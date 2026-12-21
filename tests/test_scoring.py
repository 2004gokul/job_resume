from jobtracker.scoring import contains_term, score, extract_requirements


def test_aliases_are_supported_and_false_matches_are_rejected():
    assert contains_term("Built pipelines with Azure Data Factory", "ADF")
    assert contains_term("Structured Query Language", "SQL")
    assert not contains_term("NoSQL database experience", "SQL")
    assert not contains_term("JavaScript web development", "Java")


def test_scoring_separates_profile_from_resume_and_reports_mandatory_gaps():
    requirements = {"mandatory": ["Python", "AWS"], "preferred": [], "responsibilities": [], "qualifications": [], "keywords": []}
    result = score(requirements, "Python, AWS", "Python")
    assert result["candidate_fit"] == 100.0
    assert result["resume_match"] == 50.0
    assert result["mandatory_gaps"] == []
    assert "Formatting unavailable" not in result["estimate_notice"]


def test_requirement_extraction_finds_required_technical_terms():
    result = extract_requirements("Required qualifications:\n- Python and SQL\nPreferred: Airflow")
    assert "python" in result["mandatory"]
    assert "sql" in result["mandatory"]
    assert "airflow" in result["preferred"]


def test_candidate_fit_accepts_related_technical_duties_without_exact_sentence():
    requirements = {"mandatory": ["Python", "SQL"], "responsibilities": ["Develop reliable pipelines with Python and SQL"], "keywords": []}
    result = score(requirements, "Built Python SQL pipelines for observability.", "Python SQL")
    assert result["candidate_fit"] == 100
    assert result["details"]["relevant_experience"]["profile_topic_matches"] == requirements["responsibilities"]
    # Topic overlap does not fabricate resume coverage or rewrite source facts.
    assert result["resume_match"] < result["candidate_fit"]


def test_related_duties_do_not_override_missing_tools_years_or_leadership():
    for duty in ["Build pipelines using Python and Kubernetes", "Lead a team using Python and SQL", "5 years building Python and SQL systems"]:
        result = score({"responsibilities": [duty]}, "Python SQL pipelines", "")
        assert result["candidate_fit"] == 0


def test_required_bullets_do_not_duplicate_whole_sentences_and_skills():
    requirements = extract_requirements("Requirements:\nProfessional experience developing Python and SQL applications")
    assert requirements["mandatory"] == ["python", "sql"]
    constrained = extract_requirements("Requirements:\n5 years of SQL experience and work authorization required")
    assert any("5 years" in item for item in constrained["mandatory"])
