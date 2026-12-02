# `fasteranything.ui`

Windows x64 · Python 3.12 · PySide6 기반 데스크톱 UI 패키지입니다.

## 1. 아키텍처 및 경계 준수
- **정본 `ApplicationService` 18종 전용 소비**:
  - 기본 12종: `get_capabilities`, `get_connection_status`, `begin_login`, `logout`, `create_job`, `start_job`, `cancel_job`, `subscribe_events`, `list_jobs`, `get_job`, `get_comparison`, `export_bundle`
  - v1.2.0 확장 6종: `analyze_project`, `confirm_job_plan`, `apply_candidate`, `rollback_candidate`, `resume_job`, `clone_job`
- **금지 경계**:
  - `sqlite3` 등 DB 직접 접근 금지
  - `ExecutionService` / `LocalExecutionService` / `subprocess` 직접 실행 금지
  - 사용자 프로젝트 파일 직접 읽기/쓰기 금지 (디자인 토큰 `assets/ui/`만 참조)
  - UI 스레드 블로킹 금지 (`AsyncServiceController` 백그라운드 워커 스레드풀 + Qt 시그널 마샬링)
  - 모듈 `import` 시 `QApplication` 생성·실행 금지 (명시적 `launch_gui()` 호출만 허용)

## 2. 화면 구성
1. **정직한 `FIXTURE` 배너 및 연결·준비 상태 표시줄**: `ServiceReply.fixture == True`이면 상단에 빨간색 `FIXTURE 모드` 배너를 상시 표시합니다.
2. **최상단 결과 요약 표시줄**: 코어 `Outcome`, 채택 후보, 전체 업무 `Speedup (B/C)` · `95% CI`, 표본 수, 적용(Dry-Run/실제)·롤백 버튼.
3. **탭 1 (프로젝트 설정 · 언어 추천 · 실행 제어)**: 진입점·범위·모드(`HYBRID_FUNCTION` / `WHOLE_PROJECT (UNSUPPORTED)`), 분석·생성·계획 확정·시작·취소·재개·복제, 언어 추천·Override 표.
4. **탭 2 (실시간 이벤트 · 후보 진행 · 코드/진단 비교)**: 증분 `subscribe_events` 표, 원본/후보 코드 및 진단 비교.
5. **탭 3 (성능 대시보드 · 이력 · 내보내기)**: `SpeedupChartWidget`(`QPainter`) + 비교 통계 표 + 원시 `sample_id` 표 + 작업 이력 + 번들 내보내기.
6. **탭 4 (2차 시각 · 접근성 보강)**: 함수 프로파일 표, 색상+수치 병기 코드 열지도(`CodeHeatmapWidget`), 방향 호출 그래프(`CallGraphWidget`).

## 3. 접근성 및 DPI 검증
- 디자인 토큰: [tokens.json](../../assets/ui/tokens.json), 테마: [theme.qss](../../assets/ui/theme.qss)
- 키보드 탐색: 명시적 `:focus` 포커스 링, `accessibleName`/`accessibleDescription`, `setTabOrder`, `Alt+1`..`Alt+4` 탭 단축키, `F5` 이벤트 새로고침.
- DPI 스케일링: `QT_QPA_PLATFORM=offscreen` 환경에서 **100% (`1.0`), 150% (`1.5`), 200% (`2.0`)** 렌더링 및 레이아웃 비붕괴 검수 완료.
- 미구현 프로파일·차분 확장 계약 제안은 [contract-proposal.md](contract-proposal.md)에 정리되어 있습니다.
