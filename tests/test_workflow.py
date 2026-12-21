import hashlib
import io
import json

from jobtracker import codex_client, discovery, web, workflow
from jobtracker.db import connect
from jobtracker.documents import validate_ats_readiness


def job(client, suffix="one"):
    return client.post("/api/jobs", json={"company": "Test Co", "role": "Data Engineer", "portal": "Public job feed", "url": f"https://example.com/{suffix}", "description": "Required: Python, SQL and Kubernetes. Build data pipelines."}).json["id"]


def packet(client):
    jid = job(client)
    client.post("/api/profile", json={"name": "Test User", "notice_period": "30 days"})
    client.post("/api/facts", json={"category": "skills", "label": "Python", "value": "Built Python pipelines.", "evidence": "Verified test project", "verified": True})
    client.post(f"/api/jobs/{jid}/requirements", json={"mandatory": ["Python", "Kubernetes"], "frozen": True})
    assert client.post(f"/api/jobs/{jid}/packet").status_code == 200
    version = client.get(f"/api/jobs/{jid}/resume-versions").json["versions"][0]
    return jid, version


def test_readiness_blocks_unprepared_start_but_stop_always_works(client, monkeypatch):
    original = discovery.settings()
    state = client.get("/api/system/status").json
    assert not state["can_start"] and state["scanner_state"] == "stopped"
    assert client.post("/api/system/scanner", json={"action": "start"}).status_code == 409
    assert discovery.settings() == original
    client.post("/api/profile", json={"name": "Test User", "email": "test@example.com", "location": "Bengaluru", "notice_period": "30 days"})
    client.post("/api/resume", data={"resume": (io.BytesIO(b"Test User\nSKILLS\nPython\nEXPERIENCE\nBuilt Python pipelines."), "source.txt")})
    with connect() as conn:
        conn.execute("UPDATE profile_facts SET verified=1 WHERE category='master_resume'")
    config = discovery.settings()
    config.update(feed_urls=["https://example.com/jobs.xml"])
    discovery.save_settings(config)
    monkeypatch.setattr(codex_client, "status", lambda: {"ready": True})
    result = client.post("/api/system/scanner", json={"action": "start"})
    assert result.status_code == 200 and result.json["scanner_state"] == "running"
    assert result.json["readiness"]["resume_filename"] == "source.txt"
    assert client.post("/api/system/scanner", json={"action": "stop"}).json["scanner_state"] == "stopped"


def test_running_worker_produces_draining_state_and_real_round(client):
    jid = job(client)
    with connect() as conn:
        conn.execute("INSERT INTO optimizer_runs(id,job_id,status,iteration,created_at,updated_at) VALUES('active',?,'running',2,'2026-12-16','2026-12-16')", (jid,))
    state = client.get("/api/system/status").json
    assert state["scanner_state"] == "draining"
    assert state["active_worker"]["round"] == 2
    assert state["active_worker"]["job_title"] == "Data Engineer"
    assert client.post("/api/optimization/active/cancel").status_code == 202
    assert client.get("/api/system/status").json["active_worker"]["cancel_requested"]


def test_board_builder_validates_without_saving_preferences(client, monkeypatch):
    seen = []
    def fetch(url, timeout):
        seen.append((url, timeout))
        return [{"title": "Python Engineer", "company": "Test"}]
    monkeypatch.setattr(discovery, "fetch_feed", fetch)
    result = client.post("/api/sources/validate", json={"platform": "greenhouse", "slug_or_url": "test-company"})
    assert result.json["url"] == "https://boards-api.greenhouse.io/v1/boards/test-company/jobs?content=true"
    assert result.json["sample_count"] == 1 and seen[0][1] == 5
    assert discovery.settings()["feed_urls"] == []
    for payload in ({"platform": "rss", "slug_or_url": "https://127.0.0.1/secret"}, {"platform": "rss", "slug_or_url": "https://linkedin.com/jobs"}, {"platform": "lever", "slug_or_url": "../private"}):
        assert client.post("/api/sources/validate", json=payload).status_code == 400
    assert len(seen) == 1
    assert client.post("/api/sources/validate", json={"platform": [], "slug_or_url": "company"}).status_code == 400


