"""Explicit per-job sharing with the paired companion; manual submission only.

No portal content scripts or submission transport. Receipts are user-confirmed,
not inferred from page text or represented as platform-confirmed responses.
"""
import hashlib
import io
import ipaddress
import json
import uuid
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from flask import Blueprint, jsonify, request, send_file

from . import db as database
from .companion import paired, local_dashboard
from .tracker import now

bp = Blueprint("handoffs", __name__, url_prefix="/api")


class HandoffError(ValueError):
    def __init__(self, message, code=409):
        super().__init__(message)
        self.code = code


@bp.errorhandler(HandoffError)
def handoff_error(error):
    return jsonify(error=str(error)), error.code


def canonical_job_url(value):
    try:
        parts = urlsplit(value)
        host, port = (parts.hostname or "").lower(), parts.port
    except (TypeError, ValueError):
        raise HandoffError("Use a valid HTTPS job posting URL.", 400)
    if parts.scheme != "https" or not host or parts.username or parts.password or port not in (None, 443) or any(x.isspace() for x in value):
        raise HandoffError("Use a public HTTPS job posting URL without credentials.", 400)
    if host == "localhost" or host.endswith((".local", ".internal", ".localhost")) or "." not in host:
        raise HandoffError("Private application addresses are not allowed.", 400)
    try:
        if not ipaddress.ip_address(host).is_global:
            raise HandoffError("Private application addresses are not allowed.", 400)
    except ValueError as exc:
        if isinstance(exc, HandoffError):
            raise
    # Preserve functional query parameters. Only known tracking parameters may vary.
    query = sorted((key, val) for key, val in parse_qsl(parts.query, keep_blank_values=True)
                   if not key.lower().startswith("utm_") and key.lower() not in {"trk", "trackingid", "refid", "gclid", "fbclid"})
    return urlunsplit(("https", host, parts.path.rstrip("/") or "/", urlencode(query), ""))


def _pairing_hash(conn):
    row = conn.execute("SELECT value_json FROM app_settings WHERE key='companion_token_hash'").fetchone()
    return json.loads(row[0]) if row else ""


def _body():
    value = request.get_json(silent=True)
    if not isinstance(value, dict):
        raise HandoffError("Send a JSON object.", 400)
    return value


def _validate_version(conn, jid, version_id):
    version = conn.execute("SELECT * FROM resume_versions WHERE id=? AND job_id=?", (version_id, jid)).fetchone()
    if not version or not version["approved"] or not version["evidence_valid"]:
        raise HandoffError("Approve this job's exact evidence-valid resume version first.")
    target = (database.ROOT / version["file_path"]).resolve()
    if not target.is_relative_to((database.ROOT / "applications").resolve()) or not target.is_file() or target.suffix.lower() != ".pdf":
        raise HandoffError("An approved PDF is required. Prepare a PDF version and approve it.")
    contents = target.read_bytes()
    if not contents.startswith(b"%PDF-") or hashlib.sha256(contents).hexdigest() != version["content_sha256"]:
        raise HandoffError("The approved PDF is invalid or changed after review. Prepare a new version.")
    return version, target.name, contents


def _task(conn, handoff_id, jid=None, allow_confirmed=False):
    row = conn.execute("SELECT * FROM application_handoffs WHERE id=?", (handoff_id,)).fetchone()
    if not row or (jid is not None and row["job_id"] != jid):
        raise HandoffError("Application handoff not found.", 404)
    if row["pairing_hash"] != _pairing_hash(conn):
        raise HandoffError("This handoff belonged to a previous pairing. Queue it again from the dashboard.")
    if allow_confirmed and row["state"] == "confirmed":
        return row
    if row["state"] not in {"queued", "opened"} or row["expires_at"] <= now():
        raise HandoffError("This handoff is closed or expired. Queue it again from the dashboard.")
    job = conn.execute("SELECT url,applied_at FROM jobs WHERE id=?", (row["job_id"],)).fetchone()
    if not job or job["applied_at"] or canonical_job_url(job["url"]) != row["job_url"]:
        raise HandoffError("This job was already submitted or its posting changed. Review it in the dashboard.")
    version, _, _ = _validate_version(conn, row["job_id"], row["resume_version_id"])
    if version["content_sha256"] != row["content_sha256"]:
        raise HandoffError("The handed-off resume no longer matches the approved version.")
    return row


def _check_url(row, url):
    if not url or canonical_job_url(url) != row["job_url"]:
        raise HandoffError("Open this handoff's exact job posting before accessing its packet.")


