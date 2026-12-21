"""Local workflow status and review tools. No portal browser automation."""
import hashlib
import json
import os
import re
import subprocess
import threading
import uuid
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

from flask import Blueprint, jsonify, request

from . import db as database, discovery, codex_client
from .documents import parse_resume, validate_ats_readiness
from .local_config import dashboard_origins
from .scoring import extract_requirements, score, contains_term
from .tracker import now

bp = Blueprint("workflow", __name__, url_prefix="/api")
_requeue_lock = threading.Lock()


def read_setting(key, default=None):
    with database.connect() as conn:
        row = conn.execute("SELECT value_json FROM app_settings WHERE key=?", (key,)).fetchone()
    return json.loads(row[0]) if row else default


def sync_enabled():
    return read_setting("google_background_sync", True) is True


def readiness():
    from .web import profile_data
    profile, config = profile_data(), discovery.settings()
    with database.connect() as conn:
        master = conn.execute("SELECT verified,evidence FROM profile_facts WHERE category='master_resume' ORDER BY created_at DESC LIMIT 1").fetchone()
        source = conn.execute("SELECT original_filename FROM master_resume_sources WHERE is_current=1 ORDER BY uploaded_at DESC LIMIT 1").fetchone()
    missing = [label for key, label in (("name", "Name"), ("email", "Email"), ("location", "Location"), ("notice_period", "Notice period")) if not profile.get(key, "").strip()]
    if not config["job_titles"] and not config.get("related_roles"):
        missing.append("Target role")
    valid_sources, invalid_sources = [], []
    for url in config["feed_urls"]:
        try:
            discovery.validate_source_url(url)
            valid_sources.append(url)
        except ValueError:
            invalid_sources.append(url)
    cli = codex_client.status()
    from . import gmail_alerts, google_workspace
    alert_enabled = gmail_alerts.settings()["enabled"]
    alert_ready = alert_enabled and google_workspace.status()["connected"]
    return {"profile_complete": not missing, "profile_missing": missing,
            "resume_verified": bool(master and master["verified"]),
            "resume_filename": source[0] if source else (master["evidence"].removeprefix("User uploaded ") if master else ""),
            "codex_ready": bool(cli.get("ready")), "active_sources_count": len(valid_sources) + int(alert_ready),
            "gmail_alerts_enabled": alert_enabled, "gmail_alerts_ready": alert_ready,
            "public_sources_count": len(valid_sources),
            "invalid_sources_count": len(invalid_sources)}


@bp.get("/system/status")
def system_status():
    ready, config = readiness(), discovery.settings()
    with database.connect() as conn:
        database.refresh_pipeline_stages(conn)
        worker = conn.execute("SELECT r.id,r.job_id,r.iteration,r.progress,r.cancel_requested,j.role,j.company FROM optimizer_runs r JOIN jobs j ON j.id=r.job_id WHERE r.status='running' ORDER BY r.created_at LIMIT 1").fetchone()
        scanning = conn.execute("SELECT id FROM discovery_runs WHERE status='running' AND finished_at IS NULL ORDER BY started_at DESC LIMIT 1").fetchone()
        counts = {"discovered": conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0], "applied": 0, "approved": 0, "needs_review": 0, "optimizing": 0, "handoff": 0, "needs_description": 0}
        for row in conn.execute("SELECT pipeline_stage,COUNT(*) FROM jobs GROUP BY pipeline_stage"):
            if row[0] != "discovered": counts[row[0]] = row[1]
    active = {"run_id": worker["id"], "job_id": worker["job_id"], "job_title": worker["role"], "company": worker["company"], "round": worker["iteration"], "max_rounds": config["optimization_passes"], "progress": worker["progress"], "cancel_requested": bool(worker["cancel_requested"])} if worker else None
    state = "running" if config["enabled"] else "draining" if active or scanning else "stopped"
    reasons = []
    if not ready["profile_complete"]: reasons.append("Complete profile: " + ", ".join(ready["profile_missing"]))
    if not ready["resume_verified"]: reasons.append("Upload and verify your master resume")
    if not ready["codex_ready"] and config["auto_optimize"] and ready["public_sources_count"]: reasons.append("Sign in to Codex for automatic tailoring")
    if not ready["active_sources_count"] or ready["invalid_sources_count"]: reasons.append("Add a supported public source and remove invalid URLs")
    return jsonify(readiness=ready, scanner_state=state, active_worker=active,
                   scanning=bool(scanning), pipeline_counts=counts, can_start=not reasons,
                   blockers=reasons, google_background_sync=sync_enabled(), auto_optimize=config["auto_optimize"])


