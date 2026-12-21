import os
import sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("JOB_TRACKER_DATA_DIR", ROOT / "data"))
DB_PATH = DATA_DIR / "job_tracker.sqlite3"

def connect():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(DB_PATH, timeout=30)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA busy_timeout=30000")
    db.execute("PRAGMA foreign_keys=ON")
    return db


def migrate_v2_columns(conn):
    """Add workflow metadata without replacing existing records or files."""
    migrations = (
        ("jobs", "pipeline_stage", "TEXT NOT NULL DEFAULT 'discovered'"),
        ("jobs", "apply_mode", "TEXT NOT NULL DEFAULT 'supervised'"),
        ("jobs", "opened_at", "TEXT"),
        ("jobs", "description_complete", "INTEGER NOT NULL DEFAULT 1"),
        ("jobs", "discovery_source", "TEXT NOT NULL DEFAULT 'existing'"),
        ("jobs", "external_job_id", "TEXT NOT NULL DEFAULT ''"),
        ("jobs", "source_message_id", "TEXT NOT NULL DEFAULT ''"),
        ("resume_versions", "ats_checks_json", "TEXT"),
        ("resume_versions", "matched_keywords_json", "TEXT"),
        ("resume_versions", "missing_keywords_json", "TEXT"),
        ("discovery_runs", "summary_counts_json", "TEXT"),
    )
    for table, name, declaration in migrations:
        columns = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
        if name not in columns:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {declaration}")


def refresh_pipeline_stages(conn):
    conn.execute("""UPDATE jobs SET pipeline_stage=CASE
        WHEN applied_at IS NOT NULL THEN 'applied'
        WHEN description_complete=0 THEN 'needs_description'
        WHEN EXISTS(SELECT 1 FROM application_handoffs h WHERE h.job_id=jobs.id AND h.state IN ('queued','opened') AND h.expires_at>strftime('%Y-%m-%dT%H:%M:%S+00:00','now')) THEN 'handoff'
        WHEN EXISTS(SELECT 1 FROM optimizer_runs r WHERE r.job_id=jobs.id AND r.status IN ('queued','running')) THEN 'optimizing'
        WHEN EXISTS(SELECT 1 FROM resume_versions v WHERE v.job_id=jobs.id AND v.approved=1) THEN 'approved'
        WHEN EXISTS(SELECT 1 FROM resume_versions v WHERE v.job_id=jobs.id) THEN 'needs_review'
        ELSE 'discovered' END""")

