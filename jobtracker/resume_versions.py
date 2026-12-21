"""Helpers for immutable, auditable, job-specific resume artifacts."""
import hashlib
import json
import shutil
import uuid
from pathlib import Path

from . import db
from .tracker import now


def latest_artifact(packet_path):
    packet = (db.ROOT / packet_path).resolve()
    apps = (db.ROOT / "applications").resolve()
    if not packet.is_relative_to(apps) or not packet.is_dir():
        raise ValueError("Resume packet path is outside the applications folder.")
    optimized = sorted(packet.glob("Resume_Optimized_v*.pdf"), key=lambda p: int(p.stem.rsplit("_v", 1)[1]))
    if optimized:
        return optimized[-1]
    optimized = sorted(packet.glob("Resume_Optimized_v*.docx"), key=lambda p: int(p.stem.rsplit("_v", 1)[1]))
    if optimized:
        return optimized[-1]
    return packet / ("Resume.pdf" if (packet / "Resume.pdf").is_file() else "Resume.txt")


def record_version(conn, job_id, packet_path, match_score, source, run_id="", version_no=None):
    artifact = latest_artifact(packet_path)
    if not artifact.is_file():
        raise ValueError("Generated resume file is missing.")
    if version_no is None:
        row = conn.execute("SELECT COALESCE(MAX(version_no),-1)+1 FROM resume_versions WHERE job_id=?", (job_id,)).fetchone()
        version_no = int(row[0])
    version_id = uuid.uuid4().hex
    from .documents import parse_resume, slug, run_ats_preflight
    job = conn.execute("SELECT company,requirements_json FROM jobs WHERE id=?", (job_id,)).fetchone()
    profile_row = conn.execute("SELECT value_json FROM app_settings WHERE key='career_profile'").fetchone()
    profile = json.loads(profile_row[0]) if profile_row else {}
    # A distinct file per DB version prevents a later export overwriting it.
    export_dir = artifact.parent / "versions" / version_id
    export_dir.mkdir(parents=True, exist_ok=False)
    export = export_dir / f"{slug(profile.get('name') or 'Candidate')}_{slug(job['company'])}_Resume_v{version_no + 1}{artifact.suffix}"
    shutil.copy2(artifact, export)
    artifact = export
    digest = hashlib.sha256(artifact.read_bytes()).hexdigest()
    text = parse_resume(artifact.name, artifact.read_bytes())
    requirements = json.loads(job["requirements_json"])
    terms = requirements.get("mandatory", []) + requirements.get("preferred", []) + requirements.get("keywords", [])
    snapshot = json.loads((db.ROOT / packet_path / "Resume.json").read_text(encoding="utf-8"))
    facts = [str(x.get("label", "")) + "\n" + str(x.get("value", "")) for x in snapshot.get("facts", []) if x.get("verified")]
    preflight = run_ats_preflight(text, artifact.name, terms, facts)
    conn.execute(
        "INSERT INTO resume_versions(id,job_id,version_no,source,file_path,content_sha256,match_score,optimization_run_id,evidence_valid,approved,created_at,ats_checks_json,matched_keywords_json,missing_keywords_json) VALUES(?,?,?,?,?,?,?,?,1,0,?,?,?,?)",
        (version_id, job_id, version_no, source, artifact.relative_to(db.ROOT).as_posix(), digest,
         float(match_score or 0), run_id, now(), preflight["ats_checks_json"], preflight["matched_keywords_json"], preflight["missing_keywords_json"]),
    )
    return conn.execute("SELECT * FROM resume_versions WHERE id=?", (version_id,)).fetchone()


def list_versions(conn, job_id):
    rows = conn.execute("SELECT * FROM resume_versions WHERE job_id=? ORDER BY version_no DESC", (job_id,)).fetchall()
    return [dict(row) for row in rows]
