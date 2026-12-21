import json

from jobtracker.db import connect
from jobtracker.web import create_app


def add_scan(run_id="scan-1"):
    with connect() as db:
        db.execute("INSERT INTO discovery_runs(id,status,started_at,logs_json,error) VALUES(?,'failed','2026-12-15T10:18:16+00:00',?,?)", (run_id, json.dumps(["Original source error", "0 jobs added"]), "Source unavailable"))


def reopen():
    return create_app(start_worker=False).test_client()


def test_saved_values_reload_with_a_new_app_instance(client):
    profile = {"name": "Example", "summary": "Python engineer.", "notice_period": "30 days", "location": "Remote"}
    assert client.post("/api/profile", json=profile).status_code == 200
    settings = {"job_titles": ["Data Engineer", "Python Developer", "Backend Developer", "Data Analyst"], "locations": ["Chennai", "Remote"], "minimum_fit": 65, "interval_minutes": 15, "action": "save"}
    assert client.post("/api/discovery/settings", json=settings).status_code == 200
    assert client.post("/api/answers", json={"question": "Notice period?", "answer": "30 days", "verified": True}).status_code == 201
    second = reopen()
    assert all(second.get("/api/profile").json["profile"][key] == value for key, value in profile.items())
    saved = second.get("/api/discovery/status").json["settings"]
    assert saved["job_titles"] == settings["job_titles"]
    assert saved["locations"] == settings["locations"]
    assert saved["minimum_fit"] == 65
    assert second.get("/api/answers").json[0]["answer"] == "30 days"


def test_hidden_log_and_full_content_survive_restart_and_restore(client):
    add_scan()
    assert client.delete("/api/discovery/runs/scan-1").status_code == 200
    second = reopen()
    assert second.get("/api/discovery/status").json["recent_runs"] == []
    archived = second.get("/api/discovery/status?hidden_only=1").json
    assert archived["hidden_runs"] == 1
    assert archived["recent_runs"][0]["logs"] == ["Original source error", "0 jobs added"]
    with connect() as db:
        row = db.execute("SELECT * FROM discovery_runs WHERE id='scan-1'").fetchone()
        assert row["hidden_at"] and row["status"] == "failed"
        assert row["error"] == "Source unavailable"
    assert second.post("/api/discovery/runs/scan-1/restore").status_code == 200
    assert len(reopen().get("/api/discovery/status").json["recent_runs"]) == 1
    with connect() as db:
        assert [r[0] for r in db.execute("SELECT action FROM log_visibility_events ORDER BY rowid")] == ["hidden", "restored"]


def test_bulk_hide_and_archive_pagination_keep_every_log(client):
    for number in range(35):
        add_scan(f"scan-{number:02}")
    assert client.post("/api/discovery/runs/hide-all").json["hidden_count"] == 35
    second = reopen()
    assert second.get("/api/discovery/status").json["recent_runs"] == []
    first = second.get("/api/discovery/status?hidden_only=1").json
    last = second.get("/api/discovery/status?hidden_only=1&offset=30").json
    assert len(first["recent_runs"]) == 30 and first["has_more"] is True
    assert len(last["recent_runs"]) == 5 and last["has_more"] is False
    assert len({row["id"] for row in first["recent_runs"]+last["recent_runs"]}) == 35
    with connect() as db:
        assert db.execute("SELECT COUNT(*) FROM discovery_runs").fetchone()[0] == 35
        assert db.execute("SELECT COUNT(*) FROM log_visibility_events").fetchone()[0] == 35
    assert second.get("/api/discovery/status?offset=invalid").status_code == 400
