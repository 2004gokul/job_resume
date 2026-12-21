from jobtracker.db import connect
from jobtracker import web


def prepare(client):
    with connect() as db:
        db.execute("INSERT INTO profile_facts(id,category,label,value,evidence,verified) VALUES('preview-fact','experience','Data Engineer','Built Python pipelines.','Test source',1)")
    response = client.post("/api/jobs", json={"company":"Preview Co","role":"Data Engineer","url":"https://example.com/preview-role","description":"Python pipelines required."})
    jid = response.json["id"]
    client.post(f"/api/jobs/{jid}/requirements", json={"mandatory":["Python"],"frozen":True})
    assert client.post(f"/api/jobs/{jid}/packet").status_code == 200
    version = client.get(f"/api/jobs/{jid}/resume-versions").json["versions"][0]
    return jid, version


def test_preview_and_download_use_exact_saved_version(client):
    jid, version = prepare(client)
    base = f"/api/jobs/{jid}/resume-versions/{version['id']}"
    preview = client.get(base+"/preview")
    assert preview.status_code == 200
    assert "Built Python pipelines." in preview.json["text"]
    original = client.get(base+"/download")
    assert original.status_code == 200
    assert "attachment" in original.headers["Content-Disposition"]
    assert client.post(f"/api/jobs/{jid}/packet").status_code == 200
    assert len(client.get(f"/api/jobs/{jid}/resume-versions").json["versions"]) == 2
    assert client.get(base+"/download").data == original.data
    assert client.get(base+"/preview").json["version_id"] == version["id"]
    assert client.get(f"/api/jobs/wrong-job/resume-versions/{version['id']}/preview").status_code == 404


def test_changed_file_cannot_be_previewed_or_downloaded_as_original(client):
    jid, version = prepare(client)
    artifact = web.ROOT / version["file_path"]
    artifact.write_bytes(artifact.read_bytes()+b"changed")
    base = f"/api/jobs/{jid}/resume-versions/{version['id']}"
    assert client.get(base+"/preview").status_code == 409
    assert client.get(base+"/download").status_code == 409


def test_latest_download_works_before_optimization(client):
    jid, _ = prepare(client)
    response = client.get(f"/jobs/{jid}/download/latest.txt")
    assert response.status_code == 200
    assert b"Built Python pipelines." in response.data
    assert "Resume.txt" in response.headers["Content-Disposition"]
