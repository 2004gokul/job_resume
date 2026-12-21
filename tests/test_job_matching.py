import pytest

from jobtracker.job_matching import matches_role, required_experience
from jobtracker import discovery
from jobtracker.db import connect


@pytest.mark.parametrize("title", ["Intermediate Backend Engineer", "Senior Backend Product Engineer", "BackendEngineer, Source Code: Repository Services", "Backend Developer"])
def test_backend_role_equivalents_are_not_exact_title_only(title):
    assert matches_role(title, ["Backend Developer"])


@pytest.mark.parametrize("title,description", [
    ("Platform Engineer", "Build cloud infrastructure and Python services."),
    ("DevOps Engineer", "Maintain Linux and cloud infrastructure."),
    ("Site Reliability Engineer", "Improve software development and Kubernetes services."),
    ("Database Administrator", "Maintain SQL databases."),
    ("QA Automation Engineer", "Build automated testing tools."),
    ("Full-stack Developer", "Develop TypeScript applications."),
    ("AI Engineer", "Build LLM agents with LangChain."),
    ("IT Support Specialist", "Support enterprise operating systems."),
    ("Network Engineer", "Maintain enterprise networks."),
])
def test_related_it_roles_can_pass_the_role_stage(title, description):
    assert matches_role(title, ["Data Engineer"], description, related=True)
    assert not matches_role(title, ["Data Engineer"], description, related=False)


@pytest.mark.parametrize("title,description", [
    ("Civil Engineer", "Python modeling and construction."),
    ("Mechanical Engineer", "Python mechanical systems."),
    ("AI Creative Engineer (Social Media)", "Marketing and generated content."),
    ("Finance Manager", "Financial reporting using software."),
    ("Marketing Manager", "Marketing software products."),
    ("Manager, Software Engineering", "Lead software development teams."),
])
def test_unrelated_or_management_titles_do_not_pass_by_substring(title, description):
    assert not matches_role(title, ["Software Engineer"], description, related=True)


def test_experience_does_not_merge_company_history_and_candidate_requirements():
    text = "For over 25 years, our company has built products.\nRequirements:\n7+ years of software development experience.\n1 year of SQL experience."
    ranges = required_experience(text)
    assert [(item["min"], item["max"]) for item in ranges] == [(7, 7), (1, 1)]


def test_preferred_experience_is_not_a_hard_eligibility_requirement():
    text = "Required:\n1-2 years of Python experience.\nPreferred:\n5 years of cloud experience.\nBenefits:\nOur company has 20 years of experience."
    assert [(x["min"], x["max"]) for x in required_experience(text)] == [(1, 2)]


@pytest.mark.parametrize("text,expected", [
    ("Requires 5 years experience with SQL.", [(5, 5)]),
    ("At least 3 or more years of professional experience.", [(3, 3)]),
    ("Experience: 1.5 years in software development.", [(1.5, 1.5)]),
    ("2 years old. We offer 5 years of service awards.", []),
])
def test_experience_context_and_decimal_years(text, expected):
    assert [(x["min"], x["max"]) for x in required_experience(text)] == expected


def test_related_matching_keeps_experience_and_fit_gates(client):
    config = discovery.settings()
    config.update(feed_urls=["https://example.com/feed.xml"], job_titles=["Data Engineer"], related_roles=True,
                  experience_min=1, experience_max=2, minimum_fit=50, auto_optimize=False)
    discovery.save_settings(config)
    with connect() as db:
        db.execute("INSERT INTO profile_facts(id,category,label,value,verified) VALUES('source','skills','Python','Python SQL backend software development pipelines',1)")
    posts = [
        {"title": "Backend Engineer", "url": "https://example.com/one", "description": "Required:\nPython\n1-2 years of software development experience.\nOur company has served customers for 25 years."},
        {"title": "Platform Engineer", "url": "https://example.com/two", "description": "Required:\nPython\n5 years of software development experience."},
        {"title": "DevOps Engineer", "url": "https://example.com/three", "description": "Required:\nKubernetes\nTerraform\n1-2 years of professional experience."},
        {"title": "Marketing Manager", "url": "https://example.com/four", "description": "Marketing management."},
    ]
    result = discovery.run_once(lambda _: posts)
    assert result["status"] == "completed"
    with connect() as db:
        summary = __import__("json").loads(db.execute("SELECT summary_counts_json FROM discovery_runs WHERE id=?", (result["id"],)).fetchone()[0])
    assert summary["title"] == 1
    assert summary["experience"] == 1
    assert summary["fit"] >= 1
    assert summary["seen"] == 4
    assert discovery.settings()["experience_max"] == 2
    assert discovery.settings()["minimum_fit"] == 50


def test_related_setting_is_saved_and_validated(client):
    assert client.post("/api/discovery/settings", json={"action": "save", "related_roles": False}).status_code == 200
    assert discovery.settings()["related_roles"] is False
    assert client.post("/api/discovery/settings", json={"action": "save", "related_roles": "yes"}).status_code == 400
    assert discovery.settings()["related_roles"] is False


def test_empty_role_list_in_related_mode_still_excludes_unrelated_work():
    assert matches_role("Platform Engineer", [], "Python cloud infrastructure", related=True)
    assert not matches_role("Marketing Manager", [], "Marketing management", related=True)
