import csv
import hashlib
import io
import json
import os
import re
import shutil
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit
from flask import Flask, jsonify, render_template, request, redirect, url_for, send_file, abort
from markupsafe import escape
from .db import connect, init_db, row_dict, ROOT, refresh_pipeline_stages
from .documents import parse_resume, make_packet, export_resume_text
from . import codex_client
from . import discovery as job_discovery
from .job_sources import fetch_job_description
from .scoring import extract_requirements, score
from .tracker import STATUSES, now, job_id, event_type, normalize_status, csv_export, date_only
from .resume_versions import list_versions, record_version
from . import submission as application_submission

_worker_lock = threading.Lock()
_worker_started = False
_scheduler_started = False
_background_scheduler = None

def _append_run_log(run_id, message, progress=None, iteration=None):
    round_match = re.search(r"Starting optimization round (\d+)", str(message))
    if round_match:
        iteration = int(round_match[1])
    with connect() as db:
        row = db.execute("SELECT logs_json,progress,iteration FROM optimizer_runs WHERE id=?", (run_id,)).fetchone()
        if not row: return
        logs = json.loads(row["logs_json"])
        logs.append({"at": now(), "message": str(message)[:1200]})
        db.execute("UPDATE optimizer_runs SET logs_json=?,progress=?,iteration=?,updated_at=? WHERE id=?",
                   (json.dumps(logs[-300:], ensure_ascii=False), row["progress"] if progress is None else progress,
                    row["iteration"] if iteration is None else iteration, now(), run_id))

def _auto_submit_optimized_job(jid, version_id):
    """Submit an optimized application only through an opted-in authorized adapter.

    This is deliberately a no-op for sources without a registered adapter. The
    user enables a source in settings; the adapter must still confirm every
    required answer and pass its CAPTCHA/MFA/validation preflight.
    """
    config = job_discovery.settings()
    if not config.get("auto_apply") or config.get("monitor_state") != "running":
        return
    with connect() as db:
        job_row = db.execute("SELECT * FROM jobs WHERE id=?", (jid,)).fetchone()
        version_row = db.execute("SELECT * FROM resume_versions WHERE id=? AND job_id=?", (version_id, jid)).fetchone()
        if not job_row or not version_row:
            return
        job, version = dict(job_row), dict(version_row)
        source = (job.get("portal") or "").strip().lower()
        if source not in config.get("auto_apply_sources", []) or source not in application_submission.ADAPTERS:
            return
        if job.get("applied_at") or not version.get("evidence_valid") or not version.get("approved"):
            return
        pending = db.execute("SELECT 1 FROM application_events WHERE job_id=? AND event_type='submission' AND state IN ('submitted','uncertain') LIMIT 1", (jid,)).fetchone()
        if pending:
            return
        today = now()[:10]
        submitted_today = db.execute("SELECT COUNT(*) FROM application_events WHERE event_type='submission' AND state='submitted' AND substr(created_at,1,10)=?", (today,)).fetchone()[0]
        if submitted_today >= int(config.get("max_applications_per_day", 5)):
            db.execute("INSERT INTO application_events(id,job_id,event_type,state,source,resume_version_id,score_snapshot,content_sha256,detail,created_at) VALUES(?,?,'submission','paused',?,?,?,?,?,?)",
                       (uuid.uuid4().hex, jid, job["portal"], version["id"], version["match_score"], version["content_sha256"], "Daily auto-submit limit reached; review this application manually.", now()))
            return
        packet_file = (ROOT / version["file_path"]).resolve()
        if not packet_file.is_relative_to((ROOT / "applications").resolve()) or not packet_file.is_file():
            return
        digest = hashlib.sha256(packet_file.read_bytes()).hexdigest()
        if digest != version["content_sha256"]:
            return
        answer_rows = db.execute("SELECT * FROM saved_answers WHERE verified=1").fetchall()
        answers = []
        for answer_row in answer_rows:
            answer = dict(answer_row)
            answer["source_fact_ids"] = json.loads(answer.pop("source_fact_ids_json"))
            answers.append(answer)
    try:
        # Both the source and this exact resume version must be approved.
        # The adapter must also confirm the required application answers.
        result = application_submission.submit(job, version, answers)
    except Exception as exc:
        result = {"state": "uncertain", "reason": f"Submission outcome could not be confirmed: {str(exc)[:400]}"}
    applied_at = now()
    state = result.get("state", "uncertain")
    if state == "submitted" and result.get("provider_reference"):
        with connect() as db:
            db.execute("UPDATE jobs SET status='Applied',applied_at=?,submitted_resume_version_id=?,submitted_resume_score=?,submitted_resume_sha256=?,updated_at=? WHERE id=?",
                       (applied_at, version["id"], version["match_score"], version["content_sha256"], applied_at, jid))
            db.execute("INSERT INTO application_events(id,job_id,event_type,state,source,resume_version_id,score_snapshot,content_sha256,provider_reference,created_at) VALUES(?,?,'submission','submitted',?,?,?,?,?,?)",
                       (uuid.uuid4().hex, jid, job["portal"], version["id"], version["match_score"], version["content_sha256"], result["provider_reference"], applied_at))
            update_outbox(db, dict(db.execute("SELECT * FROM jobs WHERE id=?", (jid,)).fetchone()))
        return
    if state not in {"handoff", "needs_user", "paused", "failed", "uncertain"}:
        state = "uncertain"
    with connect() as db:
        db.execute("INSERT INTO application_events(id,job_id,event_type,state,source,resume_version_id,score_snapshot,content_sha256,detail,created_at) VALUES(?,?,'submission',?,?,?,?,?,?,?)",
                   (uuid.uuid4().hex, jid, state, job["portal"], version["id"], version["match_score"], version["content_sha256"], str(result.get("reason", "Adapter did not confirm submission."))[:1000], applied_at))

def _run_optimization(run_id, jid):
    try:
        with connect() as db:
            row = db.execute("SELECT * FROM jobs WHERE id=?", (jid,)).fetchone()
        if not row: raise codex_client.CodexError("Job was removed.")
        job = dict(row); requirements = json.loads(job["requirements_json"])
        if not job["description_complete"]: raise codex_client.CodexError("Add the full job description before optimizing an alert listing.")
        if not requirements.get("frozen"): raise codex_client.CodexError("Freeze and review requirements before optimizing.")
        if not job["packet_path"]: raise codex_client.CodexError("Generate a resume packet before optimizing.")
        packet = (ROOT / job["packet_path"]).resolve()
        applications_root = (ROOT / "applications").resolve()
        if not packet.is_relative_to(applications_root) or not packet.is_dir():
            raise codex_client.CodexError("The saved application packet path is outside the applications folder.")
        def cancelled():
            with connect() as db:
                state = db.execute("SELECT cancel_requested FROM optimizer_runs WHERE id=?", (run_id,)).fetchone()
            return not state or bool(state[0])
        _append_run_log(run_id, "Checking local Codex CLI authentication…", progress=5)
        result = codex_client.optimize(run_id, packet, requirements, job["profile_score"] or 0,
                                       job["resume_score"] or 0,
                                       lambda msg: _append_run_log(run_id, msg, progress=35), cancelled,
                                       target_score=job_discovery.settings().get("target_ats_score", 95),
                                       max_passes=job_discovery.settings().get("optimization_passes", 3))
        if cancelled(): raise codex_client.CodexError("Optimization cancelled.")
        with (packet / "Resume.txt").open("r", encoding="utf-8") as f: baseline = f.read()
        if result["improved"]:
            baseline_copy = packet / "Resume_Baseline.txt"
            if not baseline_copy.exists(): baseline_copy.write_text(baseline, encoding="utf-8")
            (packet / "Resume.txt").write_text(result["resume_text"], encoding="utf-8")
        # Keep a versioned, reviewable export for every successful CLI run.
        prior_versions = list(packet.glob("Resume_Optimized_v*.txt"))
        version = len(prior_versions) + 1
        files = export_resume_text(packet, result["resume_text"], version)
        history_path = packet / "Optimization_History.json"
        history = json.loads(history_path.read_text(encoding="utf-8")) if history_path.exists() else []
        history.extend(result["history"])
        history_path.write_text(json.dumps(history, indent=2, ensure_ascii=False), encoding="utf-8")
        resume_profile = json.loads((packet / "Resume.json").read_text(encoding="utf-8"))
        final_assessment = score(requirements, json.dumps(resume_profile, ensure_ascii=False), result["resume_text"])
        report = packet / "ATS_Report.md"
        report_lines = [f"# Resume match report: {job['company']} - {job['role']}", "",
                        f"Candidate fit: {job['profile_score'] or 0}%",
                        f"Baseline resume match: {job['initial_score'] if job['initial_score'] is not None else job['resume_score'] or 0}%",
                        f"Final resume match: {result['resume_score']}%", "",
                        "Custom estimate only; not an employer ATS score.", "", "## Category detail"]
        for category, detail in final_assessment["details"].items():
            report_lines.append(f"- {category.replace('_', ' ').title()}: {len(detail['matched_resume'])}/{detail['applicable']} resume items matched; {len(detail['matched_profile'])}/{detail['applicable']} profile items matched")
        report_lines += ["", "## Mandatory gaps"] + (["- " + x for x in final_assessment["mandatory_gaps"]] or ["No mandatory gaps identified by the frozen requirement set."])
        report.write_text("\n".join(report_lines) + "\n", encoding="utf-8")
        changes = packet / "Changes.md"
        previous_changes = changes.read_text(encoding="utf-8") if changes.exists() else "# Changes\n"
        change_summary = f"\n\n## Codex optimization run\n\n- Passes attempted: {result['passes']}\n- Best valid resume match: {result['resume_score']}%\n- Improved over baseline: {'Yes' if result['improved'] else 'No'}\n- Evidence-linked output kept; review each claim before applying.\n"
        changes.write_text(previous_changes.rstrip() + change_summary, encoding="utf-8")
        with connect() as db:
            record_version(db, jid, job["packet_path"], result["resume_score"], "codex-optimized", run_id)
            version_id = db.execute("SELECT id FROM resume_versions WHERE job_id=? ORDER BY version_no DESC LIMIT 1", (jid,)).fetchone()[0]
            db.execute("UPDATE jobs SET resume_score=?,updated_at=? WHERE id=?", (result["resume_score"], now(), jid))
            update_outbox(db, dict(db.execute("SELECT * FROM jobs WHERE id=?", (jid,)).fetchone()))
            db.execute("UPDATE optimizer_runs SET status='completed',progress=100,best_score=?,iteration=?,updated_at=? WHERE id=?",
                       (result["resume_score"], result["passes"], now(), run_id))
        _append_run_log(run_id, "Optimization complete. Review all output files before applying.", progress=100)
        _auto_submit_optimized_job(jid, version_id)
    except Exception as exc:
        message = str(exc) or exc.__class__.__name__
        with connect() as db:
            row = db.execute("SELECT cancel_requested FROM optimizer_runs WHERE id=?", (run_id,)).fetchone()
            status = "cancelled" if row and row[0] else "failed"
            db.execute("UPDATE optimizer_runs SET status=?,error=?,updated_at=? WHERE id=?", (status, message[:2000], now(), run_id))
        _append_run_log(run_id, message)

