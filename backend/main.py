"""FastAPI entry point for the local Docker backend.

The current application workflows remain in the tested Flask service and are
mounted as a WSGI compatibility layer while the browser UI moves to Next.js.
The Flask app starts the durable SQLite-backed discovery/optimization worker.
"""
import os
from contextlib import asynccontextmanager

from a2wsgi import WSGIMiddleware
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from jobtracker.web import create_app, _start_worker
from jobtracker.local_config import dashboard_origins


ui_origin = os.environ.get("JOB_TRACKER_UI_ORIGIN", "http://127.0.0.1:3000")
legacy_app = create_app(start_worker=False)


@asynccontextmanager
async def lifespan(_app):
    if os.environ.get("JOB_TRACKER_ENABLE_WORKER", "true").strip().lower() not in {"0", "false", "no", "off"}:
        _start_worker()
    yield


app = FastAPI(title="Local Job Agent API", version="1.0.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=dashboard_origins(),
    allow_credentials=False,
    allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type"],
)


@app.get("/healthz")
def healthz():
    return {"status": "ok", "service": "job-agent-api"}


# Keep the proven resume, tracker, discovery, and optimization endpoints
# available under a stable prefix during this UI migration.
app.mount("/legacy", WSGIMiddleware(legacy_app))