@bp.post("/jobs/<jid>/queue-live-apply")
def queue_handoff(jid):
    if not local_dashboard():
        raise HandoffError("Queue applications from the local dashboard.", 403)
    body = _body()
    if not isinstance(body.get("resume_version_id"), str):
        raise HandoffError("Select a saved resume version.", 400)
    if body.get("apply_mode", "supervised") != "supervised":
        raise HandoffError("Automatic filling/submission is not configured. This companion supports a manual application handoff.")
    if body.get("share_confirmed") is not True:
        raise HandoffError("Confirm sharing saved contact details and confirmed answers with your paired companion.", 400)
    from .web import profile_data
    profile = profile_data()
    with database.connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        job = conn.execute("SELECT * FROM jobs WHERE id=?", (jid,)).fetchone()
        if not job:
            raise HandoffError("Job not found.", 404)
        if job["applied_at"]:
            raise HandoffError("This application is already recorded as submitted.")
        if conn.execute("SELECT 1 FROM application_events WHERE job_id=? AND event_type='submission' AND state='uncertain'", (jid,)).fetchone():
            raise HandoffError("Resolve the previous uncertain submission before creating a handoff.")
        version, filename, _ = _validate_version(conn, jid, body.get("resume_version_id"))
        job_url, pairing_hash = canonical_job_url(job["url"]), _pairing_hash(conn)
        if not pairing_hash:
            raise HandoffError("Pair the Chrome companion in Connections first.")
        conn.execute("UPDATE application_handoffs SET state='expired' WHERE state IN ('queued','opened') AND expires_at<=?", (now(),))
        existing = conn.execute("SELECT * FROM application_handoffs WHERE job_id=? AND state IN ('queued','opened')", (jid,)).fetchone()
        if existing and existing["resume_version_id"] == version["id"] and existing["job_url"] == job_url and existing["pairing_hash"] == pairing_hash:
            return jsonify(queued=True, handoff_id=existing["id"], job_id=jid, apply_url=job_url, apply_mode="supervised", reused=True)
        if existing:
            conn.execute("UPDATE application_handoffs SET state='cancelled' WHERE id=?", (existing["id"],))
        answers = [dict(x) for x in conn.execute("SELECT question,answer FROM saved_answers WHERE verified=1 ORDER BY updated_at DESC")]
        for key, label in (("notice_period", "Notice period"), ("compensation_expectation", "Expected compensation"), ("work_authorization", "Work authorization")):
            if profile.get(key): answers.append({"question": label, "answer": profile[key]})
        packet = {"profile": {key: profile.get(key, "") for key in ("name", "email", "phone", "location")}, "answers": answers, "resume_filename": filename}
        handoff_id, timestamp = uuid.uuid4().hex, now()
        expiry = (datetime.now(timezone.utc) + timedelta(hours=24)).isoformat(timespec="seconds")
        conn.execute("INSERT INTO application_handoffs(id,job_id,resume_version_id,content_sha256,pairing_hash,job_url,packet_json,state,created_at,expires_at) VALUES(?,?,?,?,?,?,?,'queued',?,?)", (handoff_id, jid, version["id"], version["content_sha256"], pairing_hash, job_url, json.dumps(packet), timestamp, expiry))
        conn.execute("UPDATE jobs SET apply_mode='supervised' WHERE id=?", (jid,))
        conn.execute("INSERT INTO application_events(id,job_id,event_type,state,source,resume_version_id,score_snapshot,content_sha256,detail,created_at) VALUES(?,?,'handoff','queued',?,?,?,?,?,?)", (uuid.uuid4().hex, jid, job["portal"], version["id"], version["match_score"], version["content_sha256"], "User shared this exact approved packet with the paired companion for manual application.", timestamp))
        database.refresh_pipeline_stages(conn)
    return jsonify(queued=True, handoff_id=handoff_id, job_id=jid, apply_url=job_url, apply_mode="supervised", reused=False)


@bp.get("/jobs/<jid>/handoffs")
def job_handoffs(jid):
    with database.connect() as conn:
        rows = [dict(x) for x in conn.execute("SELECT id,resume_version_id,state,created_at,expires_at,opened_at,confirmed_at,receipt_reference FROM application_handoffs WHERE job_id=? ORDER BY created_at DESC", (jid,))]
    return jsonify(handoffs=rows, automatic_filling_available=False, auto_submit_available=False)


@bp.post("/jobs/<jid>/handoffs/<handoff_id>/cancel")
def cancel_from_dashboard(jid, handoff_id):
    if not local_dashboard(): raise HandoffError("Cancel from the local dashboard.", 403)
    with database.connect() as conn:
        changed = conn.execute("UPDATE application_handoffs SET state='cancelled' WHERE id=? AND job_id=? AND state IN ('queued','opened')", (handoff_id, jid)).rowcount
        database.refresh_pipeline_stages(conn)
    if not changed: raise HandoffError("An active handoff was not found.", 404)
    return jsonify(cancelled=True)


