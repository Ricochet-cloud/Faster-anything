"""PySide6 MainWindow interaction, accessibility, and DPI 100%/150%/200% rendering tests."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

pytest.importorskip("PySide6")

from fasteranything.core.service import FixtureApplicationService
from fasteranything.ui import create_application, create_main_window


@pytest.fixture(scope="module")
def qapp():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    return create_application(["pytest"])


def test_fixture_window_full_18_method_flow_and_honest_fixture_banner(qapp) -> None:
    win = create_main_window(FixtureApplicationService(), auto_load=True)
    try:
        win.show()
        win.wait_for_pending_tasks()

        # Honest Fixture banner must be visible when backed by FixtureApplicationService
        assert win.state.fixture_mode is True
        assert win.fixture_banner.isVisible() is True
        assert "FIXTURE" in win.fixture_banner_label.text()
        assert "WHOLE_PROJECT" in win.capabilities_label.text()

        # Drive all primary & extended ApplicationService actions asynchronously
        win.action_begin_login()
        win.wait_for_pending_tasks()
        assert win.state.connected is True

        win.action_analyze_project()
        win.wait_for_pending_tasks()
        assert win.recommendation_table.rowCount() >= 1
        assert win.hotspot_table.rowCount() >= 1

        win.action_create_job()
        win.wait_for_pending_tasks()
        assert win.state.active_job_id is not None

        win.action_confirm_job_plan()
        win.wait_for_pending_tasks()
        assert win.state.active_job_state == "PLAN_CONFIRMED"

        win.action_start_job()
        win.wait_for_pending_tasks()
        assert win.state.active_job_state == "STARTED"
        assert win.events_table.rowCount() >= 3

        win.action_cancel_job()
        win.wait_for_pending_tasks()
        assert win.state.active_job_state == "CANCELLED"

        win.action_resume_job()
        win.wait_for_pending_tasks()
        assert win.state.active_job_state == "RESUMED"

        win.action_apply_candidate(dry_run=True)
        win.wait_for_pending_tasks()
        assert win.state.last_apply_record_id is None

        win.action_apply_candidate(dry_run=False)
        win.wait_for_pending_tasks()
        assert win.state.last_apply_record_id is not None
        assert win.btn_rollback.isEnabled() is True

        win.action_rollback_candidate()
        win.wait_for_pending_tasks()
        assert win.state.last_apply_record_id is None
        assert win.btn_rollback.isEnabled() is False

        win.action_export_bundle()
        win.wait_for_pending_tasks()
        assert "내보내기 완료" in win.export_status_label.text()

        win.action_clone_job()
        win.wait_for_pending_tasks()
        assert win.history_table.rowCount() >= 2

        win.action_logout()
        win.wait_for_pending_tasks()
        assert win.state.connected is False

        # Verify keyboard accessibility metadata & visual widgets render cleanly
        assert win.tabs.accessibleName()
        assert win.comparison_table.accessibleName()
        assert win.samples_table.accessibleName()
        assert win.hotspot_table.accessibleName()
        for tab_idx in range(4):
            win.tabs.setCurrentIndex(tab_idx)
            qapp.processEvents()
            pixmap = win.grab()
            assert not pixmap.isNull() and pixmap.width() > 400 and pixmap.height() > 300
    finally:
        win.close()


@pytest.mark.parametrize("scale", ["1", "1.5", "2"])
def test_mainwindow_renders_cleanly_at_100_150_200_dpi(tmp_path: Path, scale: str) -> None:
    out_png = tmp_path / f"ui_dpi_{scale.replace('.', '_')}.png"
    probe = (
        "import os, sys\n"
        "from pathlib import Path\n"
        "from fasteranything.core.service import FixtureApplicationService\n"
        "from fasteranything.ui import create_application, create_main_window\n"
        "app = create_application(['dpi-probe'])\n"
        "win = create_main_window(FixtureApplicationService(), auto_load=True)\n"
        "win.show()\n"
        "win.wait_for_pending_tasks()\n"
        "win.action_analyze_project()\n"
        "win.wait_for_pending_tasks()\n"
        "for i in range(4):\n"
        "    win.tabs.setCurrentIndex(i)\n"
        "    app.processEvents()\n"
        "    assert win.tabs.currentWidget().width() > 200\n"
        "    assert win.tabs.currentWidget().height() > 150\n"
        "win.tabs.setCurrentIndex(2)\n"
        "app.processEvents()\n"
        "pix = win.grab()\n"
        "assert not pix.isNull() and pix.width() > 400 and pix.height() > 300\n"
        "assert pix.save(sys.argv[1])\n"
        "win.close()\n"
    )
    env = os.environ.copy()
    env["QT_QPA_PLATFORM"] = "offscreen"
    env["QT_SCALE_FACTOR"] = scale
    proc = subprocess.run(
        [sys.executable, "-I", "-c", probe, str(out_png)],
        env=env,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr
    assert out_png.is_file() and out_png.stat().st_size > 2_000
