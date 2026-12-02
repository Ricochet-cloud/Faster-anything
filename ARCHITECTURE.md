# Faster-anything의 실행 구조

GitHub 프로젝트 이름은 `Faster-anything`이다. Python에서는 `import fasteranything`으로 패키지를 불러오고 `fasteranything` 명령으로 CLI를 실행한다. 팀원의 첫 설정과 브랜치 생성 절차는 [인계 문서](TEAM_HANDOFF.md)에 있다.

CLI와 UI는 `core.service.ApplicationService`를 통해 작업을 요청한다. 1단계에서는 UI 개발용 fixture 서비스로 응답 형식을 확인할 수 있다. 이 서비스는 모든 응답에 `fixture=True`를 표시한다. 실제 로그인·작업 생성·측정·적용은 후속 단계에서 연결한다.

정적 분석이 발급한 `obligation_id`를 동적 검사에 전달한다. 코어 어댑터는 모듈 CLI의 JSON 요청·응답과 대상 해시를 검증한다. benchmarks는 정확성을 확인한 후보와 baseline을 대상으로 prepare에서 계획을 고정한 뒤 run에서 표본을 반환한다. 팀원 모듈에는 현재 패키지 자리만 예약되어 있다.

로컬 실행기는 프로세스 한 번 실행하기와 격리된 Python 워커에서 함수 배치 실행하기를 제공한다. 함수 측정 시간은 워커 내부에서 잰다. 빌드·AI 작업과 측정이 겹치지 않도록 공통 슬롯을 사용한다. 이 실행기는 신뢰할 수 있는 코드의 실행 수명과 작업 경로를 관리한다. 호스트 파일시스템 및 네트워크 접근의 보안 격리는 제공하지 않는다.

## 후속 코어 판정 기준

HYBRID_FUNCTION은 함수 차등 검증, 실제 native 호출, 변환·FFI를 포함한 전체 workload 측정을 요구한다. WHOLE_PROJECT는 별도 확장 범위이며 현재 UNSUPPORTED다. 비교 대상, workload 가중치·정규화·동률 규칙은 측정 전에 고정한다. 대표 workload의 원본 중앙값을 후보 중앙값으로 나눈 speedup과 대응 블록의 95% 신뢰구간을 사용한다. 기본 임계값 T는 1.10이다.

정상 반복 실행시간, 최초 import·런타임 초기화 시간, 빌드 비용과 모델 호출 비용을 각각 기록한다. 정상 반복 실행시간에 초기화나 빌드·모델 비용을 더하지 않는다.

| 조건 | 코어 결과 |
| --- | --- |
| 정확성·범위·native 진입 확인 후 구간 하한 ≥ T | IMPROVED |
| 같은 전제에서 구간 상한 < T | BASELINE_RETAINED |
| 구간이 T를 걸치거나 표본 부족·과도한 변동 | INCONCLUSIVE |
| 빌드·정적·동적 검증에서 모든 후보 탈락 | NO_VALID_CANDIDATE |
| 필수 모듈·인증·도구 부족으로 평가 불가 | BLOCKED. 실행 가능한 다른 언어는 계속 진행 |

fixture, skip, 미설치 결과는 측정 근거에서 제외한다. 함수 단독 개선은 별도 기록한다. 저장·적용·원복과 Windows 패키징은 후속 단계 범위다.