@bp.get("/companion/handoffs")
@paired
def companion_handoffs():
    with database.connect() as conn:
        rows = [dict(x) for x in conn.execute("SELECT h.id,h.job_id,h.resume_version_id,h.content_sha256,h.packet_json,h.job_url,h.state,h.expires_at,v.match_score,j.company,j.role FROM application_handoffs h JOIN jobs j ON j.id=h.job_id JOIN resume_versions v ON v.id=h.resume_version_id WHERE h.state IN ('queued','opened') AND h.expires_at>? AND h.pairing_hash=? AND v.approved=1 AND j.applied_at IS NULL ORDER BY h.created_at DESC", (now(), _pairing_hash(conn)))]
        for row in rows:
            row["resume_filename"] = json.loads(row.pop("packet_json"))["resume_filename"]
    return jsonify(handoffs=rows)


@bp.post("/companion/handoffs/<handoff_id>/open")
@paired
def open_handoff(handoff_id):
    with database.connect() as conn:
        row = _task(conn, handoff_id)
        conn.execute("UPDATE application_handoffs SET state='opened',opened_at=COALESCE(opened_at,?) WHERE id=?", (now(), handoff_id))
        conn.execute("UPDATE jobs SET opened_at=COALESCE(opened_at,?) WHERE id=?", (now(), row["job_id"]))
    return jsonify(apply_url=row["job_url"], handoff_id=handoff_id)


@bp.get("/companion/active-packet")
@paired
def active_packet():
    with database.connect() as conn:
        row = _task(conn, request.args.get("handoff_id", ""))
        _check_url(row, request.args.get("url", ""))
        version, filename, _ = _validate_version(conn, row["job_id"], row["resume_version_id"])
        job = conn.execute("SELECT company,role FROM jobs WHERE id=?", (row["job_id"],)).fetchone()
    response = jsonify(active=True, handoff_id=row["id"], job_id=row["job_id"], company=job["company"], title=job["role"], apply_mode="supervised", resume_version_id=version["id"], resume_filename=filename, resume_score=version["match_score"], content_sha256=version["content_sha256"], **{k: v for k, v in json.loads(row["packet_json"]).items() if k != "resume_filename"})
    response.headers["Cache-Control"] = "no-store"
    return response


@bp.get("/companion/resume-blob/<jid>")
@paired
def resume_blob(jid):
    with database.connect() as conn:
        row = _task(conn, request.args.get("handoff_id", ""), jid)
        _check_url(row, request.args.get("url", ""))
        _, filename, contents = _validate_version(conn, jid, row["resume_version_id"])
    response = send_file(io.BytesIO(contents), mimetype="application/pdf", as_attachment=True, download_name=filename)
    response.headers["Cache-Control"] = "no-store"
    return response


@bp.post("/companion/confirm-submit/<jid>")
@paired
def confirm_submission(jid):
    from .web import update_outbox
    body = _body()
    if not isinstance(body.get("handoff_id"), str):
        raise HandoffError("Select an application handoff.", 400)
    if body.get("user_confirmed") is not True or body.get("mode") != "supervised":
        raise HandoffError("Confirm that you submitted this exact resume and saw the employer confirmation.", 400)
    reference = body.get("receipt_reference", "")
    if not isinstance(reference, str) or len(reference) > 500:
        raise HandoffError("Receipt reference must be text up to 500 characters.", 400)
    with database.connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = _task(conn, body.get("handoff_id", ""), jid, allow_confirmed=True)
        if body.get("resume_version_id") != row["resume_version_id"] or body.get("content_sha256") != row["content_sha256"]:
            raise HandoffError("The submitted version or fingerprint does not match this handoff.")
        _check_url(row, body.get("url", ""))
        if row["state"] == "confirmed":
            return jsonify(recorded=True, already_recorded=True, job_id=jid)
        version, _, _ = _validate_version(conn, jid, row["resume_version_id"])
        timestamp = now()
        conn.execute("UPDATE jobs SET status='Applied',applied_at=?,submitted_resume_version_id=?,submitted_resume_score=?,submitted_resume_sha256=?,updated_at=? WHERE id=?", (timestamp, version["id"], version["match_score"], row["content_sha256"], timestamp, jid))
        conn.execute("UPDATE application_handoffs SET state='confirmed',confirmed_at=?,receipt_reference=? WHERE id=?", (timestamp, reference.strip(), row["id"]))
        conn.execute("INSERT INTO application_events(id,job_id,event_type,state,source,resume_version_id,score_snapshot,content_sha256,provider_reference,detail,created_at) VALUES(?,?,'submission','user_confirmed','chrome-companion',?,?,?,?,?,?)", (uuid.uuid4().hex, jid, version["id"], version["match_score"], row["content_sha256"], "", "User confirmed a manual application using this exact version. User-provided receipt: " + reference.strip(), timestamp))
        update_outbox(conn, dict(conn.execute("SELECT * FROM jobs WHERE id=?", (jid,)).fetchone()))
        database.refresh_pipeline_stages(conn)
    return jsonify(recorded=True, already_recorded=False, job_id=jid)
