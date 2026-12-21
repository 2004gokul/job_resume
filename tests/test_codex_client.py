import io
import json
from pathlib import Path

from jobtracker import codex_client


def test_cli_lookup_finds_vscode_bundled_binary(monkeypatch, tmp_path):
    extension = tmp_path / ".vscode" / "extensions" / "openai.chatgpt-26.1201.41126-win32-x64" / "bin" / "windows-x86_64"
    extension.mkdir(parents=True)
    binary = extension / "codex.exe"
    binary.touch()
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setattr(codex_client.shutil, "which", lambda _: None)
    assert codex_client.executable() == str(binary)


def test_claim_validator_accepts_cited_verified_text_and_rejects_new_claims():
    evidence = [{"id": "fact-1", "verified": 1, "label": "Pipeline", "value": "Built Python ETL pipelines"}]
    good = {"resume_text": "EXPERIENCE\nBuilt Python ETL pipelines", "claims": [
        {"text": "Built Python ETL pipelines", "evidence_ids": ["fact-1"],
         "evidence_quotes": [{"evidence_id": "fact-1", "quote": "Built Python ETL pipelines"}]}]}
    assert codex_client.validate_candidate(good, evidence)[0]
    bad = {"resume_text": "EXPERIENCE\nBuilt Python ETL pipelines, improving throughput 40%", "claims": [
        {"text": "Built Python ETL pipelines, improving throughput 40%", "evidence_ids": ["fact-1"],
         "evidence_quotes": [{"evidence_id": "fact-1", "quote": "Built Python ETL pipelines"}]}]}
    assert not codex_client.validate_candidate(bad, evidence)[0]


def test_cli_invocation_is_workspace_scoped_and_uses_safe_subprocess(monkeypatch, tmp_path):
    packet = tmp_path / "packet"
    packet.mkdir()
    (packet / "Resume.txt").write_text("SKILLS\n", encoding="utf-8")
    facts = [{"id": "fact-1", "verified": True, "category": "skills", "label": "Language", "value": "Python"}]
    (packet / "Resume.json").write_text(json.dumps({"profile": {}, "facts": facts}), encoding="utf-8")
    (packet / "Job_Requirements.json").write_text(json.dumps({"frozen": True, "mandatory": ["Python"], "preferred": [], "responsibilities": [], "qualifications": [], "keywords": []}), encoding="utf-8")
    monkeypatch.setattr(codex_client, "status", lambda: {"ready": True})
    monkeypatch.setattr(codex_client, "executable", lambda: "codex")
    seen = {}

    class FakeStdin(io.StringIO):
        def close(self):
            prompt = self.getvalue()
            assert "candidate_pass_1.json" in prompt
            candidate = {"resume_text": "SKILLS\nPython", "claims": [
                {"text": "Python", "evidence_ids": ["fact-1"], "evidence_quotes": [{"evidence_id": "fact-1", "quote": "Python"}]}]}
            (packet / "candidate_pass_1.json").write_text(json.dumps(candidate), encoding="utf-8")
            super().close()

    class FakeProcess:
        def __init__(self, args, **kwargs):
            seen["args"] = args
            seen["kwargs"] = kwargs
            self.stdin = FakeStdin()
            self.stdout = iter(['{"type":"turn.completed"}\n'])
        def poll(self): return 0
        def wait(self, timeout=None): return 0
        def terminate(self): pass
        def kill(self): pass

    monkeypatch.setattr(codex_client.subprocess, "Popen", FakeProcess)
    result = codex_client.optimize("run-1", packet, {"frozen": True, "mandatory": ["Python"], "preferred": [], "responsibilities": [], "qualifications": [], "keywords": []}, 100, 0, lambda _: None, lambda: False)
    assert result["improved"] is True
    assert result["resume_score"] == 100
    assert seen["kwargs"]["shell"] is False
    assert "workspace-write" in seen["args"]
    assert str(packet) in seen["args"]