@bp.post("/system/scanner")
def scanner_control():
    action = (request.get_json(silent=True) or {}).get("action")
    if action not in {"start", "stop"}:
        return jsonify(error="Choose start or stop."), 400
    if action == "start":
        state = system_status().get_json()
        if not state["can_start"]:
            return jsonify(error="; ".join(state["blockers"])), 409
    config = discovery.settings()
    config.update(enabled=action == "start", monitor_state="running" if action == "start" else "stopped", run_now=action == "start" and bool(config["feed_urls"]))
    from . import gmail_alerts
    if gmail_alerts.settings()["enabled"]: gmail_alerts.configure(run_requested=action == "start")
    discovery.save_settings(config)
    return system_status()


@bp.post("/system/google-sync")
def google_sync_control():
    enabled = (request.get_json(silent=True) or {}).get("enabled")
    if not isinstance(enabled, bool):
        return jsonify(error="enabled must be true or false."), 400
    with database.connect() as conn:
        conn.execute("INSERT INTO app_settings(key,value_json,updated_at) VALUES('google_background_sync',?,?) ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json,updated_at=excluded.updated_at", (json.dumps(enabled), now()))
    return jsonify(enabled=enabled)


def build_source(platform, value):
    if not isinstance(value, str) or not value.strip() or len(value) > 1500:
        raise ValueError("Enter a company board identifier or public feed URL.")
    value = value.strip()
    if not isinstance(platform, str) or platform not in {"greenhouse", "lever", "rss"}:
        raise ValueError("Choose Greenhouse, Lever or RSS/Atom.")
    if platform == "rss":
        return discovery.validate_source_url(value)
    host = "boards-api.greenhouse.io" if platform == "greenhouse" else "api.lever.co"
    if value.startswith("https://"):
        parts = urlsplit(value)
        pattern = r"/v1/boards/([\w-]+)/jobs" if platform == "greenhouse" else r"/v0/postings/([\w-]+)"
        match = re.fullmatch(pattern, parts.path)
        if parts.hostname != host or not match:
            raise ValueError("Use the company board identifier or the matching platform's public API URL.")
        discovery.validate_source_url(value)
        value = match[1]
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", value):
        raise ValueError("The board identifier may contain letters, numbers, underscores and hyphens.")
    return f"https://{host}/v1/boards/{value}/jobs?content=true" if platform == "greenhouse" else f"https://{host}/v0/postings/{value}?mode=json"


@bp.post("/sources/validate")
def validate_source():
    body = request.get_json(silent=True) or {}
    try:
        url = build_source(body.get("platform"), body.get("slug_or_url"))
        listings = discovery.fetch_feed(url, timeout=5)
        return jsonify(valid=True, url=url, sample_count=len(listings), samples=[{"title": x["title"], "company": x.get("company", "")} for x in listings[:3]])
    except ValueError as exc:
        return jsonify(valid=False, error=str(exc)), 400
    except Exception:
        return jsonify(valid=False, error="Could not read this public board. Check its identifier, availability and network connection."), 422


@bp.post("/jobs/test")
def test_job():
    """A no-write assessment: no CLI, application, queue or file side effects."""
    from .web import profile_data, get_facts, fact_text
    body = request.get_json(silent=True) or {}
    description = body.get("description")
    if not isinstance(description, str) or not 20 <= len(description.strip()) <= 60000:
        return jsonify(error="Paste a job description of 20–60,000 characters."), 400
    requirements = extract_requirements(description, str(body.get("company", "")), str(body.get("role", "")))
    facts = fact_text(get_facts(True))
    result = score(requirements, facts + json.dumps(profile_data()), facts)
    return jsonify(dry_run=True, requirements=requirements, assessment=result,
                   message="Preview only. No job saved, AI run started, or application sent.")


