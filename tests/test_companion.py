"""Companion credentials must not be mintable by arbitrary web pages."""
ORIGIN = {"Origin": "http://127.0.0.1:3000"}


def test_port_3001_can_pair_and_is_remembered(client):
    from jobtracker.local_config import dashboard_origins
    assert "http://127.0.0.1:3001" in dashboard_origins()
    assert "https://example.com" not in dashboard_origins()
    response = client.post("/api/companion/pair", headers={"Origin": "http://127.0.0.1:3001"})
    assert response.status_code == 200
    auth = {"Authorization": f"Bearer {response.json['token']}"}
    assert client.get("/api/companion/snapshot", headers=auth).json["dashboard_url"] == "http://127.0.0.1:3001"


def test_pairing_requires_local_dashboard(client):
    assert client.post("/api/companion/pair").status_code == 403
    assert client.post("/api/companion/pair", headers={"Origin": "https://example.com"}).status_code == 403
    assert client.get("/api/companion/snapshot").status_code == 401


def test_rotation_and_revocation(client):
    first = client.post("/api/companion/pair", headers=ORIGIN).get_json()["token"]
    auth = {"Authorization": f"Bearer {first}"}
    assert client.get("/api/companion/snapshot", headers=auth).status_code == 200
    second = client.post("/api/companion/pair", headers=ORIGIN).get_json()["token"]
    assert client.get("/api/companion/snapshot", headers=auth).status_code == 401
    new_auth = {"Authorization": f"Bearer {second}"}
    assert client.get("/api/companion/snapshot", headers=new_auth).status_code == 200
    client.delete("/api/companion/pair", headers=ORIGIN)
    assert client.get("/api/companion/snapshot", headers=new_auth).status_code == 401


def test_portals_persist_without_enabling_submission(client):
    assert client.post("/api/companion/portals", headers=ORIGIN, json={"portals": ["linkedin", "indeed"]}).status_code == 200
    setup = client.get("/api/companion/setup").get_json()
    assert setup["selected_portals"] == ["linkedin", "indeed"]
    assert setup["submission"]["auto_submit_available"] is False
    assert client.post("/api/companion/portals", headers=ORIGIN, json={"portals": ["fake"]}).status_code == 400


def test_monitor_requires_source_and_persists_controls(client):
    token = client.post("/api/companion/pair", headers=ORIGIN).get_json()["token"]
    auth = {"Authorization": f"Bearer {token}"}
    assert client.post("/api/companion/control", headers=auth, json={"action": "start"}).status_code == 409
    for action, expected in [("pause", "paused"), ("stop", "stopped")]:
        assert client.post("/api/companion/control", headers=auth, json={"action": action}).get_json()["state"] == expected
        assert client.get("/api/companion/snapshot", headers=auth).get_json()["state"] == expected


def test_pairing_is_not_reported_as_live_connection(client):
    from jobtracker import companion
    token = client.post("/api/companion/pair", headers=ORIGIN).json["token"]
    assert client.get("/api/companion/setup").json["extension_connected"] is False
    assert client.get("/api/companion/snapshot", headers={"Authorization": "Bearer wrong-key"}).status_code == 401
    assert client.get("/api/companion/setup").json["extension_connected"] is False
    assert client.get("/api/companion/snapshot", headers={"Authorization": f"Bearer {token}"}).status_code == 200
    assert client.get("/api/companion/setup").json["extension_connected"] is True
    companion.write("companion_last_seen_at", "2000-01-01T00:00:00+00:00")
    assert client.get("/api/companion/setup").json["extension_connected"] is False
    client.get("/api/companion/snapshot", headers={"Authorization": f"Bearer {token}"})
    client.post("/api/companion/pair", headers=ORIGIN)
    assert client.get("/api/companion/setup").json["extension_connected"] is False
