"""Public RSS/Atom job-feed discovery. Does not scrape protected job boards."""
import ipaddress
import json
import re
import socket
import uuid
from datetime import datetime, timezone
from urllib.parse import urlsplit
from urllib.request import Request, build_opener, HTTPRedirectHandler
import xml.etree.ElementTree as ET

from .db import connect
from .scoring import extract_requirements, score
from .tracker import job_id, now
from .job_matching import matches_role, required_experience

DEFAULTS = {"enabled": False, "monitor_state": "stopped", "run_now": False, "feed_urls": [], "job_titles": ["Data Engineer", "Big Data Engineer", "Azure Data Engineer", "Databricks Engineer", "Python Developer"],
            "locations": [], "experience_min": 0, "experience_max": 3, "interval_minutes": 30,
            "minimum_fit": 0, "target_ats_score": 95, "optimization_passes": 3, "auto_optimize": True, "max_optimizations_per_day": 10,
            "auto_apply": False, "max_applications_per_day": 5,
            "related_roles": True,
            "last_run": "", "last_error": ""}


def settings():
    with connect() as db:
        row = db.execute("SELECT value_json FROM app_settings WHERE key='discovery'").fetchone()
    if not row:
        save_settings(DEFAULTS)
        return dict(DEFAULTS)
    value = dict(DEFAULTS); value.update(json.loads(row[0])); return value


def save_settings(value):
    merged = dict(DEFAULTS); merged.update(value)
    with connect() as db:
        db.execute("INSERT INTO app_settings(key,value_json,updated_at) VALUES('discovery',?,?) ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json,updated_at=excluded.updated_at",
                   (json.dumps(merged, ensure_ascii=False), now()))
    return merged


def validate_source_url(url):
    """Fast source checks before saving; DNS/content checks remain in the worker."""
    if not isinstance(url, str) or any(char.isspace() for char in url):
        raise ValueError("Enter a URL without spaces or line breaks.")
    try:
        parts = urlsplit(url)
        _ = parts.port
    except (TypeError, ValueError) as exc:
        raise ValueError("Enter a valid HTTPS feed or API URL.") from exc
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password:
        raise ValueError("Job feeds must use a public HTTPS URL.")
    host = parts.hostname.lower()
    if host in {"localhost", "localhost.localdomain"} or host.endswith((".local", ".internal", ".localhost")):
        raise ValueError("Private or local feed hosts are not allowed.")
    for portal in ("linkedin.com", "naukri.com", "indeed.com", "glassdoor.com"):
        if host == portal or host.endswith("." + portal):
            raise ValueError(f"{portal} webpage URLs are not supported feed sources.")
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        address = None
    if address is not None and not address.is_global:
        raise ValueError("Private or non-public feed addresses are not allowed.")
    return url


def _check_public_https(url):
    validate_source_url(url)
    parts = urlsplit(url)
    host = parts.hostname.lower()
    try:
        addresses = {ipaddress.ip_address(host)}
    except ValueError:
        try:
            addresses = {ipaddress.ip_address(x[4][0]) for x in socket.getaddrinfo(host, parts.port or 443, type=socket.SOCK_STREAM)}
        except OSError as exc:
            raise ValueError(f"Could not resolve public job feed host: {host}") from exc
    if not addresses or any(not address.is_global for address in addresses):
        raise ValueError("Private or non-public feed addresses are not allowed.")
    return url

def _valid_posting_url(url):
    try: parts = urlsplit(str(url or ""))
    except ValueError: return False
    return parts.scheme.lower() in ("http", "https") and bool(parts.hostname) and not parts.username and not parts.password


