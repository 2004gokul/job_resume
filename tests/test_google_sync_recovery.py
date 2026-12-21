import json

import pytest

from jobtracker import google_workspace as google
from jobtracker import web
from jobtracker.db import connect


def error_value(key):
    with connect() as db:
        row = db.execute("SELECT value_json FROM app_settings WHERE key=?", (key,)).fetchone()
    return json.loads(row[0]) if row else ""


@pytest.mark.parametrize("tick,key,method", [
    (web._sheets_sync_tick, "google_sheets_error", "sync_pending"),
    (web._gmail_sync_tick, "google_gmail_error", "sync_gmail"),
])
def test_background_recovery_clears_only_the_recovered_service(client, monkeypatch, tick, key, method):
    other = "google_gmail_error" if key == "google_sheets_error" else "google_sheets_error"
    web._record_scheduler_error(key, "old disabled API error")
    web._record_scheduler_error(other, "other service still failing")
    monkeypatch.setattr(google, "status", lambda: {"connected":True, "gmail_enabled":True})
    monkeypatch.setattr(google, method, lambda: {"status":"completed"})
    tick()
    assert error_value(key) == ""
    assert error_value(other) == "other service still failing"


def test_disconnected_sync_does_not_clear_errors(client, monkeypatch):
    web._record_scheduler_error("google_sheets_error", "old error")
    monkeypatch.setattr(google, "status", lambda: {"connected":False})
    web._sheets_sync_tick()
    assert error_value("google_sheets_error") == "old error"


def test_manual_sync_clears_sheets_but_preserves_disabled_gmail_error(client, monkeypatch):
    web._record_scheduler_error("google_sheets_error", "old sheets error")
    web._record_scheduler_error("google_gmail_error", "old gmail error")
    monkeypatch.setattr(google, "sync_pending", lambda: {"status":"completed", "synced":0})
    monkeypatch.setattr(google, "sync_gmail", lambda: {"status":"disabled", "imported":0})
    assert client.post("/api/google/sync").status_code == 200
    assert error_value("google_sheets_error") == ""
    assert error_value("google_gmail_error") == "old gmail error"


def test_failing_manual_sync_keeps_error_visible(client, monkeypatch):
    web._record_scheduler_error("google_sheets_error", "existing sheets error")
    def fail():
        raise RuntimeError("still failing")
    monkeypatch.setattr(google, "sync_pending", fail)
    assert client.post("/api/google/sync").status_code == 502
    assert error_value("google_sheets_error") == "existing sheets error"