def init_db():
    with connect() as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS profile_facts (
          id TEXT PRIMARY KEY, category TEXT NOT NULL, label TEXT NOT NULL,
          value TEXT NOT NULL, evidence TEXT NOT NULL DEFAULT '', verified INTEGER NOT NULL DEFAULT 0,
          created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS jobs (
          id TEXT PRIMARY KEY, company TEXT NOT NULL, role TEXT NOT NULL, portal TEXT DEFAULT '',
          url TEXT DEFAULT '', location TEXT DEFAULT '', description TEXT NOT NULL,
          requirements_json TEXT NOT NULL, profile_score REAL, initial_score REAL, resume_score REAL,
          status TEXT NOT NULL DEFAULT 'Resume Ready', applied_at TEXT, last_response TEXT DEFAULT '',
          follow_up TEXT, interview_ever INTEGER NOT NULL DEFAULT 0, notes TEXT DEFAULT '',
          packet_path TEXT DEFAULT '', google_drive_file_id TEXT DEFAULT '', google_drive_url TEXT DEFAULT '', created_at TEXT NOT NULL, updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS email_events (
          message_id TEXT PRIMARY KEY, sender TEXT DEFAULT '', subject TEXT DEFAULT '',
          received_at TEXT NOT NULL, body TEXT DEFAULT '', event_type TEXT NOT NULL,
          job_id TEXT REFERENCES jobs(id), match_state TEXT NOT NULL DEFAULT 'ambiguous', evidence TEXT DEFAULT ''
        );
        CREATE TABLE IF NOT EXISTS sync_outbox (
          job_id TEXT PRIMARY KEY REFERENCES jobs(id) ON DELETE CASCADE,
          payload_json TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'pending', attempts INTEGER NOT NULL DEFAULT 0,
          updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, last_error TEXT DEFAULT ''
        );
        CREATE TABLE IF NOT EXISTS optimizer_runs (
          id TEXT PRIMARY KEY, job_id TEXT NOT NULL REFERENCES jobs(id), status TEXT NOT NULL,
          progress INTEGER NOT NULL DEFAULT 0, iteration INTEGER NOT NULL DEFAULT 0,
          best_score REAL, logs_json TEXT NOT NULL DEFAULT '[]', error TEXT DEFAULT '',
          cancel_requested INTEGER NOT NULL DEFAULT 0, automatic INTEGER NOT NULL DEFAULT 0,
          created_at TEXT NOT NULL, updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS app_settings (
          key TEXT PRIMARY KEY, value_json TEXT NOT NULL, updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS discovery_runs (
          id TEXT PRIMARY KEY, status TEXT NOT NULL, started_at TEXT NOT NULL, finished_at TEXT,
          found INTEGER NOT NULL DEFAULT 0, logs_json TEXT NOT NULL DEFAULT '[]', error TEXT DEFAULT ''
        );
        CREATE TABLE IF NOT EXISTS resume_versions (
          id TEXT PRIMARY KEY, job_id TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
          version_no INTEGER NOT NULL, source TEXT NOT NULL DEFAULT 'optimizer',
          file_path TEXT NOT NULL, content_sha256 TEXT NOT NULL, match_score REAL NOT NULL,
          optimization_run_id TEXT DEFAULT '', evidence_valid INTEGER NOT NULL DEFAULT 1,
          approved INTEGER NOT NULL DEFAULT 0, google_drive_file_id TEXT DEFAULT '', google_drive_url TEXT DEFAULT '', created_at TEXT NOT NULL,
          UNIQUE(job_id, version_no)
        );
        CREATE TABLE IF NOT EXISTS application_events (
          id TEXT PRIMARY KEY, job_id TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
          event_type TEXT NOT NULL, state TEXT NOT NULL, source TEXT DEFAULT '',
          resume_version_id TEXT REFERENCES resume_versions(id), score_snapshot REAL,
          content_sha256 TEXT DEFAULT '', detail TEXT DEFAULT '', provider_reference TEXT DEFAULT '',
          created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS saved_answers (
          id TEXT PRIMARY KEY, question TEXT NOT NULL, normalized_question TEXT NOT NULL UNIQUE,
          answer TEXT NOT NULL, category TEXT NOT NULL DEFAULT 'general',
          verified INTEGER NOT NULL DEFAULT 0, source_fact_ids_json TEXT NOT NULL DEFAULT '[]',
          created_at TEXT NOT NULL, updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS answer_guide_progress (
          question_id TEXT PRIMARY KEY, state TEXT NOT NULL,
          updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS master_resume_sources (
          id TEXT PRIMARY KEY, original_filename TEXT NOT NULL, file_path TEXT NOT NULL,
          content_sha256 TEXT NOT NULL, is_current INTEGER NOT NULL DEFAULT 1,
          google_drive_file_id TEXT DEFAULT '', google_drive_url TEXT DEFAULT '', uploaded_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS log_visibility_events (
          id TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES discovery_runs(id),
          action TEXT NOT NULL CHECK(action IN ('hidden','restored')),
          created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS jobs_status_idx ON jobs(status);
        CREATE INDEX IF NOT EXISTS jobs_created_idx ON jobs(created_at);
        CREATE INDEX IF NOT EXISTS resume_versions_job_idx ON resume_versions(job_id,version_no);
        CREATE INDEX IF NOT EXISTS application_events_job_idx ON application_events(job_id,created_at);
        """)
        columns = {x[1] for x in db.execute("PRAGMA table_info(jobs)")}
        if "initial_score" not in columns:
            db.execute("ALTER TABLE jobs ADD COLUMN initial_score REAL")
        if "google_drive_file_id" not in columns:
            db.execute("ALTER TABLE jobs ADD COLUMN google_drive_file_id TEXT DEFAULT ''")
        if "google_drive_url" not in columns:
            db.execute("ALTER TABLE jobs ADD COLUMN google_drive_url TEXT DEFAULT ''")
        for name, declaration in (
            ("submitted_resume_version_id", "TEXT DEFAULT ''"),
            ("submitted_resume_score", "REAL"),
            ("submitted_resume_sha256", "TEXT DEFAULT ''"),
            ("skip_reason", "TEXT DEFAULT ''"),
        ):
            if name not in columns:
                db.execute(f"ALTER TABLE jobs ADD COLUMN {name} {declaration}")
        run_columns = {x[1] for x in db.execute("PRAGMA table_info(optimizer_runs)")}
        if "automatic" not in run_columns:
            db.execute("ALTER TABLE optimizer_runs ADD COLUMN automatic INTEGER NOT NULL DEFAULT 0")
        discovery_columns = {x[1] for x in db.execute("PRAGMA table_info(discovery_runs)")}
        if "hidden_at" not in discovery_columns:
            db.execute("ALTER TABLE discovery_runs ADD COLUMN hidden_at TEXT DEFAULT NULL")
        version_columns = {x[1] for x in db.execute("PRAGMA table_info(resume_versions)")}
        if "ats_checks_json" not in version_columns:
            db.execute("ALTER TABLE resume_versions ADD COLUMN ats_checks_json TEXT NOT NULL DEFAULT '{}'")
        for name in ("google_drive_file_id", "google_drive_url"):
            if name not in version_columns:
                db.execute(f"ALTER TABLE resume_versions ADD COLUMN {name} TEXT DEFAULT ''")
        master_columns = {x[1] for x in db.execute("PRAGMA table_info(master_resume_sources)")}
        for name in ("google_drive_file_id", "google_drive_url"):
            if name not in master_columns:
                db.execute(f"ALTER TABLE master_resume_sources ADD COLUMN {name} TEXT DEFAULT ''")
        migrate_v2_columns(db)
        db.executescript("""
        CREATE TABLE IF NOT EXISTS application_handoffs (
          id TEXT PRIMARY KEY, job_id TEXT NOT NULL REFERENCES jobs(id),
          resume_version_id TEXT NOT NULL REFERENCES resume_versions(id),
          content_sha256 TEXT NOT NULL, pairing_hash TEXT NOT NULL,
          job_url TEXT NOT NULL, packet_json TEXT NOT NULL,
          state TEXT NOT NULL CHECK(state IN ('queued','opened','confirmed','cancelled','expired')),
          created_at TEXT NOT NULL, expires_at TEXT NOT NULL, opened_at TEXT, confirmed_at TEXT,
          receipt_reference TEXT NOT NULL DEFAULT ''
        );
        CREATE UNIQUE INDEX IF NOT EXISTS active_handoff_job_idx ON application_handoffs(job_id)
          WHERE state IN ('queued','opened');
        CREATE INDEX IF NOT EXISTS handoff_state_idx ON application_handoffs(state,created_at);
        CREATE INDEX IF NOT EXISTS optimizer_job_status_idx ON optimizer_runs(job_id,status);
        CREATE TABLE IF NOT EXISTS gmail_alert_messages (
          account_key TEXT NOT NULL, message_id TEXT NOT NULL, filter_hash TEXT NOT NULL,
          items_json TEXT NOT NULL, outcome_json TEXT NOT NULL, processed_at TEXT NOT NULL,
          PRIMARY KEY(account_key,message_id)
        );
        """)
        refresh_pipeline_stages(db)

def row_dict(row):
    return dict(row) if row else None
