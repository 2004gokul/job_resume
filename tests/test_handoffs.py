import json
from concurrent.futures import ThreadPoolExecutor

from jobtracker import db as database
from jobtracker.documents import run_ats_preflight

ORIGIN = {"Origin": "http://127.0.0.1:3001"}


def prepare(client):
    token = client.post("/api/companion/pair", headers=ORIGIN).json["token"]
    client.post("/api/profile", json={"name": "Test User", "email": "candidate@example.com", "notice_period": "30 days"})
    client.post("/api/facts", json={"category": "skills", "label": "Python", "value": "Built Python pipelines.", "evidence": "Test project", "verified": True})
    jid = client.post("/api/jobs", json={"company": "Test Co", "role": "Data Engineer", "portal": "LinkedIn", "url": "https://www.linkedin.com/jobs/view/123456/", "description": "Required Python and SQL. Build ETL pipelines."}).json["id"]
    client.post(f"/api/jobs/{jid}/requirements", json={"mandatory": ["Python", "SQL"], "keywords": ["Python", "SQL"], "frozen": True})
    assert client.post(f"/api/jobs/{jid}/packet").status_code == 200
    version = client.get(f"/api/jobs/{jid}/resume-versions").json["versions"][0]
    assert client.post(f"/api/jobs/{jid}/resume-versions/{version['id']}/approve").status_code == 200
    auth = {"Authorization": f"Bearer {token}"}
    return jid, version, auth


def queue(client, jid, version, **extra):
    return client.post(f"/api/jobs/{jid}/queue-live-apply", headers=ORIGIN, json={"resume_version_id": version["id"], "apply_mode": "supervised", "share_confirmed": True, **extra})


def receipt(handoff_id, version):
    return {"handoff_id": handoff_id, "resume_version_id": version["id"], "content_sha256": version["content_sha256"], "url": "https://www.linkedin.com/jobs/view/123456/", "mode": "supervised", "user_confirmed": True, "receipt_reference": "USER-RECEIPT-1"}


def test_migration_is_idempotent_and_keeps_existing_versions(client):
    jid, version, _ = prepare(client)
    database.init_db()
    database.init_db()
    with database.connect() as conn:
        database.migrate_v2_columns(conn)
        assert conn.execute("SELECT COUNT(*) FROM jobs WHERE id=?", (jid,)).fetchone()[0] == 1
        row = conn.execute("SELECT * FROM resume_versions WHERE id=?", (version["id"],)).fetchone()
        assert row["approved"] == 1 and row["content_sha256"] == version["content_sha256"]
        assert json.loads(row["matched_keywords_json"]) == ["Python"]
        assert json.loads(row["missing_keywords_json"]) == ["SQL"]


def test_keyword_preflight_uses_unique_bounded_verified_matches():
    result = run_ats_preflight("SUMMARY\nEngineer\nSKILLS\nJavaScript Python\nEXPERIENCE\nSQL", "Test_Co_Resume_v1.pdf", ["Java", "Python", "python", "SQL", ""], ["Python engineer"])
    assert json.loads(result["matched_keywords_json"]) == ["Python"]
    assert json.loads(result["missing_keywords_json"]) == ["Java", "SQL"]
    assert json.loads(result["ats_checks_json"])["keyword_coverage_pct"] == 33.3


def test_queue_requires_consent_origin_approval_and_denies_auto_submit(client):
    jid, version, auth = prepare(client)
    assert client.get("/api/companion/active-packet", headers=auth).status_code == 404
    body = {"resume_version_id": version["id"], "share_confirmed": True}
    assert client.post(f"/api/jobs/{jid}/queue-live-apply", json=body).status_code == 403
    assert queue(client, jid, version, share_confirmed=False).status_code == 400
    assert queue(client, jid, version, apply_mode="auto_submit").status_code == 409
    with database.connect() as conn:
        conn.execute("UPDATE resume_versions SET approved=0 WHERE id=?", (version["id"],))
    assert queue(client, jid, version).status_code == 409


def test_packet_is_scoped_to_exact_task_url_and_approved_pdf(client):
    jid, version, auth = prepare(client)
    first = queue(client, jid, version).json
    second = queue(client, jid, version).json
    assert first["handoff_id"] == second["handoff_id"] and second["reused"]
    task = first["handoff_id"]
    assert client.get("/api/jobs").json[0]["pipeline_stage"] == "handoff"
    assert client.get("/api/system/status").json["pipeline_counts"]["handoff"] == 1
    base = f"/api/companion/active-packet?handoff_id={task}"
    assert client.get(base).status_code == 401
    assert client.get(base+"&url=https://example.com/other", headers=auth).status_code == 409
    response = client.get(base+"&url=https://www.linkedin.com/jobs/view/123456/?utm_source=test", headers=auth)
    assert response.status_code == 200 and response.json["profile"]["email"] == "candidate@example.com"
    assert response.json["resume_version_id"] == version["id"]
    blob = client.get(f"/api/companion/resume-blob/{jid}?handoff_id={task}&url=https://www.linkedin.com/jobs/view/123456/", headers=auth)
    assert blob.status_code == 200 and blob.data.startswith(b"%PDF-")
    assert blob.headers["Cache-Control"] == "no-store"
    rows = client.get("/api/companion/handoffs", headers=auth).json["handoffs"]
    assert len(rows) == 1 and "profile" not in rows[0] and "packet_json" not in rows[0]
    assert client.post(f"/api/companion/handoffs/{task}/open", headers=auth, json={}).status_code == 200
    with database.connect() as conn:
        assert conn.execute("SELECT opened_at FROM jobs WHERE id=?", (jid,)).fetchone()[0]


