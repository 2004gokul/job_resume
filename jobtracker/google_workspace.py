"""User-authorized local Google Drive, Sheets, and Gmail integration."""
import base64
import hashlib
import json
import mimetypes
import os
import re
import secrets
import time
import threading
import tempfile
from functools import wraps
from email import message_from_bytes
from email.policy import default
from pathlib import Path
from urllib.parse import quote

from . import db
from .tracker import event_type, now, date_only

_operation_lock = threading.RLock()
_token_lock = threading.RLock()


def _serialized(operation):
    @wraps(operation)
    def run(*args, **kwargs):
        with _operation_lock:
            return operation(*args, **kwargs)
    return run


def _atomic_write(path, contents):
    """Readers see either the previous complete JSON file or the new one."""
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                         prefix="." + path.name + "-", delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(contents)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


class GoogleConnectionError(ValueError):
    """A safe-to-display connection error, without codes, tokens or secrets."""


def connection_error_message(exc, stage):
    if isinstance(exc, GoogleConnectionError):
        return str(exc)
    kind = type(exc).__name__
    if kind in {"InvalidGrantError", "MismatchingStateError"}:
        return "This sign-in attempt expired or was already used. Return to the dashboard and click Authorize Google to start a new attempt."
    if kind == "InvalidClientError":
        return "Google rejected the saved OAuth client credentials. Download the current OAuth Web client JSON from your project, save it in the dashboard, and authorize again."
    if kind in {"SSLError", "ConnectionError", "Timeout", "ReadTimeout", "ConnectTimeout", "TransportError"}:
        return "The backend could not securely reach Google. Check this computer's internet/proxy connection and retry authorization from the dashboard."
    if kind == "Warning":
        return "Google did not return all required permissions. Start authorization again and approve Sheets, Drive files, and read-only Gmail access."
    if stage == "workspace":
        return "Google authorization is saved, but Drive/Sheets setup failed. Check that Google Drive API and Google Sheets API are enabled in the OAuth client's project, then retry Sync Sheets and Drive."
    if stage == "storage":
        return "Google replied, but authorization could not be saved locally. Check that the backend can write to its data directory, then start a new authorization attempt."
    return f"Google connection failed during {stage.replace('_', ' ')} ({kind}). Start a new attempt from the dashboard."

SCOPES = [
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive.file",
    "https://www.googleapis.com/auth/gmail.readonly",
]
REDIRECT_URI = os.environ.get("JOB_TRACKER_GOOGLE_REDIRECT_URI", "http://localhost:8000/legacy/api/google/callback")
HEADERS = ["Job ID", "Company", "Role", "Portal", "URL", "Location", "Processed date", "Applied date",
           "Candidate fit", "Initial ATS", "Final ATS", "Status", "Resume link", "Last response",
           "Follow-up date", "Interview ever", "Notes", "Sync status", "Submitted resume score",
           "Submitted resume version ID", "Submitted resume SHA-256"]


def _paths():
    db.DATA_DIR.mkdir(parents=True, exist_ok=True)
    return db.DATA_DIR / "credentials.json", db.DATA_DIR / "token.json"


def _settings():
    with db.connect() as conn:
        row = conn.execute("SELECT value_json FROM app_settings WHERE key='google_workspace'").fetchone()
    return json.loads(row[0]) if row else {}


def _save_settings(value):
    with db.connect() as conn:
        conn.execute("INSERT INTO app_settings(key,value_json,updated_at) VALUES('google_workspace',?,?) ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json,updated_at=excluded.updated_at",
                     (json.dumps(value, ensure_ascii=False), now()))


