import io
from email.message import Message

from jobtracker import job_sources


def test_job_url_access_blocks_private_hosts_and_unsupported_ports():
    assert not job_sources.validate_public_url("http://127.0.0.1/job")
    assert not job_sources.validate_public_url("https://example.com:8443/job")
    assert not job_sources.validate_public_url("javascript:alert(1)")


def test_public_job_page_import_extracts_text_and_ignores_scripts(monkeypatch):
    monkeypatch.setattr(job_sources, "validate_public_url", lambda _: True)

    class Response:
        headers = Message()
        def __init__(self): self.headers["Content-Type"] = "text/html; charset=utf-8"
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def read(self, size): return b"<html><script>fake secret</script><h1>Data Engineer</h1><p>Required skills include Python and SQL. Build reliable pipelines for analytics teams and support cloud data operations.</p></html>"

    class Opener:
        def open(self, request, timeout): return Response()

    monkeypatch.setattr(job_sources, "build_opener", lambda *_: Opener())
    text = job_sources.fetch_job_description("https://jobs.example/role")
    assert "Data Engineer" in text
    assert "Python and SQL" in text
    assert "fake secret" not in text