def test_changed_or_revoked_resume_blocks_shared_data_and_receipts(client):
    jid, version, auth = prepare(client)
    task = queue(client, jid, version).json["handoff_id"]
    path = database.ROOT / version["file_path"]
    path.write_bytes(path.read_bytes() + b"changed")
    assert client.get(f"/api/companion/active-packet?handoff_id={task}&url=https://www.linkedin.com/jobs/view/123456/", headers=auth).status_code == 409
    assert client.post(f"/api/companion/confirm-submit/{jid}", headers=auth, json=receipt(task, version)).status_code == 409
    with database.connect() as conn:
        assert not conn.execute("SELECT applied_at FROM jobs WHERE id=?", (jid,)).fetchone()[0]


def test_confirmation_is_explicit_idempotent_and_saves_exact_score(client):
    jid, version, auth = prepare(client)
    task = queue(client, jid, version).json["handoff_id"]
    body = receipt(task, version)
    assert client.post(f"/api/companion/confirm-submit/{jid}", headers=auth, json={**body, "user_confirmed": False}).status_code == 400
    assert client.post(f"/api/companion/confirm-submit/{jid}", headers=auth, json={**body, "resume_version_id": "wrong"}).status_code == 409
    first = client.post(f"/api/companion/confirm-submit/{jid}", headers=auth, json=body)
    assert first.status_code == 200 and not first.json["already_recorded"]
    assert client.post(f"/api/companion/confirm-submit/{jid}", headers=auth, json=body).json["already_recorded"]
    with database.connect() as conn:
        job = conn.execute("SELECT * FROM jobs WHERE id=?", (jid,)).fetchone()
        assert job["pipeline_stage"] == "applied" and job["applied_at"]
        assert job["submitted_resume_score"] == version["match_score"]
        assert job["submitted_resume_sha256"] == version["content_sha256"]
        assert conn.execute("SELECT COUNT(*) FROM application_events WHERE job_id=? AND event_type='submission'", (jid,)).fetchone()[0] == 1
        event = conn.execute("SELECT * FROM application_events WHERE job_id=? AND event_type='submission'", (jid,)).fetchone()
        assert event["state"] == "user_confirmed" and not event["provider_reference"]
        assert conn.execute("SELECT state FROM sync_outbox WHERE job_id=?", (jid,)).fetchone()[0] == "pending"


def test_parallel_confirmations_write_one_submission_event(client, app):
    jid, version, auth = prepare(client)
    task = queue(client, jid, version).json["handoff_id"]
    def confirm(_):
        with app.test_client() as local:
            return local.post(f"/api/companion/confirm-submit/{jid}", headers=auth, json=receipt(task, version)).status_code
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert list(pool.map(confirm, range(2))) == [200, 200]
    with database.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM application_events WHERE event_type='submission'").fetchone()[0] == 1


def test_cancellation_expiry_and_pair_rotation_revoke_packets(client):
    jid, version, auth = prepare(client)
    task = queue(client, jid, version).json["handoff_id"]
    assert client.post(f"/api/jobs/{jid}/handoffs/{task}/cancel", headers=ORIGIN, json={}).status_code == 200
    assert client.get(f"/api/companion/active-packet?handoff_id={task}&url=https://www.linkedin.com/jobs/view/123456/", headers=auth).status_code == 409
    task = queue(client, jid, version).json["handoff_id"]
    with database.connect() as conn:
        conn.execute("UPDATE application_handoffs SET expires_at='2000-01-01T00:00:00+00:00' WHERE id=?", (task,))
    assert client.post(f"/api/companion/confirm-submit/{jid}", headers=auth, json=receipt(task, version)).status_code == 409
    task = queue(client, jid, version).json["handoff_id"]
    new_key = client.post("/api/companion/pair", headers=ORIGIN).json["token"]
    assert client.get("/api/companion/handoffs", headers=auth).status_code == 401
    assert client.get("/api/companion/handoffs", headers={"Authorization": f"Bearer {new_key}"}).json["handoffs"] == []
    with database.connect() as conn:
        assert conn.execute("SELECT state FROM application_handoffs WHERE id=?", (task,)).fetchone()[0] == "cancelled"