def fetch_feed(url, timeout=12, max_bytes=2_000_000):
    host = (urlsplit(url).hostname or "").lower()
    if host == "linkedin.com" or host.endswith(".linkedin.com"):
        raise ValueError("LinkedIn webpage URLs are not public RSS/Atom feeds or supported job APIs. Use an authorized source integration; this app will not scrape LinkedIn.")
    url = _check_public_https(url)
    request = Request(url, headers={"User-Agent": "CareerDesk/1.0 (public job feed reader)", "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml"})
    class PublicRedirect(HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            _check_public_https(newurl)
            return super().redirect_request(req, fp, code, msg, headers, newurl)
    with build_opener(PublicRedirect()).open(request, timeout=timeout) as response:
        content_type = response.headers.get("Content-Type", "").lower()
        raw = response.read(max_bytes + 1)
    if len(raw) > max_bytes:
        raise ValueError("Feed exceeds the 2 MB size limit.")
    if b"<!DOCTYPE" in raw.upper() or b"<!ENTITY" in raw.upper():
        raise ValueError("XML external entities and document types are not allowed.")
    if "json" in content_type or raw.lstrip().startswith((b"{", b"[")):
        payload = json.loads(raw.decode("utf-8", errors="replace"))
        if not isinstance(payload, (dict, list)) or (isinstance(payload, dict) and not isinstance(payload.get("jobs"), list)):
            raise ValueError("This JSON is not a supported Greenhouse/Lever public jobs response.")
        records = payload.get("jobs", []) if isinstance(payload, dict) else payload
        source_parts = urlsplit(url)
        source_host = source_parts.hostname or "Job platform"
        path_segments = [x for x in source_parts.path.split("/") if x]
        source_company = source_host.split(".")[0]
        if "boards" in path_segments and path_segments.index("boards") + 1 < len(path_segments):
            source_company = path_segments[path_segments.index("boards") + 1]
        elif "postings" in path_segments and path_segments.index("postings") + 1 < len(path_segments):
            source_company = path_segments[path_segments.index("postings") + 1]
        results = []
        for item in records:
            if not isinstance(item, dict):
                raise ValueError("This JSON contains unsupported job records.")
            if "absolute_url" in item:  # Greenhouse public board API
                location = item.get("location") or {}
                results.append({"title": item.get("title", ""), "url": item.get("absolute_url", ""),
                                "description": re.sub(r"<[^>]+>", " ", item.get("content", "")),
                                "company": source_company, "location": location.get("name", "") if isinstance(location, dict) else str(location),
                                "external_id": str(item.get("id", ""))})
            elif "hostedUrl" in item:  # Lever public postings API
                categories = item.get("categories") or {}
                results.append({"title": item.get("text", ""), "url": item.get("hostedUrl", ""),
                                "description": item.get("descriptionPlain", ""), "company": source_company,
                                "location": categories.get("location", ""), "external_id": str(item.get("id", ""))})
            else:
                raise ValueError("This JSON contains unsupported job records.")
        return [x for x in results if x["title"] and x["url"]]
    if "html" in content_type or raw.lstrip().lower().startswith((b"<!doctype html", b"<html")):
        raise ValueError("This URL returned a web page, not an RSS/Atom feed. Enter a supported public feed/API URL.")
    root = ET.fromstring(raw)
    if root.tag.rsplit("}", 1)[-1].lower() not in {"rss", "feed", "rdf"}:
        raise ValueError("This XML document is not a supported RSS/Atom feed.")
    items = root.findall(".//item")
    if not items:
        items = [x for x in root.iter() if x.tag.endswith("}entry")]
    results = []
    for item in items:
        def val(*names):
            for name in names:
                child = next((c for c in item if c.tag.lower().endswith(name.lower())), None)
                if child is not None:
                    return child.attrib.get("href", "") or "".join(child.itertext()).strip()
            return ""
        title = val("title")
        link = val("link", "guid", "id")
        description = val("description", "summary", "content")
        company = val("company", "employer", "organization")
        location = val("location", "joblocation")
        if title and link:
            results.append({"title": title, "url": link, "description": re.sub(r"<[^>]+>", " ", description),
                            "company": company, "location": location, "external_id": val("guid", "id")})
    return results


def run_once(fetcher=fetch_feed):
    config = settings()
    run_id, started = uuid.uuid4().hex, now()
    log, found, error, feed_errors = [], 0, "", []
    stats = {"seen": 0, "invalid_url": 0, "title": 0, "location": 0,
             "experience": 0, "fit": 0, "duplicate": 0}
    detail_count = 0

    def detail(message):
        nonlocal detail_count
        if detail_count < 120:
            log.append(str(message)[:500])
            detail_count += 1
        elif detail_count == 120:
            log.append("More listing details omitted; summary counts include them all.")
            detail_count += 1
    with connect() as db:
        db.execute("INSERT INTO discovery_runs(id,status,started_at,logs_json) VALUES(?,'running',?,'[]')", (run_id, started))
    facts = []
    with connect() as db:
        facts = [dict(x) for x in db.execute("SELECT * FROM profile_facts WHERE verified=1")]
        profile_row = db.execute("SELECT value_json FROM app_settings WHERE key='career_profile'").fetchone()
    profile_path = __import__("pathlib").Path(__file__).resolve().parent.parent / "profile" / "career_profile.json"
    try: profile = json.loads(profile_row[0]) if profile_row else json.loads(profile_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError): profile = {}
    profile_text = "\n".join(f"{x['label']}\n{x['value']}" for x in facts) + "\n" + json.dumps(profile, ensure_ascii=False)
    auto_ready = False
    log.append(f"Scan started. Checking {len(config['feed_urls'])} configured source(s).")
    log.append(f"Filters: titles={', '.join(config['job_titles']) or 'any'}; locations={', '.join(config['locations']) or 'any'}; experience={config['experience_min']}-{config['experience_max']} years; minimum fit={config['minimum_fit']}%.")
    log.append("Role matching: related IT/software roles plus your selected titles; experience, location and fit checks still apply." if config["related_roles"] else "Role matching: selected role phrases and common engineer/developer equivalents.")
    if config["auto_optimize"]:
        from . import codex_client
        auto_ready = codex_client.status()["ready"]
        if not auto_ready: log.append("Automatic optimization is enabled, but Codex CLI is not authenticated; new jobs will wait for review.")
    try:
        for source_url in config["feed_urls"]:
            try: jobs = fetcher(source_url)
            except Exception as exc:
                message = f"Feed failed ({source_url}): {exc}"
                log.append(message); feed_errors.append(message); continue
            detail(f"Source checked: {source_url} — {len(jobs)} listing(s) returned.")
            for item in jobs:
                stats["seen"] += 1
                title = str(item.get("title", "")).strip()
                location = str(item.get("location", "")).strip()
                company = str(item.get("company", "")).strip() or urlsplit(source_url).hostname or "Unknown company"
                detail(f"Seen: {company} — {title or 'Untitled listing'} ({location or 'location not listed'}).")
                if not _valid_posting_url(item.get("url", "")):
                    stats["invalid_url"] += 1
                    detail(f"Skipped {company} — {title[:100]}: job URL is missing or invalid.")
                    continue
                description = str(item.get("description", "")).strip() or title
                location_terms = [x.lower() for x in config["locations"] if x.strip()]
                if not matches_role(title, config["job_titles"], description, related=config["related_roles"]):
                    stats["title"] += 1
                    detail(f"Skipped {company} — {title[:100]}: title did not match configured roles.")
                    continue
                if location_terms and not any(term in location.lower() for term in location_terms):
                    stats["location"] += 1
                    detail(f"Skipped {company} — {title[:100]}: location '{location or 'not listed'}' did not match.")
                    continue
                experience = required_experience(description)
                if experience:
                    if any(row["max"] > float(config["experience_max"]) or row["min"] < float(config["experience_min"]) for row in experience):
                        stats["experience"] += 1
                        detail(f"Skipped {company} — {title[:100]}: required experience mention(s) {', '.join(row['text'] for row in experience)} outside your {config['experience_min']}-{config['experience_max']} year range.")
                        continue
                req = extract_requirements(description, company, title, location)
                req["frozen"] = bool(config["auto_optimize"] and auto_ready)
                assessment = score(req, profile_text, "")
                if assessment["candidate_fit"] < float(config["minimum_fit"]):
                    stats["fit"] += 1
                    detail(f"Skipped {company} — {title[:100]}: estimated candidate fit {assessment['candidate_fit']:.1f}% is below your {config['minimum_fit']}% minimum.")
                    continue
                identifier = job_id(company, title, item.get("url", ""), item.get("external_id", ""), description)
                timestamp = now()
                with connect() as db:
                    existing = db.execute("SELECT 1 FROM jobs WHERE id=?", (identifier,)).fetchone()
                    if existing:
                        stats["duplicate"] += 1
                        detail(f"Skipped {company} — {title[:100]}: this job is already in your tracker.")
                        continue
                    db.execute("INSERT INTO jobs(id,company,role,portal,url,location,description,requirements_json,profile_score,initial_score,resume_score,status,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,'Resume Ready',?,?)",
                               (identifier, company, title, "Public job feed", item.get("url", ""), location, description, json.dumps(req, ensure_ascii=False), assessment["candidate_fit"], 0, 0, timestamp, timestamp))
                    row = dict(db.execute("SELECT * FROM jobs WHERE id=?", (identifier,)).fetchone())
                    payload = json.dumps({"job_id": identifier, "company": company, "role": title, "url": item.get("url", ""), "status": "Resume Ready"}, ensure_ascii=False)
                    db.execute("INSERT INTO sync_outbox(job_id,payload_json,state) VALUES(?,?,'pending')", (identifier, payload))
                    if config["auto_optimize"] and auto_ready:
                        today_count = db.execute("SELECT COUNT(*) FROM optimizer_runs WHERE automatic=1 AND substr(created_at,1,10)=?", (datetime.now(timezone.utc).date().isoformat(),)).fetchone()[0]
                        if today_count < int(config["max_optimizations_per_day"]):
                            from .documents import make_packet
                            from .scoring import score as score_resume
                            resume_facts = facts
                            resume_text = "\n".join(f"{x['label']}\n{x['value']}" for x in resume_facts)
                            result = score_resume(req, profile_text, resume_text)
                            packet = make_packet(dict(db.execute("SELECT * FROM jobs WHERE id=?", (identifier,)).fetchone()), req, result, resume_facts, profile)
                            db.execute("UPDATE jobs SET packet_path=?,resume_score=?,initial_score=?,updated_at=? WHERE id=?", (packet, result["resume_match"], result["resume_match"], timestamp, identifier))
                            from .resume_versions import record_version
                            record_version(db, identifier, packet, result["resume_match"], "feed-baseline", version_no=0)
                            sync_payload = {"job_id": identifier, "company": company, "role": title, "portal": "Public job feed", "url": item.get("url", ""), "location": location, "processed_date": timestamp[:10], "applied_date": None, "candidate_fit": result["candidate_fit"], "initial_ats": result["resume_match"], "final_ats": result["resume_match"], "status": "Resume Ready", "resume_link": packet, "last_response": "", "follow_up_date": None, "interview_ever": False, "notes": "", "sync_status": "pending"}
                            db.execute("UPDATE sync_outbox SET payload_json=?,state='pending',updated_at=? WHERE job_id=?", (json.dumps(sync_payload, ensure_ascii=False), timestamp, identifier))
                            optimization_id = uuid.uuid4().hex
                            db.execute("INSERT INTO optimizer_runs(id,job_id,status,automatic,best_score,created_at,updated_at) VALUES(?,?,'queued',1,?,?,?)", (optimization_id, identifier, result["resume_match"], timestamp, timestamp))
                            log.append(f"Queued automatic resume optimization for {company} - {title}.")
                        else:
                            log.append("Daily automatic optimization limit reached; remaining discovered jobs need review.")
                found += 1
                detail(f"Added to queue: {company} — {title} (candidate fit {assessment['candidate_fit']:.1f}%).")
        error = "; ".join(feed_errors)
        log.append(f"Scan summary: {stats['seen']} listings checked; {found} added; {stats['duplicate']} duplicates, {stats['title']} title, {stats['location']} location, {stats['experience']} experience, {stats['fit']} fit, and {stats['invalid_url']} invalid-URL skips.")
        log.append(f"Discovery finished. Added {found} new jobs.")
    except Exception as exc:
        error = str(exc); log.append(error)
    # A user may pause or edit preferences while a source request is running.
    # Preserve those changes instead of restoring the scan's old settings.
    latest_config = settings()
    latest_config["last_run"] = now(); latest_config["last_error"] = error
    save_settings(latest_config)
    with connect() as db:
        db.execute("UPDATE discovery_runs SET status=?,finished_at=?,found=?,logs_json=?,error=?,summary_counts_json=? WHERE id=?",
                   ("failed" if error else "completed", now(), found, json.dumps(log, ensure_ascii=False), error, json.dumps({**stats, "added": found, "source_errors": len(feed_errors)}), run_id))
    return {"id": run_id, "status": "failed" if error else "completed", "found": found, "logs": log, "error": error}
