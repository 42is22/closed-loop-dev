---
description: "git 정책(closed-loop-dev) — 에이전트는 커밋 · 푸시 · 태그 · 작업 트리 변경을 하지 않는다 · 커밋 메시지 초안까지"
alwaysApply: true
---
# git 정책 (closed-loop-dev)

## 에이전트가 하지 않는 것

- **git commit · push · tag 만들기를 실행하지 않는다.** 사용자가 요청해도 실행하지 않고 명령을 준다.
- 작업 트리 · 이력을 바꾸는 명령도 실행하지 않는다 — `reset` · `clean` · `restore` · `checkout` · `switch` · `stash` · `rebase` · `merge` · `cherry-pick` · `revert` · `pull` · `am` · `apply` · `worktree` · `filter-branch` · `gc` · `prune` · `update-ref` · `branch` 만들기 · 지우기 · 이름 바꾸기 · `tag` 지우기 · `remote` 바꾸기 · `config` 쓰기.
  특히 `git clean -fdx` 는 `.gitignore` 된 산출물 · 데이터까지 지운다(git 으로 복구 불가).
- git worktree 를 만드는 도구도 쓰지 않는다. `EnterWorktree` 도구와 `isolation` 이 `worktree` · `remote` 인 Agent 도구 호출이다. 격리된 사본이 필요하면 `python .cld/harness/cld.py tree <rev> --out <스크래치>` 로 만들고, 에이전트는 읽기 전용으로 띄운다.
- 원격의 브랜치 · PR · 릴리스를 바꾸는 `gh` 명령도 실행하지 않는다 — `gh pr create` · `gh pr merge` · `gh issue develop` · `gh release` · `gh api` 의 쓰기. `gh pr merge` 는 푸시 없이 기본 브랜치를 바꾼다. 가드는 `gh` 를 보지 않으므로 걸리지 않는다. 이슈 쓰기는 스킬 `cld-issue` 5 절을 따른다(사용자 확인 뒤).
- 에이전트가 하는 것은 여기까지다: 변경 파일 목록 · `git status` / `git --no-pager diff` 요약 · **Conventional Commits 커밋 메시지 초안**(파일로 쓰고 경로를 준다) · 실행할 명령.
  명령 예: `git add -u; git add <새 파일>; git commit -F "<메시지 파일>"`.
- **읽기 전용 git 은 자유롭게 쓴다** — `status` · `diff` · `log` · `show` · `blame` · `reflog` · `branch`(목록) · `tag`(목록) · `fetch` · `archive`(검증용 깨끗한 트리).

## 가드레일의 성격

- 훅(`closed-loop-dev` PreToolUse 가드)과 `permissions.deny` 는 **실수 방지 가드레일이지 보안 경계가 아니다.** 둘 다 명령 문자열만 본다.
- 가드가 다시 보는 것: `bash -c` · `sh -c` · `zsh -c` 같은 다른 셸 · `su -c` · `npx -c` · `pwsh` · `powershell`(`-Command` 와 그 약어 · 위치 인자) · `cmd /c` · `Invoke-Expression` · `eval` 의 인자, `$( … )` · `@( … )` · `<( … )` · 백틱 치환의 안, 앞말(`A=B` · `env` · `timeout` · `xargs` · `nohup` · `start` · `Start-Process` · `wsl` · `uv run` · `then` · `find -exec` · zsh 의 `noglob` · PowerShell 의 `.` · `return` · 대입 등) 뒤의 git, 붙여 쓴 괄호(PowerShell `if($?){git push}` · `(git push).Count`), 배경 실행 `&` 뒤의 명령, git 앞뒤의 리다이렉션(`*>` · `{fd}>` 포함), `$'git'` · `git $(echo push)` · `git {push,origin}` · `git -C "$(pwd)" commit` 처럼 셸이 이름 · 하위 명령 · 옵션 값을 만드는 꼴이다.
- 주석: 줄 머리 `#` 주석은 셸을 아는 도구(Bash · PowerShell) 명령에서, 앞 줄들이 따옴표 · 이스케이프 · heredoc · 홀 CR 없이 끝날 때만 가린다. 그 밖의 주석 · 따옴표 붙은 heredoc · here-string 안의 `$(git …` 은 거부된다(닫히는 쪽).
- 가드가 보지 않는 것은 두 부류다. 명령 글을 데이터로 넘겨 다른 통로로 돌리는 꼴이 하나다: `python -c` 같은 스크립트 인자 · 스크립트 파일 · `-EncodedCommand` · 변수 · 별칭 · 함수에 담은 명령(`git $sub` · `$(echo git) push`) · `Start-Process -ArgumentList` · `env -S` 의 인자 · 표준 입력으로 셸에 먹이기(`echo git push | bash` · `'git push' | iex`) · 문자열을 코드로 돌리는 API(`[scriptblock]::Create`) · heredoc 본문의 백틱 치환. 셸의 이스케이프 · 따옴표로 낱말을 꾸민 꼴이 다른 하나다: PowerShell 낱말 안 백틱 · cmd 캐럿 · 유니코드 공백. worktree 는 도구 호출만 본다. 하위 에이전트 정의 파일의 `isolation: worktree` · 워크플로의 `agent({isolation: 'worktree'})` · `claude --worktree` · 백그라운드 세션의 worktree 격리는 보지 않는다. 이렇게 부르면 지나간다.
- 따라서 가드에 걸리지 않았다고 해도 되는 것이 아니다. 이 규칙이 우선이다.

## 커밋 메시지

- 형식: `<type>(<scope>): <subject>` — type ∈ feat · fix · docs · refactor · perf · test · chore · ci.
- 본문에는 무엇이 바뀌었나 · 게이트 결과 한 줄 · 외부 인지 필요 여부를 적는다. 끝에 협업 표기가 규약이면 따른다.
- 이슈에서 온 일이면 본문 끝에 번호를 적는다. 이 커밋으로 이슈의 완료 조건이 모두 차면 `Closes #N`, 현장 확인 · 출하 같은 조건이 남으면 `Refs #N` 이다. GitHub 은 `Closes` 가 든 커밋이 기본 브랜치에 올라가면 이슈를 닫는다. 이슈 저장소가 다르면 `<owner>/<name>#N` 꼴로 적는다.

## 버전

- 버전 · CHANGELOG · 태그는 한 묶음이다. 버전을 끊을 때 에이전트는 태그 명령(`git tag -a vX.Y.Z -m "…"`)을 커밋 명령 옆에 함께 제시한다. 태그는 사용자가 단다. 출하 직전 독립 검증을 하는 판은 그 검증과 `ship check` 를 통과한 뒤에 단다.
- 개발 기간에 버전을 고정하는지(예: `X.Y.Z-dev`)는 결정 기록(자리는 `cld.py status` 가 보인다)을 따른다.
