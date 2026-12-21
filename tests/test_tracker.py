from jobtracker.tracker import job_id, date_only, event_type


def test_job_keys_normalize_tracking_urls_and_fall_back_to_description():
    assert job_id("A", "B", "https://www.example.com/jobs/123/?utm_source=x") == job_id("A", "B", "https://example.com/jobs/123")
    assert job_id("A", "B", "", description="  Python  engineer ") == job_id("Different", "Role", "", description="python engineer")


def test_email_classification_and_dates():
    assert event_type("Interview invitation", "Please choose a time") == "interview"
    assert date_only("Mon, 08 Dec 2026 10:30:00 +0000") == "2026-12-08"
    assert date_only("2026-12-08T10:30:00Z") == "2026-12-08"
