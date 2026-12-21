from jobtracker.db import connect
from jobtracker.web import create_app


def questions(client):
    response = client.get("/api/answer-guide")
    assert response.status_code == 200
    return {q["id"]: q for q in response.json["questions"]}


def test_common_questions_work_without_codex_and_never_autoconfirm_profile(client):
    client.post("/api/profile", json={"notice_period": "90 days"})
    guide = questions(client)
    assert len(guide) >= 18
    assert guide["notice"]["suggestion"] == "90 days"
    assert guide["notice"]["state"] == "pending"
    assert guide["notice"]["answer"] == ""
    assert client.get("/api/answers").json == []
    assert client.post("/api/answer-guide/notice", json={"answer": "90 days"}).status_code == 400
    assert client.post("/api/answer-guide/notice", json={"answer": "90 days", "verified": "false"}).status_code == 400
    assert client.get("/api/answers").json == []


def test_confirmed_answer_updates_bank_and_survives_reopen(client):
    for answer in ("90 days", "60 days"):
        assert client.post("/api/answer-guide/notice", json={"answer": answer, "verified": True}).status_code == 200
    second = create_app(start_worker=False).test_client()
    notice = questions(second)["notice"]
    assert notice["answer"] == "60 days" and notice["state"] == "answered"
    answers = second.get("/api/answers").json
    assert len(answers) == 1 and answers[0]["verified"] == 1
    assert answers[0]["question"] == "What is your notice period?"
    second.delete(f"/api/answers/{answers[0]['id']}")
    assert questions(second)["notice"]["state"] == "pending"


def test_skip_and_revisit_survive_reopen_without_creating_answers(client):
    assert client.post("/api/answer-guide/compensation", json={"action": "skip"}).status_code == 200
    second = create_app(start_worker=False).test_client()
    assert questions(second)["compensation"]["state"] == "skipped"
    assert second.get("/api/answers").json == []
    assert second.post("/api/answer-guide/compensation", json={"action": "revisit"}).status_code == 200
    assert questions(second)["compensation"]["state"] == "pending"


def test_roles_add_questions_without_inventing_skill_answers(client):
    client.post("/api/discovery/settings", json={"job_titles": ["Data Engineer"], "action": "save"})
    guide = questions(client)
    assert {"skill-python", "skill-sql", "skill-etl", "skill-cloud"} <= set(guide)
    for key in ("skill-python", "skill-sql", "skill-etl", "skill-cloud"):
        assert guide[key]["answer"] == "" and guide[key]["suggestion"] == ""
    assert client.post("/api/answer-guide/made-up", json={"answer": "yes", "verified": True}).status_code == 404
    assert client.post("/api/answer-guide/notice", json={"answer": " ", "verified": True}).status_code == 400
    with connect() as db:
        assert db.execute("SELECT COUNT(*) FROM saved_answers").fetchone()[0] == 0