def status():
    credentials_path, token_path = _paths()
    settings = _settings()
    connected = False
    try:
        creds = _credentials()
        connected = bool(creds and creds.valid)
    except Exception:
        connected = False
    with db.connect() as conn:
        sheets_error = conn.execute("SELECT value_json FROM app_settings WHERE key='google_sheets_error'").fetchone()
        gmail_error = conn.execute("SELECT value_json FROM app_settings WHERE key='google_gmail_error'").fetchone()
    return {"credentials_uploaded": credentials_path.exists(), "connected": connected,
            "oauth_flow_version": 2,
            "credentials_filename": settings.get("credentials_filename", "credentials.json") if credentials_path.exists() else "",
            "credentials_saved_at": settings.get("credentials_saved_at", ""),
            "authorization_saved": token_path.exists(),
            "connected_at": settings.get("connected_at", ""),
            "redirect_uri": REDIRECT_URI,
            "authorization_error": settings.get("authorization_error", ""),
            "workspace_error": settings.get("workspace_error", ""),
            "sheet_id": settings.get("sheet_id", ""),
            "sheet_url": settings.get("sheet_url", ""),
            "gmail_enabled": bool(settings.get("gmail_enabled", False)) and connected,
            "sheets_error": json.loads(sheets_error[0]) if sheets_error else "",
            "gmail_error": json.loads(gmail_error[0]) if gmail_error else "",
            "message": "Google connected" if connected else ("Upload credentials.json" if not credentials_path.exists() else "Authorize your Google account")}