def _optimization_worker():
    while True:
        automatic_enabled = bool(job_discovery.settings().get("enabled"))
        with connect() as db:
            run = db.execute("SELECT id,job_id FROM optimizer_runs WHERE status='queued' AND (automatic=0 OR ?=1) ORDER BY created_at LIMIT 1", (int(automatic_enabled),)).fetchone()
            if run:
                db.execute("UPDATE optimizer_runs SET status='running',updated_at=? WHERE id=? AND status='queued'", (now(), run["id"]))
        if run:
            _run_optimization(run["id"], run["job_id"])
        else:
            threading.Event().wait(1)

def _start_worker():
    global _worker_started, _scheduler_started, _background_scheduler
    with _worker_lock:
        if _worker_started: return
        with connect() as db:
            # A process restart cannot resume a live subprocess. Make recovery visible.
            rows = db.execute("SELECT id FROM optimizer_runs WHERE status='running'").fetchall()
            for row in rows:
                db.execute("UPDATE optimizer_runs SET status='interrupted',error='App restarted while Codex was running. Start a new optimization run.',updated_at=? WHERE id=?", (now(), row["id"]))
            for row in db.execute("SELECT id,logs_json FROM discovery_runs WHERE status='running' AND finished_at IS NULL").fetchall():
                logs = json.loads(row["logs_json"])
                logs.append("The backend restarted before this scan finished. Start a new scan to retry.")
                db.execute("UPDATE discovery_runs SET status='interrupted',finished_at=?,logs_json=?,error='Backend restarted during scan.' WHERE id=?", (now(), json.dumps(logs), row["id"]))
        thread = threading.Thread(target=_optimization_worker, name="resume-optimizer", daemon=True)
        thread.start()
        _worker_started = True
        if not _scheduler_started:
            from apscheduler.schedulers.background import BackgroundScheduler
            scheduler = BackgroundScheduler(timezone=timezone.utc)
            scheduler.add_job(_discovery_tick, "interval", seconds=15, id="discovery", max_instances=1, coalesce=True, misfire_grace_time=600)
            scheduler.add_job(_sheets_sync_tick, "interval", seconds=60, id="sheets-sync", max_instances=1, coalesce=True, misfire_grace_time=600)
            scheduler.add_job(_gmail_sync_tick, "interval", seconds=300, id="gmail-sync", max_instances=1, coalesce=True, misfire_grace_time=900)
            from .gmail_alerts import tick as job_alert_tick
            scheduler.add_job(job_alert_tick, "interval", seconds=30, id="gmail-job-alerts", max_instances=1, coalesce=True, misfire_grace_time=600)
            scheduler.start()
            _background_scheduler = scheduler
            _scheduler_started = True

def _record_scheduler_error(key, exc):
    with connect() as db:
        db.execute("INSERT INTO app_settings(key,value_json,updated_at) VALUES(?,?,?) ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json,updated_at=excluded.updated_at", (key, json.dumps(str(exc)), now()))


def _clear_scheduler_error(key):
    with connect() as db:
        db.execute("UPDATE app_settings SET value_json=?,updated_at=? WHERE key=?", (json.dumps(""), now(), key))

def _discovery_tick():
    try:
        from .workflow import requeue_recent_jobs
        requeue_recent_jobs()
        config = job_discovery.settings()
        current = datetime.now(timezone.utc)
        last = None
        if config.get("last_run"):
            try: last = datetime.fromisoformat(config["last_run"].replace("Z", "+00:00"))
            except ValueError: last = None
        due = bool(config.get("run_now")) or (config.get("enabled") and config.get("feed_urls") and (last is None or (current-last).total_seconds() >= int(config["interval_minutes"])*60))
        if due and config.get("feed_urls"):
            config["run_now"] = False
            job_discovery.save_settings(config)
            job_discovery.run_once()
    except Exception as exc:
        _record_scheduler_error("discovery_error", exc)

def _sheets_sync_tick():
    try:
        from .workflow import sync_enabled
        if not sync_enabled(): return
        from . import google_workspace
        if google_workspace.status()["connected"]:
            result = google_workspace.sync_pending()
            if result.get("status") == "completed":
                _clear_scheduler_error("google_sheets_error")
    except Exception as exc:
        _record_scheduler_error("google_sheets_error", exc)

def _gmail_sync_tick():
    try:
        from .workflow import sync_enabled
        if not sync_enabled(): return
        from . import google_workspace
        if google_workspace.status()["gmail_enabled"]:
            result = google_workspace.sync_gmail()
            if result.get("status") == "completed":
                _clear_scheduler_error("google_gmail_error")
    except Exception as exc:
        _record_scheduler_error("google_gmail_error", exc)

def profile_data():
    path = ROOT / "profile" / "career_profile.json"
    defaults = {"name":"", "email":"", "phone":"", "location":"", "summary":"", "notice_period":"", "work_authorization":"", "compensation_expectation":"", "relocation":""}
    with connect() as db:
        row = db.execute("SELECT value_json FROM app_settings WHERE key='career_profile'").fetchone()
    if row: return {**defaults, **json.loads(row[0])}
    # Import an existing local JSON profile into SQLite once for compatibility.
    if path.exists():
        try: value = {**defaults, **json.loads(path.read_text(encoding="utf-8"))}
        except (OSError, json.JSONDecodeError): value = defaults
        with connect() as db:
            db.execute("INSERT OR IGNORE INTO app_settings(key,value_json,updated_at) VALUES('career_profile',?,?)", (json.dumps(value, ensure_ascii=False), now()))
        return value
    return defaults

def store_profile(value):
    with connect() as db:
        db.execute("INSERT INTO app_settings(key,value_json,updated_at) VALUES('career_profile',?,?) ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json,updated_at=excluded.updated_at",
                   (json.dumps(value, ensure_ascii=False), now()))

def validate_job_url(value):
    if not value: return True
    try: parts = urlsplit(value)
    except ValueError: return False
    return parts.scheme.lower() in ("http", "https") and bool(parts.hostname) and not parts.username and not parts.password

def fact_text(facts):
    return "\n".join(f"{x['label']}\n{x['value']}" for x in facts)

def get_facts(verified=None):
    with connect() as db:
        q = "SELECT * FROM profile_facts"
        if verified is not None: q += " WHERE verified=?"
        return [dict(x) for x in db.execute(q, (() if verified is None else (int(verified),))).fetchall()]

def get_jobs():
    with connect() as db:
        refresh_pipeline_stages(db)
        rows = [dict(x) for x in db.execute("SELECT * FROM jobs ORDER BY created_at DESC").fetchall()]
        outbox = {x["job_id"]: x["state"] for x in db.execute("SELECT job_id,state FROM sync_outbox")}
        for x in rows:
            x["requirements"] = json.loads(x.pop("requirements_json"))
            x["sync_state"] = outbox.get(x["id"], "pending")
            x["interview_ever"] = bool(x["interview_ever"])
        return rows

def save_master_resume(filename, raw):
    safe_suffix = Path(filename).suffix.lower()
    if safe_suffix not in {".pdf", ".docx", ".txt", ".md"}:
        raise ValueError("Use a PDF, DOCX, TXT, or Markdown resume.")
    text = parse_resume(filename, raw)
    if not text.strip():
        raise ValueError("No selectable text was found. Add evidence facts manually or use an OCR text version.")
    resume_dir = ROOT / "profile" / "private"
    resume_dir.mkdir(parents=True, exist_ok=True)
    saved_resume = resume_dir / f"master_resume{safe_suffix}"
    archive_dir = resume_dir / "archive"
    archive_dir.mkdir(parents=True, exist_ok=True)
    archived_sources = []
    for old_resume in resume_dir.glob("master_resume.*"):
        if old_resume.is_file():
            archive_path = archive_dir / f"{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}_{old_resume.name}"
            shutil.copy2(old_resume, archive_path)
            archived_sources.append((archive_path.relative_to(ROOT).as_posix(), hashlib.sha256(old_resume.read_bytes()).hexdigest()))
            old_resume.unlink(missing_ok=True)
    saved_resume.write_bytes(raw)
    timestamp = now()
    digest = hashlib.sha256(raw).hexdigest()
    with connect() as db:
        for archive_path, old_digest in archived_sources:
            db.execute("UPDATE master_resume_sources SET file_path=?,is_current=0 WHERE content_sha256=?", (archive_path, old_digest))
        db.execute("UPDATE master_resume_sources SET is_current=0 WHERE is_current=1")
        db.execute("INSERT INTO master_resume_sources(id,original_filename,file_path,content_sha256,is_current,uploaded_at) VALUES(?,?,?,?,1,?)",
                   (uuid.uuid4().hex, Path(filename).name, saved_resume.relative_to(ROOT).as_posix(), digest, timestamp))
        db.execute("DELETE FROM profile_facts WHERE category='master_resume'")
        db.execute("INSERT INTO profile_facts(id,category,label,value,evidence,verified) VALUES(?,?,?,?,?,0)",
                   (uuid.uuid4().hex, "master_resume", "Imported master resume", text, f"User uploaded {Path(filename).name}"))
    return {"filename": saved_resume.name, "characters_extracted": len(text), "verified": False}