@bp.post("/files/reveal")
def reveal_file():
    # Native app launching must be an explicit action from our local dashboard.
    if request.headers.get("Origin") not in dashboard_origins():
        return jsonify(error="Reveal files from the local dashboard."), 403
    if os.name != "nt":
        return jsonify(error="Explorer reveal is available on Windows. Use Download on this system."), 409
    body = request.get_json(silent=True) or {}
    with database.connect() as conn:
        row = conn.execute("SELECT file_path,content_sha256 FROM resume_versions WHERE id=? AND job_id=?", (body.get("version_id"), body.get("job_id"))).fetchone()
    if not row:
        return jsonify(error="Saved resume version not found."), 404
    target = (database.ROOT / row["file_path"]).resolve()
    if not target.is_relative_to((database.ROOT / "applications").resolve()) or not target.is_file() or target.suffix.lower() not in {".pdf", ".docx", ".txt"}:
        return jsonify(error="Saved resume file is unavailable."), 409
    if hashlib.sha256(target.read_bytes()).hexdigest() != row["content_sha256"]:
        return jsonify(error="The saved file changed after review."), 409
    try:
        subprocess.Popen([os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "explorer.exe"), "/select,", str(target)], shell=False)
    except OSError:
        return jsonify(error="Windows Explorer could not open. Download this version instead."), 422
    return jsonify(revealed=True)


@bp.get("/jobs/<jid>/review/<version_id>")
def review_details(jid, version_id):
    from .web import get_facts, fact_text, profile_data
    with database.connect() as conn:
        job = conn.execute("SELECT * FROM jobs WHERE id=?", (jid,)).fetchone()
        version = conn.execute("SELECT * FROM resume_versions WHERE id=? AND job_id=?", (version_id, jid)).fetchone()
        answers = [dict(x) for x in conn.execute("SELECT id,question,answer FROM saved_answers WHERE verified=1 ORDER BY updated_at DESC")]
    if not job or not version:
        return jsonify(error="Job or resume version not found."), 404
    target = (database.ROOT / version["file_path"]).resolve()
    if not target.is_relative_to((database.ROOT / "applications").resolve()) or not target.is_file() or hashlib.sha256(target.read_bytes()).hexdigest() != version["content_sha256"]:
        return jsonify(error="The saved resume is missing or changed."), 409
    try:
        text = parse_resume(target.name, target.read_bytes())
    except Exception:
        return jsonify(error="Could not inspect this resume file."), 422
    checks = json.loads(version["ats_checks_json"] or "{}")
    if not checks:
        checks = validate_ats_readiness(text, export_filename=target.name)
        with database.connect() as conn:
            conn.execute("UPDATE resume_versions SET ats_checks_json=? WHERE id=?", (json.dumps(checks), version_id))
    requirements = json.loads(job["requirements_json"])
    terms = list(dict.fromkeys(requirements.get("mandatory", []) + requirements.get("preferred", []) + requirements.get("keywords", [])))[:80]
    evidence = fact_text(get_facts(True))
    profile = profile_data()
    for key, question in (("notice_period", "Notice period"), ("compensation_expectation", "Expected compensation"), ("work_authorization", "Work authorization")):
        if profile.get(key):
            answers.append({"id": "profile." + key, "question": question, "answer": profile[key]})
    return jsonify(ats_checks=checks, matched_keywords=json.loads(version["matched_keywords_json"]) if version["matched_keywords_json"] is not None else None,
                   missing_keywords=json.loads(version["missing_keywords_json"]) if version["missing_keywords_json"] is not None else None,
                   keywords=[{"term": term, "in_profile": contains_term(evidence, term), "in_resume": contains_term(text, term)} for term in terms], answers=answers)