@_serialized
def save_client_credentials(filename, data):
    if Path(filename).suffix.lower() != ".json":
        raise ValueError("Choose the OAuth client JSON downloaded from Google Cloud Console.")
    try:
        parsed = json.loads(data.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("The credentials file is not valid JSON.") from exc
    if isinstance(parsed, dict) and parsed.get("type") == "service_account":
        raise ValueError("This is a service-account key. This Google sign-in setup requires an OAuth client JSON. In Google Cloud, open Google Auth platform > Clients > Create client > Web application, add the callback shown below, and download that client's JSON. Renaming this service-account file will not convert it.")
    if not isinstance(parsed, dict) or not ("installed" in parsed or "web" in parsed):
        raise ValueError("Expected an OAuth Desktop app or Web application client credentials file.")
    config = parsed.get("web", parsed.get("installed"))
    if not isinstance(config, dict) or any(not isinstance(config.get(key), str) or not config[key].strip() for key in ("client_id", "client_secret", "auth_uri", "token_uri")):
        raise ValueError("The OAuth client JSON is incomplete. Download the full client JSON from Google Cloud Console.")
    path, _ = _paths()
    _atomic_write(path, json.dumps(parsed, indent=2))
    settings = _settings()
    settings.update(credentials_filename=Path(filename).name, credentials_saved_at=now())
    _save_settings(settings)
    return status()


@_serialized
def authorization_url():
    from google_auth_oauthlib.flow import Flow
    credentials_path, _ = _paths()
    if not credentials_path.exists():
        raise ValueError("Upload credentials.json first.")
    # The callback runs with a new Flow instance. Preserve the PKCE verifier;
    # recreating a Flow without it makes a fresh Google code fail as invalid_grant.
    verifier = secrets.token_urlsafe(64)
    flow = Flow.from_client_secrets_file(str(credentials_path), scopes=SCOPES,
                                         code_verifier=verifier, autogenerate_code_verifier=False)
    flow.redirect_uri = REDIRECT_URI
    url, state = flow.authorization_url(access_type="offline", include_granted_scopes="true", prompt="consent")
    with db.connect() as conn:
        conn.execute("INSERT INTO app_settings(key,value_json,updated_at) VALUES('google_oauth_state',?,?) ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json,updated_at=excluded.updated_at",
                     (json.dumps({"state": state, "code_verifier": verifier,
                                  "redirect_uri": REDIRECT_URI, "created_at": time.time(),
                                  "client_sha256": hashlib.sha256(credentials_path.read_bytes()).hexdigest()}), now()))
    workspace = _settings()
    workspace["authorization_error"] = ""
    _save_settings(workspace)
    return url


@_serialized
def complete_authorization(code, state):
    from google_auth_oauthlib.flow import Flow
    credentials_path, token_path = _paths()
    stage = "state_check"
    try:
        if not code:
            raise GoogleConnectionError("Google did not return an authorization code. Start sign-in again from the dashboard.")
        with db.connect() as conn:
            # Claim once before contacting Google, including across concurrent callbacks.
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT value_json FROM app_settings WHERE key='google_oauth_state'").fetchone()
            attempt = json.loads(row[0]) if row else {}
            expected = attempt.get("state")
            if not expected or not state or not secrets.compare_digest(state, expected):
                raise GoogleConnectionError("This sign-in attempt is no longer active. Return to the dashboard and click Authorize Google once to start a fresh attempt.")
            if not attempt.get("code_verifier") or not attempt.get("redirect_uri"):
                raise GoogleConnectionError("This attempt was started before the Google sign-in update. Return to Connections and click Authorize Google to start a new attempt.")
            if time.time() - attempt.get("created_at", 0) > 15 * 60:
                raise GoogleConnectionError("This sign-in attempt expired. Return to Connections and click Authorize Google again.")
            if hashlib.sha256(credentials_path.read_bytes()).hexdigest() != attempt.get("client_sha256"):
                raise GoogleConnectionError("The Google client credentials changed during sign-in. Return to Connections and start authorization again.")
            conn.execute("DELETE FROM app_settings WHERE key='google_oauth_state'")
        stage = "token_exchange"
        flow = Flow.from_client_secrets_file(str(credentials_path), scopes=SCOPES, state=expected,
                                             code_verifier=attempt["code_verifier"], autogenerate_code_verifier=False)
        flow.redirect_uri = attempt["redirect_uri"]
        try:
            flow.fetch_token(code=code, timeout=30)
        except Warning as warning:
            # Google may include previously granted scopes. Accept additions
            # only when every required scope is still granted. Never relax
            # validation globally or retry a consumed authorization code.
            granted = getattr(warning, "new_scope", [])
            token = getattr(warning, "token", None)
            if isinstance(granted, (list, tuple, set)) and set(SCOPES).issubset(set(granted)) and isinstance(token, dict) and token.get("access_token"):
                flow.oauth2session.token = dict(token)
            else:
                raise
        granted_scope = flow.oauth2session.token.get("scope")
        if granted_scope is not None:
            granted_scope = granted_scope.split() if isinstance(granted_scope, str) else granted_scope
            if not isinstance(granted_scope, (list, tuple, set)) or not set(SCOPES).issubset(set(granted_scope)):
                raise GoogleConnectionError("Google did not grant all required permissions. Authorize again and approve Sheets, Drive files, and read-only Gmail access.")
        stage = "storage"
        with _token_lock:
            _atomic_write(token_path, flow.credentials.to_json())
    except Exception as exc:
        message = connection_error_message(exc, stage)
        workspace = _settings()
        workspace["authorization_error"] = message
        _save_settings(workspace)
        raise GoogleConnectionError(message) from None
    workspace = _settings()
    workspace["connected_at"] = now()
    workspace["authorization_error"] = ""
    _save_settings(workspace)
    try:
        _ensure_workspace(flow.credentials)
        workspace = _settings()
        workspace["workspace_error"] = ""
    except Exception as exc:
        workspace = _settings()
        workspace["workspace_error"] = connection_error_message(exc, "workspace")
    _save_settings(workspace)
    return status()


@_serialized
def disconnect():
    _, token_path = _paths()
    with _token_lock:
        token_path.unlink(missing_ok=True)
    with db.connect() as conn:
        conn.execute("DELETE FROM app_settings WHERE key='google_oauth_state'")
    return status()


@_serialized
def set_gmail_enabled(enabled):
    settings = _settings()
    settings["gmail_enabled"] = bool(enabled)
    _save_settings(settings)
    return status()


def _credentials():
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    _, token_path = _paths()
    try:
        creds = Credentials.from_authorized_user_file(str(token_path), SCOPES)
    except FileNotFoundError:
        return None
    if creds.expired and creds.refresh_token:
        with _token_lock:
            # Another thread may have refreshed or disconnected while we waited.
            try:
                creds = Credentials.from_authorized_user_file(str(token_path), SCOPES)
            except FileNotFoundError:
                return None
            if creds.expired and creds.refresh_token:
                creds.refresh(Request())
                _atomic_write(token_path, creds.to_json())
    return creds


def _services(creds=None):
    from googleapiclient.discovery import build
    creds = creds or _credentials()
    if not creds or not creds.valid:
        raise RuntimeError("Google is not connected. Authorize Google in the dashboard.")
    return (build("sheets", "v4", credentials=creds, cache_discovery=False),
            build("drive", "v3", credentials=creds, cache_discovery=False),
            build("gmail", "v1", credentials=creds, cache_discovery=False))


@_serialized
def _ensure_workspace(creds):
    sheets, drive, _ = _services(creds)
    settings = _settings()
    sheet_id = settings.get("sheet_id")
    if not sheet_id:
        created = sheets.spreadsheets().create(body={"properties": {"title": "AI Job Application Tracker"},
                                                      "sheets": [{"properties": {"title": "Applications"}}]},
                                                fields="spreadsheetId,spreadsheetUrl").execute()
        sheet_id = created["spreadsheetId"]
        settings.update({"sheet_id": sheet_id, "sheet_url": created.get("spreadsheetUrl", "")})
        _save_settings(settings)
    # Refresh the header for both new and previously connected sheets.
    sheets.spreadsheets().values().update(spreadsheetId=sheet_id, range="Applications!A1:U1",
                                          valueInputOption="RAW", body={"values": [HEADERS]}).execute()
    folder_id = settings.get("drive_folder_id")
    if not folder_id:
        folder = drive.files().create(body={"name": "AI Job Agent Resumes", "mimeType": "application/vnd.google-apps.folder"},
                                      fields="id").execute()
        folder_id = folder["id"]
        settings["drive_folder_id"] = folder_id
    settings["workspace_error"] = ""
    _save_settings(settings)


def _sync_master_resumes(drive, folder_id):
    """Upload new immutable master-resume sources to the user's Drive folder."""
    with db.connect() as conn:
        rows = conn.execute("SELECT * FROM master_resume_sources WHERE google_drive_file_id='' ORDER BY uploaded_at").fetchall()
    uploaded_count = 0
    private_root = (db.ROOT / "profile" / "private").resolve()
    for row in rows:
        source = (db.ROOT / row["file_path"]).resolve()
        if not source.is_relative_to(private_root) or not source.is_file():
            continue
        try:
            from googleapiclient.http import MediaFileUpload
            mime = mimetypes.guess_type(source.name)[0] or "application/octet-stream"
            label = f"master_{row['uploaded_at'][:10]}_{Path(row['original_filename']).name}"
            result = drive.files().create(body={"name": label, "parents": [folder_id]},
                                          media_body=MediaFileUpload(str(source), mimetype=mime, resumable=True),
                                          fields="id,webViewLink").execute()
            link = result.get("webViewLink", f"https://drive.google.com/file/d/{result['id']}/view")
            with db.connect() as conn:
                conn.execute("UPDATE master_resume_sources SET google_drive_file_id=?,google_drive_url=? WHERE id=?",
                             (result["id"], link, row["id"]))
            uploaded_count += 1
        except Exception:
            continue
    return uploaded_count


@_serialized
def sync_pending(limit=25):
    """Upsert the local outbox by stable Job ID and upload each tailored PDF once."""
    creds = _credentials()
    if not creds or not creds.valid:
        return {"status": "not_connected", "synced": 0, "master_uploaded": 0}
    _ensure_workspace(creds)
    sheets, drive, _ = _services(creds)
    settings = _settings()
    sheet_id, folder_id = settings["sheet_id"], settings["drive_folder_id"]
    master_uploaded = _sync_master_resumes(drive, folder_id)
    existing_values = sheets.spreadsheets().values().get(spreadsheetId=sheet_id, range="Applications!A2:A").execute().get("values", [])
    row_by_id = {row[0]: index + 2 for index, row in enumerate(existing_values) if row}
    with db.connect() as conn:
        rows = conn.execute("SELECT s.job_id,s.payload_json,j.packet_path,j.google_drive_file_id,j.google_drive_url,j.submitted_resume_version_id,j.submitted_resume_score,j.submitted_resume_sha256 FROM sync_outbox s JOIN jobs j ON j.id=s.job_id WHERE s.state='pending' ORDER BY s.updated_at LIMIT ?", (limit,)).fetchall()
    synced = 0
    for row in rows:
        job_id = row["job_id"]
        payload = json.loads(row["payload_json"])
        try:
            drive_id, drive_url = row["google_drive_file_id"], row["google_drive_url"]
            with db.connect() as conn:
                version_row = (conn.execute("SELECT * FROM resume_versions WHERE id=? AND job_id=?", (row["submitted_resume_version_id"], job_id)).fetchone()
                               if row["submitted_resume_version_id"] else
                               conn.execute("SELECT * FROM resume_versions WHERE job_id=? ORDER BY version_no DESC LIMIT 1", (job_id,)).fetchone())
            version = dict(version_row) if version_row else None
            version_drive_id = version.get("google_drive_file_id", "") if version else ""
            version_drive_url = version.get("google_drive_url", "") if version else ""
            if not version_drive_id and row["packet_path"]:
                if version:
                    resume_file = (db.ROOT / version["file_path"]).resolve()
                    packet = (db.ROOT / row["packet_path"]).resolve()
                else:
                    packet = (db.ROOT / row["packet_path"]).resolve()
                    candidates = sorted(packet.glob("Resume_Optimized_v*.pdf")) if packet.is_dir() else []
                    resume_file = candidates[-1] if candidates else packet / "Resume.pdf"
                apps = (db.ROOT / "applications").resolve()
                if resume_file.is_relative_to(apps) and resume_file.is_file():
                    from googleapiclient.http import MediaFileUpload
                    mime = mimetypes.guess_type(resume_file.name)[0] or "application/octet-stream"
                    suffix = resume_file.suffix.lower()
                    label = f"{job_id}_v{version['version_no']}_resume{suffix}" if version else f"{job_id}_resume{suffix}"
                    uploaded = drive.files().create(body={"name": label, "parents": [folder_id]}, media_body=MediaFileUpload(str(resume_file), mimetype=mime, resumable=True), fields="id,webViewLink").execute()
                    version_drive_id = uploaded["id"]
                    version_drive_url = uploaded.get("webViewLink", f"https://drive.google.com/file/d/{uploaded['id']}/view")
                    if version:
                        with db.connect() as conn:
                            conn.execute("UPDATE resume_versions SET google_drive_file_id=?,google_drive_url=? WHERE id=?", (version_drive_id, version_drive_url, version["id"]))
                    else:
                        drive_id, drive_url = version_drive_id, version_drive_url
                        with db.connect() as conn:
                            conn.execute("UPDATE jobs SET google_drive_file_id=?,google_drive_url=? WHERE id=?", (drive_id, drive_url, job_id))
            payload["resume_link"] = version_drive_url or drive_url or payload.get("resume_link", "")
            payload["sync_status"] = "synced"
            values = [job_id, payload.get("company", ""), payload.get("role", ""), payload.get("portal", ""), payload.get("url", ""), payload.get("location", ""), payload.get("processed_date", ""), payload.get("applied_date", ""), payload.get("candidate_fit", ""), payload.get("initial_ats", ""), payload.get("final_ats", ""), payload.get("status", ""), payload.get("resume_link", ""), payload.get("last_response", ""), payload.get("follow_up_date", ""), payload.get("interview_ever", False), payload.get("notes", ""), "synced", row["submitted_resume_score"] or "", row["submitted_resume_version_id"] or "", row["submitted_resume_sha256"] or ""]
            target_row = row_by_id.get(job_id)
            if target_row:
                sheets.spreadsheets().values().update(spreadsheetId=sheet_id, range=f"Applications!A{target_row}:U{target_row}", valueInputOption="RAW", body={"values": [values]}).execute()
            else:
                sheets.spreadsheets().values().append(spreadsheetId=sheet_id, range="Applications!A:U", valueInputOption="RAW", insertDataOption="INSERT_ROWS", body={"values": [values]}).execute()
            with db.connect() as conn:
                conn.execute("UPDATE sync_outbox SET state='synced',attempts=attempts+1,updated_at=?,last_error='' WHERE job_id=?", (now(), job_id))
            synced += 1
        except Exception as exc:
            with db.connect() as conn:
                conn.execute("UPDATE sync_outbox SET attempts=attempts+1,updated_at=?,last_error=? WHERE job_id=?", (now(), str(exc)[:1200], job_id))
    return {"status": "completed", "synced": synced, "attempted": len(rows), "master_uploaded": master_uploaded}


def _walk_parts(payload):
    if payload.get("parts"):
        for part in payload["parts"]:
            yield from _walk_parts(part)
    else:
        yield payload


def _message_payload(payload):
    headers = {x.get("name", "").lower(): x.get("value", "") for x in payload.get("headers", [])}
    body = ""
    for part in _walk_parts(payload):
        data = part.get("body", {}).get("data")
        if data and part.get("mimeType", "").startswith("text/"):
            try: body += base64.urlsafe_b64decode(data + "==").decode("utf-8", errors="replace") + "\n"
            except Exception: pass
    return {"message_id": payload.get("id", ""), "sender": headers.get("from", ""), "subject": headers.get("subject", ""),
            "received_at": headers.get("date", now()), "body": re.sub(r"<[^>]+>", " ", body).strip()[:12000]}


@_serialized
def sync_gmail():
    """Read recent mailbox messages; only confident unique matches change jobs."""
    if not _settings().get("gmail_enabled", False):
        return {"status": "disabled", "imported": 0}
    creds = _credentials()
    if not creds or not creds.valid:
        return {"status": "not_connected", "imported": 0}
    _, _, gmail = _services(creds)
    from email.utils import parsedate_to_datetime
    from .web import get_jobs, update_outbox
    messages = gmail.users().messages().list(userId="me", q="newer_than:2d", maxResults=100).execute().get("messages", [])
    jobs = [x for x in get_jobs() if x.get("applied_at")]
    imported = 0
    for stub in messages:
        with db.connect() as conn:
            if conn.execute("SELECT 1 FROM email_events WHERE message_id=?", (stub["id"],)).fetchone():
                continue
        message = gmail.users().messages().get(userId="me", id=stub["id"], format="full").execute()
        # Discovery alerts are not evidence of an employer response or submission.
        from .gmail_alerts import SENDERS
        from email.utils import parseaddr
        headers = {h.get("name", "").lower(): h.get("value", "") for h in message.get("payload", {}).get("headers", [])}
        if parseaddr(headers.get("from", ""))[1].lower() in SENDERS:
            continue
        item = _message_payload(message.get("payload", {}))
        item["message_id"] = stub["id"]
        kind = event_type(item["subject"], item["body"])
        haystack = (item["subject"] + " " + item["body"] + " " + item["sender"]).casefold()
        matches = [job for job in jobs if job["company"].casefold() in haystack]
        role_matches = [job for job in matches if job["role"].strip() and job["role"].casefold() in haystack]
        # Prefer an explicit role mention when several applications share a
        # company. Company-only matches are accepted only when unique.
        match = role_matches[0] if len(role_matches) == 1 else (matches[0] if len(matches) == 1 else None)
        evidence = "Unique company name matched to a submitted application" if match else "No unique submitted-application match; review required"
        received = item["received_at"]
        try: received = parsedate_to_datetime(received).astimezone().isoformat()
        except Exception: pass
        try:
            with db.connect() as conn:
                conn.execute("INSERT INTO email_events(message_id,sender,subject,received_at,body,event_type,job_id,match_state,evidence) VALUES(?,?,?,?,?,?,?,?,?)",
                             (item["message_id"], item["sender"], item["subject"], received, item["body"], kind, match["id"] if match else None, "matched" if match else "ambiguous", evidence))
                if match:
                    new_status = {"offer": "Offer Received", "interview": "Interview Scheduled", "assessment": "Assessment", "rejection": "Rejected", "confirmation": "Under Review"}.get(kind)
                    if new_status:
                        old = conn.execute("SELECT * FROM jobs WHERE id=?", (match["id"],)).fetchone()
                        conn.execute("UPDATE jobs SET status=?,last_response=?,interview_ever=?,updated_at=? WHERE id=?", (new_status, date_only(received), int(old["interview_ever"] or kind == "interview"), now(), match["id"]))
                        update_outbox(conn, dict(conn.execute("SELECT * FROM jobs WHERE id=?", (match["id"],)).fetchone()))
            imported += 1
        except Exception:
            # Gmail may return the same messages on the next poll; the primary
            # key makes retries idempotent. Leave any matching error for later.
            continue
    return {"status": "completed", "imported": imported, "checked": len(messages)}
