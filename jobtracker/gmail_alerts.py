"""Read LinkedIn alert emails through the user's authorized Gmail connection.

No mail mutations, portal requests, remote image loading or AI instructions are
executed. Alert cards are incomplete evidence, never complete job descriptions.
"""
import base64
import hashlib
import json
import re
import threading
import uuid
from datetime import datetime, timezone
from email.utils import parseaddr
from html.parser import HTMLParser
from urllib.parse import parse_qs, unquote, urlsplit

from flask import Blueprint, jsonify, request

from . import db as database, discovery, google_workspace
from .job_matching import matches_role, required_experience
from .tracker import job_id, now

bp = Blueprint("gmail_alerts", __name__, url_prefix="/api/google/job-alerts")
_lock = threading.Lock()
SENDERS = {"jobs-noreply@linkedin.com", "jobalerts-noreply@linkedin.com", "jobs-listings@linkedin.com"}
QUERY = "newer_than:14d {" + " ".join("from:" + value for value in sorted(SENDERS)) + "}"
DEFAULTS = {"enabled": False, "interval_minutes": 5, "run_requested": False, "last_run": "", "last_error": "", "last_result": {}, "page_token": "", "page_filter_hash": "", "error_action_url": ""}


def settings():
    with database.connect() as conn:
        row = conn.execute("SELECT value_json FROM app_settings WHERE key='gmail_job_alerts'").fetchone()
    return {**DEFAULTS, **(json.loads(row[0]) if row else {})}


def configure(**changes):
    with database.connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT value_json FROM app_settings WHERE key='gmail_job_alerts'").fetchone()
        value = {**DEFAULTS, **(json.loads(row[0]) if row else {}), **changes}
        conn.execute("INSERT INTO app_settings(key,value_json,updated_at) VALUES('gmail_job_alerts',?,?) ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json,updated_at=excluded.updated_at", (json.dumps(value), now()))
    return value


def linkedin_job_id(value, depth=0):
    try:
        parts = urlsplit(value)
        host = (parts.hostname or "").lower()
        if parts.scheme != "https" or not (host == "linkedin.com" or host.endswith(".linkedin.com")) or parts.username or parts.password or parts.port not in (None, 443): return None
        match = re.fullmatch(r"/(?:comm/)?jobs/view/(?:[^/?]*-)?(\d{5,20})/?", parts.path)
        if match: return match[1]
        if depth < 2:
            query = parse_qs(parts.query)
            for key in ("url", "redirect", "redirectUrl", "target"):
                for target in query.get(key, []):
                    identifier = linkedin_job_id(unquote(target), depth + 1)
                    if identifier: return identifier
    except (TypeError, ValueError): pass
    return None


class Node:
    def __init__(self, tag="", attrs=(), parent=None):
        self.tag, self.attrs, self.parent, self.children = tag, dict(attrs), parent, []

    def text(self):
        return "".join(child if isinstance(child, str) else (("\n" if child.tag in {"p", "div", "td", "tr", "li", "br", "h1", "h2", "h3"} else " ") + child.text() + " ") for child in self.children)

    def links(self):
        result = [self] if self.tag == "a" else []
        for child in self.children:
            if isinstance(child, Node): result.extend(child.links())
        return result


