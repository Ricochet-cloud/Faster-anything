# `fasteranything.benchmarks`

Qt(`PySide6`) 비의존 성능 측정 및 통계 평가 엔진입니다. 정본 계약(`src/fasteranything/contracts/`)과 공통 로컬 실행기(`src/fasteranything/execution/`)를 직접 사용하며, Python API와 모듈 CLI가 동일한 실행 함수(`execute_benchmark_request`)를 호출합니다.

## 1. 모듈 진입점 및 종료 코드

```bash
python -m fasteranything.benchmarks --request request.json --response response.json
```

선택 옵션:
- `--workspace PATH`: 작업공간 루트 경로(기본값: 현재 작업 디렉터리)
- `--spec RELPATH`: 작업공간 상대 경로의 `benchmark_spec.json`
- `--phase {public,final_confirmation}`: `prepare` 단계의 비교 단계 지정
- `--overall-timeout-ms MS`: 전체 측정 예산 초과 시 종료 코드 `4`로 중단

공통 프로토콜 종료 코드(`CONTRACTS.md`):
- `0`: 규격에 맞는 `ResponseEnvelope`를 원자적 UTF-8 JSON으로 기록 완료 (`COMPLETED`, `INCONCLUSIVE`, `UNSUPPORTED`, `ERROR`, `CANCELLED` 포함)
- `1`: 내부 크래시 또는 요청/응답 파일 I/O 실패
- `2`: CLI 인자 오류, 중복 JSON 키, 비유한 숫자(`NaN`/`Infinity`), 모델·프로토콜 버전 오류
- `3`: 요청/대상 집합/계획/스냅샷/바이너리 해시 불일치 또는 작업공간 경로 탈출(`IntegrityError`)
- `4`: 취소 또는 전체 시간 초과로 유효한 응답을 완성할 수 없음

## 2. 2단계 프로토콜 (`prepare` → `run`)

1. **`operation="prepare"`**:
   - `candidate_id=null`, `benchmark_plan_sha256=null`, `test_plan_sha256=null`을 검증합니다.
   - `baseline` 1개와 `correctness_passed=true` 후보 집합(`comparison_targets`)의 결정적 정렬 및 `target_set_sha256`과 작업공간 파일 해시를 검증합니다.
   - 새 `BenchmarkPlan`과 정본 바이트 SHA-256(`benchmark_plan_sha256`)을 `PreparedPlan` 응답 payload에 반환합니다. 표본(`samples`)이나 순위는 생성하지 않습니다.
2. **`operation="run"`**:
   - `benchmark_plan_sha256`, `target_set_sha256`, 원본·후보 산출물 해시를 실행 전·후로 재검증합니다.
   - 직전 `prepare` 요청/응답이 함께 전달되면 `validate_prepare_to_run`으로 계획 바꿔치기를 차단합니다.
   - 원본 누락, 바이너리 바꿔치기, 변경된 계획, 필수 블록 누락, `public`/`final_confirmation` 혼합 계획은 즉시 `IntegrityError`(종료 코드 `3`)로 거부합니다.

## 3. 공정한 실행 경계와 통계 엔진

- **실행 경계 (`HYBRID_FUNCTION`)**:
  - 전체 업무 벽시계 시간(최종 개선 근거): `ExecutionService.run_process`
  - 함수 단위 측정(별도 진단·기록): `ExecutionService.run_worker_batch` (`tagged_codec` 직렬화/역직렬화)
  - 모든 측정은 `ExecutionService.acquire_exclusive_benchmark_slot(job_id)` 내부에서 순차 실행합니다.
  - `WHOLE_PROJECT` 모드는 현재 `BenchmarkStatus.UNSUPPORTED`를 반환합니다.
- **균형 블록 스케줄 (`scheduler.py`)**:
  - 대상 2개(baseline + 후보 1개): 연속 블록 쌍마다 정확한 **AB / BA** 교차 배치.
  - 대상 3개 이상: 계획 해시와 대상 집합 해시에서 파생된 seed로 **Williams 균형 블록 순서**를 생성하고 seed 및 블록별 실행 순서를 기록합니다.
- **비용 분리 및 결측·제외 정책**:
  - warmup 및 최초 cold/import 초기화 비용, 빌드/모델 비용은 `CostBreakdown`에 별도 기록하며 정상 반복 `samples`에 더하지 않습니다.
  - `all_fallback` 또는 미호출(`not_invoked`) workload는 개선 근거에서 제외합니다.
  - 취소(`CANCELLED`), 충돌(`CRASHED`/`ERROR`), 시간 초과(`TIMEOUT`) 표본은 절대 `0` ns로 저장하거나 조용히 삭제하지 않으며 `failed_samples`와 `diagnostics`에 명시 기록합니다.
- **주 목적함수와 통계 (`stats.py`)**:
  - 주 목적함수는 전체 업무 벽시계 시간 중앙값 최소화이며 `speedup = B / C`, `time_saved_ns = B - C`, `percent_reduction = 100 * (1 - C / B)`를 계산합니다.
  - 독립 블록 단위 대응 bootstrap 신뢰구간(기본 95%, 재표본 2000회)을 계산하여 정본 `ComparisonSummary`와 최소 개선폭 `T = 1.10` 비교 근거를 생성합니다.
  - 개발 비교(`public`)와 독립 최종 확인(`final_confirmation`)은 계획·seed·분석 결과에서 엄격히 분리됩니다.
