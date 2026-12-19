---
description: "git 정책(closed-loop-dev) — 커밋 · 푸시는 사용자가 한다(설정이 연 것만 에이전트) · 기본 브랜치 푸시 · 머지 · 태그는 늘 사용자 · 작업 트리 변경 금지 · 커밋 메시지 형식"
alwaysApply: true
---
# git 정책 (closed-loop-dev)

## 누가 무엇을 하나

`.cld/config.toml` 의 `[guard]` 가 정한다. 두 키 `allow_commit` · `push_branches` 가 없으면 «기본» 열이다.

| 일 | 기본 | 설정이 열었을 때 |
|---|---|---|
| 커밋 | 사용자 | `allow_commit = true` 면 에이전트. 사용자가 요청할 때만 한다 |
| 이슈 브랜치의 푸시 · PR 만들기 | 사용자 | `push_branches` 에 맞는 브랜치면 에이전트(PR 만들기는 초안 확인 뒤) |
| 기본 브랜치(`main` · `master` 등)의 푸시 · 머지 · 태그 | 사용자 | 사용자 |

- «사용자» 칸의 일은 요청을 받아도 에이전트가 실행하지 않는다. 명령을 준다.
- 사용자가 이슈를 맡기는 말은 그 이슈 브랜치의 커밋 요청까지 담는다. 커밋마다 다시 묻지 않는다. 그 이슈 브랜치가 아닌 곳(기본 브랜치도 여기 든다)의 커밋은 따로 요청받는다.
- 이슈 브랜치의 푸시는 따로 요청받지 않아도 된다. 끝내기 점검을 ✗ 0 으로 마치고 그 일을 커밋한 뒤에 한다(점검은 커밋 전에 돈다. 머지 커밋과 이미 커밋한 일은 커밋 뒤에 `check --base` 로 본다). PR 만들기(`gh pr create`)는 제목 · 본문 초안을 사용자에게 보이고 확인을 받은 뒤에만 실행한다.
- 에이전트가 커밋했으면 곧바로(푸시하거나 해시를 알리기 전에) `git status --short` 로 그 일의 파일이 커밋에서 빠지지 않았는지 본다. 점검은 빠진 파일을 알리지 않는다. 무시된 파일(`.gitignore`)은 이 명령에도 나오지 않는다.
- 다른 에이전트나 도구의 배정으로 일하는 워커는 배정에 사용자의 커밋 요청이 적혀 있을 때만 커밋하고 푸시한다. 없으면 명령을 돌려준다.
- 커밋 요청은 그 일의 문서 셋이 든 문서 저장소의 커밋까지 담는다. 문서 저장소의 푸시는 사용자가 한다.
- 다른 규칙 · 스킬의 «커밋은 사용자가 한다» · «커밋 명령을 준다» 는 요청받지 않았거나 설정이 닫혀 있을 때의 말이다. 요청받았고 열려 있으면 직접 커밋하고 해시를 알린다.
- 하위 에이전트(검토 · 반증 · 실행자)는 커밋 · 푸시하지 않는다.
- 이슈 브랜치는 사용자나 작업 도구(예: 오르카)가 만든다. 에이전트는 브랜치를 만들거나 옮겨 타지 않는다.
- 머지는 사용자가 시작한다. 충돌을 푸는 일은 에이전트가 할 수 있다(스킬 `cld-merge`). 푼 결과의 커밋은 위 표의 «커밋» 과 같다.
- 열린 꼴은 `git add <파일>; git commit -F "<메시지 파일>"` 과 `git push -u <원격> <브랜치>` 다. 다른 일과 한 줄에 섞지 않는다.

## 에이전트가 하지 않는 것

- **요청받지 않은 커밋, 설정이 열지 않은 커밋 · 푸시, 태그 만들기를 실행하지 않는다.** 가드는 요청이 있었는지 알 수 없다.
- 설정이 열었어도 하지 않는 것이 있다. 강제 푸시 · 원격 브랜치 지우기 · 앞 커밋 고치기(`--amend`) · 훅 건너뛰기(`--no-verify`) · `git -c cld.push=…`(사용자가 기본 브랜치를 푸시할 때만 쓰는 값)다.
- 작업 트리 · 이력을 바꾸는 명령도 실행하지 않는다 — `reset` · `clean` · `restore` · `checkout` · `switch` · `stash` · `rebase` · `merge` · `cherry-pick` · `revert` · `pull` · `am` · `apply` · `worktree` · `filter-branch` · `gc` · `prune` · `update-ref` · `branch` 만들기 · 지우기 · 이름 바꾸기 · `tag` 지우기 · `remote` 바꾸기 · `config` 쓰기.
  특히 `git clean -fdx` 는 `.gitignore` 된 산출물 · 데이터까지 지운다(git 으로 복구 불가).
- git worktree 를 만드는 도구도 쓰지 않는다. `EnterWorktree` 도구와 `isolation` 이 `worktree` · `remote` 인 Agent 도구 호출이다. 격리된 사본이 필요하면 `python .cld/harness/cld.py tree <rev> --out <스크래치>` 로 만들고, 에이전트는 읽기 전용으로 띄운다.
- 원격의 브랜치 · PR · 릴리스를 바꾸는 `gh` 명령도 실행하지 않는다 — `gh pr merge` · `gh issue develop` · `gh release` · `gh api` 의 쓰기. `gh pr create` 는 위 표가 열었을 때 초안을 보이고 사용자 확인을 받은 뒤에만 쓴다. `gh pr merge` 는 푸시 없이 기본 브랜치를 바꾼다. 가드는 `gh` 로 하는 머지(`gh pr merge` · `gh api` 의 머지)만 거부한다. 나머지는 걸리지 않으므로 이 규칙이 막는다. 이슈 쓰기는 스킬 `cld-issue` 5 절을 따른다(사용자 확인 뒤).
- 커밋을 하지 않을 때 에이전트가 하는 것은 여기까지다: 변경 파일 목록 · `git status` / `git --no-pager diff` 요약 · **Conventional Commits 커밋 메시지 초안**(파일로 쓰고 경로를 준다) · 실행할 명령.
  명령 예: `git add -u; git add <새 파일>; git commit -F "<메시지 파일>"`.
- **읽기 전용 git 은 자유롭게 쓴다** — `status` · `diff` · `log` · `show` · `blame` · `reflog` · `branch`(목록) · `tag`(목록) · `fetch` · `archive`(검증용 깨끗한 트리).

## 가드레일의 성격

- 훅(`closed-loop-dev` PreToolUse 가드)과 `permissions.deny` 는 **실수 방지 가드레일이지 보안 경계가 아니다.** 둘 다 명령 문자열만 본다. 훅은 설정이 연 커밋 · 푸시를 가릴 때만 저장소 상태(원격 · 브랜치 · 푸시 설정)를 함께 읽는다.
- 로컬 `pre-push` 훅(`cld.py githook install` 로 깐다)은 기본 브랜치로 가는 푸시를 git 이 막는다. 어느 도구가 불러도 듣는다. `--no-verify` · 훅을 깔지 않은 클론 · GitHub API 는 막지 못한다.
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
