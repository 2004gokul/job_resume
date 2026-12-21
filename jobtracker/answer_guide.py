"""Common screening questions, asked individually without inventing answers."""
import json
import re
import uuid

from flask import Blueprint, jsonify, request

from .db import connect
from .tracker import now

bp = Blueprint("answer_guide", __name__, url_prefix="/api/answer-guide")


def question(key, text, category, hint, profile_key=""):
    return {"id": key, "question": text, "category": category, "hint": hint, "profile_key": profile_key}


COMMON = [
    question("notice", "What is your notice period?", "availability", "For example: 90 days. Include whether it is negotiable only if true.", "notice_period"),
    question("location", "What is your current location?", "general", "Enter your current city and country.", "location"),
    question("relocation", "Are you willing to relocate?", "availability", "Specify the cities or countries you would consider.", "relocation"),
    question("compensation", "What is your expected compensation?", "salary", "Include currency, annual/monthly basis, and whether the figure is negotiable.", "compensation_expectation"),
    question("authorization", "In which countries are you authorized to work, and under what conditions?", "eligibility", "Give the exact country and any restrictions; do not assume this applies everywhere.", "work_authorization"),
    question("sponsorship", "For your target work country, do you require employer visa sponsorship now or in the future?", "eligibility", "Name the country and distinguish current and future sponsorship needs."),
    question("experience", "How many years of professional work experience do you have?", "experience", "Use an accurate number and separate internships if needed. Do not round up."),
    question("start", "What is your earliest available start date?", "availability", "Use a date or explain how your notice period affects availability."),
    question("work-mode", "Which work arrangements are you open to?", "availability", "For example: remote, hybrid, or office; include any location restrictions."),
    question("employment", "What is your current employment status?", "general", "For example: employed full time, serving notice, or available."),
    question("education", "What is your highest completed qualification?", "experience", "Include qualification, institution, and completion year only if accurate."),
    question("certifications", "Which professional certifications do you currently hold?", "experience", "List valid certifications and expiry dates where relevant, or answer None."),
    question("portfolio", "Which professional profile or portfolio links would you like to share?", "general", "Add your LinkedIn, GitHub, or portfolio URLs. Share only public links you own."),
    question("shifts", "Are you available for shifts, weekends, or on-call duties?", "availability", "Describe what you can accept and any restrictions."),
    question("travel", "Are you willing to travel for work?", "availability", "Specify frequency or percentage if known, or say no."),
    question("languages", "Which languages can you use professionally?", "general", "State your actual proficiency for each language."),
    question("reason", "Why are you looking for a new role?", "general", "Give a short, truthful explanation without confidential employer information."),
    question("target", "What type of role are you looking for?", "general", "Describe the work you want to do and the skills you want to use."),
]


def catalog(db):
    questions = list(COMMON)
    row = db.execute("SELECT value_json FROM app_settings WHERE key='discovery'").fetchone()
    roles = " ".join(json.loads(row[0]).get("job_titles", [])) if row else ""
    for key, skill, pattern in [("python", "Python", r"python|data|backend"), ("sql", "SQL", r"data|database|etl"), ("etl", "ETL/data pipelines", r"data|etl"), ("cloud", "cloud platforms", r"cloud|azure|aws|data")]:
        if re.search(pattern, roles, re.I):
            questions.append(question(f"skill-{key}", f"What professional experience do you have with {skill}?", "experience", "Describe verified hands-on work and actual duration. If you have none, say so."))
    return questions


def normalize(text):
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


@bp.get("")
def guide():
    with connect() as db:
        questions = catalog(db)
        answers = {r["normalized_question"]: dict(r) for r in db.execute("SELECT * FROM saved_answers")}
        progress = {r["question_id"]: r["state"] for r in db.execute("SELECT * FROM answer_guide_progress")}
        row = db.execute("SELECT value_json FROM app_settings WHERE key='career_profile'").fetchone()
        profile = json.loads(row[0]) if row else {}
    output = []
    for q in questions:
        answer = answers.get(normalize(q["question"]))
        state = "answered" if answer and answer["verified"] else ("skipped" if progress.get(q["id"]) == "skipped" else "pending")
        output.append({**q, "state": state, "answer": answer["answer"] if answer else "", "suggestion": profile.get(q["profile_key"], "") if not answer else ""})
    return jsonify(questions=output, total=len(output), answered=sum(q["state"] == "answered" for q in output), skipped=sum(q["state"] == "skipped" for q in output))


@bp.post("/<question_id>")
def update(question_id):
    body = request.get_json(silent=True) or {}
    action = body.get("action", "save")
    with connect() as db:
        q = next((q for q in catalog(db) if q["id"] == question_id), None)
        if not q:
            return jsonify(error="This question is not in the current guide."), 404
        timestamp = now()
        if action == "save":
            answer = body.get("answer")
            if not isinstance(answer, str) or not answer.strip() or len(answer) > 4000:
                return jsonify(error="Enter an answer of 1–4000 characters, or skip this question."), 400
            if body.get("verified") is not True:
                return jsonify(error="Confirm this answer is accurate before saving it for reuse."), 400
            db.execute("INSERT INTO saved_answers(id,question,normalized_question,answer,category,verified,source_fact_ids_json,created_at,updated_at) VALUES(?,?,?,?,?,1,'[]',?,?) ON CONFLICT(normalized_question) DO UPDATE SET answer=excluded.answer,verified=1,source_fact_ids_json='[]',updated_at=excluded.updated_at", (uuid.uuid4().hex, q["question"], normalize(q["question"]), answer.strip(), q["category"], timestamp, timestamp))
            state = "answered"
        elif action in {"skip", "revisit"}:
            state = "skipped" if action == "skip" else "pending"
        else:
            return jsonify(error="Choose save, skip, or revisit."), 400
        db.execute("INSERT INTO answer_guide_progress(question_id,state,updated_at) VALUES(?,?,?) ON CONFLICT(question_id) DO UPDATE SET state=excluded.state,updated_at=excluded.updated_at", (question_id, state, timestamp))
    return jsonify(saved=action == "save", state=state)
