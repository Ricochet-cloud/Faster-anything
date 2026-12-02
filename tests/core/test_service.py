import pytest

from fasteranything.contracts.models import LanguageRecommendationReport, ProjectManifest
from fasteranything.core.service import ApplicationService, FixtureApplicationService


def test_analysis_fixture_matches_ui_contracts():
    fixture = FixtureApplicationService()
    job = fixture.create_job({"entrypoint": "pkg/cli.py"})["data"]["job_id"]
    reply = fixture.analyze_project({"job_id": job, "entrypoint": "pkg/cli.py"})
    assert reply["fixture"] is True
    data = reply["data"]
    manifest = ProjectManifest.model_validate(data["project_manifest"])
    report = LanguageRecommendationReport.model_validate(data["language_recommendation_report"])
    assert manifest.entrypoint == "pkg/cli.py"
    assert manifest.entrypoint in {item.path for item in manifest.snapshot.files}
    assert report.job_id == job


def test_fixture_ui_flow():
    fixture = FixtureApplicationService()
    assert isinstance(fixture, ApplicationService)

    def read(result):
        assert result["fixture"] is True
        return result["data"]

    assert set(read(fixture.get_capabilities())["modules"].values()) == {"FIXTURE_ONLY"}
    assert read(fixture.get_connection_status())["connected"] is False
    assert read(fixture.begin_login())["connected"] is True
    read(fixture.analyze_project({"entrypoint": "main.py"}))
    assert read(fixture.list_jobs()) == {"jobs": []}
    job = read(fixture.create_job({"entrypoint": "main.py"}))["job_id"]
    read(fixture.confirm_job_plan(job, ["sum_half_floor"], {"sum_half_floor": "rust"}, {}))
    read(fixture.start_job(job))
    read(fixture.cancel_job(job))
    read(fixture.resume_job(job))
    assert read(fixture.get_job(job))["state"] == "RESUMED"
    events = read(fixture.subscribe_events(job, after_sequence=3))["events"]
    assert [event["sequence"] for event in events] == [4, 5]
    assert all(event["fixture"] for event in events)
    assert read(fixture.get_comparison(job))["outcome"] is None
    assert read(fixture.apply_candidate(job, "candidate", dry_run=True))["apply_record_id"] is None
    record = read(fixture.apply_candidate(job, "candidate"))["apply_record_id"]
    read(fixture.rollback_candidate(job, record))
    with pytest.raises(KeyError):
        fixture.rollback_candidate(job, record)
    assert read(fixture.export_bundle(job))["artifacts"] == []
    copy = read(fixture.clone_job(job, {"entrypoint": "other.py"}))
    assert job != copy["job_id"]
    assert read(fixture.get_job(job))["spec"]["entrypoint"] == "main.py"
    assert read(fixture.logout())["connected"] is False
