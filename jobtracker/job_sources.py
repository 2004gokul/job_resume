"""Fetch accessible public job pages without bypassing access controls."""
import ipaddress
import re
import socket
from html.parser import HTMLParser
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


def validate_public_url(url):
    try: parts = urlsplit(str(url or ""))
    except ValueError: return False
    if parts.scheme.lower() not in ("http", "https") or not parts.hostname or parts.username or parts.password:
        return False
    try: port = parts.port
    except ValueError: return False
    if port and port not in (80, 443): return False
    host = parts.hostname.lower()
    if host == "localhost" or host.endswith((".local", ".internal", ".localhost")): return False
    try: addresses = {ipaddress.ip_address(host)}
    except ValueError:
        try: addresses = {ipaddress.ip_address(row[4][0]) for row in socket.getaddrinfo(host, port or (443 if parts.scheme.lower() == "https" else 80), type=socket.SOCK_STREAM)}
        except OSError: return False
    return bool(addresses) and all(x.is_global for x in addresses)


class _SafeRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not validate_public_url(newurl):
            raise URLError("Redirect target is not a public HTTP(S) destination.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class _TextExtractor(HTMLParser):
    blocked = {"script", "style", "noscript", "svg", "iframe", "form", "nav", "footer"}
    def __init__(self):
        super().__init__(convert_charrefs=True); self.depth = 0; self.parts = []
    def handle_starttag(self, tag, attrs):
        if tag.lower() in self.blocked: self.depth += 1
        elif not self.depth and tag.lower() in ("p", "br", "li", "h1", "h2", "h3", "h4", "section", "article"): self.parts.append("\n")
    def handle_endtag(self, tag):
        if tag.lower() in self.blocked and self.depth: self.depth -= 1
        elif not self.depth and tag.lower() in ("p", "li", "h1", "h2", "h3", "h4", "section", "article"): self.parts.append("\n")
    def handle_data(self, data):
        if not self.depth: self.parts.append(data)


def fetch_job_description(url, timeout=12, max_bytes=3_000_000):
    if not validate_public_url(url):
        raise ValueError("Use a public HTTP or HTTPS job URL. Private and local hosts are blocked.")
    opener = build_opener(_SafeRedirect())
    request = Request(url, headers={"User-Agent": "CareerDesk/1.0 (user-requested public job page)", "Accept": "text/html,text/plain"})
    try:
        with opener.open(request, timeout=timeout) as response:
            content_type = response.headers.get("Content-Type", "").lower()
            if not any(x in content_type for x in ("text/html", "text/plain", "application/xhtml")):
                raise ValueError("The job URL did not return a readable HTML or text page.")
            data = response.read(max_bytes + 1)
    except HTTPError as exc:
        raise ValueError(f"The job page returned HTTP {exc.code}. Paste the description if you can access it in your browser.") from exc
    except URLError as exc:
        raise ValueError(f"The page could not be fetched: {exc.reason}. Paste the description if you can access it in your browser.") from exc
    if len(data) > max_bytes: raise ValueError("The page exceeds the 3 MB text-import limit.")
    decoded = data.decode("utf-8", errors="replace")
    if "text/plain" in content_type: text = decoded
    else:
        parser = _TextExtractor(); parser.feed(decoded); parser.close()
        text = "\n".join(re.sub(r"\s+", " ", line).strip() for line in "".join(parser.parts).splitlines() if line.strip())
    if len(text.strip()) < 120:
        raise ValueError("This page has too little readable job text. It may be protected or dynamically rendered; paste the description instead.")
    return text.strip()
