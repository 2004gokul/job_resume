import csv
import hashlib
import io
from datetime import datetime, timezone
from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode
from email.utils import parsedate_to_datetime

STATUSES = ["Resume Ready", "Applied", "Under Review", "Assessment", "Interview Scheduled", "Rejected", "Offer Received", "Withdrawn", "Needs description"]

def now(): return datetime.now(timezone.utc).isoformat(timespec="seconds")

def date_only(value):
    value = (value or "").strip()
    if not value: return ""
    try: return datetime.fromisoformat(value.replace("Z", "+00:00")).date().isoformat()
    except ValueError:
        try: return parsedate_to_datetime(value).date().isoformat()
        except (TypeError, ValueError): return value[:10]

def job_id(company, role, url, external_id="", description=""):
    if external_id:
        source = "portal:" + external_id.strip().lower()
    elif url:
        parts = urlsplit(url.strip())
        query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if not k.lower().startswith("utm_") and k.lower() not in {"ref", "source", "trackingid"}]
        host = (parts.hostname or "").lower().removeprefix("www.")
        port = f":{parts.port}" if parts.port else ""
        source = urlunsplit((parts.scheme.lower() or "https", host + port, parts.path.rstrip("/").lower(), urlencode(sorted(query)), ""))
    else:
        source = "description:" + " ".join((description or f"{company}|{role}").lower().split())
    return hashlib.sha256(source.encode("utf-8")).hexdigest()[:20]

def normalize_status(value):
    value = (value or "").strip().lower()
    mapping = {"submitted": "Applied", "application received": "Under Review", "interview": "Interview Scheduled", "rejected": "Rejected", "offer": "Offer Received", "assessment": "Assessment"}
    return mapping.get(value, next((x for x in STATUSES if x.lower() == value), None))

def event_type(subject, body):
    text = (subject + " " + body).lower()
    for kind, words in [("offer", ["offer of employment", "pleased to offer", "job offer"]),
                        ("interview", ["interview", "schedule a call", "availability for a conversation"]),
                        ("assessment", ["assessment", "coding challenge", "take-home"]),
                        ("rejection", ["not moving forward", "unfortunately", "other candidates"]),
                        ("confirmation", ["application received", "thank you for applying", "successfully submitted"]),
                        ("recruiter", ["opportunity", "recruiter", "position"])]:
        if any(x in text for x in words): return kind
    return "other"

def csv_export(rows):
    fields = ["job_id", "company", "role", "portal", "url", "location", "processed_date", "applied_date", "candidate_fit", "initial_ats", "final_ats", "status", "resume_link", "last_response", "follow_up_date", "interview_ever", "notes", "sync_status", "submitted_resume_score", "submitted_resume_version_id", "submitted_resume_sha256"]
    stream = io.StringIO(newline=""); writer = csv.DictWriter(stream, fieldnames=fields, extrasaction="ignore"); writer.writeheader()
    for row in rows:
        writer.writerow({**row, "processed_date": row.get("created_at", "")[:10], "applied_date": row.get("applied_at", ""),
                         "candidate_fit": row.get("profile_score", ""), "initial_ats": row.get("initial_score", ""), "final_ats": row.get("resume_score", ""),
                         "resume_link": row.get("google_drive_url") or row.get("packet_path", ""), "follow_up_date": row.get("follow_up", ""),
                         "submitted_resume_score": row.get("submitted_resume_score", ""), "submitted_resume_version_id": row.get("submitted_resume_version_id", ""), "submitted_resume_sha256": row.get("submitted_resume_sha256", ""),
                         "interview_ever": bool(row.get("interview_ever")), "sync_status": row.get("sync_state", "pending")})
    return stream.getvalue()