def update_outbox(db, job):
    payload = {"job_id": job["id"], "company": job["company"], "role": job["role"], "portal": job["portal"], "url": job["url"], "location": job["location"], "processed_date": job["created_at"][:10], "applied_date": job["applied_at"], "candidate_fit": job["profile_score"], "initial_ats": job["initial_score"], "final_ats": job["resume_score"], "submitted_resume_score": job.get("submitted_resume_score"), "submitted_resume_version_id": job.get("submitted_resume_version_id", ""), "status": job["status"], "resume_link": job.get("google_drive_url") or job["packet_path"], "last_response": job["last_response"], "follow_up_date": job["follow_up"], "interview_ever": bool(job["interview_ever"]), "notes": job["notes"]}
    db.execute("INSERT INTO sync_outbox(job_id,payload_json,state,attempts,updated_at,last_error) VALUES(?,?,'pending',0,?,'') ON CONFLICT(job_id) DO UPDATE SET payload_json=excluded.payload_json,state='pending',updated_at=excluded.updated_at", (job["id"], json.dumps(payload, ensure_ascii=False), now()))

def create_app(start_worker=True):
    init_db()
    worker_enabled = os.environ.get("JOB_TRACKER_ENABLE_WORKER", "true").strip().lower() not in {"0", "false", "no", "off"}
    if start_worker and worker_enabled:
        _start_worker()
    app = Flask(__name__)
    from .companion import bp as companion_blueprint
    app.register_blueprint(companion_blueprint)
    from .answer_guide import bp as answer_guide_blueprint
    app.register_blueprint(answer_guide_blueprint)
    from .workflow import bp as workflow_blueprint
    app.register_blueprint(workflow_blueprint)
    from .handoffs import bp as handoff_blueprint
    app.register_blueprint(handoff_blueprint)
    from .gmail_alerts import bp as gmail_alert_blueprint
    app.register_blueprint(gmail_alert_blueprint)
    app.config["MAX_CONTENT_LENGTH"] = 12 * 1024 * 1024

    @app.get("/")
    def home():
        jobs = get_jobs(); facts = get_facts()
        applied = [x for x in jobs if x["applied_at"]]
        with connect() as db:
            pending_emails = db.execute("SELECT COUNT(*) FROM email_events WHERE match_state='ambiguous'").fetchone()[0]
            pending_sync = db.execute("SELECT COUNT(*) FROM sync_outbox WHERE state='pending'").fetchone()[0]
            events = [dict(x) for x in db.execute("SELECT * FROM email_events ORDER BY received_at DESC LIMIT 100").fetchall()]
            discovery_runs = [dict(x) for x in db.execute("SELECT * FROM discovery_runs ORDER BY started_at DESC LIMIT 10").fetchall()]
            saved_answers = [dict(x) for x in db.execute("SELECT * FROM saved_answers ORDER BY updated_at DESC").fetchall()]
        discovery_config = job_discovery.settings()
        master_resume_facts = [x for x in facts if x["category"] == "master_resume"]
        master_uploaded = bool(master_resume_facts)
        master_verified = any(bool(x["verified"]) for x in master_resume_facts)
        master_resume_path = next(iter((ROOT / "profile" / "private").glob("master_resume.*")), None)
        for run in discovery_runs:
            run["logs"] = json.loads(run.pop("logs_json"))
        return render_template("index.html", jobs=jobs, facts=facts, profile=profile_data(), statuses=STATUSES,
                               applied=len(applied), interviews=sum(bool(x["interview_ever"]) for x in jobs),
                               offers=sum(x["status"] == "Offer Received" for x in jobs), pending_emails=pending_emails,
                               pending_sync=pending_sync, events=events, codex_status=codex_client.status(),
                               saved_answers=saved_answers,
                               discovery_config=discovery_config, discovery_runs=discovery_runs,
                               master_uploaded=master_uploaded, master_verified=master_verified,
                               master_resume_filename=master_resume_path.name if master_resume_path else "")

    @app.post("/profile")
    def save_profile():
        p = profile_data()
        for key in ("name", "email", "phone", "location", "summary", "notice_period", "work_authorization", "compensation_expectation", "relocation"):
            p[key] = request.form.get(key, "").strip()
        store_profile(p)
        return redirect(url_for("home") + "#profile")

    @app.post("/facts")
    def add_fact():
        label, value = request.form.get("label", "").strip(), request.form.get("value", "").strip()
        if not label or not value: return "Fact label and value are required.", 400
        import uuid
        with connect() as db:
            db.execute("INSERT INTO profile_facts(id,category,label,value,evidence,verified) VALUES(?,?,?,?,?,?)",
                       (uuid.uuid4().hex, request.form.get("category", "experience"), label, value,
                        request.form.get("evidence", "").strip(), int(request.form.get("verified") == "on")))
        return redirect(url_for("home") + "#profile")

    @app.post("/answers")
    def add_saved_answer():
        question = re.sub(r"\s+", " ", request.form.get("question", "").strip())[:500]
        answer = request.form.get("answer", "").strip()[:4000]
        category = request.form.get("category", "general").strip().lower()[:80] or "general"
        if not question or not answer: return "Question and answer are required.", 400
        normalized = re.sub(r"[^a-z0-9]+", " ", question.lower()).strip()
        timestamp = now()
        with connect() as db:
            db.execute("INSERT INTO saved_answers(id,question,normalized_question,answer,category,verified,source_fact_ids_json,created_at,updated_at) VALUES(?,?,?,?,?,?,'[]',?,?) ON CONFLICT(normalized_question) DO UPDATE SET question=excluded.question,answer=excluded.answer,category=excluded.category,verified=excluded.verified,updated_at=excluded.updated_at",
                       (uuid.uuid4().hex, question, normalized, answer, category, int(request.form.get("verified") == "on"), timestamp, timestamp))
        return redirect(url_for("home") + "#answers")

    @app.post("/answers/<answer_id>/delete")
    def delete_saved_answer(answer_id):
        with connect() as db: db.execute("DELETE FROM saved_answers WHERE id=?", (answer_id,))
        return redirect(url_for("home") + "#answers")

    @app.post("/facts/<fact_id>/verify")
    def verify_fact(fact_id):
        with connect() as db: db.execute("UPDATE profile_facts SET verified=1 WHERE id=?", (fact_id,))
        return redirect(url_for("home") + "#profile")

    @app.post("/facts/<fact_id>/delete")
    def delete_fact(fact_id):
        with connect() as db: db.execute("DELETE FROM profile_facts WHERE id=?", (fact_id,))
        return redirect(url_for("home") + "#profile")

    @app.post("/resume")
    def upload_resume():
        f = request.files.get("resume")
        if not f or not f.filename: return "Choose a resume file.", 400
        try: save_master_resume(f.filename, f.read())
        except Exception as e: return str(e), 400
        return redirect(url_for("home") + "#profile")

    @app.post("/jobs")
    def add_job():
        company, role, description = (request.form.get(x, "").strip() for x in ("company", "role", "description"))
        url = request.form.get("url", "").strip()
        if not company or not role: return "Company and role are required.", 400
        if not validate_job_url(url): return "Job URLs must use HTTP or HTTPS and cannot include credentials.", 400
        if not description and url:
            try: description = fetch_job_description(url)
            except ValueError as exc: return str(exc), 400
        if not description: return "Paste the job description or provide a publicly accessible job URL.", 400
        jid = job_id(company, role, url, request.form.get("portal_job_id", "").strip(), description)
        reqs = extract_requirements(description, company, role, request.form.get("location", "").strip())
        reqs["mandatory"] = [x.strip() for x in request.form.get("mandatory", "").splitlines() if x.strip()] or reqs["mandatory"]
        reqs["preferred"] = [x.strip() for x in request.form.get("preferred", "").splitlines() if x.strip()] or reqs["preferred"]
        reqs["responsibilities"] = [x.strip() for x in request.form.get("responsibilities", "").splitlines() if x.strip()] or reqs["responsibilities"]
        reqs["qualifications"] = [x.strip() for x in request.form.get("qualifications", "").splitlines() if x.strip()] or reqs["qualifications"]
        reqs["frozen"] = request.form.get("freeze") == "on"
        verified = get_facts(True); p = profile_data()
        prof_text = fact_text(verified) + "\n" + json.dumps(p, ensure_ascii=False)
        res_text = fact_text([x for x in verified if x["category"] in ("master_resume", "experience", "skills", "projects", "education", "achievement")])
        result = score(reqs, prof_text, res_text)
        timestamp = now()
        with connect() as db:
            existing = db.execute("SELECT * FROM jobs WHERE id=?", (jid,)).fetchone()
            if existing:
                return redirect(url_for("home") + "#jobs")
            db.execute("INSERT INTO jobs(id,company,role,portal,url,location,description,requirements_json,profile_score,initial_score,resume_score,status,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?, 'Resume Ready',?,?)",
                       (jid, company, role, request.form.get("portal", "").strip(), url, request.form.get("location", "").strip(), description, json.dumps(reqs, ensure_ascii=False), result["candidate_fit"], result["resume_match"], result["resume_match"], timestamp, timestamp))
            row = dict(db.execute("SELECT * FROM jobs WHERE id=?", (jid,)).fetchone()); update_outbox(db, row)
        return redirect(url_for("job_detail", jid=jid))

    @app.get("/jobs/<jid>")
    def job_detail(jid):
        with connect() as db:
            row = db.execute("SELECT * FROM jobs WHERE id=?", (jid,)).fetchone()
        if not row: abort(404)
        job = dict(row); reqs = json.loads(job["requirements_json"])
        facts = get_facts(True); p = profile_data()
        res = fact_text([x for x in facts if x["category"] in ("master_resume", "experience", "skills", "projects", "education", "achievement")])
        result = score(reqs, fact_text(facts) + "\n" + json.dumps(p, ensure_ascii=False), res)
        with connect() as db:
            recent_run = db.execute("SELECT id FROM optimizer_runs WHERE job_id=? ORDER BY created_at DESC LIMIT 1", (jid,)).fetchone()
            versions = list_versions(db, jid)
        packet_dir = (ROOT / job["packet_path"]).resolve() if job["packet_path"] else None
        packet_files = {p.name for p in packet_dir.iterdir() if p.is_file()} if packet_dir and packet_dir.is_dir() else set()
        return render_template("job.html", job=job, requirements=reqs, result=result, statuses=STATUSES,
                               recent_run=recent_run["id"] if recent_run else None,
                               resume_versions=versions,
                               packet_files=packet_files,
                               codex_status=codex_client.status())

    @app.post("/jobs/<jid>/requirements")
    def update_requirements(jid):
        with connect() as db:
            row = db.execute("SELECT * FROM jobs WHERE id=?", (jid,)).fetchone()
            if not row: abort(404)
            req = json.loads(row["requirements_json"])
            for key in ("mandatory", "preferred", "responsibilities", "qualifications", "keywords"):
                req[key] = [x.strip() for x in request.form.get(key, "").splitlines() if x.strip()]
            req["frozen"] = request.form.get("frozen") == "on"
            facts = get_facts(True); p = profile_data()
            res = fact_text([x for x in facts if x["category"] in ("master_resume", "experience", "skills", "projects", "education", "achievement")])
            result = score(req, fact_text(facts) + "\n" + json.dumps(p, ensure_ascii=False), res)
            db.execute("UPDATE jobs SET requirements_json=?,profile_score=?,initial_score=CASE WHEN packet_path='' THEN ? ELSE initial_score END,resume_score=?,updated_at=? WHERE id=?", (json.dumps(req, ensure_ascii=False), result["candidate_fit"], result["resume_match"], result["resume_match"], now(), jid))
            row = dict(db.execute("SELECT * FROM jobs WHERE id=?", (jid,)).fetchone()); update_outbox(db, row)
        return redirect(url_for("job_detail", jid=jid))

    @app.post("/jobs/<jid>/packet")
    def generate_packet(jid):
        with connect() as db:
            row = db.execute("SELECT * FROM jobs WHERE id=?", (jid,)).fetchone()
            if not row: abort(404)
            job = dict(row); req = json.loads(job["requirements_json"])
            if not req.get("frozen"): return "Freeze reviewed requirements before generating the packet.", 409
            facts, p = get_facts(True), profile_data()
            resume_facts = [x for x in facts if x["category"] in ("master_resume", "experience", "skills", "projects", "education", "achievement")]
            result = score(req, fact_text(facts) + "\n" + json.dumps(p, ensure_ascii=False), fact_text(resume_facts))
            packet = make_packet(job, req, result, resume_facts, p)
            db.execute("UPDATE jobs SET packet_path=?,profile_score=?,initial_score=COALESCE(initial_score,?),resume_score=?,updated_at=? WHERE id=?", (packet, result["candidate_fit"], result["resume_match"], result["resume_match"], now(), jid))
            record_version(db, jid, packet, result["resume_match"], "job-baseline")
            row = dict(db.execute("SELECT * FROM jobs WHERE id=?", (jid,)).fetchone()); update_outbox(db, row)
        return redirect(url_for("job_detail", jid=jid))

    @app.post("/jobs/<jid>/optimize")
    def queue_optimization(jid):
        cli_state = codex_client.status()
        if not cli_state["ready"]:
            return jsonify(error=cli_state["message"], integration=cli_state), 503
        with connect() as db:
            job = db.execute("SELECT * FROM jobs WHERE id=?", (jid,)).fetchone()
            if not job: return jsonify(error="Job not found"), 404
            if not job["description_complete"]: return jsonify(error="Add the full job description before optimization."), 409
            req = json.loads(job["requirements_json"])
            if not req.get("frozen"): return jsonify(error="Review and freeze requirements first."), 409
            if not job["packet_path"]: return jsonify(error="Generate the resume packet first."), 409
            active = db.execute("SELECT id FROM optimizer_runs WHERE job_id=? AND status IN ('queued','running') ORDER BY created_at DESC LIMIT 1", (jid,)).fetchone()
            if active: return jsonify(run_id=active["id"], status="already_running"), 200
            run_id = uuid.uuid4().hex
            timestamp = now()
            db.execute("INSERT INTO optimizer_runs(id,job_id,status,progress,iteration,best_score,logs_json,created_at,updated_at) VALUES(?,?,'queued',0,0,?,'[]',?,?)",
                       (run_id, jid, job["resume_score"], timestamp, timestamp))
        return jsonify(run_id=run_id, status="queued"), 202

    @app.get("/api/integrations")
    def integration_status():
        from . import google_workspace, companion
        errors = {}
        providers = {
            "codex": lambda: codex_client.status(force_refresh=True) if request.args.get("refresh") == "1" else codex_client.status(),
            "google": google_workspace.status, "companion": companion.setup_data,
            "submission": application_submission.capabilities,
        }
        result = {}
        for name, provider in providers.items():
            try:
                result[name] = provider()
            except Exception:
                result[name] = {}
                errors[name] = "Connection unavailable. Retry."
        google = result["google"]
        return jsonify(**result, errors=errors,
                       gmail={"connected": bool(google.get("gmail_enabled")), "mode": "Gmail read-only response reconciliation" if google.get("gmail_enabled") else "CSV import/manual review"},
                       sheets={"connected": bool(google.get("connected")), "mode": "Google Sheets API upsert" if google.get("connected") else "CSV export/manual upsert"})

    @app.get("/api/discovery/status")
    def discovery_status():
        config = job_discovery.settings()
        try:
            offset = max(0, int(request.args.get("offset", "0")))
        except ValueError:
            return jsonify(error="Log offset must be a number."), 400
        with connect() as db:
            include_hidden = request.args.get("include_hidden") == "1"
            hidden_only = request.args.get("hidden_only") == "1"
            where = "WHERE hidden_at IS NOT NULL" if hidden_only else ("" if include_hidden else "WHERE hidden_at IS NULL")
            runs = [dict(x) for x in db.execute(f"SELECT * FROM discovery_runs {where} ORDER BY started_at DESC,id DESC LIMIT 30 OFFSET ?", (offset,)).fetchall()]
            visible_total = db.execute(f"SELECT COUNT(*) FROM discovery_runs {where}").fetchone()[0]
            hidden_total = db.execute("SELECT COUNT(*) FROM discovery_runs WHERE hidden_at IS NOT NULL").fetchone()[0]
            total = db.execute("SELECT COUNT(*) FROM jobs WHERE portal='Public job feed'").fetchone()[0]
        for run in runs:
            run["logs"] = json.loads(run.pop("logs_json"))
            run["summary_counts"] = json.loads(run.pop("summary_counts_json") or "null")
        return jsonify(settings=config, recent_runs=runs, hidden_runs=hidden_total, discovered_total=total, total_runs=visible_total, offset=offset, has_more=offset+len(runs)<visible_total)

    @app.delete("/api/discovery/runs/<run_id>")
    def hide_discovery_run(run_id):
        # Keep the complete scan and logs in SQLite; hide only from the default UI view.
        with connect() as db:
            changed = db.execute("UPDATE discovery_runs SET hidden_at=? WHERE id=? AND hidden_at IS NULL", (now(), run_id)).rowcount
            if changed:
                db.execute("INSERT INTO log_visibility_events(id,run_id,action,created_at) VALUES(?,?,'hidden',?)", (uuid.uuid4().hex, run_id, now()))
        if not changed: return jsonify(error="Scan log was not found or is already hidden."), 404
        return jsonify(hidden=True)

    @app.post("/api/discovery/runs/hide-all")
    def hide_all_discovery_runs():
        with connect() as db:
            ids = [row[0] for row in db.execute("SELECT id FROM discovery_runs WHERE hidden_at IS NULL")]
            timestamp = now()
            db.execute("UPDATE discovery_runs SET hidden_at=? WHERE hidden_at IS NULL", (timestamp,))
            db.executemany("INSERT INTO log_visibility_events(id,run_id,action,created_at) VALUES(?,?,'hidden',?)", [(uuid.uuid4().hex, run_id, timestamp) for run_id in ids])
        return jsonify(hidden_count=len(ids))

    @app.post("/api/discovery/runs/<run_id>/restore")
    def restore_discovery_run(run_id):
        with connect() as db:
            changed = db.execute("UPDATE discovery_runs SET hidden_at=NULL WHERE id=? AND hidden_at IS NOT NULL", (run_id,)).rowcount
            if changed:
                db.execute("INSERT INTO log_visibility_events(id,run_id,action,created_at) VALUES(?,?,'restored',?)", (uuid.uuid4().hex, run_id, now()))
        if not changed: return jsonify(error="Archived scan log was not found."), 404
        return jsonify(restored=True)

    @app.post("/api/discovery/settings")
    def discovery_control():
        body = request.get_json(silent=True) or {}
        config = job_discovery.settings()
        action = body.get("action", "save")
        if action in ("save", "start", "pause", "stop", "run_now"):
            sources = body.get("feed_urls", config["feed_urls"])
            if not isinstance(sources, list) or any(not isinstance(source, str) for source in sources):
                return jsonify(error="Enter one feed or API URL per line.", field="feed_urls"), 400
            config["feed_urls"] = list(dict.fromkeys(source.strip() for source in sources if source.strip()))
            config["job_titles"] = [str(x).strip() for x in body.get("job_titles", config["job_titles"]) if str(x).strip()]
            config["locations"] = [str(x).strip() for x in body.get("locations", config["locations"]) if str(x).strip()]
            try:
                config["interval_minutes"] = max(15, min(1440, int(body.get("interval_minutes", config["interval_minutes"]))))
                config["experience_min"] = max(0, min(40, int(body.get("experience_min", config["experience_min"]))))
                config["experience_max"] = max(config["experience_min"], min(40, int(body.get("experience_max", config["experience_max"]))))
                config["minimum_fit"] = max(0, min(100, float(body.get("minimum_fit", config["minimum_fit"]))))
                config["target_ats_score"] = max(0, min(100, float(body.get("target_ats_score", config["target_ats_score"]))))
                config["optimization_passes"] = max(1, min(3, int(body.get("optimization_passes", config.get("optimization_passes", 3)))))
                config["max_optimizations_per_day"] = max(1, min(10, int(body.get("max_optimizations_per_day", config["max_optimizations_per_day"]))))
                config["max_applications_per_day"] = max(1, min(20, int(body.get("max_applications_per_day", config["max_applications_per_day"]))))
            except (TypeError, ValueError): return jsonify(error="Discovery settings contain an invalid numeric value."), 400
            config["auto_optimize"] = bool(body.get("auto_optimize", config["auto_optimize"]))
            if "related_roles" in body:
                if not isinstance(body["related_roles"], bool): return jsonify(error="related_roles must be true or false."), 400
                config["related_roles"] = body["related_roles"]
            selected_sources = body.get("auto_apply_sources", config.get("auto_apply_sources", []))
            if not isinstance(selected_sources, list): return jsonify(error="auto_apply_sources must be a list."), 400
            unsupported = [str(x) for x in selected_sources if str(x).strip().lower() not in application_submission.ADAPTERS]
            if unsupported:
                return jsonify(error="No authorized submission adapter is installed for: " + ", ".join(unsupported)), 409
            config["auto_apply_sources"] = [str(x).strip().lower() for x in selected_sources]
            config["auto_apply"] = bool(config["auto_apply_sources"])
        if action in {"save", "start", "run_now"}:
            try:
                for source in config["feed_urls"]:
                    job_discovery.validate_source_url(source)
            except ValueError as exc:
                return jsonify(error=str(exc), field="feed_urls"), 400
        if action == "start":
            from . import gmail_alerts
            if not config["feed_urls"] and not gmail_alerts.settings()["enabled"]: return jsonify(error="Add a supported feed/API or enable Gmail job alerts first."), 400
            if gmail_alerts.settings()["enabled"]: gmail_alerts.configure(run_requested=True)
            config["enabled"] = True; config["monitor_state"] = "running"; config["run_now"] = bool(config["feed_urls"])
        elif action == "pause":
            config["enabled"] = False; config["monitor_state"] = "paused"; config["run_now"] = False
            from . import gmail_alerts
            gmail_alerts.configure(run_requested=False)
        elif action == "stop":
            config["enabled"] = False; config["monitor_state"] = "stopped"; config["run_now"] = False
            from . import gmail_alerts
            gmail_alerts.configure(run_requested=False)
        elif action == "run_now":
            from . import gmail_alerts
            if not config["feed_urls"] and not gmail_alerts.settings()["enabled"]: return jsonify(error="Add a public feed/API or enable Gmail job alerts first."), 400
            if gmail_alerts.settings()["enabled"]: gmail_alerts.configure(run_requested=True)
            config["run_now"] = bool(config["feed_urls"])
        elif action != "save": return jsonify(error="Unknown action"), 400
        saved = job_discovery.save_settings(config)
        return jsonify(settings=saved)

    @app.get("/api/submission/capabilities")
    def submission_capabilities():
        return jsonify(application_submission.capabilities())

    @app.post("/api/jobs/<jid>/submit")
    def submit_job(jid):
        # An adapter must be explicitly registered for the source before an
        # application can be transmitted. No browser automation fallback exists.
        with connect() as db:
            job = db.execute("SELECT * FROM jobs WHERE id=?", (jid,)).fetchone()
            if not job: return jsonify(error="Job not found"), 404
            if not job["packet_path"]: return jsonify(error="Prepare a job-specific resume first."), 409
            version = db.execute("SELECT * FROM resume_versions WHERE job_id=? AND approved=1 ORDER BY version_no DESC LIMIT 1", (jid,)).fetchone()
            if not version: return jsonify(error="Approve a resume version before submission."), 409
            settings_row = db.execute("SELECT value_json FROM app_settings WHERE key='discovery'").fetchone()
            settings = json.loads(settings_row[0]) if settings_row else {}
            if not settings.get("auto_apply"):
                return jsonify(error="Enable auto-submit in settings first."), 409
            if (job["portal"] or "").strip().lower() not in settings.get("auto_apply_sources", []):
                return jsonify(error="Auto-submit is not enabled for this job source."), 409
            if job["applied_at"]:
                return jsonify(error="This job is already recorded as submitted."), 409
            uncertain = db.execute("SELECT 1 FROM application_events WHERE job_id=? AND event_type='submission' AND state='uncertain' LIMIT 1", (jid,)).fetchone()
            if uncertain:
                return jsonify(error="A previous submission attempt has an uncertain outcome. Verify it with the employer before trying again."), 409
            version_path = (ROOT / version["file_path"]).resolve()
            if not version_path.is_relative_to((ROOT / "applications").resolve()) or not version_path.is_file():
                return jsonify(error="Approved resume file is missing or outside the application folder."), 409
            if hashlib.sha256(version_path.read_bytes()).hexdigest() != version["content_sha256"]:
                return jsonify(error="Approved resume changed after review. Create and approve a new version."), 409
            if not version["evidence_valid"]:
                return jsonify(error="The resume did not pass evidence validation."), 409
            answer_rows = db.execute("SELECT * FROM saved_answers WHERE verified=1").fetchall()
            if not application_submission.ADAPTERS.get((job["portal"] or "").strip().lower()):
                reason = application_submission.capabilities()["message"]
                db.execute("INSERT INTO application_events(id,job_id,event_type,state,source,resume_version_id,score_snapshot,content_sha256,detail,created_at) VALUES(?,?, 'submission','handoff',?,?,?,?,?,?)",
                           (uuid.uuid4().hex, jid, job["portal"], version["id"], version["match_score"], version["content_sha256"], reason, now()))
                return jsonify(state="handoff", reason=reason, job_url=job["url"]), 409
        try:
            approved_answers = []
            for answer_row in answer_rows:
                answer = dict(answer_row)
                answer["source_fact_ids"] = json.loads(answer.pop("source_fact_ids_json"))
                approved_answers.append(answer)
            result = application_submission.submit(dict(job), dict(version), approved_answers)
        except Exception as exc:
            # A transport error may occur after the provider accepted the application.
            # Mark it uncertain and block blind retries until the user checks.
            result = {"state": "uncertain", "reason": f"Submission outcome could not be confirmed: {str(exc)[:400]}"}
        if result.get("state") != "submitted" or not result.get("provider_reference"):
            state = result.get("state", "uncertain")
            if state not in {"handoff", "needs_user", "paused", "failed", "uncertain"}: state = "uncertain"
            with connect() as db:
                db.execute("INSERT INTO application_events(id,job_id,event_type,state,source,resume_version_id,score_snapshot,content_sha256,detail,created_at) VALUES(?,?,'submission',?,?,?,?,?,?,?)",
                           (uuid.uuid4().hex, jid, state, job["portal"], version["id"], version["match_score"], version["content_sha256"], str(result.get("reason", "Provider did not confirm submission."))[:1000], now()))
            return jsonify(state=state, reason=result.get("reason", "Provider did not confirm submission.")), 409
        applied_at = now()
        with connect() as db:
            db.execute("UPDATE jobs SET status='Applied',applied_at=?,submitted_resume_version_id=?,submitted_resume_score=?,submitted_resume_sha256=?,updated_at=? WHERE id=?",
                       (applied_at, version["id"], version["match_score"], version["content_sha256"], applied_at, jid))
            db.execute("INSERT INTO application_events(id,job_id,event_type,state,source,resume_version_id,score_snapshot,content_sha256,provider_reference,created_at) VALUES(?,?,'submission','submitted',?,?,?,?,?,?)",
                       (uuid.uuid4().hex, jid, job["portal"], version["id"], version["match_score"], version["content_sha256"], result["provider_reference"], applied_at))
            update_outbox(db, dict(db.execute("SELECT * FROM jobs WHERE id=?", (jid,)).fetchone()))
        return jsonify(state="submitted", provider_reference=result["provider_reference"]), 200

    @app.get("/api/optimization/<run_id>")
    def optimization_status(run_id):
        with connect() as db:
            row = db.execute("SELECT * FROM optimizer_runs WHERE id=?", (run_id,)).fetchone()
        if not row: return jsonify(error="Run not found"), 404
        value = dict(row); value["logs"] = json.loads(value.pop("logs_json"))
        value["cancel_requested"] = bool(value["cancel_requested"])
        return jsonify(value)

    @app.post("/api/optimization/<run_id>/cancel")
    def cancel_optimization(run_id):
        with connect() as db:
            row = db.execute("SELECT status FROM optimizer_runs WHERE id=?", (run_id,)).fetchone()
            if not row: return jsonify(error="Run not found"), 404
            if row["status"] == "queued":
                db.execute("UPDATE optimizer_runs SET status='cancelled',cancel_requested=1,updated_at=? WHERE id=?", (now(), run_id))
            elif row["status"] == "running":
                db.execute("UPDATE optimizer_runs SET cancel_requested=1,updated_at=? WHERE id=?", (now(), run_id))
            else: return jsonify(status=row["status"]), 200
        codex_client.cancel(run_id)
        return jsonify(status="cancelling"), 202

    @app.get("/jobs/<jid>/download/<filename>")
    def download_resume(jid, filename):
        allowed = {"Resume.txt", "Resume.pdf", "Resume.docx", "ATS_Report.md", "Changes.md", "Codex_Optimization_Prompt.md"}
        latest = re.fullmatch(r"latest\.(txt|pdf|docx)", filename)
        if latest:
            filename = "Resume_Optimized_latest." + latest.group(1)
        if filename.startswith("Resume_Optimized_latest."):
            ext = filename.rsplit(".", 1)[-1]
            filename = ""
        if not re.fullmatch(r"Resume_Optimized_v\d+\.(txt|pdf|docx)", filename):
            if filename not in allowed and filename != "": abort(404)
        with connect() as db:
            job = db.execute("SELECT packet_path FROM jobs WHERE id=?", (jid,)).fetchone()
        if not job or not job["packet_path"]: abort(404)
        target = (ROOT / job["packet_path"] / filename).resolve()
        if not filename:
            candidates = list((ROOT / job["packet_path"]).glob(f"Resume_Optimized_v*.{ext}"))
            if candidates:
                target = max(candidates, key=lambda x: int(re.search(r"_v(\d+)", x.stem).group(1))).resolve()
            else:
                target = (ROOT / job["packet_path"] / f"Resume.{ext}").resolve()
        if not target.is_relative_to((ROOT / "applications").resolve()) or not target.is_file(): abort(404)
        return send_file(target, as_attachment=True, download_name=target.name)

    @app.post("/jobs/<jid>/status")
    def update_status(jid):
        status = normalize_status(request.form.get("status"))
        if not status: return "Invalid application status.", 400
        applied_at = request.form.get("applied_at", "").strip()
        # Applied is only set after the user confirms actual submission.
        if status in ("Applied", "Under Review", "Assessment", "Interview Scheduled", "Rejected", "Offer Received") and not applied_at:
            return "Set the confirmed submission date before choosing an applied status.", 400
        with connect() as db:
            row = db.execute("SELECT * FROM jobs WHERE id=?", (jid,)).fetchone()
            if not row: abort(404)
            original = row["applied_at"]
            applied_at = original or (applied_at + "T00:00:00+00:00" if applied_at else None)
            if status in STATUSES[1:7] and not original:
                version_id = request.form.get("resume_version_id", "").strip()
                version = (db.execute("SELECT * FROM resume_versions WHERE id=? AND job_id=?", (version_id, jid)).fetchone()
                           if version_id else db.execute("SELECT * FROM resume_versions WHERE job_id=? ORDER BY version_no DESC LIMIT 1", (jid,)).fetchone())
                if not version: return "Prepare a job-specific resume before recording the submitted application.", 409
                version_path = (ROOT / version["file_path"]).resolve()
                if (not version["evidence_valid"] or not version_path.is_relative_to((ROOT / "applications").resolve())
                        or not version_path.is_file()
                        or hashlib.sha256(version_path.read_bytes()).hexdigest() != version["content_sha256"]):
                    return "The selected resume version is missing, changed, or failed evidence validation. Prepare a new version before recording submission.", 409
                db.execute("UPDATE jobs SET submitted_resume_version_id=?,submitted_resume_score=?,submitted_resume_sha256=? WHERE id=?",
                           (version["id"], version["match_score"], version["content_sha256"], jid))
                db.execute("INSERT INTO application_events(id,job_id,event_type,state,source,resume_version_id,score_snapshot,content_sha256,detail,created_at) VALUES(?,?,'submission','user_confirmed',?,?,?,?,?,?)",
                           (uuid.uuid4().hex, jid, row["portal"], version["id"], version["match_score"], version["content_sha256"], "User confirmed that this resume version was submitted.", now()))
            db.execute("UPDATE jobs SET status=?,applied_at=?,follow_up=?,notes=?,interview_ever=MAX(interview_ever,?),updated_at=? WHERE id=?",
                       (status, applied_at, request.form.get("follow_up", "").strip() or None, request.form.get("notes", "").strip(), int(status == "Interview Scheduled"), now(), jid))
            row = dict(db.execute("SELECT * FROM jobs WHERE id=?", (jid,)).fetchone()); update_outbox(db, row)
        return redirect(url_for("job_detail", jid=jid))

    @app.post("/gmail/import")
    def gmail_import():
        uploaded = request.files.get("emails")
        if not uploaded or not uploaded.filename: return "Choose a Gmail CSV export.", 400
        try: rows = list(csv.DictReader(io.StringIO(uploaded.read().decode("utf-8-sig"))))
        except Exception as e: return f"Could not read CSV: {e}", 400
        jobs = [x for x in get_jobs() if x["applied_at"]]
        added = duplicates = ambiguous = 0
        with connect() as db:
            for item in rows:
                mid = (item.get("message_id") or item.get("Message-ID") or item.get("id") or "").strip()
                subject = (item.get("subject") or item.get("Subject") or "").strip()
                body = (item.get("body") or item.get("Body") or item.get("snippet") or "").strip()
                received = (item.get("received_at") or item.get("date") or item.get("Date") or now()).strip()
                sender = (item.get("sender") or item.get("from") or item.get("From") or "").strip()
                if not mid: mid = __import__("hashlib").sha256((sender+subject+received+body).encode()).hexdigest()
                kind = event_type(subject, body)
                matches = [j for j in jobs if j["company"].lower() in (subject + " " + body + " " + sender).lower()]
                match = matches[0] if len(matches) == 1 else None
                try:
                    db.execute("INSERT INTO email_events(message_id,sender,subject,received_at,body,event_type,job_id,match_state,evidence) VALUES(?,?,?,?,?,?,?,?,?)",
                               (mid, sender, subject, received, body, kind, match["id"] if match else None, "matched" if match else "ambiguous", "Company name match" if match else "No unique applied-job company match"))
                    added += 1
                except Exception: duplicates += 1; continue
                if not match: ambiguous += 1; continue
                new_status = {"offer":"Offer Received", "interview":"Interview Scheduled", "assessment":"Assessment", "rejection":"Rejected", "confirmation":"Under Review"}.get(kind)
                if new_status:
                    old = db.execute("SELECT * FROM jobs WHERE id=?", (match["id"],)).fetchone()
                    db.execute("UPDATE jobs SET status=?,last_response=?,interview_ever=?,updated_at=? WHERE id=?",
                               (new_status, date_only(received), int(old["interview_ever"] or kind == "interview"), now(), match["id"]))
                    update_outbox(db, dict(db.execute("SELECT * FROM jobs WHERE id=?", (match["id"],)).fetchone()))
        return redirect(url_for("home") + f"#gmail")

    @app.post("/gmail/<message_id>/match")
    def match_email(message_id):
        jid = request.form.get("job_id", "")
        with connect() as db:
            ev = db.execute("SELECT * FROM email_events WHERE message_id=?", (message_id,)).fetchone()
            job = db.execute("SELECT * FROM jobs WHERE id=?", (jid,)).fetchone()
            if not ev or not job or not job["applied_at"]: return "Choose an existing submitted application.", 400
            kind = ev["event_type"]
            new_status = {"offer":"Offer Received", "interview":"Interview Scheduled", "assessment":"Assessment", "rejection":"Rejected", "confirmation":"Under Review"}.get(kind)
            db.execute("UPDATE email_events SET job_id=?,match_state='matched',evidence='Manually confirmed by user' WHERE message_id=?", (jid,message_id))
            if new_status:
                db.execute("UPDATE jobs SET status=?,last_response=?,interview_ever=MAX(interview_ever,?),updated_at=? WHERE id=?", (new_status,date_only(ev["received_at"]),int(kind=="interview"),now(),jid))
                update_outbox(db,dict(db.execute("SELECT * FROM jobs WHERE id=?",(jid,)).fetchone()))
        return redirect(url_for("home") + "#gmail")

    @app.post("/sync/mark")
    def mark_synced():
        with connect() as db:
            db.execute("UPDATE sync_outbox SET state='synced',attempts=attempts+1,updated_at=?,last_error='' WHERE job_id=?", (now(),request.form.get("job_id")))
        return redirect(url_for("home") + "#sync")

    @app.get("/export/tracker.csv")
    def export_csv():
        return send_file(io.BytesIO(csv_export(get_jobs()).encode("utf-8-sig")), mimetype="text/csv", as_attachment=True, download_name="application_tracker.csv")

    @app.get("/api/jobs")
    def api_jobs(): return jsonify(get_jobs())

    @app.get("/api/jobs/<jid>/resume-versions")
    def api_resume_versions(jid):
        with connect() as db:
            if not db.execute("SELECT 1 FROM jobs WHERE id=?", (jid,)).fetchone(): return jsonify(error="Job not found"), 404
            return jsonify(versions=list_versions(db, jid))

    @app.get("/api/jobs/<jid>/application-events")
    def api_application_events(jid):
        with connect() as db:
            if not db.execute("SELECT 1 FROM jobs WHERE id=?", (jid,)).fetchone(): return jsonify(error="Job not found"), 404
            rows = [dict(row) for row in db.execute("SELECT * FROM application_events WHERE job_id=? ORDER BY created_at DESC", (jid,)).fetchall()]
        return jsonify(rows)

    @app.get("/api/jobs/<jid>/resume-versions/<version_id>/preview")
    def preview_resume_version(jid, version_id):
        with connect() as db:
            row = db.execute("SELECT * FROM resume_versions WHERE id=? AND job_id=?", (version_id, jid)).fetchone()
        if not row:
            return jsonify(error="Resume version not found."), 404
        target = (ROOT / row["file_path"]).resolve()
        if not target.is_relative_to((ROOT / "applications").resolve()) or not target.is_file():
            return jsonify(error="This resume file is missing or outside the application folder."), 409
        if hashlib.sha256(target.read_bytes()).hexdigest() != row["content_sha256"]:
            return jsonify(error="This file changed after its version was recorded. Prepare a new version before reviewing it."), 409
        if target.suffix.lower() not in {".pdf", ".docx", ".txt", ".md"}:
            return jsonify(error="This resume format cannot be previewed."), 415
        try:
            text = parse_resume(target.name, target.read_bytes())
        except Exception:
            return jsonify(error="This resume could not be read. Download the file to review it."), 422
        return jsonify(text=text, version_id=version_id, match_score=row["match_score"], approved=bool(row["approved"]), evidence_valid=bool(row["evidence_valid"]))

    @app.get("/api/jobs/<jid>/resume-versions/<version_id>/download")
    def download_resume_version(jid, version_id):
        with connect() as db:
            row = db.execute("SELECT file_path,content_sha256 FROM resume_versions WHERE id=? AND job_id=?", (version_id, jid)).fetchone()
        if not row:
            return jsonify(error="Resume version not found."), 404
        target = (ROOT / row["file_path"]).resolve()
        if not target.is_relative_to((ROOT / "applications").resolve()) or not target.is_file():
            return jsonify(error="Saved resume file is not available."), 409
        if hashlib.sha256(target.read_bytes()).hexdigest() != row["content_sha256"]:
            return jsonify(error="Saved resume file changed after it was recorded."), 409
        return send_file(target, as_attachment=True, download_name=target.name)

    @app.post("/api/jobs/<jid>/resume-versions/<version_id>/approve")
    def api_approve_resume_version(jid, version_id):
        with connect() as db:
            version = db.execute("SELECT * FROM resume_versions WHERE id=? AND job_id=?", (version_id, jid)).fetchone()
            if not version: return jsonify(error="Resume version not found."), 404
            target = (ROOT / version["file_path"]).resolve()
            if not target.is_relative_to((ROOT / "applications").resolve()) or not target.is_file() or hashlib.sha256(target.read_bytes()).hexdigest() != version["content_sha256"]:
                return jsonify(error="Saved resume is missing or changed. Prepare a new version before approving."), 409
            changed = db.execute("UPDATE resume_versions SET approved=1 WHERE id=? AND job_id=? AND evidence_valid=1", (version_id, jid)).rowcount
            if not changed: return jsonify(error="Evidence-valid resume version not found."), 404
            db.execute("UPDATE resume_versions SET approved=0 WHERE job_id=? AND id<>?", (jid, version_id))
        return jsonify(approved_version_id=version_id)

    @app.get("/api/answers")
    def api_answers():
        with connect() as db:
            rows = [dict(row) for row in db.execute("SELECT * FROM saved_answers ORDER BY category,question").fetchall()]
        for row in rows: row["source_fact_ids"] = json.loads(row.pop("source_fact_ids_json"))
        return jsonify(rows)

    @app.post("/api/answers")
    def api_save_answer():
        body = request.get_json(silent=True) or {}
        question = re.sub(r"\s+", " ", str(body.get("question", "")).strip())[:500]
        answer = str(body.get("answer", "")).strip()[:4000]
        category = str(body.get("category", "general")).strip().lower()[:80] or "general"
        if not question or not answer: return jsonify(error="Question and answer are required."), 400
        normalized = re.sub(r"[^a-z0-9]+", " ", question.lower()).strip()
        source_ids = body.get("source_fact_ids", [])
        if not isinstance(source_ids, list): return jsonify(error="source_fact_ids must be an array."), 400
        verified_ids = {x["id"] for x in get_facts(True)}
        if any(str(x) not in verified_ids for x in source_ids): return jsonify(error="Saved answers can reference verified facts only."), 400
        answer_id = str(body.get("id") or uuid.uuid4().hex)
        timestamp = now()
        with connect() as db:
            db.execute("INSERT INTO saved_answers(id,question,normalized_question,answer,category,verified,source_fact_ids_json,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(normalized_question) DO UPDATE SET question=excluded.question,answer=excluded.answer,category=excluded.category,verified=excluded.verified,source_fact_ids_json=excluded.source_fact_ids_json,updated_at=excluded.updated_at",
                       (answer_id, question, normalized, answer, category, int(bool(body.get("verified"))), json.dumps(source_ids), timestamp, timestamp))
            row = db.execute("SELECT * FROM saved_answers WHERE normalized_question=?", (normalized,)).fetchone()
        value = dict(row); value["source_fact_ids"] = json.loads(value.pop("source_fact_ids_json"))
        return jsonify(value), 201

    @app.delete("/api/answers/<answer_id>")
    def api_delete_answer(answer_id):
        with connect() as db: changed = db.execute("DELETE FROM saved_answers WHERE id=?", (answer_id,)).rowcount
        if not changed: return jsonify(error="Saved answer not found."), 404
        return jsonify(deleted=True)

    @app.post("/api/jobs/<jid>/answer-drafts")
    def api_answer_drafts(jid):
        body = request.get_json(silent=True) or {}
        with connect() as db:
            row = db.execute("SELECT * FROM jobs WHERE id=?", (jid,)).fetchone()
            if not row: return jsonify(error="Job not found."), 404
            saved_rows = db.execute("SELECT * FROM saved_answers WHERE verified=1 ORDER BY updated_at DESC").fetchall()
        facts = get_facts(True)
        answers = []
        for saved in saved_rows:
            item = dict(saved)
            item["source_fact_ids"] = json.loads(item.pop("source_fact_ids_json"))
            answers.append(item)
        try:
            from .application_answers import draft
            drafts = draft(dict(row), body.get("questions"), facts, profile_data(), answers)
        except ValueError as exc:
            return jsonify(error=str(exc)), 400
        except codex_client.CodexError as exc:
            return jsonify(error=str(exc)), 503
        return jsonify(answers=drafts, reminder="Review every draft. New AI drafts are not approved for reuse until you save and confirm them."), 200

    @app.get("/api/profile")
    def api_profile(): return jsonify(profile=profile_data(), facts=get_facts())

    @app.post("/api/profile")
    def api_save_profile():
        body = request.get_json(silent=True) or {}
        profile = profile_data()
        for key in ("name", "email", "phone", "location", "summary", "notice_period", "work_authorization", "compensation_expectation", "relocation"):
            if key in body: profile[key] = str(body[key]).strip()
        store_profile(profile)
        return jsonify(profile=profile)

    @app.post("/api/resume")
    def api_upload_resume():
        f = request.files.get("resume")
        if not f or not f.filename: return jsonify(error="Choose a resume file."), 400
        try: result = save_master_resume(f.filename, f.read())
        except Exception as exc: return jsonify(error=str(exc)), 400
        return jsonify(result), 201

    @app.get("/api/resume/history")
    def api_resume_history():
        with connect() as db:
            rows = [dict(x) for x in db.execute("SELECT id,original_filename,content_sha256,is_current,google_drive_url,uploaded_at FROM master_resume_sources ORDER BY uploaded_at DESC").fetchall()]
        return jsonify(rows)

    @app.post("/api/facts")
    def api_add_fact():
        body = request.get_json(silent=True) or {}
        category = str(body.get("category", "")).strip().lower()
        label = str(body.get("label", "")).strip()
        value = str(body.get("value", "")).strip()
        evidence = str(body.get("evidence", "")).strip()
        if category not in {"experience", "skills", "projects", "education", "achievement"} or not label or not value:
            return jsonify(error="Choose a valid fact type and provide a heading and fact."), 400
        fact_id = uuid.uuid4().hex
        with connect() as db:
            db.execute("INSERT INTO profile_facts(id,category,label,value,evidence,verified) VALUES(?,?,?,?,?,?)",
                       (fact_id, category, label, value, evidence, int(bool(body.get("verified")))))
        return jsonify(fact=next(x for x in get_facts() if x["id"] == fact_id)), 201

    @app.post("/api/facts/<fact_id>/verify")
    def api_verify_fact(fact_id):
        with connect() as db:
            changed = db.execute("UPDATE profile_facts SET verified=1 WHERE id=?", (fact_id,)).rowcount
        if not changed: return jsonify(error="Fact not found"), 404
        return jsonify(fact=next(x for x in get_facts() if x["id"] == fact_id))

    @app.delete("/api/facts/<fact_id>")
    def api_delete_fact(fact_id):
        with connect() as db:
            changed = db.execute("DELETE FROM profile_facts WHERE id=?", (fact_id,)).rowcount
        if not changed: return jsonify(error="Fact not found"), 404
        return jsonify(deleted=True)

    @app.get("/api/google/status")
    def google_status():
        from . import google_workspace
        return jsonify(google_workspace.status())

    @app.post("/api/google/credentials")
    def google_credentials():
        from . import google_workspace
        uploaded = request.files.get("credentials")
        if not uploaded or not uploaded.filename: return jsonify(error="Choose credentials.json first."), 400
        try: return jsonify(google_workspace.save_client_credentials(uploaded.filename, uploaded.read()))
        except Exception as exc: return jsonify(error=str(exc)), 400

    @app.get("/api/google/connect")
    def google_connect():
        from . import google_workspace
        try: return jsonify(authorization_url=google_workspace.authorization_url())
        except Exception as exc: return jsonify(error=str(exc)), 400

    @app.get("/api/google/callback")
    def google_callback():
        from . import google_workspace
        if request.args.get("error"): return "Google authorization was not completed. Return to the dashboard and try again.", 400
        try:
            result = google_workspace.complete_authorization(request.args.get("code", ""), request.args.get("state", ""))
            detail = result.get("workspace_error") or "Drive and Sheets are ready. Gmail monitoring stays off until enabled in the dashboard."
            return f"<h2>Google authorization saved</h2><p>{escape(detail)}</p><p>Return to your dashboard's Google section to check status and sync.</p>", 200
        except google_workspace.GoogleConnectionError as exc:
            return f"<h2>Google authorization could not finish</h2><p>{escape(str(exc))}</p><p>Return to the dashboard and start a fresh authorization attempt. Refreshing this callback page will not retry sign-in.</p>", 400
        except Exception:
            return "Google connection could not finish. Check the local data directory and return to the dashboard to start a new attempt.", 400

    @app.post("/api/google/disconnect")
    def google_disconnect():
        from . import google_workspace
        return jsonify(google_workspace.disconnect())

    @app.post("/api/google/gmail")
    def google_gmail_toggle():
        from . import google_workspace
        body = request.get_json(silent=True) or {}
        return jsonify(google_workspace.set_gmail_enabled(bool(body.get("enabled"))))

    @app.post("/api/google/sync")
    def google_sync_now():
        from . import google_workspace
        try:
            sheets = google_workspace.sync_pending()
            if sheets.get("status") == "completed":
                _clear_scheduler_error("google_sheets_error")
            gmail = google_workspace.sync_gmail()
            if gmail.get("status") == "completed":
                _clear_scheduler_error("google_gmail_error")
            return jsonify(sheets=sheets, gmail=gmail)
        except Exception as exc: return jsonify(error=str(exc)), 502

    @app.post("/api/jobs/<jid>/requirements")
    def api_requirements(jid):
        body = request.get_json(silent=True) or {}
        with connect() as db:
            row = db.execute("SELECT * FROM jobs WHERE id=?", (jid,)).fetchone()
            if not row: return jsonify(error="Job not found"), 404
            if not row["description_complete"] and body.get("frozen"):
                return jsonify(error="Add the full job description before freezing requirements."), 409
            req = json.loads(row["requirements_json"])
            for key in ("mandatory", "preferred", "responsibilities", "qualifications", "keywords"):
                if key in body:
                    if not isinstance(body[key], list): return jsonify(error=f"{key} must be an array"), 400
                    req[key] = [str(x).strip() for x in body[key] if str(x).strip()]
            if "frozen" in body: req["frozen"] = bool(body["frozen"])
            facts,p=get_facts(True),profile_data(); resume=fact_text([x for x in facts if x["category"] in ("master_resume","experience","skills","projects","education","achievement")])
            result=score(req,fact_text(facts)+json.dumps(p),resume)
            db.execute("UPDATE jobs SET requirements_json=?,profile_score=?,initial_score=CASE WHEN packet_path='' THEN ? ELSE initial_score END,resume_score=?,updated_at=? WHERE id=?",(json.dumps(req,ensure_ascii=False),result["candidate_fit"],result["resume_match"],result["resume_match"],now(),jid))
            update_outbox(db,dict(db.execute("SELECT * FROM jobs WHERE id=?",(jid,)).fetchone()))
        return jsonify(requirements=req,result=result)

    @app.post("/api/jobs/<jid>/status")
    def api_status(jid):
        body=request.get_json(silent=True) or {}; status=normalize_status(body.get("status"))
        if not status: return jsonify(error="Invalid application status"),400
        with connect() as db:
            row=db.execute("SELECT * FROM jobs WHERE id=?",(jid,)).fetchone()
            if not row: return jsonify(error="Job not found"),404
            applied=row["applied_at"] or body.get("applied_at")
            if status in STATUSES[1:7] and not applied: return jsonify(error="Confirmed applied_at date is required for submitted statuses"),400
            if applied and len(applied)==10: applied += "T00:00:00+00:00"
            version_id = str(body.get("resume_version_id") or "")
            if status in STATUSES[1:7] and not row["applied_at"]:
                if version_id:
                    version = db.execute("SELECT * FROM resume_versions WHERE id=? AND job_id=?", (version_id, jid)).fetchone()
                    if not version: return jsonify(error="Selected resume version does not belong to this job."), 400
                else:
                    version = db.execute("SELECT * FROM resume_versions WHERE job_id=? ORDER BY version_no DESC LIMIT 1", (jid,)).fetchone()
                if not version: return jsonify(error="Prepare a job-specific resume before recording the submitted application."), 409
                version_path = (ROOT / version["file_path"]).resolve()
                if (not version["evidence_valid"] or not version_path.is_relative_to((ROOT / "applications").resolve())
                        or not version_path.is_file()
                        or hashlib.sha256(version_path.read_bytes()).hexdigest() != version["content_sha256"]):
                    return jsonify(error="The selected resume version is missing, changed, or failed evidence validation. Prepare a new version before recording submission."), 409
                version_id = version["id"]
                db.execute("UPDATE jobs SET submitted_resume_version_id=?,submitted_resume_score=?,submitted_resume_sha256=? WHERE id=?",
                           (version_id, version["match_score"], version["content_sha256"], jid))
                db.execute("INSERT INTO application_events(id,job_id,event_type,state,source,resume_version_id,score_snapshot,content_sha256,detail,created_at) VALUES(?,?,'submission','user_confirmed',?,?,?,?,?,?)",
                           (uuid.uuid4().hex, jid, row["portal"], version_id, version["match_score"], version["content_sha256"], "User confirmed that this resume version was submitted.", now()))
            db.execute("UPDATE jobs SET status=?,applied_at=?,follow_up=?,notes=?,interview_ever=MAX(interview_ever,?),updated_at=? WHERE id=?",(status,applied,body.get("follow_up") or row["follow_up"],body.get("notes",row["notes"]),int(status=="Interview Scheduled"),now(),jid))
            update_outbox(db,dict(db.execute("SELECT * FROM jobs WHERE id=?",(jid,)).fetchone()))
        return jsonify(next(x for x in get_jobs() if x["id"]==jid))

    @app.post("/api/jobs/<jid>/packet")
    def api_packet(jid):
        with connect() as db:
            row=db.execute("SELECT * FROM jobs WHERE id=?",(jid,)).fetchone()
            if not row: return jsonify(error="Job not found"),404
            if not row["description_complete"]: return jsonify(error="Add the full job description before preparing a resume."),409
            job=dict(row); req=json.loads(job["requirements_json"])
            if not req.get("frozen"): return jsonify(error="Review and freeze requirements first"),409
            facts,p=get_facts(True),profile_data(); resume_facts=[x for x in facts if x["category"] in ("master_resume","experience","skills","projects","education","achievement")]
            result=score(req,fact_text(facts)+json.dumps(p),fact_text(resume_facts)); packet=make_packet(job,req,result,resume_facts,p)
            db.execute("UPDATE jobs SET packet_path=?,profile_score=?,initial_score=COALESCE(initial_score,?),resume_score=?,updated_at=? WHERE id=?",(packet,result["candidate_fit"],result["resume_match"],result["resume_match"],now(),jid))
            record_version(db,jid,packet,result["resume_match"],"job-baseline")
            update_outbox(db,dict(db.execute("SELECT * FROM jobs WHERE id=?",(jid,)).fetchone()))
        return jsonify(packet=packet,result=result)

    @app.post("/api/jobs")
    def api_create_job():
        body = request.get_json(silent=True) or {}
        for key in ("company", "role"):
            if not str(body.get(key, "")).strip(): return jsonify(error=f"{key} is required"), 400
        if not validate_job_url(str(body.get("url", "")).strip()): return jsonify(error="Job URLs must use HTTP or HTTPS and cannot include credentials"), 400
        if not str(body.get("description", "")).strip() and body.get("url"):
            try: body["description"] = fetch_job_description(body["url"])
            except ValueError as exc: return jsonify(error=str(exc)), 400
        if not str(body.get("description", "")).strip(): return jsonify(error="Paste a job description or provide a publicly accessible job URL"), 400
        jid = job_id(body["company"],body["role"],body.get("url", ""),body.get("portal_job_id", ""),body.get("description", ""))
        req = body.get("requirements") or extract_requirements(body["description"],body["company"],body["role"],body.get("location", ""))
        req["frozen"] = bool(body.get("frozen",req.get("frozen",False)))
        facts,p=get_facts(True),profile_data(); resume=fact_text([x for x in facts if x["category"] in ("master_resume","experience","skills","projects","education","achievement")])
        result=score(req,fact_text(facts)+json.dumps(p),resume); timestamp=now()
        with connect() as db:
            if db.execute("SELECT 1 FROM jobs WHERE id=?",(jid,)).fetchone(): return jsonify(id=jid,duplicate=True),200
            db.execute("INSERT INTO jobs(id,company,role,portal,url,location,description,requirements_json,profile_score,initial_score,resume_score,status,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?, 'Resume Ready',?,?)",(jid,body["company"],body["role"],body.get("portal",""),body.get("url",""),body.get("location",""),body["description"],json.dumps(req),result["candidate_fit"],result["resume_match"],result["resume_match"],timestamp,timestamp))
            update_outbox(db,dict(db.execute("SELECT * FROM jobs WHERE id=?",(jid,)).fetchone()))
        return jsonify(id=jid,result=result),201

    @app.get("/api/health")
    def health():
        from . import google_workspace
        google = google_workspace.status()
        return jsonify(status="ok", storage="sqlite", integrations={"codex": codex_client.status(), "gmail": "Gmail API" if google["gmail_enabled"] else "CSV import/manual review", "sheets": "Google Sheets API" if google["connected"] else "CSV outbox/manual import"})

    return app
