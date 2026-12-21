import json
import threading
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

from jobtracker import codex_client, discovery, google_workspace as google


def test_codex_cache_is_shared_expires_and_retry_bypasses_it(monkeypatch):
    monkeypatch.setattr(codex_client, "_status_cache", None)
    monkeypatch.setattr(codex_client, "_status_cache_until", 0)
    clock=[100.0]
    monkeypatch.setattr(codex_client.time, "monotonic", lambda: clock[0])
    calls=[]
    monkeypatch.setattr(codex_client, "_read_status", lambda: calls.append(1) or {"ready":True})
    result=codex_client.status()
    result["ready"]=False
    assert codex_client.status()["ready"] is True
    assert len(calls)==1
    codex_client.status(force_refresh=True)
    assert len(calls)==2
    clock[0]+=31
    codex_client.status()
    assert len(calls)==3


def test_concurrent_codex_checks_launch_only_one_check(monkeypatch):
    monkeypatch.setattr(codex_client, "_status_cache", None)
    monkeypatch.setattr(codex_client, "_status_cache_until", 0)
    calls=[]
    monkeypatch.setattr(codex_client, "_read_status", lambda: calls.append(1) or {"ready":True})
    with ThreadPoolExecutor(max_workers=6) as pool:
        assert all(value["ready"] for value in pool.map(lambda _:codex_client.status(),range(12)))
    assert len(calls)==1


def test_integration_snapshot_isolates_a_failed_service(client,monkeypatch):
    def fail(): raise RuntimeError("private-provider-response")
    monkeypatch.setattr(google,"status",fail)
    response=client.get("/api/integrations")
    assert response.status_code==200
    assert response.json["codex"]["ready"] is False
    assert "google" in response.json["errors"]
    assert response.json["companion"]["paired"] is False
    assert response.json["submission"]["auto_submit_available"] is False
    assert b"private-provider-response" not in response.data


def test_integration_retry_forces_a_new_codex_check(client,monkeypatch):
    calls=[]
    monkeypatch.setattr(codex_client,"status",lambda force_refresh=False:calls.append(force_refresh) or {"ready":True})
    assert client.get("/api/integrations").status_code==200
    assert client.get("/api/integrations?refresh=1").status_code==200
    assert calls==[False,True]


@pytest.mark.parametrize("source",["https://www.linkedin.com/jobs/","https://indeed.com/","http://jobs.example/rss","https://127.0.0.1/rss","https://jobs.example:bad/rss"])
def test_invalid_sources_never_overwrite_saved_preferences(client,source):
    previous=discovery.settings()
    previous.update(feed_urls=["https://jobs.example/feed.xml"],job_titles=["Data Engineer"])
    discovery.save_settings(previous)
    result=client.post("/api/discovery/settings",json={"action":"save","feed_urls":[source],"job_titles":["Changed"]})
    assert result.status_code==400
    assert result.json["field"]=="feed_urls"
    assert discovery.settings()["job_titles"]==["Data Engineer"]
    assert discovery.settings()["feed_urls"]==previous["feed_urls"]


def test_legacy_invalid_source_can_be_paused_and_stopped(client):
    settings=discovery.settings()
    settings.update(feed_urls=["https://linkedin.com/"],enabled=True,monitor_state="running")
    discovery.save_settings(settings)
    for action in ("pause","stop"):
        assert client.post("/api/discovery/settings",json={"action":action}).status_code==200
    assert client.post("/api/discovery/settings",json={"action":"start"}).status_code==400
    assert discovery.settings()["monitor_state"]=="stopped"


def test_atomic_token_write_failure_keeps_original_and_cleans_temp(client,monkeypatch):
    _,path=google._paths()
    path.write_text('{"original":true}',encoding="utf-8")
    def fail(*_):raise OSError("simulated replacement failure")
    monkeypatch.setattr(google.os,"replace",fail)
    with pytest.raises(OSError):google._atomic_write(path,'{"new":true}')
    assert json.loads(path.read_text())=={"original":True}
    assert list(path.parent.glob(".token.json-*"))==[]


def test_concurrent_google_setup_creates_one_sheet_and_folder(client,monkeypatch):
    counts={"sheet":0,"folder":0}
    barrier=threading.Barrier(2)
    def request(value):return SimpleNamespace(execute=lambda:value)
    def create_sheet(**_):
        def execute():
            counts["sheet"]+=1
            try:barrier.wait(timeout=0.15)
            except threading.BrokenBarrierError:pass
            return {"spreadsheetId":"test-sheet","spreadsheetUrl":"https://example.com/test-sheet"}
        return SimpleNamespace(execute=execute)
    def create_folder(**_):
        counts["folder"]+=1
        return request({"id":"test-folder"})
    sheets=SimpleNamespace(spreadsheets=lambda:SimpleNamespace(create=create_sheet,values=lambda:SimpleNamespace(update=lambda **_:request({}))))
    drive=SimpleNamespace(files=lambda:SimpleNamespace(create=create_folder))
    monkeypatch.setattr(google,"_services",lambda *_:(sheets,drive,None))
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(google._ensure_workspace,[object(),object()]))
    assert counts=={"sheet":1,"folder":1}
    assert google._settings()["sheet_id"]=="test-sheet"
    assert google._settings()["drive_folder_id"]=="test-folder"


def test_concurrent_token_refresh_reuses_the_first_refreshed_token(client,monkeypatch):
    from google.oauth2 import credentials as credentials_module
    _,path=google._paths()
    path.write_text('{"expired":true}',encoding="utf-8")
    expired_reads=[]
    refreshes=[]
    both_read_old_token=threading.Event()
    class Credentials:
        refresh_token="fake-refresh"
        def __init__(self,expired):self.expired=expired
        @classmethod
        def from_authorized_user_file(cls,filename,scopes):
            expired=json.loads(path.read_text())["expired"]
            if expired:
                expired_reads.append(1)
                if len(expired_reads)>=3:both_read_old_token.set()
            return cls(expired)
        def refresh(self,_):
            refreshes.append(1)
            assert both_read_old_token.wait(timeout=2)
            self.expired=False
        def to_json(self):return json.dumps({"expired":self.expired})
    monkeypatch.setattr(credentials_module,"Credentials",Credentials)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(lambda _:google._credentials(),range(2)))
    assert len(refreshes)==1
    assert all(not result.expired for result in results)
    assert json.loads(path.read_text())=={"expired":False}
