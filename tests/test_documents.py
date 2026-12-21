import importlib.util
import json

import pytest

from jobtracker import documents
from jobtracker.scoring import score


def test_summary_prioritizes_the_job_using_only_saved_sentences():
    summary = "Built Python pipelines. Delivered SQL reporting. Developed Java services. Supported cloud deployments."
    python_summary = documents.tailor_summary(summary, {"mandatory": ["Python"]})
    java_summary = documents.tailor_summary(summary, {"mandatory": ["Java"]})
    assert python_summary.startswith("Built Python pipelines.")
    assert java_summary.startswith("Developed Java services.")
    assert python_summary != java_summary
    for sentence in java_summary.split(". "):
        assert sentence in summary


def test_summary_does_not_invent_missing_experience():
    assert documents.tailor_summary("Python developer.", {"mandatory": ["Kubernetes", "10 years"]}) == "Python developer."


def test_packet_exports_docx_and_selectable_text_pdf_when_libraries_are_installed(tmp_path, monkeypatch):
    monkeypatch.setattr(documents, "ROOT", tmp_path)
    facts = [{"id": "evidence-1", "category": "experience", "label": "Data Engineer", "value": "Built Python pipelines for analytics.", "verified": 1, "evidence": "Verified master resume"}]
    profile = {"name": "Alex Example", "email": "alex@example.test", "phone": "", "location": "Remote", "summary": "Python data engineer."}
    requirements = {"frozen": True, "mandatory": ["Python"], "preferred": [], "responsibilities": [], "qualifications": [], "keywords": ["Python"]}
    result = score(requirements, json.dumps(profile) + " Python pipelines", "Data Engineer Built Python pipelines for analytics")
    job = {"id": "job-123456", "company": "Example Co", "role": "Data Engineer", "description": "Python engineering role."}
    relative = documents.make_packet(job, requirements, result, facts, profile)
    folder = tmp_path / relative
    assert (folder / "Resume.txt").read_text(encoding="utf-8").find("Built Python pipelines") >= 0
    if importlib.util.find_spec("docx"):
        from docx import Document
        assert "Built Python pipelines" in "\n".join(x.text for x in Document(folder / "Resume.docx").paragraphs)
    if importlib.util.find_spec("reportlab"):
        from pypdf import PdfReader
        reader = PdfReader(folder / "Resume.pdf")
        assert len(reader.pages) >= 1
        assert "Built Python pipelines" in "\n".join(x.extract_text() or "" for x in reader.pages)