def test_test_one_job_has_no_persistent_or_ai_side_effects(client, monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("Test preview must not invoke AI")
    monkeypatch.setattr(codex_client, "optimize", forbidden)
    result = client.post("/api/jobs/test", json={"description": "Required Python and SQL. Build data pipelines."})
    assert result.status_code == 200 and result.json["dry_run"]
    with connect() as conn:
        for table in ("jobs", "optimizer_runs", "application_events", "resume_versions"):
            assert conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0


def test_checks_report_warnings_and_do_not_claim_pdf_certification():
    checks = validate_ats_readiness("Test User\nSUMMARY\nEngineer\nEXPERIENCE\nAWS SQL\nleft | middle | right", export_filename="Test_User_Co_Resume_v1.pdf")
    values = {x["id"]: x for x in checks["checks"]}
    assert values["structure"]["state"] == "warning"
    assert values["acronyms"]["state"] == "warning"
    assert values["filename"]["state"] == "pass"
    assert "not certified" in checks["notice"]


def test_version_checks_evidence_and_approval_use_exact_file(client):
    jid, version = packet(client)
    assert version["file_path"].endswith("Test_User_Test_Co_Resume_v1.pdf")
    assert len(json.loads(version["ats_checks_json"])["checks"]) == 4
    result = client.get(f"/api/jobs/{jid}/review/{version['id']}")
    assert result.status_code == 200
    keywords = {x["term"]: x for x in result.json["keywords"]}
    assert keywords["Python"]["in_profile"] and not keywords["Kubernetes"]["in_profile"]
    assert any(x["answer"] == "30 days" for x in result.json["answers"])
    path = web.ROOT / version["file_path"]
    original = path.read_bytes()
    assert hashlib.sha256(original).hexdigest() == version["content_sha256"]
    assert client.post(f"/api/jobs/{jid}/packet").status_code == 200
    assert path.read_bytes() == original
    path.write_bytes(original + b"changed")
    assert client.post(f"/api/jobs/{jid}/resume-versions/{version['id']}/approve").status_code == 409
    assert client.get(f"/api/jobs/{jid}/review/{version['id']}").status_code == 409


def test_reveal_requires_dashboard_origin_and_rejects_outside_files(client, monkeypatch):
    jid, version = packet(client)
    payload = {"job_id": jid, "version_id": version["id"]}
    assert client.post("/api/files/reveal", json=payload).status_code == 403
    if workflow.os.name == "nt":
        launched = []
        monkeypatch.setattr(workflow.subprocess, "Popen", lambda args, **kw: launched.append(args))
        headers = {"Origin": "http://127.0.0.1:3001"}
        assert client.post("/api/files/reveal", json=payload, headers=headers).status_code == 200
        assert len(launched) == 1 and launched[0][1] == "/select,"
        with connect() as conn:
            conn.execute("UPDATE resume_versions SET file_path='../secret.txt' WHERE id=?", (version["id"],))
        assert client.post("/api/files/reveal", json=payload, headers=headers).status_code == 409
        assert len(launched) == 1


def test_sync_toggle_is_persistent_and_independent_of_scanner(client, monkeypatch):
    assert client.post("/api/system/google-sync", json={"enabled": "false"}).status_code == 400
    assert client.post("/api/system/google-sync", json={"enabled": False}).json == {"enabled": False}
    from jobtracker import google_workspace
    monkeypatch.setattr(google_workspace, "status", lambda: (_ for _ in ()).throw(AssertionError("Sync must stay disabled")))
    web._sheets_sync_tick()
    web._gmail_sync_tick()
    assert not client.get("/api/system/status").json["google_background_sync"]
    client.post("/api/system/scanner", json={"action": "stop"})
    assert not workflow.sync_enabled()


def test_requeue_recovers_only_recent_feed_jobs_once_and_respects_daily_cap(client, monkeypatch):
    with connect() as conn:
        conn.execute("INSERT INTO profile_facts(id,category,label,value,verified) VALUES('master','master_resume','Source','Verified Python data engineer',1)")
    config = discovery.settings()
    config.update(enabled=True, monitor_state="running", auto_optimize=True, max_optimizations_per_day=1)
    discovery.save_settings(config)
    first = job(client)
    job(client, "two")
    old = job(client, "old")
    with connect() as conn:
        conn.execute("UPDATE jobs SET created_at='2000-01-01T00:00:00+00:00' WHERE id=?", (old,))
    monkeypatch.setattr(codex_client, "status", lambda: {"ready": False})
    assert workflow.requeue_recent_jobs() == 0
    monkeypatch.setattr(codex_client, "status", lambda: {"ready": True})
    assert workflow.requeue_recent_jobs() == 1
    assert workflow.requeue_recent_jobs() == 0
    with connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM optimizer_runs").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM resume_versions WHERE job_id=?", (old,)).fetchone()[0] == 0
    config.update(enabled=False)
    discovery.save_settings(config)
    assert workflow.requeue_recent_jobs() == 0


def test_pipeline_stages_follow_versions_and_real_submissions(client):
    jid, version = packet(client)
    assert client.get("/api/jobs").json[0]["pipeline_stage"] == "needs_review"
    assert client.post(f"/api/jobs/{jid}/resume-versions/{version['id']}/approve").status_code == 200
    assert client.get("/api/jobs").json[0]["pipeline_stage"] == "approved"
    assert client.get("/api/system/status").json["pipeline_counts"]["approved"] == 1
