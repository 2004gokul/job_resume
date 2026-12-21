"""Explicit local dashboard origins shared by CORS and companion pairing."""
import os


def dashboard_origins():
    origins = [f"http://{host}:{port}" for host in ("127.0.0.1", "localhost") for port in (3000, 3001)]
    configured = os.environ.get("JOB_TRACKER_UI_ORIGIN", "").strip()
    if configured:
        origins.append(configured)
    return list(dict.fromkeys(origins))
