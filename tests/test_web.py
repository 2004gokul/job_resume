import io
from pathlib import Path
from jobtracker import documents


def create_job(client, url="https://example.com/jobs/1"):
    response = client.post("/api/jobs", json={"company": "Example Co", "role": "Data Engineer", "url": url,
                                               "description": "Required qualifications:\n- Python and SQL\nPreferred: Airflow"})
    assert response.status_code == 201
    return response.json["id"]


def prepare_submission(client, jid):
    assert client.post(f"/api/jobs/{jid}/requirements", json={"mandatory": ["Python"], "frozen": True}).status_code == 200
    assert client.post(f"/api/jobs/{jid}/packet").status_code == 200


def test_home_page_and_health_endpoint(client):
    page = client.get("/")
    assert page.status_code == 200
    assert b"AI Job Agent" in page.data
    assert b"Your resume" in page.data
    assert client.get("/api/submission/capabilities").json["auto_submit_available"] is False
    health = client.get("/api/health").json
    assert health["status"] == "ok"
    assert health["integrations"]["gmail"] == "CSV import/manual review"


def test_uploaded_master_resume_file_persists_until_replaced_and_stays_pending(client, tmp_path):
    response = client.post("/resume", data={"resume": (io.BytesIO(b"Alex Example\nPython data engineer"), "master.txt")}, content_type="multipart/form-data")
    assert response.status_code == 302
    saved_original = tmp_path / "profile" / "private" / "master_resume.txt"
    assert saved_original.read_bytes() == b"Alex Example\nPython data engineer"
    from jobtracker.db import connect
    with connect() as db:
        fact = db.execute("SELECT id,verified,value FROM profile_facts WHERE category='master_resume'").fetchone()
        assert fact["verified"] == 0
        assert "Python data engineer" in fact["value"]
    client.post(f"/facts/{fact['id']}/verify")
    with connect() as db:
        assert db.execute("SELECT verified FROM profile_facts WHERE id=?", (fact["id"],)).fetchone()[0] == 1


def test_job_create_is_idempotent_and_requirements_can_be_frozen(client):
    jid = create_job(client)
    duplicate = client.post("/api/jobs", json={"company": "Other", "role": "Other", "url": "https://www.example.com/jobs/1/?utm_source=mail", "description": "Other job"})
    assert duplicate.status_code == 200
    assert duplicate.json["id"] == jid
    result = client.post(f"/api/jobs/{jid}/requirements", json={"mandatory": ["Python"], "frozen": True})
    assert result.status_code == 200
    packet = client.post(f"/api/jobs/{jid}/packet")
    assert packet.status_code == 200
    packet_file = documents.ROOT / Path(packet.json["packet"]) / "Resume.txt"
    assert packet_file.exists()
    detail = client.get(f"/jobs/{jid}")
    assert detail.status_code == 200
    assert b"Freezing reviewed requirements" in detail.data
    assert b"Automatically optimize" in detail.data
    assert b"Download manual Codex handoff" in detail.data


def test_submission_date_is_required_and_then_retained(client):
    jid = create_job(client)
    denied = client.post(f"/api/jobs/{jid}/status", json={"status": "Applied"})
    assert denied.status_code == 400
    assert client.post(f"/api/jobs/{jid}/status", json={"status": "Applied", "applied_at": "2026-12-08"}).status_code == 409
    prepare_submission(client, jid)
    applied = client.post(f"/api/jobs/{jid}/status", json={"status": "Applied", "applied_at": "2026-12-08"})
    assert applied.status_code == 200
    assert applied.json["applied_at"].startswith("2026-12-08")
    changed = client.post(f"/api/jobs/{jid}/status", json={"status": "Interview Scheduled"})
    assert changed.status_code == 200
    assert changed.json["interview_ever"] is True
    assert changed.json["applied_at"].startswith("2026-12-08")


