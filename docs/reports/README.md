# `fasteranything.reports`

Qt(`PySide6`) 비의존 오프라인 보고서 생성 패키지입니다. 읽기 전용 근거 스냅샷(`ReportEvidenceSnapshot`)으로부터 정본 `ReportModel`과 표준화된 표·해시 원장(`AssembledReport`)을 **단 한 번** 조립하고, 오프라인 HTML · Windows 한국어 PDF · 원시 CSV가 동일한 수치, `sample_id`, 코어 결정(`Outcome`, `selected_candidate_id`), 해시를 참조하도록 보장합니다.

## 1. 단일 스냅샷 조립 및 제외 정책

- `assemble_report(snapshot) -> AssembledReport`:
  - 정본 `fasteranything.contracts.models.ReportModel`을 한 번 조립합니다.
  - 모든 원시 표본에 결정적 `sample_id` (`e2e:...` / `fn:...`)를 부여해 HTML · PDF · CSV가 정확히 같은 식별자를 공유합니다.
  - **필수 포함 8개 섹션**:
    1. 모드 · 포팅 범위 · 누락 (`OptimizationMode`, `requested_scope`, `CoverageResult`)
    2. 언어 추천 근거 · 사용자 Override (`LanguageRecommendationReport`, `language_overrides`)
    3. 원본 · 후보 · 공개 입출력 · 환경 · 재현 명령
    4. 실제 경로 · `native_calls` / `fallback_calls` · 측정 경계 및 균형 스케줄
    5. 수정 계보 · 시도 횟수 · 분리 비용(정상 반복, Cold/Import Init, 빌드, 모델)
    6. 정적 · 동적 검증 근거
    7. 전체/함수 통계 · 95% 신뢰구간 · 최소 개선폭 `T = 1.10` 비교 · 원본 유지 사유 · 한계 · 원시 표본 표
    8. 모든 암호화 해시(SHA-256)
  - **엄격한 제외 규칙**:
    - 상세 디버그/컴파일 로그(`raw_logs`) 제외
    - API 키·토큰·비밀값(`secrets`, `OPENAI_API_KEY`, `Bearer ...`, `sk-...`, `ghp_...` 등) 자동 마스킹/제외
    - 비공개 최종 확인 입력(`private_final_confirmation_inputs`, `final_confirmation` 입력 경로) 제외
  - **`FIXTURE` 배지**: `ReportModel.fixture == True`이면 모든 HTML 상단 배너·각 섹션 헤더, 모든 PDF 페이지 상단 헤더, CSV `fixture=true` 열에 명시적으로 표식합니다.

## 2. 출력 형식 및 원자적 교체

- **오프라인 정적 HTML (`html_renderer.py`)**:
  - 외부 CDN/폰트/스크립트 요청이 전혀 없는 단일 정적 HTML5 문서.
  - 모든 코드·경로·모델 텍스트·진단 문자열을 `html.escape(..., quote=True)`로 엄격히 이스케이프.
  - 인라인 SVG 차트(전체 업무 Speedup, 95% CI 오차막대, 함수 단독 Speedup, `T=1.10` 기준선, 범례)를 원시 수치 표 바로 옆(`.chart-and-table`)에 배치.
- **Windows 한국어 PDF (`pdf_renderer.py`, `pdf_builtin.py`, `fonts.py`)**:
  - WeasyPrint를 사용하지 않으며 다음 우선순위로 오프라인 PDF를 생성합니다:
    1. `reportlab` (+ Windows `C:\Windows\Fonts\malgun.ttf` / `malgunbd.ttf` 자동 탐색 및 번들·오픈소스 한글 폰트 fallback + `matplotlib` 300-DPI 정적 차트 또는 ReportLab 벡터 차트)
    2. `typst` CLI (설치 시 선택 가능)
    3. `builtin` 순수 Python PDF 1.4 엔진 (TrueType `Identity-H` + `/ToUnicode` CMap 한글 폰트 내장, CI `--locked --extra dev` 환경에서도 외부 의존성 없이 실제 다중 페이지 한국어 PDF 생성)
  - 모든 백엔드에서 다중 페이지 나눔, 표 반복 제목행(`repeatRows=1`), 긴 경로·SHA-256 줄바꿈, 범례, 전 페이지 `FIXTURE` 배지를 지원합니다.
- **원시 CSV (`csv_renderer.py`)**:
  - `sample_id`, `outcome`, `selected_candidate_id`, `fixture`, `elapsed`, `speedup`, `ci95_lower`, `ci95_upper`, `native_calls`, `fallback_calls`, 해시 등을 RFC-4180 UTF-8 CSV로 기록합니다.
- **원자적 파일 교체**: HTML · PDF · CSV 모두 같은 디렉터리의 임시 파일(`.fa-report-*`)에 기록한 뒤 `os.replace`로 원자적으로 교체합니다.

## 3. 사용 예시

```python
from pathlib import Path
from fasteranything.reports import export_report_bundle

assembled, paths = export_report_bundle(snapshot, Path("out/reports"), stem="job-01")
```
