# 팀 소유 경로

| 담당자 | 브랜치 | 패키지 및 작업 범위 |
| --- | --- | --- |
| 이경민 | `feat/lkm` | `contracts/`, `core/`, `ai/`, `profiling/`, `porting/`, `backends/`, `execution/`, `storage/`, `experiments/`, `packaging/`, 스크립트, 루트 설정과 CI |
| 임채령 | `feat/static` | `src/fasteranything/static/`, `tests/static/`, `docs/static/`. 정적 의미·위험 분석, coverage와 동적 확인 의무 발급 |
| 신능일 | `feat/dynamic` | `src/fasteranything/dynamic/`, `tests/dynamic/`, `docs/dynamic/`. 함수 차등 비교, 통합 회귀, 반례 축소와 독립 확인 |
| 최정우 | `feat/bench-ui` | `src/fasteranything/{benchmarks,reports,ui}/`, 해당 테스트·문서, `assets/ui/`. 벤치마크 계획·측정·통계, Qt UI, HTML/PDF 보고서 |

공통 데이터 형식에 변경이 필요하면 LKM과 계약, 스키마, fixture를 함께 검토한다. 각 팀원은 공통 실행기를 호출한다. 성능 신뢰구간은 benchmarks가 계산하고 채택 여부는 core가 결정한다. UI와 보고서는 저장된 결과를 표시한다. Qt 의존성은 ui에만 둔다.
