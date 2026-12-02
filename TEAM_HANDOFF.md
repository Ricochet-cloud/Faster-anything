# 세 팀원의 첫 체크아웃

원본은 공개 저장소 [leekmny/Faster-anything](https://github.com/leekmny/Faster-anything)이며 기본 브랜치는 `main`이다. 세 팀원은 Collaborator 초대 없이 개인 계정으로 포크할 수 있다. 이경민이 인계한 40자리 `BOOTSTRAP_SHA`를 준비한다. 역할 코드는 임채령 `static`, 신능일 `dynamic`, 최정우 `bench-ui`다.

1. Git, GitHub CLI, Python 3.12, uv를 준비한다. PowerShell에서 `git --version`, `gh --version`, `py -3.12 --version`, `uv --version`을 확인한다. Python 런처가 없는 환경에서는 `python --version`으로 3.12인지 확인한다.
2. `gh auth status --hostname github.com`에서 본인 계정을 확인한다. 미인증이면 `gh auth login --hostname github.com --git-protocol https --web`로 브라우저 인증을 마친다. 다음 명령으로 원본의 이름, 공개 범위와 기본 브랜치를 확인한다.

   ```powershell
   gh auth setup-git --hostname github.com
   $login = (gh api --hostname github.com user --jq .login).Trim()
   $upstream = 'leekmny/Faster-anything'
   $fork = "$login/Faster-anything"
   gh repo view "https://github.com/$upstream" --json nameWithOwner,visibility,defaultBranchRef
   ```

3. 본인 계정에 포크가 없으면 `gh repo fork "https://github.com/$upstream" --clone=false --remote=false`로 만든다. 기존 포크도 아래 명령으로 소유자와 부모 저장소를 확인한다. 클론할 상위 폴더에서 실행한다.

   ```powershell
   $info = gh api --hostname github.com "repos/$fork" | ConvertFrom-Json
   if ($LASTEXITCODE -ne 0 -or $info.full_name -ne $fork -or $info.parent.full_name -ne $upstream) {
       throw '본인 계정의 포크와 원본을 확인하세요.'
   }
   git clone "https://github.com/$fork.git" Faster-anything
   if ($LASTEXITCODE -ne 0) { throw '포크 클론 실패' }
   Set-Location -LiteralPath Faster-anything
   git remote add upstream "https://github.com/$upstream.git"
   git remote set-url --push upstream DISABLED
   git remote -v
   ```

   `origin`의 fetch/push 대상은 개인 포크여야 한다. `upstream`의 fetch 대상은 원본이며 push 대상은 `DISABLED`여야 한다.

4. 전달받은 해시가 원본 기본 브랜치 이력에 속하는지 확인하고 역할 브랜치를 만든다.

   ```powershell
   $sha = Read-Host '전달받은 BOOTSTRAP_SHA'
   $role = Read-Host 'static, dynamic 또는 bench-ui'
   if ($sha -notmatch '^[0-9a-f]{40}$' -or $role -notin @('static','dynamic','bench-ui')) { throw '입력 확인 필요' }
   git fetch upstream main
   if ($LASTEXITCODE -ne 0) { throw '원본 fetch 실패' }
   git merge-base --is-ancestor $sha upstream/main
   if ($LASTEXITCODE -ne 0) { throw '원본 main에서 기준 SHA를 확인할 수 없음' }
   git switch -c "feat/$role" $sha
   if ($LASTEXITCODE -ne 0) { throw '브랜치 생성 실패' }
   uv sync --locked --extra dev
   uv run --locked --extra dev python -m pytest -q tests/contracts
   uv run --locked --extra dev fasteranything selftest
   ```

5. 위 설치·검사 명령이 모두 종료 코드 0이어야 작업을 시작할 수 있다. `doctor`는 사용 가능한 도구 목록을 출력하면 0으로 끝나며 설치되지 않은 도구에는 BLOCKED를 표시한다. selftest 실패는 1이다. 외부 모듈 CLI의 코드 0·1·2·3·4는 [계약 문서](CONTRACTS.md)를 따른다.
6. 소유 경로의 구현과 테스트를 커밋한 뒤 개인 포크로 push하고 원본에 PR을 연다.

   ```powershell
   uv run --locked --extra dev ruff check .
   uv run --locked --extra dev mypy
   uv run --locked --extra dev pytest -q
   git push -u origin "feat/$role"
   gh pr create --repo "github.com/$upstream" --base main --head "${login}:feat/$role" --draft --fill
   ```
