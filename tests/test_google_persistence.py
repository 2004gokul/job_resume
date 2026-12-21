import io
import json
from types import SimpleNamespace

import pytest

from jobtracker import google_workspace as google
from jobtracker.web import create_app


def client_json():
    return {"web": {"client_id": "test-client.apps.googleusercontent.com", "client_secret": "test-only-placeholder", "auth_uri": "https://accounts.google.com/o/oauth2/auth", "token_uri": "https://oauth2.googleapis.com/token"}}


def test_uploaded_client_and_metadata_survive_reopening(client, monkeypatch):
    monkeypatch.setattr(google, "_credentials", lambda: None)
    payload = json.dumps(client_json()).encode()
    response = client.post("/api/google/credentials", data={"credentials": (io.BytesIO(payload), "client_download.json")}, content_type="multipart/form-data")
    assert response.status_code == 200
    assert response.json["credentials_uploaded"] is True
    assert response.json["credentials_filename"] == "client_download.json"
    assert response.json["credentials_saved_at"]
    second = create_app(start_worker=False).test_client()
    status = second.get("/api/google/status").json
    assert status["credentials_uploaded"] is True
    assert status["credentials_filename"] == "client_download.json"
    assert status["authorization_saved"] is False
    assert status["connected"] is False
    assert "client_secret" not in status
    path, _ = google._paths()
    assert path.name == "credentials.json" and json.loads(path.read_text()) == client_json()


def test_authorization_and_google_settings_remain_saved(client, monkeypatch):
    monkeypatch.setattr(google, "_credentials", lambda: SimpleNamespace(valid=True))
    _, token_path = google._paths()
    token_path.write_text('{"test_token_placeholder":true}', encoding="utf-8")
    google._save_settings({"sheet_id": "test-sheet", "sheet_url": "https://docs.google.com/spreadsheets/d/test-sheet", "gmail_enabled": True})
    second = create_app(start_worker=False).test_client()
    status = second.get("/api/google/status").json
    assert status["authorization_saved"] is True and status["connected"] is True
    assert status["sheet_id"] == "test-sheet" and status["gmail_enabled"] is True
    assert "test_token_placeholder" not in json.dumps(status)


def test_invalid_replacement_preserves_saved_credentials(client, monkeypatch):
    monkeypatch.setattr(google, "_credentials", lambda: None)
    google.save_client_credentials("valid.json", json.dumps(client_json()).encode())
    path, _ = google._paths()
    original = path.read_bytes()
    with pytest.raises(ValueError, match="incomplete"):
        google.save_client_credentials("broken.json", b'{"web":{}}')
    with pytest.raises(ValueError, match="service-account key"):
        google.save_client_credentials("service.json", b'{"type":"service_account"}')
    assert path.read_bytes() == original
    assert google.status()["credentials_filename"] == "valid.json"


def test_service_account_upload_returns_clear_error_without_storing_key(client):
    response = client.post("/api/google/credentials", data={"credentials": (io.BytesIO(b'{"type":"service_account","private_key":"test-only-placeholder"}'), "service-key.json")}, content_type="multipart/form-data")
    assert response.status_code == 400
    assert "service-account key" in response.json["error"]
    assert "OAuth client JSON" in response.json["error"]
    assert "test-only-placeholder" not in response.json["error"]
    path, _ = google._paths()
    assert not path.exists()


def test_oauth_json_with_utf8_bom_is_accepted(client, monkeypatch):
    monkeypatch.setattr(google, "_credentials", lambda: None)
    assert google.save_client_credentials("oauth.json", json.dumps(client_json()).encode("utf-8-sig"))["credentials_uploaded"] is True