def requeue_recent_jobs():
    """Recover recent feed jobs that arrived without a ready CLI, once each.

    Safe on repeated readiness checks and backend restarts. Never enqueue after
    Stop, and count queued runs toward the existing UTC daily limit.
    """
    from .web import profile_data, get_facts, fact_text, update_outbox
    from .documents import make_packet
    from .resume_versions import record_version
    if not _requeue_lock.acquire(blocking=False):
        return 0
    try:
        config = discovery.settings()
        if not config["enabled"] or not config["auto_optimize"] or not codex_client.status().get("ready"):
            return 0
        facts, profile = get_facts(True), profile_data()
        if not any(x["category"] == "master_resume" for x in facts):
            return 0
        cutoff = (datetime.now(timezone.utc) - timedelta(hours=24)).isoformat(timespec="seconds")
        count = 0
        with database.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            used = conn.execute("SELECT COUNT(*) FROM optimizer_runs WHERE automatic=1 AND substr(created_at,1,10)=?", (now()[:10],)).fetchone()[0]
            remaining = max(0, int(config["max_optimizations_per_day"]) - used)
            rows = conn.execute("SELECT * FROM jobs WHERE portal='Public job feed' AND created_at>=? AND applied_at IS NULL AND NOT EXISTS(SELECT 1 FROM optimizer_runs r WHERE r.job_id=jobs.id) ORDER BY created_at LIMIT ?", (cutoff, remaining)).fetchall()
            for row in rows:
                job = dict(row)
                requirements = json.loads(job["requirements_json"])
                requirements["frozen"] = True
                result = score(requirements, fact_text(facts) + json.dumps(profile), fact_text(facts))
                if not job["packet_path"]:
                    packet = make_packet(job, requirements, result, facts, profile)
                    conn.execute("UPDATE jobs SET packet_path=?,requirements_json=?,resume_score=?,initial_score=?,updated_at=? WHERE id=?", (packet, json.dumps(requirements), result["resume_match"], result["resume_match"], now(), job["id"]))
                    record_version(conn, job["id"], packet, result["resume_match"], "recovered-baseline")
                else:
                    conn.execute("UPDATE jobs SET requirements_json=? WHERE id=?", (json.dumps(requirements), job["id"]))
                conn.execute("INSERT INTO optimizer_runs(id,job_id,status,automatic,best_score,created_at,updated_at) VALUES(?,?,'queued',1,?,?,?)", (uuid.uuid4().hex, job["id"], result["resume_match"], now(), now()))
                update_outbox(conn, dict(conn.execute("SELECT * FROM jobs WHERE id=?", (job["id"],)).fetchone()))
                count += 1
        return count
    finally:
        _requeue_lock.release()


@bp.post("/jobs/<jid>/description")
def complete_job_description(jid):
    from .web import profile_data, get_facts, fact_text, update_outbox
    body = request.get_json(silent=True)
    if not isinstance(body, dict) or body.get("confirmed_complete") is not True:
        return jsonify(error="Confirm that you pasted the full job description."), 400
    description = body.get("description")
    if not isinstance(description, str) or not 120 <= len(description.strip()) <= 60000:
        return jsonify(error="Paste a full job description of 120–60,000 characters."), 400
    with database.connect() as conn:
        job = conn.execute("SELECT * FROM jobs WHERE id=?", (jid,)).fetchone()
        if not job: return jsonify(error="Job not found."), 404
        if job["description_complete"] or job["packet_path"]:
            return jsonify(error="This job already has a description. Review its requirements instead."), 409
        requirements = extract_requirements(description, job["company"], job["role"], job["location"])
        facts = fact_text(get_facts(True))
        assessment = score(requirements, facts + json.dumps(profile_data()), facts)
        conn.execute("UPDATE jobs SET description=?,description_complete=1,requirements_json=?,profile_score=?,initial_score=?,resume_score=?,status='Resume Ready',updated_at=? WHERE id=?", (description.strip(), json.dumps(requirements), assessment["candidate_fit"], assessment["resume_match"], assessment["resume_match"], now(), jid))
        update_outbox(conn, dict(conn.execute("SELECT * FROM jobs WHERE id=?", (jid,)).fetchone()))
        database.refresh_pipeline_stages(conn)
    return jsonify(saved=True, requirements=requirements, assessment=assessment)
