"""Tests for UI architecture boundaries, non-blocking async controller, and design tokens."""

from __future__ import annotations

import ast
import subprocess
import sys
import threading
from pathlib import Path

from fasteranything.core.service import FixtureApplicationService, ServiceReply
from fasteranything.ui import (
    CANONICAL_SERVICE_METHODS,
    AsyncServiceController,
    load_design_tokens,
    load_stylesheet,
)

UI_SRC_DIR = Path(__file__).resolve().parents[2] / "src" / "fasteranything" / "ui"


def test_import_ui_does_not_auto_launch_qt_or_service() -> None:
    script = (
        "import sys\n"
        "import fasteranything.ui as ui\n"
        "assert 'PySide6.QtWidgets' not in sys.modules\n"
        "assert callable(ui.launch_gui)\n"
        "assert len(ui.CANONICAL_SERVICE_METHODS) == 18\n"
    )
    proc = subprocess.run([sys.executable, "-I", "-c", script], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr


def test_ui_package_forbids_direct_db_execution_service_and_subprocess() -> None:
    forbidden_roots = {"sqlite3", "subprocess"}
    forbidden_paths = {"fasteranything.execution", "fasteranything.execution.service"}

    for py_file in sorted(UI_SRC_DIR.glob("*.py")):
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert alias.name.split(".")[0] not in forbidden_roots, f"{py_file}: {alias.name}"
                    assert alias.name not in forbidden_paths, f"{py_file}: {alias.name}"
            elif isinstance(node, ast.ImportFrom) and node.module:
                assert node.module.split(".")[0] not in forbidden_roots, f"{py_file}: {node.module}"
                assert node.module not in forbidden_paths, f"{py_file}: {node.module}"


def test_async_controller_runs_all_18_canonical_methods_off_ui_thread() -> None:
    main_tid = threading.get_ident()
    observed_threads: dict[str, int] = {}

    class ThreadRecordingFixtureService(FixtureApplicationService):
        def _record(self, name: str, reply: ServiceReply) -> ServiceReply:
            observed_threads[name] = threading.get_ident()
            return reply

        def get_capabilities(self) -> ServiceReply:
            return self._record("get_capabilities", super().get_capabilities())

        def get_connection_status(self) -> ServiceReply:
            return self._record("get_connection_status", super().get_connection_status())

        def begin_login(self) -> ServiceReply:
            return self._record("begin_login", super().begin_login())

        def logout(self) -> ServiceReply:
            return self._record("logout", super().logout())

        def create_job(self, spec):
            return self._record("create_job", super().create_job(spec))

        def start_job(self, job_id: str) -> ServiceReply:
            return self._record("start_job", super().start_job(job_id))

        def cancel_job(self, job_id: str) -> ServiceReply:
            return self._record("cancel_job", super().cancel_job(job_id))

        def subscribe_events(self, job_id: str, after_sequence: int = 0) -> ServiceReply:
            return self._record("subscribe_events", super().subscribe_events(job_id, after_sequence))

        def list_jobs(self) -> ServiceReply:
            return self._record("list_jobs", super().list_jobs())

        def get_job(self, job_id: str) -> ServiceReply:
            return self._record("get_job", super().get_job(job_id))

        def get_comparison(self, job_id: str) -> ServiceReply:
            return self._record("get_comparison", super().get_comparison(job_id))

        def export_bundle(self, job_id: str, format: str = "json") -> ServiceReply:
            return self._record("export_bundle", super().export_bundle(job_id, format))

        def analyze_project(self, spec):
            return self._record("analyze_project", super().analyze_project(spec))

        def confirm_job_plan(self, job_id, selected_targets, language_overrides, policy):
            return self._record(
                "confirm_job_plan",
                super().confirm_job_plan(job_id, selected_targets, language_overrides, policy),
            )

        def apply_candidate(self, job_id: str, candidate_id: str, dry_run: bool = False):
            return self._record(
                "apply_candidate", super().apply_candidate(job_id, candidate_id, dry_run)
            )

        def rollback_candidate(self, job_id: str, apply_record_id: str):
            return self._record(
                "rollback_candidate", super().rollback_candidate(job_id, apply_record_id)
            )

        def resume_job(self, job_id: str):
            return self._record("resume_job", super().resume_job(job_id))

        def clone_job(self, job_id: str, overrides):
            return self._record("clone_job", super().clone_job(job_id, overrides))

    controller = AsyncServiceController(ThreadRecordingFixtureService())
    try:
        assert controller.get_capabilities().result().error is None
        assert controller.get_connection_status().result().error is None
        assert controller.begin_login().result().error is None
        assert controller.analyze_project({"entrypoint": "main.py"}).result().error is None
        created = controller.create_job({"entrypoint": "main.py"}).result()
        assert created.reply is not None
        job_id = str(created.reply["data"]["job_id"])
        assert controller.confirm_job_plan(job_id, ["example"], {"example": "rust"}, {}).result().error is None
        assert controller.start_job(job_id).result().error is None
        assert controller.subscribe_events(job_id, after_sequence=0).result().error is None
        assert controller.cancel_job(job_id).result().error is None
        assert controller.resume_job(job_id).result().error is None
        assert controller.list_jobs().result().error is None
        assert controller.get_job(job_id).result().error is None
        assert controller.get_comparison(job_id).result().error is None
        assert controller.export_bundle(job_id, format="pdf").result().error is None
        applied = controller.apply_candidate(job_id, "cand-1", dry_run=False).result()
        assert applied.reply is not None
        rec_id = str(applied.reply["data"]["apply_record_id"])
        assert controller.rollback_candidate(job_id, rec_id).result().error is None
        assert controller.clone_job(job_id, {"entrypoint": "other.py"}).result().error is None
        assert controller.logout().result().error is None
    finally:
        controller.close()

    assert set(observed_threads.keys()) == CANONICAL_SERVICE_METHODS
    assert all(tid != main_tid for tid in observed_threads.values())


def test_design_tokens_and_qss_accessibility_assets() -> None:
    tokens = load_design_tokens()
    qss = load_stylesheet()
    assert tokens["colors"]["fixture_bg"]
    assert tokens["accessibility"]["dpi_scales_verified"] == [1.0, 1.5, 2.0]
    assert ":focus" in qss
    assert "#fixtureBanner" in qss