def test_gmail_import_deduplicates_and_requires_an_unambiguous_company_match(client):
    jid = create_job(client)
    prepare_submission(client, jid)
    client.post(f"/api/jobs/{jid}/status", json={"status": "Applied", "applied_at": "2026-12-08"})
    payload = b"message_id,sender,subject,received_at,body\nmsg-1,hr@example.com,Interview invite from Example Co,2026-12-08T10:30:00Z,Please schedule an interview\n"
    response = client.post("/gmail/import", data={"emails": (io.BytesIO(payload), "emails.csv")}, content_type="multipart/form-data", follow_redirects=True)
    assert response.status_code == 200
    job = next(x for x in client.get("/api/jobs").json if x["id"] == jid)
    assert job["status"] == "Interview Scheduled"
    assert job["interview_ever"] is True
    client.post("/gmail/import", data={"emails": (io.BytesIO(payload), "emails.csv")}, content_type="multipart/form-data")
    from jobtracker.db import connect
    with connect() as db:
        assert db.execute("SELECT COUNT(*) FROM email_events").fetchone()[0] == 1


def test_ambiguous_company_email_waits_for_user_match(client):
    first = create_job(client, "https://example.com/jobs/1")
    second = client.post("/api/jobs", json={"company": "Example Co", "role": "Python Engineer", "url": "https://example.com/jobs/2", "description": "Python role."}).json["id"]
    for jid in (first, second):
        prepare_submission(client, jid)
        client.post(f"/api/jobs/{jid}/status", json={"status": "Applied", "applied_at": "2026-12-08"})
    payload = b"message_id,sender,subject,received_at,body\nambig-1,hr@example.com,Interview invitation - Example Co,2026-12-08T10:30:00Z,Please schedule an interview\n"
    client.post("/gmail/import", data={"emails": (io.BytesIO(payload), "emails.csv")}, content_type="multipart/form-data")
    from jobtracker.db import connect
    with connect() as db:
        event = db.execute("SELECT match_state FROM email_events WHERE message_id='ambig-1'").fetchone()
        assert event[0] == "ambiguous"
    client.post("/gmail/ambig-1/match", data={"job_id": first})
    job = next(x for x in client.get("/api/jobs").json if x["id"] == first)
    assert job["status"] == "Interview Scheduled"
    assert job["interview_ever"] is True


def test_optimization_queue_persists_and_can_be_cancelled(client, monkeypatch):
    from jobtracker import web
    monkeypatch.setattr(web.codex_client, "status", lambda: {"ready": True, "message": "ready"})
    jid = create_job(client)
    client.post(f"/api/jobs/{jid}/requirements", json={"mandatory": ["Python"], "frozen": True})
    client.post(f"/api/jobs/{jid}/packet")
    queued = client.post(f"/jobs/{jid}/optimize")
    assert queued.status_code == 202
    run_id = queued.json["run_id"]
    assert client.get(f"/api/optimization/{run_id}").json["status"] == "queued"
    cancelled = client.post(f"/api/optimization/{run_id}/cancel")
    assert cancelled.status_code == 202
    assert client.get(f"/api/optimization/{run_id}").json["status"] == "cancelled"


def test_discovery_controls_persist_and_reject_bad_numeric_settings(client):
    saved = client.post("/api/discovery/settings", json={"action": "start", "feed_urls": ["https://jobs.example/feed.xml"], "job_titles": ["Data Engineer"], "interval_minutes": 15, "target_ats_score": 92, "auto_apply": True})
    assert saved.status_code == 200
    assert saved.json["settings"]["enabled"] is True
    assert saved.json["settings"]["interval_minutes"] == 15
    assert saved.json["settings"]["target_ats_score"] == 92
    assert saved.json["settings"]["auto_apply"] is False
    unsupported = client.post("/api/discovery/settings", json={"action": "save", "auto_apply_sources": ["linkedin"]})
    assert unsupported.status_code == 409
    invalid = client.post("/api/discovery/settings", json={"action": "save", "interval_minutes": "soon"})
    assert invalid.status_code == 400
    paused = client.post("/api/discovery/settings", json={"action": "pause"})
    assert paused.status_code == 200
    assert paused.json["settings"]["enabled"] is False
