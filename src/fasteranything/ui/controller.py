"""Non-blocking background controller wrapping all 18 canonical ApplicationService methods."""

from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from typing import Literal

from fasteranything.core.service import ApplicationService, Payload, ServiceReply

ServiceMethodName = Literal[
    "get_capabilities",
    "get_connection_status",
    "begin_login",
    "logout",
    "create_job",
    "start_job",
    "cancel_job",
    "subscribe_events",
    "list_jobs",
    "get_job",
    "get_comparison",
    "export_bundle",
    "analyze_project",
    "confirm_job_plan",
    "apply_candidate",
    "rollback_candidate",
    "resume_job",
    "clone_job",
]

CANONICAL_SERVICE_METHODS: frozenset[str] = frozenset(
    {
        # Base 12
        "get_capabilities",
        "get_connection_status",
        "begin_login",
        "logout",
        "create_job",
        "start_job",
        "cancel_job",
        "subscribe_events",
        "list_jobs",
        "get_job",
        "get_comparison",
        "export_bundle",
        # v1.2.0 Extended 6
        "analyze_project",
        "confirm_job_plan",
        "apply_candidate",
        "rollback_candidate",
        "resume_job",
        "clone_job",
    }
)


@dataclass(frozen=True)
class TaskOutcome:
    """Result envelope delivered asynchronously from the worker thread to the UI."""

    method: str
    reply: ServiceReply | None = None
    error: str | None = None


class AsyncServiceController:
    """Dispatches all 18 ApplicationService calls off the UI thread via a thread pool.

    Never accesses SQLite, user files, or ExecutionService directly.
    """

    def __init__(
        self,
        service: ApplicationService,
        *,
        max_workers: int = 2,
    ) -> None:
        if not isinstance(service, ApplicationService):
            raise TypeError("service must implement fasteranything.core.service.ApplicationService")
        self._service = service
        self._executor = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="fa-ui")

    def close(self) -> None:
        self._executor.shutdown(wait=True, cancel_futures=False)

    def _submit(
        self,
        method: ServiceMethodName,
        call: Callable[[], ServiceReply],
        on_done: Callable[[TaskOutcome], None] | None = None,
    ) -> Future[TaskOutcome]:
        def run() -> TaskOutcome:
            try:
                reply = call()
                return TaskOutcome(method=method, reply=reply)
            except Exception as exc:
                return TaskOutcome(method=method, error=f"{type(exc).__name__}: {exc}")

        future = self._executor.submit(run)
        if on_done is not None:
            future.add_done_callback(lambda fut: on_done(fut.result()))
        return future

    # --- Base 12 ApplicationService methods ---

    def get_capabilities(
        self, on_done: Callable[[TaskOutcome], None] | None = None
    ) -> Future[TaskOutcome]:
        return self._submit("get_capabilities", self._service.get_capabilities, on_done)

    def get_connection_status(
        self, on_done: Callable[[TaskOutcome], None] | None = None
    ) -> Future[TaskOutcome]:
        return self._submit("get_connection_status", self._service.get_connection_status, on_done)

    def begin_login(
        self, on_done: Callable[[TaskOutcome], None] | None = None
    ) -> Future[TaskOutcome]:
        return self._submit("begin_login", self._service.begin_login, on_done)

    def logout(
        self, on_done: Callable[[TaskOutcome], None] | None = None
    ) -> Future[TaskOutcome]:
        return self._submit("logout", self._service.logout, on_done)

    def create_job(
        self, spec: Payload, on_done: Callable[[TaskOutcome], None] | None = None
    ) -> Future[TaskOutcome]:
        return self._submit("create_job", lambda: self._service.create_job(spec), on_done)

    def start_job(
        self, job_id: str, on_done: Callable[[TaskOutcome], None] | None = None
    ) -> Future[TaskOutcome]:
        return self._submit("start_job", lambda: self._service.start_job(job_id), on_done)

    def cancel_job(
        self, job_id: str, on_done: Callable[[TaskOutcome], None] | None = None
    ) -> Future[TaskOutcome]:
        return self._submit("cancel_job", lambda: self._service.cancel_job(job_id), on_done)

    def subscribe_events(
        self,
        job_id: str,
        after_sequence: int = 0,
        on_done: Callable[[TaskOutcome], None] | None = None,
    ) -> Future[TaskOutcome]:
        return self._submit(
            "subscribe_events",
            lambda: self._service.subscribe_events(job_id, after_sequence=after_sequence),
            on_done,
        )

    def list_jobs(
        self, on_done: Callable[[TaskOutcome], None] | None = None
    ) -> Future[TaskOutcome]:
        return self._submit("list_jobs", self._service.list_jobs, on_done)

    def get_job(
        self, job_id: str, on_done: Callable[[TaskOutcome], None] | None = None
    ) -> Future[TaskOutcome]:
        return self._submit("get_job", lambda: self._service.get_job(job_id), on_done)

    def get_comparison(
        self, job_id: str, on_done: Callable[[TaskOutcome], None] | None = None
    ) -> Future[TaskOutcome]:
        return self._submit("get_comparison", lambda: self._service.get_comparison(job_id), on_done)

    def export_bundle(
        self,
        job_id: str,
        *,
        format: str = "json",
        on_done: Callable[[TaskOutcome], None] | None = None,
    ) -> Future[TaskOutcome]:
        return self._submit(
            "export_bundle",
            lambda: self._service.export_bundle(job_id, format=format),
            on_done,
        )

    # --- v1.2.0 Extended 6 ApplicationService methods ---

    def analyze_project(
        self, spec: Payload, on_done: Callable[[TaskOutcome], None] | None = None
    ) -> Future[TaskOutcome]:
        return self._submit(
            "analyze_project", lambda: self._service.analyze_project(spec), on_done
        )

    def confirm_job_plan(
        self,
        job_id: str,
        selected_targets: list[str],
        language_overrides: dict[str, str],
        policy: Payload,
        on_done: Callable[[TaskOutcome], None] | None = None,
    ) -> Future[TaskOutcome]:
        return self._submit(
            "confirm_job_plan",
            lambda: self._service.confirm_job_plan(
                job_id, selected_targets, language_overrides, policy
            ),
            on_done,
        )

    def apply_candidate(
        self,
        job_id: str,
        candidate_id: str,
        *,
        dry_run: bool = False,
        on_done: Callable[[TaskOutcome], None] | None = None,
    ) -> Future[TaskOutcome]:
        return self._submit(
            "apply_candidate",
            lambda: self._service.apply_candidate(job_id, candidate_id, dry_run=dry_run),
            on_done,
        )

    def rollback_candidate(
        self,
        job_id: str,
        apply_record_id: str,
        on_done: Callable[[TaskOutcome], None] | None = None,
    ) -> Future[TaskOutcome]:
        return self._submit(
            "rollback_candidate",
            lambda: self._service.rollback_candidate(job_id, apply_record_id),
            on_done,
        )

    def resume_job(
        self, job_id: str, on_done: Callable[[TaskOutcome], None] | None = None
    ) -> Future[TaskOutcome]:
        return self._submit("resume_job", lambda: self._service.resume_job(job_id), on_done)

    def clone_job(
        self,
        job_id: str,
        overrides: Payload,
        on_done: Callable[[TaskOutcome], None] | None = None,
    ) -> Future[TaskOutcome]:
        return self._submit(
            "clone_job", lambda: self._service.clone_job(job_id, overrides), on_done
        )
