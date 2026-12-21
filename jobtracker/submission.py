"""Authorized application submission boundary.

This workspace intentionally ships with no job-board submission adapters. Add an
adapter only when the source explicitly authorizes candidate-side submission.
Never use browser automation as a fallback.
"""

ADAPTERS = {}


def capabilities():
    adapters = sorted(ADAPTERS)
    return {
        "auto_submit_available": bool(adapters),
        "adapters": adapters,
        "message": ("Authorized submission integrations: " + ", ".join(adapters) + ".") if adapters else
                   "No authorized job-board submission integration is configured. Open the employer page to submit manually.",
    }


def submit(job, resume_version, approved_answers):
    adapter = ADAPTERS.get((job.get("portal") or "").strip().lower())
    if not adapter:
        return {"state": "handoff", "reason": "No authorized submission integration exists for this source."}
    prepared = adapter.prepare(job, resume_version, approved_answers)
    if not isinstance(prepared, dict):
        return {"state": "paused", "reason": "The authorized integration returned an invalid preflight result."}
    if prepared.get("captcha") or prepared.get("mfa") or prepared.get("validation_error"):
        return {"state": "paused", "reason": prepared.get("reason", "A verification or form error needs your attention.")}
    if not prepared.get("all_required_answers_approved"):
        return {"state": "needs_user", "reason": prepared.get("reason", "One or more required answers need your review.")}
    # `prepare` must not submit; submit is called only after all preflight gates pass.
    return adapter.submit(job, resume_version, approved_answers, prepared)
