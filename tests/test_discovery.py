from jobtracker import discovery
from jobtracker.db import connect


def test_public_feed_discovery_filters_deduplicates_and_persists_settings(client):
    config = discovery.settings()
    config.update({"feed_urls": ["https://jobs.example/feed.xml"], "job_titles": ["data engineer"],
                   "locations": ["remote"], "experience_min": 0, "experience_max": 3, "minimum_fit": 0})
    discovery.save_settings(config)
    postings = [
        {"title": "Data Engineer", "company": "Example Co", "location": "Remote", "url": "https://jobs.example/1", "external_id": "1", "description": "Build Python data pipelines."},
        {"title": "Data Engineer", "company": "Example Co", "location": "Remote", "url": "https://jobs.example/1", "external_id": "1", "description": "Build Python data pipelines."},
        {"title": "Data Engineer", "company": "Example Co", "location": "Remote", "url": "https://jobs.example/2", "external_id": "2", "description": "Requires 5 years experience with SQL."},
        {"title": "Marketing Manager", "company": "Other Co", "location": "Remote", "url": "https://jobs.example/3", "external_id": "3", "description": "Marketing role."},
    ]
    outcome = discovery.run_once(lambda _: postings)
    assert outcome["status"] == "completed"
    assert outcome["found"] == 1
    log_text = "\n".join(outcome["logs"])
    assert "Source checked" in log_text
    assert "already in your tracker" in log_text
    assert "experience" in log_text and "5 years" in log_text
    assert "title did not match" in log_text
    assert "Scan summary: 4 listings checked; 1 added" in log_text
    assert discovery.settings()["last_run"]
    with connect() as db:
        row = db.execute("SELECT company,role,status FROM jobs").fetchone()
        assert tuple(row) == ("Example Co", "Data Engineer", "Resume Ready")
        assert db.execute("SELECT COUNT(*) FROM sync_outbox").fetchone()[0] == 1


def test_discovery_rejects_local_feed_urls():
    try:
        discovery._check_public_https("https://127.0.0.1/feed.xml")
    except ValueError as exc:
        assert "Private" in str(exc)
    else:
        raise AssertionError("local feed URL was accepted")


def test_opt_in_discovery_queues_no_more_than_the_configured_daily_limit(client, monkeypatch):
    from jobtracker import codex_client
    monkeypatch.setattr(codex_client, "status", lambda: {"ready": True})
    config = discovery.settings()
    config.update({"feed_urls": ["https://jobs.example/feed.xml"], "job_titles": ["Data Engineer"],
                   "locations": [], "auto_optimize": True, "max_optimizations_per_day": 1})
    discovery.save_settings(config)
    postings = [{"title": f"Data Engineer {n}", "company": "Example Co", "location": "Remote",
                 "url": f"https://jobs.example/{n}", "external_id": str(n), "description": "Python engineering role."}
                for n in range(3)]
    outcome = discovery.run_once(lambda _: postings)
    assert outcome["found"] == 3
    with connect() as db:
        assert db.execute("SELECT COUNT(*) FROM optimizer_runs WHERE automatic=1").fetchone()[0] == 1
        assert db.execute("SELECT COUNT(*) FROM jobs WHERE packet_path!=''").fetchone()[0] == 1
        scan = db.execute("SELECT * FROM discovery_runs WHERE id=?", (outcome["id"],)).fetchone()
        assert scan is not None and scan["status"] == "completed"
        assert scan["finished_at"] is not None


def test_pause_during_scan_is_preserved(client):
    config = discovery.settings()
    config.update(feed_urls=["https://jobs.example/feed.xml"], enabled=True, monitor_state="running", auto_optimize=False)
    discovery.save_settings(config)

    def pause_while_fetching(_):
        updated = discovery.settings()
        updated.update(enabled=False, monitor_state="paused", job_titles=["New preference"])
        discovery.save_settings(updated)
        return []

    discovery.run_once(pause_while_fetching)
    latest = discovery.settings()
    assert latest["enabled"] is False
    assert latest["monitor_state"] == "paused"
    assert latest["job_titles"] == ["New preference"]
