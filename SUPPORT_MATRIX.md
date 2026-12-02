# 지원 범위

기준 호스트는 Windows x64 및 Python 3.12다. 새 셸에서 `uv sync --locked --extra dev` 후 `uv run --locked --extra dev fasteranything doctor`를 실행하면 현재 PATH와 Python 환경에서 확인한 도구 상태가 표시된다.

| 경로 | 필요 조건 | 부트스트랩에서 확인하는 범위 |
| --- | --- | --- |
| Core / UI | Python 3.12, uv 또는 pip. UI는 별도 ui extra의 PySide6 필요 | 계약, 로컬 실행기, fixture 서비스. 실제 GUI는 팀원 담당 |
| AI | 공식 Codex CLI와 로그인 | `codex --version`, `codex app-server --help`, `codex login status`로 확인. provider 구현은 2단계 |
| Rust | rustc, cargo, maturin, MSVC linker | PyO3 release 빌드용 도구 조사 |
| Go | Go, CGO 활성화, 호환 gcc/MinGW-w64 | c-shared + C ABI 도구 조사. DLL은 후보별 워커 프로세스에서만 사용 |
| C++ | nanobind, CMake, Ninja와 컴파일러 또는 MSVC cl.exe | 빌드 도구 조사. MSVC는 개발자 셸에서 실행 |
| Zig / Nim / Mojo / Julia | 후속 backend 등록 대상 | UNSUPPORTED |
| WHOLE_PROJECT | 프로젝트 단위 포팅 | UNSUPPORTED |

doctor의 READY는 도구 확인 결과다. 실제 네이티브 빌드나 성능 개선 여부는 개별 후보를 실행한 뒤 판정한다. 설치되지 않은 필수 도구는 BLOCKED로 표시한다. 현재 단계에서 profile, optimize, inspect, export, gui는 NOT_CONFIGURED와 종료 코드 2를 반환한다.

1단계 작성 환경은 Windows x64, Python 3.12.10, uv 0.13.8, Git 2.56.0.windows.4, GitHub CLI 2.104.0, Codex CLI 0.172.0이다. Python 패키지별 설치 버전과 배포물 해시는 `uv.lock`에서 확인할 수 있다. Git 연동과 로그인 상태 조회에는 각 도구의 공식 인터페이스를 사용한다. [GitHub CLI 인증과 Git](https://cli.github.com/manual/gh_auth_setup-git) · [Codex 인증](https://developers.openai.com/codex/auth/)
