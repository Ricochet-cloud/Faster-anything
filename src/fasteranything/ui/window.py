"""PySide6 MainWindow consuming exclusively the 18 canonical ApplicationService methods."""

from __future__ import annotations

import importlib
from typing import Any

from fasteranything.core.service import ApplicationService, FixtureApplicationService, ServiceReply

from .controller import AsyncServiceController, TaskOutcome
from .state import (
    UiState,
    build_default_profile_visuals,
    parse_comparison_reply,
)
from .tokens import load_stylesheet
from .widgets import (
    create_call_graph_widget,
    create_code_heatmap_widget,
    create_speedup_chart_widget,
)


def create_main_window(
    service: ApplicationService | None = None,
    *,
    auto_load: bool = True,
) -> Any:
    """Instantiate the Faster-anything PySide6 MainWindow without launching an event loop."""
    qt_core = importlib.import_module("PySide6.QtCore")
    qt_gui = importlib.import_module("PySide6.QtGui")
    qt_widgets = importlib.import_module("PySide6.QtWidgets")

    base_qobject: Any = qt_core.QObject
    base_mainwindow: Any = qt_widgets.QMainWindow
    signal_cls: Any = qt_core.Signal

    class _OutcomeBridge(base_qobject):
        completed = signal_cls(object)

    class FasterAnythingMainWindow(base_mainwindow):
        def __init__(self, app_service: ApplicationService) -> None:
            super().__init__()
            self.setWindowTitle("Faster-anything — 최적화 · 검증 · 성능 대시보드")
            self.resize(1240, 820)
            self.setMinimumSize(820, 600)

            self.state = UiState()
            self.controller = AsyncServiceController(app_service)
            self._bridge = _OutcomeBridge(self)
            self._bridge.completed.connect(
                self._handle_task_outcome, qt_core.Qt.ConnectionType.QueuedConnection
            )
            self._pending_futures: list[Any] = []
            self._inflight_count = 0

            self._build_ui()
            self._wire_actions()
            self._configure_accessibility_and_shortcuts()

            qss = load_stylesheet()
            if qss:
                self.setStyleSheet(qss)

            if auto_load:
                self.refresh_initial_state()

        # --- Asynchronous service dispatch (NEVER blocks the Qt UI thread) ---

        def _submit(self, launcher: Any) -> Any:
            self._inflight_count += 1
            future = launcher(self._on_worker_done)
            self._pending_futures.append(future)
            return future

        def _on_worker_done(self, outcome: TaskOutcome) -> None:
            self._bridge.completed.emit(outcome)

        def wait_for_pending_tasks(self, timeout_ms: int = 5_000) -> None:
            """Helper for deterministic tests to drain background worker futures safely."""
            from time import monotonic, sleep

            app = qt_widgets.QApplication.instance()
            deadline = monotonic() + timeout_ms / 1000.0
            while self._inflight_count > 0 or self._pending_futures:
                if monotonic() >= deadline:
                    raise TimeoutError("timed out waiting for pending UI service tasks")
                if self._pending_futures:
                    batch = list(self._pending_futures)
                    self._pending_futures.clear()
                    for fut in batch:
                        fut.result(timeout=max(0.1, deadline - monotonic()))
                if app is not None:
                    app.processEvents()
                if self._inflight_count > 0:
                    sleep(0.005)

        # --- UI Construction ---

        def _build_ui(self) -> None:
            central = qt_widgets.QWidget(self)
            root_layout = qt_widgets.QVBoxLayout(central)
            root_layout.setContentsMargins(10, 8, 10, 8)
            root_layout.setSpacing(8)

            # 0. Honest Fixture Mode Banner (always visible when fixture=True)
            self.fixture_banner = qt_widgets.QFrame(central)
            self.fixture_banner.setObjectName("fixtureBanner")
            fb_layout = qt_widgets.QHBoxLayout(self.fixture_banner)
            fb_layout.setContentsMargins(10, 4, 10, 4)
            self.fixture_banner_label = qt_widgets.QLabel(
                "FIXTURE 모드 — 합성 테스트 데이터 표시 중 (실제 로그인 · 측정 · 적용 근거 아님)",
                self.fixture_banner,
            )
            self.fixture_banner_label.setObjectName("fixtureBannerLabel")
            self.fixture_banner_label.setWordWrap(True)
            fb_layout.addWidget(self.fixture_banner_label)
            self.fixture_banner.setVisible(False)
            root_layout.addWidget(self.fixture_banner)

            # 0b. Connection & Capability Bar
            conn_bar = qt_widgets.QFrame(central)
            conn_bar.setObjectName("connectionBar")
            cb_layout = qt_widgets.QHBoxLayout(conn_bar)
            cb_layout.setContentsMargins(10, 6, 10, 6)
            self.connection_label = qt_widgets.QLabel("연결 상태: 확인 중...", conn_bar)
            self.capabilities_label = qt_widgets.QLabel("모듈 상태: 확인 중...", conn_bar)
            self.capabilities_label.setWordWrap(True)
            self.btn_login = qt_widgets.QPushButton("로그인", conn_bar)
            self.btn_logout = qt_widgets.QPushButton("로그아웃", conn_bar)
            cb_layout.addWidget(self.connection_label)
            cb_layout.addWidget(self.capabilities_label, 1)
            cb_layout.addWidget(self.btn_login)
            cb_layout.addWidget(self.btn_logout)
            root_layout.addWidget(conn_bar)

            # 1. Top Result Summary Bar (always visible)
            summary_bar = qt_widgets.QFrame(central)
            summary_bar.setObjectName("summaryBar")
            sb_layout = qt_widgets.QHBoxLayout(summary_bar)
            sb_layout.setContentsMargins(12, 8, 12, 8)
            sb_layout.setSpacing(12)

            self.summary_outcome_label = qt_widgets.QLabel("판정: 대기 중", summary_bar)
            self.summary_outcome_label.setObjectName("summaryOutcome")
            self.summary_candidate_label = qt_widgets.QLabel("채택 후보: 없음", summary_bar)
            self.summary_speedup_label = qt_widgets.QLabel("Speedup (B/C): — | 95% CI: —", summary_bar)
            self.summary_samples_label = qt_widgets.QLabel("표본 수: 0", summary_bar)
            self.summary_job_label = qt_widgets.QLabel("Job: —", summary_bar)

            self.btn_apply_dry = qt_widgets.QPushButton("적용 Dry-Run", summary_bar)
            self.btn_apply = qt_widgets.QPushButton("후보 적용", summary_bar)
            self.btn_rollback = qt_widgets.QPushButton("롤백", summary_bar)
            self.btn_rollback.setEnabled(False)

            sb_layout.addWidget(self.summary_outcome_label)
            sb_layout.addWidget(self.summary_candidate_label)
            sb_layout.addWidget(self.summary_speedup_label, 1)
            sb_layout.addWidget(self.summary_samples_label)
            sb_layout.addWidget(self.summary_job_label)
            sb_layout.addWidget(self.btn_apply_dry)
            sb_layout.addWidget(self.btn_apply)
            sb_layout.addWidget(self.btn_rollback)
            root_layout.addWidget(summary_bar)

            # 2. Main Tab Workspace
            self.tabs = qt_widgets.QTabWidget(central)
            self.tabs.addTab(self._build_setup_tab(), "1. 프로젝트 설정 · 추천 · 제어")
            self.tabs.addTab(self._build_monitor_tab(), "2. 실시간 이벤트 · 진행 · 코드/진단")
            self.tabs.addTab(self._build_performance_tab(), "3. 성능 대시보드 · 이력 · 내보내기")
            self.tabs.addTab(self._build_visuals_tab(), "4. 함수 표 · 코드 열지도 · 호출 그래프")
            root_layout.addWidget(self.tabs, 1)

            self.status_label = qt_widgets.QLabel("준비 완료", central)
            self.statusBar().addWidget(self.status_label, 1)
            self.setCentralWidget(central)

        def _build_setup_tab(self) -> Any:
            scroll = qt_widgets.QScrollArea()
            scroll.setWidgetResizable(True)
            page = qt_widgets.QWidget()
            layout = qt_widgets.QVBoxLayout(page)
            layout.setSpacing(10)

            form_box = qt_widgets.QGroupBox("프로젝트 설정 및 실행 제어", page)
            grid = qt_widgets.QGridLayout(form_box)
            self.entrypoint_input = qt_widgets.QLineEdit("main.py", form_box)
            self.scope_input = qt_widgets.QLineEdit("example", form_box)
            self.mode_combo = qt_widgets.QComboBox(form_box)
            self.mode_combo.addItems(["HYBRID_FUNCTION", "WHOLE_PROJECT (UNSUPPORTED)"])

            grid.addWidget(qt_widgets.QLabel("진입점 경로:"), 0, 0)
            grid.addWidget(self.entrypoint_input, 0, 1)
            grid.addWidget(qt_widgets.QLabel("요청 범위(함수):"), 0, 2)
            grid.addWidget(self.scope_input, 0, 3)
            grid.addWidget(qt_widgets.QLabel("최적화 모드:"), 1, 0)
            grid.addWidget(self.mode_combo, 1, 1)

            btn_row = qt_widgets.QHBoxLayout()
            self.btn_analyze = qt_widgets.QPushButton("프로젝트 분석", form_box)
            self.btn_create_job = qt_widgets.QPushButton("작업 생성", form_box)
            self.btn_confirm_plan = qt_widgets.QPushButton("계획 확정", form_box)
            self.btn_start_job = qt_widgets.QPushButton("실행 시작", form_box)
            self.btn_start_job.setObjectName("primaryButton")
            self.btn_cancel_job = qt_widgets.QPushButton("취소", form_box)
            self.btn_resume_job = qt_widgets.QPushButton("재개", form_box)
            self.btn_clone_job = qt_widgets.QPushButton("작업 복제", form_box)
            for btn in (
                self.btn_analyze,
                self.btn_create_job,
                self.btn_confirm_plan,
                self.btn_start_job,
                self.btn_cancel_job,
                self.btn_resume_job,
                self.btn_clone_job,
            ):
                btn_row.addWidget(btn)
            btn_row.addStretch(1)
            grid.addLayout(btn_row, 2, 0, 1, 4)
            layout.addWidget(form_box)

            rec_box = qt_widgets.QGroupBox("언어 추천 근거 및 사용자 Override", page)
            rec_layout = qt_widgets.QVBoxLayout(rec_box)
            self.recommendation_table = qt_widgets.QTableWidget(0, 4, rec_box)
            self.recommendation_table.setHorizontalHeaderLabels(
                ["대상 함수", "추천 언어", "추천 근거", "Override 언어"]
            )
            self.recommendation_table.horizontalHeader().setStretchLastSection(True)
            rec_layout.addWidget(self.recommendation_table)
            layout.addWidget(rec_box, 1)

            scroll.setWidget(page)
            return scroll

        def _build_monitor_tab(self) -> Any:
            page = qt_widgets.QWidget()
            layout = qt_widgets.QVBoxLayout(page)
            layout.setSpacing(8)

            top_row = qt_widgets.QHBoxLayout()
            self.job_state_label = qt_widgets.QLabel("현재 작업 상태: IDLE", page)
            self.btn_refresh_events = qt_widgets.QPushButton("실시간 이벤트 동기화", page)
            top_row.addWidget(self.job_state_label, 1)
            top_row.addWidget(self.btn_refresh_events)
            layout.addLayout(top_row)

            splitter = qt_widgets.QSplitter(qt_core.Qt.Orientation.Vertical, page)

            ev_box = qt_widgets.QGroupBox("실시간 이벤트 및 후보 진행", splitter)
            ev_layout = qt_widgets.QVBoxLayout(ev_box)
            self.events_table = qt_widgets.QTableWidget(0, 4, ev_box)
            self.events_table.setHorizontalHeaderLabels(["순번", "상태 / 이벤트", "Fixture", "세부 정보"])
            self.events_table.horizontalHeader().setStretchLastSection(True)
            ev_layout.addWidget(self.events_table)

            diff_box = qt_widgets.QGroupBox("코드 및 정적/동적 진단 비교", splitter)
            diff_layout = qt_widgets.QHBoxLayout(diff_box)
            self.baseline_code_view = qt_widgets.QPlainTextEdit(diff_box)
            self.baseline_code_view.setReadOnly(True)
            self.baseline_code_view.setPlaceholderText("원본(Baseline) 코드 요약")
            self.candidate_code_view = qt_widgets.QPlainTextEdit(diff_box)
            self.candidate_code_view.setReadOnly(True)
            self.candidate_code_view.setPlaceholderText("후보(Candidate) 코드 및 래퍼 요약")
            self.diagnostics_view = qt_widgets.QPlainTextEdit(diff_box)
            self.diagnostics_view.setReadOnly(True)
            self.diagnostics_view.setPlaceholderText("정적/동적 검증 진단 및 코어 판정 사유")
            diff_layout.addWidget(self.baseline_code_view)
            diff_layout.addWidget(self.candidate_code_view)
            diff_layout.addWidget(self.diagnostics_view)

            layout.addWidget(splitter, 1)
            return page

        def _build_performance_tab(self) -> Any:
            page = qt_widgets.QWidget()
            layout = qt_widgets.QVBoxLayout(page)
            layout.setSpacing(8)

            # Top: Chart adjacent to Comparison Table
            top_split = qt_widgets.QSplitter(qt_core.Qt.Orientation.Horizontal, page)
            self.speedup_chart = create_speedup_chart_widget(top_split)

            comp_box = qt_widgets.QGroupBox("비교 통계 표 (전체 업무 Speedup · 95% CI · T=1.10)", top_split)
            comp_layout = qt_widgets.QVBoxLayout(comp_box)
            self.comparison_table = qt_widgets.QTableWidget(0, 6, comp_box)
            self.comparison_table.setHorizontalHeaderLabels(
                ["후보 ID", "Speedup (B/C)", "95% CI", "T=1.10 충족", "native/fallback", "적격성"]
            )
            self.comparison_table.horizontalHeader().setStretchLastSection(True)
            comp_layout.addWidget(self.comparison_table)
            top_split.setSizes([480, 620])
            layout.addWidget(top_split, 2)

            # Middle: Raw Samples Table with exact canonical sample_id
            samples_box = qt_widgets.QGroupBox("원시 표본 표 (benchmarks · HTML · PDF · CSV 동일 sample_id)", page)
            samples_layout = qt_widgets.QVBoxLayout(samples_box)
            self.samples_table = qt_widgets.QTableWidget(0, 6, samples_box)
            self.samples_table.setHorizontalHeaderLabels(
                ["sample_id", "경계", "대상 ID", "Workload", "블록", "elapsed (ns)"]
            )
            self.samples_table.horizontalHeader().setStretchLastSection(True)
            samples_layout.addWidget(self.samples_table)
            layout.addWidget(samples_box, 2)

            # Bottom: Job History + Export Bundle controls
            bottom_row = qt_widgets.QHBoxLayout()
            hist_box = qt_widgets.QGroupBox("작업 이력", page)
            hist_layout = qt_widgets.QVBoxLayout(hist_box)
            self.history_table = qt_widgets.QTableWidget(0, 3, hist_box)
            self.history_table.setHorizontalHeaderLabels(["Job ID", "상태", "진입점"])
            self.history_table.horizontalHeader().setStretchLastSection(True)
            hist_layout.addWidget(self.history_table)
            bottom_row.addWidget(hist_box, 2)

            export_box = qt_widgets.QGroupBox("오프라인 보고서 번들 내보내기", page)
            exp_layout = qt_widgets.QVBoxLayout(export_box)
            self.export_format_combo = qt_widgets.QComboBox(export_box)
            self.export_format_combo.addItems(["json", "html", "pdf", "csv"])
            self.btn_refresh_comparison = qt_widgets.QPushButton("비교 결과 새로고침", export_box)
            self.btn_refresh_jobs = qt_widgets.QPushButton("이력 새로고침", export_box)
            self.btn_export = qt_widgets.QPushButton("번들 내보내기", export_box)
            self.export_status_label = qt_widgets.QLabel("내보내기 대기 중", export_box)
            self.export_status_label.setWordWrap(True)
            exp_layout.addWidget(self.export_format_combo)
            exp_layout.addWidget(self.btn_refresh_comparison)
            exp_layout.addWidget(self.btn_refresh_jobs)
            exp_layout.addWidget(self.btn_export)
            exp_layout.addWidget(self.export_status_label)
            exp_layout.addStretch(1)
            bottom_row.addWidget(export_box, 1)

            layout.addLayout(bottom_row, 2)
            return page

        def _build_visuals_tab(self) -> Any:
            page = qt_widgets.QWidget()
            layout = qt_widgets.QVBoxLayout(page)
            layout.setSpacing(8)

            hotspot_box = qt_widgets.QGroupBox("함수 프로파일 표 (Self% / Total% / 추천 언어)", page)
            h_layout = qt_widgets.QVBoxLayout(hotspot_box)
            self.hotspot_table = qt_widgets.QTableWidget(0, 6, hotspot_box)
            self.hotspot_table.setHorizontalHeaderLabels(
                ["함수명", "Self %", "Total %", "호출 횟수", "추천 언어", "Override"]
            )
            self.hotspot_table.horizontalHeader().setStretchLastSection(True)
            h_layout.addWidget(self.hotspot_table)
            layout.addWidget(hotspot_box, 1)

            vis_split = qt_widgets.QSplitter(qt_core.Qt.Orientation.Horizontal, page)
            hm_box = qt_widgets.QGroupBox("코드 열지도 (색상 + % 수치 병기)", vis_split)
            hm_layout = qt_widgets.QVBoxLayout(hm_box)
            hm_scroll = qt_widgets.QScrollArea(hm_box)
            hm_scroll.setWidgetResizable(True)
            self.code_heatmap = create_code_heatmap_widget()
            hm_scroll.setWidget(self.code_heatmap)
            hm_layout.addWidget(hm_scroll)

            cg_box = qt_widgets.QGroupBox("함수 호출 그래프", vis_split)
            cg_layout = qt_widgets.QVBoxLayout(cg_box)
            self.call_graph = create_call_graph_widget(cg_box)
            cg_layout.addWidget(self.call_graph)

            layout.addWidget(vis_split, 2)
            return page

        def _wire_actions(self) -> None:
            self.btn_login.clicked.connect(self.action_begin_login)
            self.btn_logout.clicked.connect(self.action_logout)
            self.btn_analyze.clicked.connect(self.action_analyze_project)
            self.btn_create_job.clicked.connect(self.action_create_job)
            self.btn_confirm_plan.clicked.connect(self.action_confirm_job_plan)
            self.btn_start_job.clicked.connect(self.action_start_job)
            self.btn_cancel_job.clicked.connect(self.action_cancel_job)
            self.btn_resume_job.clicked.connect(self.action_resume_job)
            self.btn_clone_job.clicked.connect(self.action_clone_job)
            self.btn_refresh_events.clicked.connect(self.action_subscribe_events)
            self.btn_refresh_comparison.clicked.connect(self.action_refresh_comparison)
            self.btn_refresh_jobs.clicked.connect(self.action_list_jobs)
            self.btn_export.clicked.connect(self.action_export_bundle)
            self.btn_apply_dry.clicked.connect(lambda: self.action_apply_candidate(dry_run=True))
            self.btn_apply.clicked.connect(lambda: self.action_apply_candidate(dry_run=False))
            self.btn_rollback.clicked.connect(self.action_rollback_candidate)

        def _configure_accessibility_and_shortcuts(self) -> None:
            self.tabs.setAccessibleName("메인 작업 탭")
            self.entrypoint_input.setAccessibleName("프로젝트 진입점 경로 입력")
            self.scope_input.setAccessibleName("최적화 대상 함수 범위 입력")
            self.mode_combo.setAccessibleName("최적화 모드 선택")
            self.comparison_table.setAccessibleName("후보 성능 비교 표")
            self.samples_table.setAccessibleName("원시 벤치마크 표본 표")
            self.hotspot_table.setAccessibleName("함수 프로파일 표")

            # Logical keyboard tab order across primary controls
            self.setTabOrder(self.btn_login, self.btn_logout)
            self.setTabOrder(self.btn_logout, self.btn_apply_dry)
            self.setTabOrder(self.btn_apply_dry, self.btn_apply)
            self.setTabOrder(self.btn_apply, self.btn_rollback)
            self.setTabOrder(self.entrypoint_input, self.scope_input)
            self.setTabOrder(self.scope_input, self.mode_combo)
            self.setTabOrder(self.mode_combo, self.btn_analyze)
            self.setTabOrder(self.btn_analyze, self.btn_create_job)
            self.setTabOrder(self.btn_create_job, self.btn_confirm_plan)
            self.setTabOrder(self.btn_confirm_plan, self.btn_start_job)

            # Keyboard shortcuts Alt+1..Alt+4 for tab switching and F5 for refresh
            for idx in range(4):
                shortcut = qt_gui.QShortcut(qt_gui.QKeySequence(f"Alt+{idx + 1}"), self)
                shortcut.activated.connect(lambda i=idx: self.tabs.setCurrentIndex(i))
            refresh_sc = qt_gui.QShortcut(qt_gui.QKeySequence("F5"), self)
            refresh_sc.activated.connect(self.action_subscribe_events)

        # --- Public async actions bound to all 18 ApplicationService methods ---

        def refresh_initial_state(self) -> None:
            self._submit(lambda cb: self.controller.get_capabilities(cb))
            self._submit(lambda cb: self.controller.get_connection_status(cb))
            self._submit(lambda cb: self.controller.list_jobs(cb))

        def action_begin_login(self) -> Any:
            return self._submit(lambda cb: self.controller.begin_login(cb))

        def action_logout(self) -> Any:
            return self._submit(lambda cb: self.controller.logout(cb))

        def action_analyze_project(self) -> Any:
            spec = {
                "entrypoint": self.entrypoint_input.text().strip() or "main.py",
                "job_id": self.state.active_job_id or "preview-job",
            }
            return self._submit(lambda cb: self.controller.analyze_project(spec, cb))

        def action_create_job(self) -> Any:
            mode_text = self.mode_combo.currentText()
            mode = "WHOLE_PROJECT" if "WHOLE_PROJECT" in mode_text else "HYBRID_FUNCTION"
            spec = {
                "entrypoint": self.entrypoint_input.text().strip() or "main.py",
                "requested_scope": self.scope_input.text().strip() or "example",
                "optimization_mode": mode,
            }
            return self._submit(lambda cb: self.controller.create_job(spec, cb))

        def action_confirm_job_plan(self) -> Any:
            if not self.state.active_job_id:
                self.status_label.setText("먼저 작업을 생성하세요.")
                return None
            job_id = self.state.active_job_id
            overrides = self._collect_language_overrides()
            targets = list(self.state.recommendations.keys()) or [
                self.scope_input.text().strip() or "example"
            ]
            return self._submit(
                lambda cb: self.controller.confirm_job_plan(
                    job_id,
                    targets,
                    overrides,
                    {"threshold": 1.10, "confidence_level": 0.95},
                    cb,
                )
            )

        def action_start_job(self) -> Any:
            if not self.state.active_job_id:
                self.status_label.setText("먼저 작업을 생성하세요.")
                return None
            job_id = self.state.active_job_id
            return self._submit(lambda cb: self.controller.start_job(job_id, cb))

        def action_cancel_job(self) -> Any:
            if not self.state.active_job_id:
                return None
            job_id = self.state.active_job_id
            return self._submit(lambda cb: self.controller.cancel_job(job_id, cb))

        def action_resume_job(self) -> Any:
            if not self.state.active_job_id:
                return None
            job_id = self.state.active_job_id
            return self._submit(lambda cb: self.controller.resume_job(job_id, cb))

        def action_clone_job(self) -> Any:
            if not self.state.active_job_id:
                return None
            job_id = self.state.active_job_id
            scope = self.scope_input.text().strip() or "example"
            return self._submit(
                lambda cb: self.controller.clone_job(job_id, {"requested_scope": scope}, cb)
            )

        def action_subscribe_events(self) -> Any:
            if not self.state.active_job_id:
                return None
            job_id = self.state.active_job_id
            after_seq = self.state.last_event_sequence
            return self._submit(
                lambda cb: self.controller.subscribe_events(
                    job_id, after_sequence=after_seq, on_done=cb
                )
            )

        def action_list_jobs(self) -> Any:
            return self._submit(lambda cb: self.controller.list_jobs(cb))

        def action_get_job(self, job_id: str) -> Any:
            return self._submit(lambda cb: self.controller.get_job(job_id, cb))

        def action_refresh_comparison(self, job_id: str | None = None) -> Any:
            target_job = job_id or self.state.active_job_id
            if not target_job:
                return None
            return self._submit(lambda cb: self.controller.get_comparison(target_job, cb))

        def action_export_bundle(self) -> Any:
            if not self.state.active_job_id:
                self.export_status_label.setText("내보낼 작업이 선택되지 않았습니다.")
                return None
            job_id = self.state.active_job_id
            fmt = self.export_format_combo.currentText()
            return self._submit(
                lambda cb: self.controller.export_bundle(job_id, format=fmt, on_done=cb)
            )

        def action_apply_candidate(self, *, dry_run: bool = False) -> Any:
            if not self.state.active_job_id:
                return None
            job_id = self.state.active_job_id
            cand_id = (
                self.state.summary.selected_candidate_id
                if self.state.summary and self.state.summary.selected_candidate_id
                else (self.state.comparisons[0].candidate_id if self.state.comparisons else "candidate")
            )
            return self._submit(
                lambda cb: self.controller.apply_candidate(
                    job_id, cand_id, dry_run=dry_run, on_done=cb
                )
            )

        def action_rollback_candidate(self) -> Any:
            if not self.state.active_job_id or not self.state.last_apply_record_id:
                return None
            job_id = self.state.active_job_id
            rec_id = self.state.last_apply_record_id
            return self._submit(lambda cb: self.controller.rollback_candidate(job_id, rec_id, cb))

        def _collect_language_overrides(self) -> dict[str, str]:
            overrides: dict[str, str] = {}
            for row_idx in range(self.recommendation_table.rowCount()):
                fn_item = self.recommendation_table.item(row_idx, 0)
                combo = self.recommendation_table.cellWidget(row_idx, 3)
                if fn_item is not None and combo is not None:
                    val = combo.currentText()
                    if val and val != "(자동 추천)":
                        overrides[fn_item.text()] = val
            return overrides

        # --- UI Thread State Reducer ---

        def _handle_task_outcome(self, outcome: TaskOutcome) -> None:
            try:
                self._process_task_outcome(outcome)
            finally:
                self._inflight_count = max(0, self._inflight_count - 1)

        def _process_task_outcome(self, outcome: TaskOutcome) -> None:
            if outcome.error is not None:
                self.status_label.setText(f"오류 ({outcome.method}): {outcome.error}")
                return
            reply = outcome.reply
            if reply is None:
                return

            if reply.get("fixture"):
                self.state.fixture_mode = True
                self.fixture_banner.setVisible(True)
            elif outcome.method in {"get_capabilities", "get_comparison"} and not reply.get(
                "fixture"
            ):
                self.state.fixture_mode = False
                self.fixture_banner.setVisible(False)

            data = reply.get("data", {})
            if not isinstance(data, dict):
                return

            method = outcome.method
            if method == "get_capabilities":
                self.state.capabilities = data
                mods = data.get("modules", {})
                modes = data.get("optimization_modes", {})
                self.capabilities_label.setText(
                    f"모듈: {mods} | 모드: {modes}"
                )
            elif method in {"get_connection_status", "begin_login", "logout"}:
                self.state.connected = bool(data.get("connected", False))
                self.state.provider = str(data.get("provider", ""))
                state_txt = "연결됨" if self.state.connected else "미연결"
                self.connection_label.setText(
                    f"연결 상태: {state_txt} ({self.state.provider or 'unknown'})"
                )
            elif method == "analyze_project":
                rec_report = data.get("language_recommendation_report", {})
                if isinstance(rec_report, dict):
                    raw_recs = rec_report.get("recommendations", {})
                    raw_rats = rec_report.get("rationale", {})
                    if isinstance(raw_recs, dict):
                        self.state.recommendations = {
                            str(k): [str(x) for x in v]
                            for k, v in raw_recs.items()
                            if isinstance(v, list)
                        }
                    if isinstance(raw_rats, dict):
                        self.state.rationales = {str(k): str(v) for k, v in raw_rats.items()}
                self._render_recommendations()
                self._refresh_profile_visuals()
            elif method in {"create_job", "confirm_job_plan", "start_job", "cancel_job", "resume_job", "clone_job", "get_job"}:
                job_id = data.get("job_id")
                if isinstance(job_id, str) and job_id:
                    self.state.active_job_id = job_id
                self.state.active_job_state = str(data.get("state", "UNKNOWN"))
                self.summary_job_label.setText(f"Job: {self.state.active_job_id or '—'}")
                self.job_state_label.setText(
                    f"현재 작업 상태: {self.state.active_job_state} (Job: {self.state.active_job_id})"
                )
                if method in {"create_job", "clone_job"}:
                    self.state.last_event_sequence = 0
                    self.state.events.clear()
                    self.action_list_jobs()
                if self.state.active_job_id:
                    self.action_subscribe_events()
                    self.action_refresh_comparison(self.state.active_job_id)
            elif method == "subscribe_events":
                raw_events = data.get("events", [])
                if isinstance(raw_events, list):
                    for ev in raw_events:
                        if isinstance(ev, dict):
                            seq = ev.get("sequence")
                            if isinstance(seq, int) and seq > self.state.last_event_sequence:
                                self.state.last_event_sequence = seq
                            self.state.events.append(ev)
                self._render_events()
            elif method == "list_jobs":
                raw_jobs = data.get("jobs", [])
                if isinstance(raw_jobs, list):
                    self.state.jobs = [j for j in raw_jobs if isinstance(j, dict)]
                self._render_history()
            elif method == "get_comparison":
                self._apply_comparison_reply(reply)
            elif method == "export_bundle":
                fmt = data.get("format", "json")
                raw_artifacts = data.get("artifacts", [])
                artifact_count = len(raw_artifacts) if isinstance(raw_artifacts, list) else 0
                self.export_status_label.setText(
                    f"내보내기 완료 (format={fmt}, 산출물 {artifact_count}건, fixture={reply.get('fixture')})"
                )
            elif method == "apply_candidate":
                rec_id = data.get("apply_record_id")
                if isinstance(rec_id, str) and rec_id:
                    self.state.last_apply_record_id = rec_id
                    self.btn_rollback.setEnabled(True)
                    self.status_label.setText(f"후보 적용 완료: record={rec_id}")
                else:
                    self.status_label.setText("후보 Dry-Run 적용 미리보기 완료")
            elif method == "rollback_candidate":
                self.state.last_apply_record_id = None
                self.btn_rollback.setEnabled(False)
                self.status_label.setText("후보 적용 롤백 완료")

            self.status_label.setText(f"완료: {method}")

        def _apply_comparison_reply(self, reply: ServiceReply) -> None:
            summary_vm, comp_rows, sample_rows = parse_comparison_reply(reply)
            self.state.summary = summary_vm
            self.state.comparisons = comp_rows
            self.state.samples = sample_rows

            self.summary_outcome_label.setText(f"판정: {summary_vm.outcome}")
            self.summary_candidate_label.setText(
                f"채택 후보: {summary_vm.selected_candidate_id or '없음 (원본 유지)'}"
            )
            if (
                summary_vm.headline_speedup is not None
                and summary_vm.headline_ci95_lower is not None
                and summary_vm.headline_ci95_upper is not None
            ):
                self.summary_speedup_label.setText(
                    f"Speedup (B/C): {summary_vm.headline_speedup:.4f}x | "
                    f"95% CI: [{summary_vm.headline_ci95_lower:.4f}, {summary_vm.headline_ci95_upper:.4f}]"
                )
            else:
                self.summary_speedup_label.setText("Speedup (B/C): — | 95% CI: —")
            self.summary_samples_label.setText(f"표본 수: {summary_vm.sample_count}")
            if summary_vm.job_id:
                self.summary_job_label.setText(f"Job: {summary_vm.job_id}")

            # Render chart & comparison table
            self.speedup_chart.set_data(comp_rows)
            self.comparison_table.setRowCount(len(comp_rows))
            for r_idx, row in enumerate(comp_rows):
                nf = (
                    f"{row.native_calls}/{row.fallback_calls}"
                    if row.native_calls is not None or row.fallback_calls is not None
                    else "—"
                )
                elig = "포함" if row.eligible_for_improvement else f"제외({row.exclusion_reason})"
                values = [
                    row.candidate_id,
                    f"{row.speedup:.4f}x",
                    f"[{row.ci95_lower:.4f}, {row.ci95_upper:.4f}]",
                    "충족" if row.meets_threshold else "미달",
                    nf,
                    elig,
                ]
                for c_idx, val in enumerate(values):
                    self.comparison_table.setItem(r_idx, c_idx, qt_widgets.QTableWidgetItem(val))

            # Render raw samples table with exact canonical sample_id
            self.samples_table.setRowCount(len(sample_rows))
            for r_idx, sample in enumerate(sample_rows):
                values = [
                    sample.sample_id,
                    sample.boundary,
                    sample.target_id,
                    sample.workload_id,
                    sample.block_id,
                    f"{sample.elapsed:,}",
                ]
                for c_idx, val in enumerate(values):
                    self.samples_table.setItem(r_idx, c_idx, qt_widgets.QTableWidgetItem(val))

            # Populate diagnostics/code panes if provided in comparison payload
            data = reply.get("data", {})
            if isinstance(data, dict):
                if isinstance(data.get("baseline_code"), str):
                    self.baseline_code_view.setPlainText(data["baseline_code"])
                if isinstance(data.get("candidate_code"), str):
                    self.candidate_code_view.setPlainText(data["candidate_code"])
                if summary_vm.reasons:
                    self.diagnostics_view.setPlainText("\n".join(summary_vm.reasons))

        def _render_recommendations(self) -> None:
            items = sorted(self.state.recommendations.items())
            self.recommendation_table.setRowCount(len(items))
            for r_idx, (fn_name, langs) in enumerate(items):
                self.recommendation_table.setItem(r_idx, 0, qt_widgets.QTableWidgetItem(fn_name))
                self.recommendation_table.setItem(
                    r_idx, 1, qt_widgets.QTableWidgetItem(", ".join(langs))
                )
                self.recommendation_table.setItem(
                    r_idx,
                    2,
                    qt_widgets.QTableWidgetItem(self.state.rationales.get(fn_name, "")),
                )
                combo = qt_widgets.QComboBox(self.recommendation_table)
                combo.addItems(["(자동 추천)", "rust", "cpp", "go"])
                self.recommendation_table.setCellWidget(r_idx, 3, combo)

        def _render_events(self) -> None:
            self.events_table.setRowCount(len(self.state.events))
            for r_idx, ev in enumerate(self.state.events):
                seq = str(ev.get("sequence", r_idx + 1))
                ev_type = str(ev.get("state") or ev.get("event_type") or "")
                is_fix = "FIXTURE" if ev.get("fixture") else "LIVE"
                detail = str({k: v for k, v in ev.items() if k not in {"sequence", "state", "fixture"}})
                for c_idx, val in enumerate((seq, ev_type, is_fix, detail)):
                    self.events_table.setItem(r_idx, c_idx, qt_widgets.QTableWidgetItem(val))

        def _render_history(self) -> None:
            self.history_table.setRowCount(len(self.state.jobs))
            for r_idx, job in enumerate(self.state.jobs):
                jid = str(job.get("job_id", ""))
                st = str(job.get("state", ""))
                spec = job.get("spec", {})
                ep = str(spec.get("entrypoint", "")) if isinstance(spec, dict) else ""
                for c_idx, val in enumerate((jid, st, ep)):
                    self.history_table.setItem(r_idx, c_idx, qt_widgets.QTableWidgetItem(val))

        def _refresh_profile_visuals(self) -> None:
            hotspots, heatmap_lines, call_edges = build_default_profile_visuals(
                self.state.recommendations,
                self._collect_language_overrides(),
                entrypoint=self.entrypoint_input.text().strip() or "main.py",
            )
            self.state.hotspots = hotspots
            self.state.heatmap_lines = heatmap_lines
            self.state.call_edges = call_edges

            self.hotspot_table.setRowCount(len(hotspots))
            for r_idx, row in enumerate(hotspots):
                vals = [
                    row.function_name,
                    f"{row.self_pct:.1f}%",
                    f"{row.total_pct:.1f}%",
                    f"{row.call_count:,}",
                    row.recommended_language,
                    row.override_language or "—",
                ]
                for c_idx, val in enumerate(vals):
                    self.hotspot_table.setItem(r_idx, c_idx, qt_widgets.QTableWidgetItem(val))
            self.code_heatmap.set_lines(heatmap_lines)
            self.call_graph.set_edges(call_edges)

        def closeEvent(self, event: Any) -> None:  # noqa: N802
            self.controller.close()
            super().closeEvent(event)

    resolved_service: ApplicationService = (
        service if service is not None else FixtureApplicationService()
    )
    return FasterAnythingMainWindow(resolved_service)
