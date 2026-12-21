"""Paired, limited Chrome companion API. No access to portal sessions or secrets."""
import hashlib
import json
import secrets
from functools import wraps
from datetime import datetime, timezone

from flask import Blueprint, jsonify, request

from .db import connect
from . import discovery, submission
from .tracker import now
from .local_config import dashboard_origins


def cancel_handoffs():
    from .db import refresh_pipeline_stages
    with connect() as db:
        db.execute("UPDATE application_handoffs SET state='cancelled' WHERE state IN ('queued','opened')")
        refresh_pipeline_stages(db)

bp = Blueprint("companion", __name__, url_prefix="/api/companion")
PORTALS = [
    {"id": "linkedin", "name": "LinkedIn", "url": "https://www.linkedin.com/jobs/"},
    {"id": "naukri", "name": "Naukri", "url": "https://www.naukri.com/"},
    {"id": "indeed", "name": "Indeed", "url": "https://www.indeed.com/"},
    {"id": "glassdoor", "name": "Glassdoor", "url": "https://www.glassdoor.com/Job/"},
]


def read(key, default=None):
    with connect() as db:
        row = db.execute("SELECT value_json FROM app_settings WHERE key=?", (key,)).fetchone()
    return json.loads(row[0]) if row else default


def write(key, value):
    with connect() as db:
        db.execute("INSERT INTO app_settings(key,value_json,updated_at) VALUES(?,?,?) ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json,updated_at=excluded.updated_at", (key, json.dumps(value), now()))


def local_dashboard():
    return request.headers.get("Origin") in dashboard_origins()


def connection_age():
    try:
        seen = datetime.fromisoformat(read("companion_last_seen_at", ""))
        return (datetime.now(timezone.utc) - seen).total_seconds()
    except (ValueError, TypeError):
        return None


def paired(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        header = request.headers.get("Authorization", "")
        token = header.removeprefix("Bearer ") if header.startswith("Bearer ") else ""
        digest = hashlib.sha256(token.encode()).hexdigest()
        expected = read("companion_token_hash", "")
        if not token or not expected or not secrets.compare_digest(digest, expected):
            return jsonify(error="Connect the extension using a new pairing key from the dashboard."), 401
        return fn(*args, **kwargs)
    return wrapper


def setup_data():
    has_key = bool(read("companion_token_hash"))
    age = connection_age()
    return dict(portals=PORTALS, selected_portals=read("preferred_portals", ["linkedin"]), paired=has_key,
                extension_connected=has_key and age is not None and 0 <= age < 45,
                submission=submission.capabilities())


@bp.get("/setup")
def setup():
    return jsonify(setup_data())


@bp.post("/portals")
def portals():
    if not local_dashboard():
        return jsonify(error="Change portal preferences from the local dashboard."), 403
    selected = (request.get_json(silent=True) or {}).get("portals")
    if not isinstance(selected, list) or any(x not in {p["id"] for p in PORTALS} for x in selected):
        return jsonify(error="Choose supported portal names."), 400
    write("preferred_portals", list(dict.fromkeys(selected)))
    return jsonify(saved=True)


@bp.post("/pair")
def pair():
    if not local_dashboard():
        return jsonify(error="Create a pairing key from the local dashboard."), 403
    token = secrets.token_urlsafe(32)
    write("companion_token_hash", hashlib.sha256(token.encode()).hexdigest())
    write("companion_dashboard_origin", request.headers["Origin"])
    write("companion_last_seen_at", "")
    cancel_handoffs()
    return jsonify(token=token)


@bp.delete("/pair")
def unpair():
    if not local_dashboard():
        return jsonify(error="Disconnect the extension from the local dashboard."), 403
    write("companion_token_hash", "")
    write("companion_last_seen_at", "")
    cancel_handoffs()
    return jsonify(disconnected=True)


@bp.get("/snapshot")
@paired
def snapshot():
    age = connection_age()
    if age is None or age < 0 or age >= 15:
        write("companion_last_seen_at", now())
    with connect() as db:
        rows = [dict(r) for r in db.execute("SELECT id,company,role,portal,url,status,resume_score,applied_at FROM jobs ORDER BY created_at DESC LIMIT 50")]
        counts = dict(db.execute("SELECT COUNT(*) tracked, SUM(CASE WHEN applied_at IS NOT NULL THEN 1 ELSE 0 END) applied, SUM(CASE WHEN packet_path != '' AND applied_at IS NULL THEN 1 ELSE 0 END) ready FROM jobs").fetchone())
    config = discovery.settings()
    dashboard_url = read("companion_dashboard_origin", "http://127.0.0.1:3000")
    if dashboard_url not in dashboard_origins():
        dashboard_url = "http://127.0.0.1:3000"
    return jsonify(jobs=rows, counts=counts, dashboard_url=dashboard_url, state=config.get("monitor_state", "stopped"), portals=[p for p in PORTALS if p["id"] in read("preferred_portals", ["linkedin"])], submission=submission.capabilities())


@bp.post("/control")
@paired
def control():
    action = (request.get_json(silent=True) or {}).get("action")
    if action not in {"start", "pause", "stop"}:
        return jsonify(error="Choose Start, Pause, or Stop."), 400
    config = discovery.settings()
    from . import gmail_alerts
    if action == "start" and not config["feed_urls"] and not gmail_alerts.settings()["enabled"]:
        return jsonify(error="Save a supported public feed/API in dashboard Search first. Portal homepages cannot be monitored as feeds."), 409
    if action == "start":
        try:
            for source in config["feed_urls"]:
                discovery.validate_source_url(source)
        except ValueError as exc:
            return jsonify(error=str(exc), field="feed_urls"), 409
        from .workflow import system_status
        readiness = system_status().get_json()
        if not readiness["can_start"]:
            return jsonify(error="; ".join(readiness["blockers"])), 409
    config.update(enabled=action == "start", monitor_state={"start": "running", "pause": "paused", "stop": "stopped"}[action], run_now=action == "start" and bool(config["feed_urls"]))
    if gmail_alerts.settings()["enabled"]: gmail_alerts.configure(run_requested=action == "start")
    discovery.save_settings(config)
    return jsonify(state=config["monitor_state"])