class AlertHTML(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = Node("root"); self.current = self.root; self.count = 0

    def handle_starttag(self, tag, attrs):
        self.count += 1
        if self.count > 30000: raise ValueError("Email template exceeds the parser limit.")
        depth, parent = 0, self.current
        while parent.parent:
            depth += 1; parent = parent.parent
        if depth > 80: raise ValueError("Email nesting exceeds the parser limit.")
        node = Node(tag, attrs, self.current); self.current.children.append(node)
        if tag == "img" and node.attrs.get("alt"): node.children.append(node.attrs["alt"])
        if tag not in {"br", "img", "hr", "meta", "link", "input", "wbr"}: self.current = node

    def handle_endtag(self, tag):
        node = self.current
        while node.parent and node.tag != tag: node = node.parent
        if node.tag == tag: self.current = node.parent or self.root

    def handle_data(self, text):
        if self.current.tag not in {"style", "script"}: self.current.children.append(text)


def _clean(text):
    return re.sub(r"\s+", " ", text).strip()[:500]


def _role_title(text):
    title = _clean(text)
    if len(title) < 3 or len(title) > 200 or re.fullmatch(r"(?:view|see|apply|save|learn|show|explore|recommended|new)\b.*", title, re.I): return ""
    if re.search(r"unsubscribe|privacy|job alerts?|new jobs|jobs for you", title, re.I): return ""
    return title


def _card(anchor, identifier):
    role = _role_title(anchor.text())
    if not role: return None
    context = anchor
    node = anchor.parent
    for _ in range(12):
        if node is None: break
        ids = {linkedin_job_id(link.attrs.get("href", "")) for link in node.links()} - {None}
        if ids != {identifier} or len(node.text()) > 6000: break
        context = node
        candidate_lines = [_clean(value) for value in node.text().splitlines() if _clean(value)]
        if role in candidate_lines and len(candidate_lines[candidate_lines.index(role)+1:]) >= 2:
            break
        node = node.parent
    lines = [_clean(x) for x in context.text().splitlines() if _clean(x)]
    company = ""
    for link in context.links():
        href = link.attrs.get("href", "")
        try:
            parts = urlsplit(href)
            host = parts.hostname or ""
            if (host == "linkedin.com" or host.endswith(".linkedin.com")) and re.search(r"/(?:comm/)?company/", parts.path):
                company = _clean(link.text()); break
        except ValueError: pass
    after = lines[lines.index(role)+1:] if role in lines else []
    after = [line for line in after if line.casefold() not in {"apply", "view job", "save job", "easy apply", "promoted", role.casefold()} and not re.search(r"\b(?:unsubscribe|see all|view all|jobs you may|job alerts|salary|applicants|posted)\b", line, re.I)]
    location = ""
    if not company and after:
        combined = after.pop(0).split(" · ", 1)
        company = combined[0]
        if len(combined) > 1: location = combined[1]
    elif after and after[0] == company: after.pop(0)
    if not location and after: location = after[0]
    # Ambiguous headers must not become invented employer/location metadata.
    if not company or len(company) > 160 or re.search(r"https?://|@|jobs? alert|view job", company, re.I): return None
    return {"external_id": identifier, "title": role, "company": company, "location": location[:200], "snippet": "\n".join(lines)[:2000], "url": f"https://www.linkedin.com/jobs/view/{identifier}/"}


def parse_message(message):
    payload = message.get("payload", {})
    headers = {item.get("name", "").lower(): item.get("value", "") for item in payload.get("headers", [])}
    if parseaddr(headers.get("from", ""))[1].lower() not in SENDERS: return []
    if re.search(r"(?:dmarc|dkim)\s*=\s*fail", headers.get("authentication-results", ""), re.I): return []
    html_parts, text_parts = [], []
    def walk(part, depth=0):
        if depth > 12 or part.get("filename"): return
        for child in part.get("parts", []): walk(child, depth + 1)
        mime = part.get("mimeType", "")
        data = part.get("body", {}).get("data", "")
        if mime not in {"text/html", "text/plain"} or not data or len(data) > 2_000_000: return
        try: decoded = base64.urlsafe_b64decode(data + "===").decode("utf-8", errors="replace")
        except (ValueError, TypeError): return
        (html_parts if mime == "text/html" else text_parts).append(decoded[:1_000_000])
    walk(payload)
    results = {}
    for html in html_parts[:3]:
        parser = AlertHTML()
        try: parser.feed(html)
        except (ValueError, RecursionError): continue
        for anchor in parser.root.links():
            identifier = linkedin_job_id(anchor.attrs.get("href", ""))
            if identifier:
                item = _card(anchor, identifier)
                if item and identifier not in results: results[identifier] = item
    # Text-only notifications: require explicit role/company/location lines;
    # never manufacture a title from the subject or the user's desired roles.
    for text in text_parts[:3]:
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        for index, line in enumerate(lines):
            for url in re.findall(r"https://[^\s<>]+", line):
                identifier = linkedin_job_id(url.rstrip(").,"))
                if not identifier or identifier in results: continue
                preceding = lines[max(0, index-4):index]
                for offset in reversed(range(len(preceding))):
                    candidate = preceding[offset]
                    if not _role_title(candidate) or not matches_role(candidate, [], related=True): continue
                    rest = preceding[offset+1:]
                    if not rest or "https://" in rest[0]: break
                    results[identifier] = {"external_id": identifier, "title": candidate, "company": rest[0][:160], "location": rest[1][:200] if len(rest)>1 else "", "snippet": "\n".join(preceding[offset:])[:2000], "url": f"https://www.linkedin.com/jobs/view/{identifier}/"}
                    break
    return list(results.values())[:100]


def _gmail_service():
    creds = google_workspace._credentials()
    if not creds or not creds.valid: raise ValueError("Authorize your existing Google connection before importing Gmail alerts.")
    import httplib2
    from google_auth_httplib2 import AuthorizedHttp
    from googleapiclient.discovery import build
    return build("gmail", "v1", http=AuthorizedHttp(creds, http=httplib2.Http(timeout=15)), cache_discovery=False)


def connection_error(exc):
    code = getattr(getattr(exc, "resp", None), "status", None)
    try: payload = json.loads(exc.content).get("error", {})
    except (AttributeError, ValueError, TypeError): payload = {}
    reasons = {item.get("reason") for item in payload.get("errors", []) + payload.get("details", [])}
    if reasons & {"accessNotConfigured", "SERVICE_DISABLED"}:
        project = ""
        try:
            path, _ = google_workspace._paths()
            client = json.loads(path.read_text(encoding="utf-8")).get("web", {})
            if re.fullmatch(r"[A-Za-z0-9_-]+", client.get("project_id", "")): project = client["project_id"]
        except (OSError, ValueError): pass
        url = "https://console.cloud.google.com/apis/library/gmail.googleapis.com" + ("?project=" + project if project else "")
        return "Gmail API is disabled in the OAuth client's Google Cloud project. Enable it, wait a few minutes, then click Import now. Your saved authorization is retained.", url
    if code in (401, 403):
        return "Gmail access denied. Reconnect Google and grant read-only Gmail access.", ""
    if isinstance(exc, ValueError) and str(exc).startswith("Authorize your existing Google connection"):
        return str(exc), ""
    return "Gmail alert import failed. Check your Google connection and network, then retry.", ""


def _filter(item, config):
    if not matches_role(item["title"], config["job_titles"], item["snippet"], related=config["related_roles"]): return "title"
    if config["experience_max"] <= 2 and re.search(r"\b(?:senior|sr\.?|staff|principal|lead|director|head|manager)\b", item["title"], re.I): return "seniority"
    if item["location"] and config["locations"] and not any(value.casefold() in item["location"].casefold() for value in config["locations"]): return "location"
    ranges = required_experience(item["snippet"])
    if any(value["min"] < config["experience_min"] or value["max"] > config["experience_max"] for value in ranges): return "experience"
    return "pending_requirements"


def sync(force=False):
    if not _lock.acquire(blocking=False): return {"status": "running", "added": 0}
    run_id, timestamp = uuid.uuid4().hex, now()
    stats = {"messages": 0, "seen": 0, "added": 0, "duplicate": 0, "title": 0, "seniority": 0, "location": 0, "experience": 0, "unparsed": 0, "cached": 0, "fit_pending": 0}
    logs = ["LinkedIn Gmail alert import started. Read-only access; portal pages are not fetched."]
    try:
        if not settings()["enabled"] and not force: return {"status": "disabled", "added": 0}
        with database.connect() as conn:
            conn.execute("INSERT INTO discovery_runs(id,status,started_at,logs_json) VALUES(?,'running',?,?)", (run_id, timestamp, json.dumps(logs)))
        service = _gmail_service()
        account = service.users().getProfile(userId="me").execute().get("emailAddress", "")
        if not account: raise ValueError("Gmail did not identify the authorized account. Reconnect Google.")
        account_key = hashlib.sha256(account.casefold().encode()).hexdigest()
        config = discovery.settings()
        fingerprint = hashlib.sha256(json.dumps({key: config[key] for key in ("job_titles", "related_roles", "locations", "experience_min", "experience_max", "minimum_fit")}, sort_keys=True).encode()).hexdigest()
        saved = settings()
        page_token = saved["page_token"] if saved["page_filter_hash"] == fingerprint else ""
        for page in range(3):
            kwargs = {"userId": "me", "q": QUERY, "maxResults": 25, "includeSpamTrash": False}
            if page_token: kwargs["pageToken"] = page_token
            response = service.users().messages().list(**kwargs).execute()
            for stub in response.get("messages", []):
                message_id = stub["id"]; stats["messages"] += 1
                with database.connect() as conn:
                    previous = conn.execute("SELECT * FROM gmail_alert_messages WHERE account_key=? AND message_id=?", (account_key, message_id)).fetchone()
                if previous and previous["filter_hash"] == fingerprint:
                    stats["cached"] += 1; continue
                if previous:
                    items = json.loads(previous["items_json"])
                else:
                    message = service.users().messages().get(userId="me", id=message_id, format="full").execute()
                    items = parse_message(message)
                if not items: stats["unparsed"] += 1
                outcomes = []
                for item in items:
                    stats["seen"] += 1
                    verdict = _filter(item, config)
                    if verdict != "pending_requirements":
                        stats[verdict] += 1; outcomes.append({"job": item["external_id"], "decision": verdict})
                        logs.append(f"Skipped {item['company']} — {item['title']}: {verdict} filter.")
                        continue
                    with database.connect() as conn:
                        conn.execute("BEGIN IMMEDIATE")
                        duplicate = conn.execute("SELECT id FROM jobs WHERE external_job_id=?", ("linkedin:"+item["external_id"],)).fetchone()
                        if not duplicate:
                            duplicate = next((row for row in conn.execute("SELECT id,url FROM jobs WHERE url LIKE '%linkedin.com/%'") if linkedin_job_id(row["url"]) == item["external_id"]), None)
                        if duplicate:
                            stats["duplicate"] += 1; outcomes.append({"job": item["external_id"], "decision": "duplicate"}); continue
                        jid = job_id(item["company"], item["title"], item["url"], "linkedin:"+item["external_id"])
                        req = {"frozen": False, "incomplete": True, "identity": {"company": item["company"], "role": item["title"], "location": item["location"]}, "mandatory": [], "preferred": [], "responsibilities": [], "qualifications": [], "keywords": []}
                        conn.execute("INSERT INTO jobs(id,company,role,portal,url,location,description,requirements_json,status,created_at,updated_at,description_complete,discovery_source,external_job_id,source_message_id) VALUES(?,?,?,?,?,?,?,?,'Needs description',?,?,0,'linkedin_gmail_alert',?,?)", (jid, item["company"], item["title"], "LinkedIn", item["url"], item["location"], "LinkedIn job alert excerpt (incomplete):\n"+item["snippet"], json.dumps(req), now(), now(), "linkedin:"+item["external_id"], message_id))
                        from .web import update_outbox
                        update_outbox(conn, dict(conn.execute("SELECT * FROM jobs WHERE id=?", (jid,)).fetchone()))
                        database.refresh_pipeline_stages(conn)
                    stats["added"] += 1; stats["fit_pending"] += 1
                    outcomes.append({"job": item["external_id"], "decision": "added", "job_id": jid})
                    logs.append(f"Added {item['company']} — {item['title']}: needs full description; fit, experience and eligibility remain unverified.")
                with database.connect() as conn:
                    conn.execute("INSERT INTO gmail_alert_messages(account_key,message_id,filter_hash,items_json,outcome_json,processed_at) VALUES(?,?,?,?,?,?) ON CONFLICT(account_key,message_id) DO UPDATE SET filter_hash=excluded.filter_hash,items_json=excluded.items_json,outcome_json=excluded.outcome_json,processed_at=excluded.processed_at", (account_key, message_id, fingerprint, json.dumps(items), json.dumps(outcomes), now()))
            page_token = response.get("nextPageToken")
            if not page_token: break
        if page_token: logs.append("More alert messages remain; the next check will continue with cached messages skipped.")
        logs.append(f"Import summary: {stats['messages']} messages checked; {stats['seen']} listings parsed; {stats['added']} added; {stats['duplicate']} duplicate listings; {stats['title']} title, {stats['seniority']} seniority, {stats['location']} location and {stats['experience']} experience skips. Fit cannot be scored from incomplete alerts.")
        result = {"status": "completed", "run_id": run_id, **stats}
        configure(last_run=now(), last_error="", error_action_url="", last_result=result, page_token=page_token or "", page_filter_hash=fingerprint)
        with database.connect() as conn:
            conn.execute("UPDATE discovery_runs SET status='completed',finished_at=?,found=?,logs_json=?,summary_counts_json=? WHERE id=?", (now(), stats["added"], json.dumps(logs[-200:]), json.dumps({**stats, "fit": 0}), run_id))
        return result
    except Exception as exc:
        code = getattr(getattr(exc, "resp", None), "status", None)
        error, action_url = connection_error(exc)
        configure(last_run=now(), last_error=error, error_action_url=action_url, last_result={"status": "failed", **stats}, **({"page_token": ""} if code == 400 else {}))
        with database.connect() as conn:
            conn.execute("UPDATE discovery_runs SET status='failed',finished_at=?,found=?,logs_json=?,error=?,summary_counts_json=? WHERE id=?", (now(), stats["added"], json.dumps((logs+[error])[-200:]), error, json.dumps({**stats, "fit": 0}), run_id))
        return {"status": "failed", "error": error, "added": stats["added"]}
    finally:
        _lock.release()


def tick():
    config = settings()
    if not config["enabled"] and not config["run_requested"]: return
    scan = discovery.settings()
    if not config["run_requested"] and not scan["enabled"]: return
    try: elapsed = (datetime.now(timezone.utc) - datetime.fromisoformat(config["last_run"])).total_seconds()
    except (TypeError, ValueError): elapsed = float("inf")
    if config["run_requested"] or elapsed >= config["interval_minutes"] * 60:
        configure(run_requested=False)
        sync(force=True)


@bp.get("")
def get_status():
    visible = {key: value for key, value in settings().items() if key not in {"page_token", "page_filter_hash"}}
    return jsonify(**visible, query=QUERY, connected=google_workspace.status()["connected"], running=_lock.locked())


@bp.post("")
def save_settings():
    body = request.get_json(silent=True)
    if not isinstance(body, dict) or not isinstance(body.get("enabled"), bool): return jsonify(error="enabled must be true or false."), 400
    value = configure(enabled=body["enabled"], run_requested=body["enabled"])
    return jsonify(enabled=value["enabled"], run_requested=value["run_requested"])


@bp.post("/sync")
def request_sync():
    if not google_workspace.status()["connected"]: return jsonify(error="Authorize Google before importing job alerts."), 409
    if _lock.locked(): return jsonify(queued=False, running=True)
    configure(run_requested=True)
    return jsonify(queued=True)
