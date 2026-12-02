# `ApplicationService` UI 확장 계약 제안 (v1.2.0 후속)

현재 `src/fasteranything/ui/`는 정본 `ApplicationService` 18종(기본 12종 + v1.2.0 확장 6종)만 엄격히 호출하며, 미구현 확장 메서드를 임의로 호출하지 않습니다. 2차 시각 보강(함수 프로파일 열지도·호출 그래프·후보별 코드 diff·적용 이력)을 실데이터와 무손실 연결하기 위해 코어(`feat/lkm`)에 아래 확장 메서드를 제안합니다.

## 제안 목록

| 제안 메서드 | 목적 | 현재 v1.2.0 UI 동작 |
| --- | --- | --- |
| `get_profile_snapshot(job_id: str) -> ServiceReply` | 함수별 self/total 시간, 호출 횟수, 라인별 코드 열지도(`line_no`, `hotness_pct`), 호출 그래프 간선(`caller`, `callee`, `call_count`) 반환 | `analyze_project`의 `LanguageRecommendationReport` 기반 요약으로 안전하게 대체 표시 |
| `get_candidate_diff(job_id: str, candidate_id: str) -> ServiceReply` | 원본 대비 래퍼·네이티브 코드 unified diff와 정적·동적 진단 요약 반환 | `get_comparison` 응답의 선택 필드(`baseline_code`, `candidate_code`, `reasons`) 표시 |
| `list_apply_records(job_id: str) -> ServiceReply` | 적용/롤백 이력(`apply_record_id`, `candidate_id`, `dry_run`, `applied_at`, `rolled_back`) 조회 | 세션 내 직전 `apply_candidate` 반환 `apply_record_id`로 롤백 지원 |
| `get_report_artifact_summary(job_id: str, format: str) -> ServiceReply` | 오프라인 HTML/PDF/CSV 내보내기 결과 경로 및 `FileDigest` 요약 조회 | `export_bundle(job_id, format=...)` 반환 메타데이터 표시 |

## 계약 원칙
- 모든 제안 메서드는 기존 `ServiceReply` (`{"fixture": bool, "data": Payload}`)와 `contracts/` 정본 모델을 따릅니다.
- UI는 상세 디버그 로그·비밀값·비공개 `final_confirmation` 입력을 요청하거나 표시하지 않습니다.
