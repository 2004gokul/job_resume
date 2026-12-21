import json
import hashlib
import sys
import time
import base64
from types import ModuleType, SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest

from jobtracker import google_workspace as google
from jobtracker.db import connect


def write_test_client():
    path, _ = google._paths()
    path.write_text(json.dumps({"web": {
        "client_id": "test-client.apps.googleusercontent.com", "client_secret": "test-secret",
        "auth_uri": "https://accounts.google.com/o/oauth2/auth",
        "token_uri": "https://oauth2.googleapis.com/token",
    }}), encoding="utf-8")
    return path


def setup_flow(monkeypatch, error=None, workspace_error=None):
    credentials = SimpleNamespace(to_json=lambda: '{"fake_token_for_test":true}')
    flow = SimpleNamespace(credentials=credentials, oauth2session=SimpleNamespace(token={"scope": " ".join(google.SCOPES)}))
    def fetch_token(**kwargs):
        if error:
            raise error
    flow.fetch_token = fetch_token
    module = ModuleType("google_auth_oauthlib.flow")
    module.Flow = SimpleNamespace(from_client_secrets_file=lambda *args, **kwargs: flow)
    monkeypatch.setitem(sys.modules, "google_auth_oauthlib", ModuleType("google_auth_oauthlib"))
    monkeypatch.setitem(sys.modules, "google_auth_oauthlib.flow", module)
    monkeypatch.setattr(google, "_credentials", lambda: SimpleNamespace(valid=True))
    def ensure(_):
        if workspace_error:
            raise workspace_error
    monkeypatch.setattr(google, "_ensure_workspace", ensure)
    path = write_test_client()
    with connect() as db:
        db.execute("INSERT INTO app_settings(key,value_json,updated_at) VALUES('google_oauth_state',?,'now')", (json.dumps({
            "state":"test-state", "code_verifier":"test-verifier-" + "a"*64,
            "redirect_uri":"http://localhost:8001/legacy/api/google/callback",
            "created_at":time.time(), "client_sha256":hashlib.sha256(path.read_bytes()).hexdigest(),
        }),))
    return flow


def test_scope_additions_accepted_only_with_all_required_permissions(client, monkeypatch):
    warning = Warning("raw provider message must not be displayed")
    warning.new_scope = google.SCOPES + ["openid"]
    warning.token = {"access_token":"fake-test-token", "scope":" ".join(warning.new_scope)}
    flow = setup_flow(monkeypatch, error=warning)
    result = google.complete_authorization("fake-code", "test-state")
    assert result["authorization_saved"] is True
    assert flow.oauth2session.token["scope"].endswith("openid")
    assert result["authorization_error"] == ""


def test_missing_permissions_rejected_without_saving_token(client, monkeypatch):
    warning = Warning("private provider details")
    warning.new_scope = google.SCOPES[:1]
    warning.token = {"access_token":"fake-test-token", "scope":google.SCOPES[0]}
    setup_flow(monkeypatch, error=warning)
    with pytest.raises(google.GoogleConnectionError, match="required permissions"):
        google.complete_authorization("fake-code", "test-state")
    assert not google._paths()[1].exists()
    assert "private provider details" not in google._settings()["authorization_error"]


def test_bad_state_does_not_consume_valid_pending_attempt(client, monkeypatch):
    setup_flow(monkeypatch)
    with pytest.raises(google.GoogleConnectionError, match="no longer active"):
        google.complete_authorization("fake-code", "wrong-state")
    assert google.complete_authorization("fake-code", "test-state")["authorization_saved"] is True


def test_token_failure_has_safe_callback_error_and_persisted_reason(client, monkeypatch):
    error = type("InvalidGrantError", (Exception,), {})("must-not-expose-code-or-secret")
    setup_flow(monkeypatch, error=error)
    response = client.get("/api/google/callback?code=fake-code&state=test-state")
    assert response.status_code == 400
    assert b"expired or was already used" in response.data
    assert b"must-not-expose-code-or-secret" not in response.data
    assert "expired" in google._settings()["authorization_error"]


def test_workspace_failure_keeps_successful_authorization(client, monkeypatch):
    setup_flow(monkeypatch, workspace_error=RuntimeError("private provider response"))
    response = client.get("/api/google/callback?code=fake-code&state=test-state")
    assert response.status_code == 200
    assert b"authorization saved" in response.data
    assert b"setup failed" in response.data
    assert b"private provider response" not in response.data
    assert google._paths()[1].exists()
    assert google._settings()["workspace_error"]


def test_real_library_keeps_pkce_and_redirect_across_app_restart(client, monkeypatch):
    """Exercise two real Flow instances; mock only Google's network exchange."""
    from requests import Request, Response
    from requests.sessions import Session
    from jobtracker.web import create_app

    write_test_client()
    callback = "http://localhost:8001/legacy/api/google/callback"
    monkeypatch.setattr(google, "REDIRECT_URI", callback)
    url = client.get("/api/google/connect").json["authorization_url"]
    query = parse_qs(urlsplit(url).query)
    assert query["code_challenge_method"] == ["S256"]
    assert query["redirect_uri"] == [callback]
    exchanges = []

    def exchange(session, method, token_url, **kwargs):
        assert method.upper() == "POST"
        assert token_url == "https://oauth2.googleapis.com/token"
        payload = kwargs["data"]
        if isinstance(payload, str):
            payload = {key: values[0] for key, values in parse_qs(payload).items()}
        verifier = payload.get("code_verifier")
        assert verifier
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        assert challenge == query["code_challenge"][0]
        assert session.redirect_uri == callback
        exchanges.append(payload["code"])
        response = Response()
        response.status_code = 200
        response.url = token_url
        response.request = Request("POST", token_url).prepare()
        response.headers["Content-Type"] = "application/json"
        response._content = json.dumps({"access_token":"fake-token", "refresh_token":"fake-refresh", "token_type":"Bearer", "expires_in":3600, "scope":" ".join(google.SCOPES)}).encode()
        return response

    monkeypatch.setattr(Session, "request", exchange)
    monkeypatch.setattr(google, "_credentials", lambda: SimpleNamespace(valid=True))
    monkeypatch.setattr(google, "_ensure_workspace", lambda _: None)
    # The attempt's callback must survive process configuration changes too.
    monkeypatch.setattr(google, "REDIRECT_URI", "http://localhost:8000/legacy/api/google/callback")
    restarted = create_app(start_worker=False).test_client()
    params = {"code":"fake-code", "state":query["state"][0]}
    response = restarted.get("/api/google/callback", query_string=params)
    assert response.status_code == 200, response.get_data(as_text=True)
    assert google._paths()[1].exists()
    assert restarted.get("/api/google/callback", query_string=params).status_code == 400
    assert exchanges == ["fake-code"]


def test_expired_attempt_is_rejected_before_token_exchange(client, monkeypatch):
    flow = setup_flow(monkeypatch)
    flow.fetch_token = lambda **_: pytest.fail("Expired attempt must not reach Google")
    monkeypatch.setattr(google.time, "time", lambda: time.time_ns()/1e9 + 901)
    with pytest.raises(google.GoogleConnectionError, match="attempt expired"):
        google.complete_authorization("fake-code", "test-state")


def test_client_replacement_is_rejected_before_token_exchange(client, monkeypatch):
    flow = setup_flow(monkeypatch)
    flow.fetch_token = lambda **_: pytest.fail("Changed client must not reach Google")
    google._paths()[0].write_text('{"replacement":true}', encoding="utf-8")
    with pytest.raises(google.GoogleConnectionError, match="credentials changed"):
        google.complete_authorization("fake-code", "test-state")
