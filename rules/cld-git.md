---
description: "git 정책(closed-loop-dev) — 에이전트는 커밋 · 푸시 · 태그 · 작업 트리 변경을 하지 않는다 · 커밋 메시지 초안까지"
alwaysApply: true
---
# git 정책 (closed-loop-dev)

## 에이전트가 하지 않는 것

- **git commit · push · tag 만들기를 실행하지 않는다.** 사용자가 요청해도 실행하지 않고 명령을 준다.
- 작업 트리 · 이력을 바꾸는 명령도 실행하지 않는다 — `reset` · `clean` · `restore` · `checkout` · `switch` · `stash` · `rebase` · `merge` · `cherry-pick` · `revert` · `pull` · `branch` 만들기 · 지우기.
  특히 `git clean -fdx` 는 `.gitignore` 된 산출물 · 데이터까지 지운다(git 으로 복구 불가).
- 에이전트가 하는 것은 여기까지다: 변경 파일 목록 · `git status` / `git --no-pager diff` 요약 · **Conventional Commits 커밋 메시지 초안**(파일로 쓰고 경로를 준다) · 실행할 명령.
  명령 예: `git add -u; git add <새 파일>; git commit -F "<메시지 파일>"`.
- **읽기 전용 git 은 자유롭게 쓴다** — `status` · `diff` · `log` · `show` · `blame` · `reflog` · `branch`(목록) · `tag`(목록) · `fetch` · `archive`(검증용 깨끗한 트리).

## 가드레일의 성격

- 훅(`closed-loop-dev` PreToolUse 가드)과 `permissions.deny` 는 **실수 방지 가드레일이지 보안 경계가 아니다.** 둘 다 명령 문자열만 본다.
- 가드가 다시 보는 것: `bash -c` · `sh -c` · `pwsh` · `powershell`(`-Command` 와 그 약어 · 위치 인자) · `cmd /c` · `Invoke-Expression` 의 인자, `$( … )` · `@( … )` · `<( … )` · 백틱 치환의 안(작은따옴표 · 주석 · 따옴표 붙은 heredoc 안은 펼치지 않는다. 다만 그 안의 `$(git …` 꼴은 낱말로 걸려 거부된다), 앞말(`A=B` · `env` · `timeout` · `xargs` · `nohup` · `then` · `find -exec` 등) 뒤의 git 이다.
- 가드가 보지 않는 것: `python -c` 같은 스크립트 인자 · 스크립트 파일 · `-EncodedCommand` · 변수 · 별칭 · 함수에 담은 명령 · `Start-Process` · `env -S` 의 인자 · 붙여 쓴 `iex("…")` · `eval` 의 인자 · 배경 실행 `&` 뒤의 명령 · git 앞뒤의 리다이렉션 · `$'git'` 처럼 셸이 만드는 이름이다. 이렇게 부르면 지나간다.
- 따라서 가드에 걸리지 않았다고 해도 되는 것이 아니다. 이 규칙이 우선이다.

## 커밋 메시지

- 형식: `<type>(<scope>): <subject>` — type ∈ feat · fix · docs · refactor · perf · test · chore · ci.
- 본문에는 무엇이 바뀌었나 · 게이트 결과 한 줄 · 외부 인지 필요 여부를 적는다. 끝에 협업 표기가 규약이면 따른다.

## 버전

- 버전 · CHANGELOG · 태그는 한 묶음이다. 버전을 끊을 때 에이전트는 태그 명령(`git tag -a vX.Y.Z -m "…"`)을 커밋 명령 옆에 함께 제시한다. 태그는 사용자가 단다. 출하 직전 독립 검증을 하는 판은 그 검증과 `ship check` 를 통과한 뒤에 단다.
- 개발 기간에 버전을 고정하는지(예: `X.Y.Z-dev`)는 결정 기록(자리는 `cld.py status` 가 보인다)을 따른다.
