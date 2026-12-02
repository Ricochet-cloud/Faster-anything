"""Application boundary and an in-memory UI development fixture."""
from copy import deepcopy
from dataclasses import dataclass, field
from hashlib import sha256
from typing import Protocol, TypedDict, runtime_checkable
from uuid import uuid4

from pydantic import JsonValue

from fasteranything.contracts.models import (
    FileDigest, LanguageRecommendationReport, ProjectManifest, SourceSnapshot,
)

type Payload = dict[str, JsonValue]


class ServiceReply(TypedDict):
    fixture: bool
    data: Payload


@runtime_checkable
class ApplicationService(Protocol):
    def get_capabilities(self) -> ServiceReply: ...
    def get_connection_status(self) -> ServiceReply: ...
    def begin_login(self) -> ServiceReply: ...
    def logout(self) -> ServiceReply: ...
    def create_job(self, spec: Payload) -> ServiceReply: ...
    def start_job(self, job_id: str) -> ServiceReply: ...
    def cancel_job(self, job_id: str) -> ServiceReply: ...
    def subscribe_events(self, job_id: str, after_sequence: int = 0) -> ServiceReply: ...
    def list_jobs(self) -> ServiceReply: ...
    def get_job(self, job_id: str) -> ServiceReply: ...
    def get_comparison(self, job_id: str) -> ServiceReply: ...
    def export_bundle(self, job_id: str, format: str = "json") -> ServiceReply: ...
    def analyze_project(self, spec: Payload) -> ServiceReply: ...
    def confirm_job_plan(self, job_id: str, selected_targets: list[str],
                         language_overrides: dict[str, str], policy: Payload) -> ServiceReply: ...
    def apply_candidate(self, job_id: str, candidate_id: str, dry_run: bool = False) -> ServiceReply: ...
    def rollback_candidate(self, job_id: str, apply_record_id: str) -> ServiceReply: ...
    def resume_job(self, job_id: str) -> ServiceReply: ...
    def clone_job(self, job_id: str, overrides: Payload) -> ServiceReply: ...


@dataclass
class _Job:
    job_id: str
    spec: Payload
    state: str = "CREATED"
    plan: Payload = field(default_factory=dict)
    events: list[Payload] = field(default_factory=list)
    applied: set[str] = field(default_factory=set)

    def snapshot(self) -> Payload:
        return {"job_id": self.job_id, "spec": self.spec, "state": self.state, "plan": self.plan}


def _reply(**fields: JsonValue) -> ServiceReply:
    return {"fixture": True, "data": deepcopy(fields)}


class FixtureApplicationService:
    """Simulate UI interactions in memory. Event sequences start at one."""

    def __init__(self) -> None:
        self._connected = False
        self._jobs: dict[str, _Job] = {}

    def get_capabilities(self) -> ServiceReply:
        return _reply(modules={name: "FIXTURE_ONLY" for name in ("static", "dynamic", "benchmarks")},
                      optimization_modes={"HYBRID_FUNCTION": "FIXTURE_ONLY", "WHOLE_PROJECT": "UNSUPPORTED"})

    def get_connection_status(self) -> ServiceReply:
        return _reply(connected=self._connected, provider="fixture")

    def begin_login(self) -> ServiceReply:
        self._connected = True
        return self.get_connection_status()

    def logout(self) -> ServiceReply:
        self._connected = False
        return self.get_connection_status()

    def _transition(self, job_id: str, state: str) -> ServiceReply:
        job = self._jobs[job_id]
        job.state = state
        job.events.append({"sequence": len(job.events) + 1, "state": state, "fixture": True})
        return self.get_job(job_id)

    def create_job(self, spec: Payload) -> ServiceReply:
        job_id = f"fixture-{uuid4().hex}"
        self._jobs[job_id] = _Job(job_id, deepcopy(spec))
        return self._transition(job_id, "CREATED")

    def start_job(self, job_id: str) -> ServiceReply:
        return self._transition(job_id, "STARTED")

    def cancel_job(self, job_id: str) -> ServiceReply:
        return self._transition(job_id, "CANCELLED")

    def subscribe_events(self, job_id: str, after_sequence: int = 0) -> ServiceReply:
        if after_sequence < 0:
            raise ValueError("after_sequence must be nonnegative")
        return _reply(events=list(self._jobs[job_id].events[after_sequence:]))

    def list_jobs(self) -> ServiceReply:
        return _reply(jobs=[job.snapshot() for job in self._jobs.values()])

    def get_job(self, job_id: str) -> ServiceReply:
        return _reply(**self._jobs[job_id].snapshot())

    def get_comparison(self, job_id: str) -> ServiceReply:
        return _reply(job_id=self._jobs[job_id].job_id, candidates=[], samples=[], outcome=None)

    def export_bundle(self, job_id: str, format: str = "json") -> ServiceReply:
        return _reply(job=self._jobs[job_id].snapshot(), format=format, artifacts=[])

    def analyze_project(self, spec: Payload) -> ServiceReply:
        entrypoint = spec.get("entrypoint", "main.py")
        job_id = spec.get("job_id", "fixture-preview")
        if not isinstance(entrypoint, str) or not isinstance(job_id, str):
            raise ValueError("entrypoint and job_id must be text")
        # This synthetic source belongs to the preview. No user project is read.
        source = FileDigest(path=entrypoint, sha256=sha256(b"def example(): return 1\n").hexdigest())
        manifest = ProjectManifest(project_id="fixture-project", entrypoint=entrypoint,
                                   snapshot=SourceSnapshot(files=[source]))
        report = LanguageRecommendationReport(
            job_id=job_id, recommendations={"example": ["rust"]},
            rationale={"example": "UI fixture for a synthetic function"},
        )
        return _reply(project_manifest=manifest.model_dump(mode="json"),
                      language_recommendation_report=report.model_dump(mode="json"))

    def confirm_job_plan(self, job_id: str, selected_targets: list[str],
                         language_overrides: dict[str, str], policy: Payload) -> ServiceReply:
        job = self._jobs[job_id]
        job.plan = {"selected_targets": list(selected_targets), "language_overrides": dict(language_overrides),
                    "policy": deepcopy(policy)}
        return self._transition(job_id, "PLAN_CONFIRMED")

    def apply_candidate(self, job_id: str, candidate_id: str, dry_run: bool = False) -> ServiceReply:
        job = self._jobs[job_id]
        record = None if dry_run else f"fixture-apply-{uuid4().hex}"
        if record:
            job.applied.add(record)
        return _reply(job_id=job_id, candidate_id=candidate_id, dry_run=dry_run,
                      apply_record_id=record, changed_files=[])

    def rollback_candidate(self, job_id: str, apply_record_id: str) -> ServiceReply:
        self._jobs[job_id].applied.remove(apply_record_id)
        return _reply(job_id=job_id, apply_record_id=apply_record_id, changed_files=[])

    def resume_job(self, job_id: str) -> ServiceReply:
        return self._transition(job_id, "RESUMED")

    def clone_job(self, job_id: str, overrides: Payload) -> ServiceReply:
        return self.create_job({**self._jobs[job_id].spec, **overrides})
