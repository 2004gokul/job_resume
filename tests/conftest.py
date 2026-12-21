import pytest

from jobtracker import db as database
from jobtracker import documents
from jobtracker import web
from jobtracker import discovery
from jobtracker.web import create_app


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "ROOT", tmp_path)
    monkeypatch.setattr(database, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(database, "DB_PATH", tmp_path / "data" / "tracker.sqlite3")
    monkeypatch.setattr(documents, "ROOT", tmp_path)
    monkeypatch.setattr(web, "ROOT", tmp_path)
    monkeypatch.setattr(discovery, "ROOT", tmp_path, raising=False)
    monkeypatch.setattr(web.codex_client, "status", lambda: {"installed": False, "authenticated": False, "ready": False, "message": "Not connected in tests"})
    application = create_app(start_worker=False)
    application.config.update(TESTING=True)
    return application


@pytest.fixture
def client(app):
    return app.test_client()
