# 변경 이력 (Changelog)

형식은 [Keep a Changelog](https://keepachangelog.com/ko/1.1.0/)를 기반으로 한다.

## [Unreleased]

## [0.3.0] - 2026-12-08

0.2.0 규칙(판정 줄 · 출하 직전 검증 · 게이트 증거 · 문서 셋)을 하네스가 점검하고 프로세스 문서를 그 명령에 맞췄다. 옛 설정과 문서는 그대로 돈다. 예외로 목록 키의 문자열 · `git_write` 의 참 · 거짓이 아닌 값 · `[docs]` 아래의 하위 표는 이제 설정 오류다(S2 · S3). 옮기는 법은 README «0.2.x 에서 0.3.0 으로 옮기기» 다.

### V2 고침 — 복사 설치 훅 명령(🔴) · 문서 사실

- **복사 설치 훅 명령(🔴 · 0.1.0 부터)**: 복사 설치가 settings.json 에 쓴 훅 명령은 맨 `$CLAUDE_PROJECT_DIR` 이었다. Git Bash 가 없는 Windows 에서 Claude Code 는 훅을 PowerShell 로 돌린다. PowerShell 은 맨 꼴을 빈 값으로 읽는다. 그래서 SessionStart · PreToolUse · Stop 훅이 막지 않는 오류(exit 1)로 끝나고 git 가드가 아무 신호 없이 꺼졌다. 0.3.0 사본의 PreCompact 는 `; exit 0` 꼬리 때문에 아무것도 내지 않고 exit 0 이었다. 이제 중괄호 꼴 `${CLAUDE_PROJECT_DIR}` 을 쓴다. Claude Code 는 PowerShell 훅에서 이 꼴을 `${env:CLAUDE_PROJECT_DIR}` 로 바꿔 준다. `--upgrade-copies` 와 `install.py` 재실행은 cld 훅의 옛 맨 꼴 명령을 중괄호 꼴로 고친다. 남의 훅은 그대로 두고 `.cldbak` 백업을 남긴다. V2 독립 검증이 찾았다(심각도 🔴 · 고침 범위는 사용자 결정 2026-12-08).
- **시험**: 151 → 152. 맨 꼴을 기대하던 기대값 세 곳(설치 · 남의 훅 묶음 · PreCompact)을 중괄호 꼴로 바꿨다(사용자 승인 2026-12-08). `test_hook_state_semantics` 의 «다 갖춘 cld 훅» 꾸러미도 중괄호 꼴로 바꿨고 단언은 그대로다. 새 시험은 복사 설치 명령을 Git Bash · PowerShell 로 실제로 돌린다. 옛 맨 꼴이 PowerShell 에서 실패하는 것을 음성 대조로 본다.
- **문서**: V2 가 찾은 문서 사실 오류를 고쳤다. README «한계 · 주의» 에 가드 판정의 시간 초과 · 사건 `cwd` 기준 설정 찾기 · 하위 폴더 세션 · POSIX 미시험 · BOM 설정 · 주석 안 `$(git` 거부 · 가드가 보지 않는 꼴(`eval` · 배경 실행 `&` · git 앞뒤 리다이렉션 · 셸이 만드는 이름) · `expect` 꼴 검사 없음을, 옮기기 절에 설정 오류 예외와 `code_paths` 넓히기를, 설정 표에 셋 이름 따옴표를, 게이트 한계에 `--tree` 의 `HEAD` 를 적었다. 규칙 `cld-git` 에 주석 안 `$(git` 과 가드가 보지 않는 꼴을, 규칙 `cld-verification` 과 스킬 `cld-verify` 에 🔴 고침 커밋의 장부 head 를 적었다. [0.3.0] 머리의 «옛 설정은 그대로 돈다» 와 S5 «운용 영향» 의 덜 거부하는 꼴 목록도 바로잡았다.
- **운용 영향 · 롤백**: 갱신을 돌린 복사 설치는 settings.json 의 cld 훅 명령 글이 바뀐다. Git Bash 에서는 두 꼴이 같게 돈다. 롤백은 이 커밋을 되돌리고, 고쳐 쓴 settings.json 은 `.cldbak` 으로 되돌린다.
- **독립 검증(2026-12-08 · V2)**: 범위는 `v0.2.2..32a7cd5` 다. 고침 커밋의 깨끗한 트리에서 게이트 넷(unit 152 · validate · validate-manifest · repro)이 통과했다. 관점 여덟과 실제 Claude Code 하위 세션 셋으로 봤고, 🔴 · 🟡 발견마다 반증을 붙였다. 🔴 1(위 복사 설치 훅 명령)을 고쳤다. 🟡 12 는 과제(T-19 ~ T-29 · T-33)로 넘겼다. ⚪ 48 은 문서를 고치거나 과제 사실 · 마스터 몫으로 넘겼다. 이월 목록은 인수인계 S5 «다음 사람에게» 8 이다. 가드가 조용히 열리는 좁은 길 셋(저장소 밖 `cwd` · 긴 명령 · 하위 폴더 세션)은 README «한계 · 주의» 에 적었다. S5 · S2 «운용 영향» 에 빠졌던 차이(V2 L4-6)는 검증 기록 커밋에서 더 적었다.

### S5 — 스킬 · 규칙 · 틀 문구 · PreCompact 훅 · README · T-05 · T-11 · T-17

S2 ~ S4 가 더한 명령을 스킬 · 규칙 · 틀 · README 에 잇고, 가드가 놓치던 꼴(V1 🟡)과 판을 끊는 커밋의 거짓 ✗ 를 고쳤다.

- **T-05 가드**: 앞말 뒤의 git 을 놓쳤다(0.2.0 부터). 이제 bash 대입(`GIT_EDITOR=true git …`) · 셸 낱말(`if` · `then` · `do` · `!`) · 감싸는 명령(`env` · `timeout` · `xargs` · `sudo -u x` 등) · `find -exec` 뒤를 명령 머리로 본다. 치환(`$( … )` · `@( … )` · `<( … )` · 백틱)은 셸이 펼치는 자리만 펼친다. 작은따옴표 · 주석 · 따옴표 붙은 heredoc 은 펼치지 않는다. 따옴표 없는 백슬래시 경로 · `&git` · `$x = git` · `$x += git` · `[void](git …)` · `powershell "git push"` · `-Com` 약어 · 붙여 쓴 `cmd /cgit` · `bash -c --` 도 막는다. 치환은 Bash 도구면 bash 로, PowerShell 도구면 PowerShell 로(백틱은 이스케이프) 읽는다. 셸 낱말 · 치환이 16겹 넘게 중첩되거나 PowerShell 위치 인자 후보가 8개를 넘으면 거부한다(RecursionError · 시간 초과로 열리던 꼴). 기존 거부 · 허용 표는 그대로다. 대가로 `xargs echo git push` 처럼 git 을 글자로 넘기는 명령도 거부된다. 리다이렉션은 git 인자로 보지 않고 `git config <이름>` 은 값 읽기로 본다. 그래서 0.2.x 가 거부하던 `git tag 2>/dev/null` · `git branch 2>&1` · `git config user.name` 은 이제 된다. 막지 않는 꼴은 README «한계 · 주의» 와 규칙 `cld-git.md` 에 적었다(T-11).
- **훅 stdin(🔴 · 0.1.0 부터)**: 훅이 사건 JSON 을 로캘 코드 페이지(cp949 등)로 읽었다. Claude Code 는 UTF-8 로 쓴다. 그래서 저장소 경로에 비 ASCII 가 있으면 설정을 못 찾았고, git 가드를 포함한 훅이 아무 신호 없이 꺼졌다. 이제 바이트를 UTF-8 로 읽는다(S5 검토 · 사용자 승인 2026-12-08).
- **T-17 `check` 4 · 7**: 판을 끊는 커밋은 `[Unreleased]` 의 글을 새 `## [<판>]` 절로 옮겨 4 가 늘 ✗ 였다. 이제 판 절이 늘면 `[Unreleased]` 와 이름 수가 바뀐 판 절의 글만 줄 다중 집합으로 HEAD 판과 대 본다. 옮긴 글 · 옮기며 바꾼 순서 · 판 절 이름 바꿈 · 그대로인 옛 판 절의 고침(검증 한 줄 · 링크 정의)은 더한 글로 세지 않는다(사용자 결정 2026-12-07). 옮기기만 한 판 커밋 · 빈 판 절 · 지우기만 한 커밋은 ✗ 다. 판 절은 숫자(앞 v 허용)로 시작하는 이름만이다. HEAD 판의 BOM 도 뗀다.
- **PreCompact 훅**: `hook pre-compact` 는 설정이 있으면 압축 요약에 남길 것을 stdout 글로 낸다. Claude Code 는 그 글을 압축 요약의 지시로 쓴다. 복사 설치 · `--upgrade-copies` 는 빠진 사건으로 이 훅을 더한다. 이 훅 명령만 끝에 `; exit 0` 을 붙였다. 0.2.x 하네스는 이 인자에 exit 2 를 내고, PreCompact 의 exit 2 는 압축을 막기 때문이다. `doctor` 는 이 훅이 빠진 것을 보지 않는다(사용자 결정 2026-12-07).
- **결정 기록**: `[docs] decisions` · `[docsets.<이름>] decisions`(선택 · 물려받지 않음)가 결정 기록 문서다. `status` 긴 꼴 · `prompt build` 경고 · `doctor` 가 본다. 틀의 결정 표에 «다시 열 조건» · «상태» 칸을 더했다.
- **틀 · 규칙 · 스킬**: 공통 블록에 «되읽기» 와 끝내기 순서(문서 → 게이트 → `check`)를 넣었다. 규칙 `cld-process` 에 판정 기준 변경 항목과 모드 권고 문구(기준 ⓐ ~ ⓓ · 어디에도 걸리지 않으면 🟢)를, `cld-verification` 에 검증 장부를, `cld-git` 에 가드가 보는 꼴 · 보지 않는 꼴(T-11)과 태그 시점을 넣었다. 스킬 일곱을 계획 §S5 표대로 고쳤다. `cld-verify` 에 선택 절 넷과 출하 흐름(기록 커밋 뒤 HEAD 에서 게이트 → `ship check`)을 더했다.
- **README**: 가정 표 · 옮기는 법 · 모드 문구 · 판 표기 다섯 곳 · 출하 흐름.
- **시험**: 139 → 151. 기존 시험 `test_hook_state_semantics` 의 «다 갖춘 cld 훅» 꾸러미에 PreCompact 를 더했다(사용자 승인 2026-12-07). 없으면 갱신이 그 훅을 더해 «이미 있음» 이 아니다. 단언은 바꾸지 않았다.
- **운용 영향 · 롤백**: 가드는 대체로 더 많이 거부한다(닫히는 쪽). 0.2.x 보다 덜 거부하는 것은 git 읽기 꼴이다. 리다이렉션이 붙은 `tag` · `branch`(`2>/dev/null` · `2>&1` · `&>f` · `> f`), `stash` · `worktree` 와 `list` 사이에 리다이렉션이 낀 목록(`git stash 2>/dev/null list` 등 20꼴), `git config` 값 읽기(`<이름>` · `get` · `list` · `--get-regexp` · `--global <이름>`)다. 쓰기 꼴 셋(`(git config <키> '')` · `cmd /c git config <키> ''` · `git config edit&`)도 지나가게 됐다(V2 🟡 · 과제). 옛 설정의 하네스 명령 출력은 `status` 긴 꼴의 결정 기록 자리 하나만 늘었다. 롤백은 이 커밋을 되돌린다. 복사 설치에 더해진 PreCompact 훅은 남아도 압축을 막지 않는다.

### S4 — 검증 장부 · check · ship check · status · handover check · T-04

0.2.0 규칙(판정 줄 · 출하 직전 검증 · 게이트 증거)은 문장으로만 있었고, 직전 검증이 어느 커밋인지 하네스가 몰랐다. 이제 기계로 점검한다. 새 명령 · 키는 모두 선택이고 아무것도 고치지 않는다(장부에 쓰는 것은 `verify record` 뿐).

- **검증 장부**: `verify record` 가 `[verify] ledger`(기본 `docs/cld-verify-ledger.md`)에 `V-NN` 줄을 붙인다. `--gates` 는 head 커밋의 증거여야 한다(다른 커밋 · 덧씌움 · 더러운 트리 · FAIL 은 exit 1). `verify scope` 의 base 는 선택이다(장부 마지막 head). 장부의 head 는 해시나 태그여야 한다. `evidence_dir` 를 두면 기본 `--out` 이 `<그 폴더>/V-NN_<head>/scope.md` 다.
- **`check`**(끝내기): 인수인계 항목 · 판정 줄 · 계획 행 상태가 HEAD 와 다름 · `[Unreleased]` 에 더한 글 · 게이트 증거(HEAD · 지문 · 전부 PASS · 0개와 `--only` 는 ✗) · 판정 기준 변경 ⚠ · 크기 ⚠. 아무것도 안 바꾼 트리는 3 · 4 가 ✗ 다. 게이트 뒤 작업 트리(추적 안 된 파일 내용 포함)가 바뀌면 5 가 ✗ 다. 대 보지 못한 것(git 밖 문서 · 추적 안 하는 설정)은 ℹ 다.
- **`ship check <판>`**: 판 파일 · `## [<판>]` · 깨끗한 트리 · 장부 head 와 HEAD 의 코드 내용(squash 도 같으면 ✓ · code_paths 가 추적 파일에 안 맞으면 ✗) · HEAD 에서 전부 돈 증거 · 태그(없으면 ℹ 와 명령). 장부 파일이 없으면 4 는 ℹ 다.
- **status**: 일정 표 목표일 지남 ⚠ · 바깥 대기 ℹ · 맨 위 항목의 판정 · 장부 한 줄. 세션 시작 훅에도 든다.
- **handover check**: `max_section_chars`(3000) · `max_head_chars`(200)는 경고(제안값 · 시험 전), `require_verdict` · `required_lines` 는 실패다. `require_verdict` 는 키가 없으면 끔이고 init 틀은 true 다(사용자 결정 2026-12-07). 켜져 있으면 `handover new` 가 판정 줄 자리표시를 넣는다.
- **prompt build**: 조립본이 `total_warn_lines`(200)를 넘거나 셋의 문서에 커밋 안 된 변경이 있으면 경고.
- **증거 · 지문**: `dirty_digest` 에 추적 안 된 파일의 크기 · 수정 시각을 넣었다(S3 는 이름만 — 게이트 뒤 고친 새 파일을 못 봤다). `summary.json` 에 `source_root`(부른 설정 루트)를 더했다.
- **T-04**: `required_lenses = []` 인데 이름이 같은 glob 관점 하나를 버렸다. 이름 겹침은 필수 관점과 뒤 관점 사이에서만 지운다. 0.2.1 R5 의 «`[]` 면 0.2.0 과 같다» 가 이제 맞다.
- **시험**: 101 → 139. 기존 기대값은 바꾸지 않았다.
- **운용 영향 · 롤백**: 옛 설정의 판정 · exit 는 그대로다. 출력은 status · 세션 시작 문맥(장부 ℹ · 판정 · 일정 ⚠ · 대기 ℹ · 명령 목록), handover check 의 크기 ⚠, prompt build 경고가 는다. 새 틀 설정을 0.2.2 로 돌리면 새 키를 알리지 않고 버린다(`require_verdict` 도 — 판정 줄 검사가 꺼진다). 롤백은 이 커밋을 되돌린다. 장부는 남아도 0.2.x 가 읽지 않는다.

### S3 — 게이트 확장 · T-09 · T-13

게이트 판정이 exit 코드와 정규식 하나뿐이라 기대 수는 사람이 대 봤고, 공허 통과는 긴 정규식으로 막다 거짓 붉음을 냈다(ETALS). 게이트를 고르는 일과 깨끗한 트리를 만드는 일도 손으로 했다. `summary.txt` 에는 어느 커밋 · 어떤 작업 트리에서 돌았는지가 없었다. 새 게이트 칸 · 실행 인자는 모두 선택이고, 옛 설정의 게이트 판정과 명령 출력은 그대로다.

- **게이트 칸**: `reject`(출력에 있으면 실패 «금지 문구») · `count`(마지막 일치의 첫 그룹을 정수로 뽑는다 · 못 뽑으면 «수 없음») · `count_min` · `count_eq`(`count` 와 함께) · `watches`(glob 목록) · `needs_git`. 판정 순서는 시간 초과 · exit 코드 · `reject` · `expect` · `count` 다. 새 칸은 읽을 때 꼴을 검사한다. 틀린 정규식 · 그룹 없는 `count` · 정수가 아닌 경계 · `count` 없는 경계 · 문자열 `watches` 는 설정 오류다.
- **실행 인자**: `gates run --changed <base>` 는 바뀐 파일(작업 트리 · 추적 안 된 파일 포함, 이름 바꿈은 옛 · 새 경로 둘 다)에 `watches` 가 맞는 게이트와 `watches` 없는 게이트만 돈다. 고른 게이트가 0 이면 ⚠ 와 exit 0 이다(사용자 결정 2026-12-07). `--tree <rev>` 는 `<out>/tree` 에 풀고 트리 안의 설정(커밋된 것 · `--overlay` 면 작업 트리의 것)으로 돈다. 모든 게이트의 환경에서 호출자의 `GIT_DIR` · `GIT_INDEX_FILE` 등을 지우고 `GIT_CEILING_DIRECTORIES` 로 트리 위 탐색을 막는다. `needs_git` 게이트에만 `GIT_DIR` · `GIT_WORK_TREE` 를 넣는다. `--eol repo|checkout` 은 그 트리의 줄 끝이다. `--overlay` 는 `--tree HEAD` 위에 작업 트리의 바뀐 파일을 올린다. 임시 인덱스에서 git 이 정규화하고, HEAD 대비 지운 경로(`git rm --cached` 한 파일 포함)는 뺀다. 경로는 설정 루트 기준이다(`git diff --relative`). `--only` 와 `--changed`, `--tree` 없는 `--eol` · `--overlay`, HEAD 가 아닌 rev 의 `--overlay` 는 exit 2 다.
- **실측(2026-12-07 · Windows · git 2.53)**: `git archive` 는 `core.autocrlf` 와 `.gitattributes` 의 `text` · `eol` · `-text` · `binary` 를 체크아웃처럼 따른다. 그래서 `--eol checkout` 은 `-c core.autocrlf=false` 를 빼는 것으로 구현했다. 지금 동작(`repo`)도 `.gitattributes` 의 `eol=crlf` 와 `text=auto`(`core.eol` — Git for Windows 기본 CRLF)는 적용한다. 계획의 «저장소 그대로» 는 이 점에서 틀렸다. `repo` 의 동작은 바꾸지 않고 문서만 고쳤다.
- **증거 `summary.json`**: `summary.txt` 옆에 쓴다. 하네스 판 · 루트 · `tree` · `eol` · `overlay` · `head` · `dirty` · `dirty_digest`(`git diff HEAD --binary` 와 추적 안 된 파일 목록의 sha256 · 저장소 전체) · `state_error` · 시각 · `selected_by` · 게이트별 결과(`count` · `selected_reason` · `seconds`) · 건너뛴 게이트(`skipped`)다. 시작 때 `--out` 의 앞 실행 `summary.json` 을 지우고, 게이트를 돌기 전에 `finished: null` 로 먼저 쓴다. 지문을 읽지 못하면(객체 손상 · 600초 시간 초과) `dirty` · `dirty_digest` 를 null 로 두고 `state_error` 와 stderr ⚠ 로 알린 뒤 게이트는 돈다. 쓰기는 고유한 임시 파일 뒤 바꿔 달기다(Windows 에서 다른 프로그램이 열고 있으면 0.2초 간격으로 다섯 번 해 보고 exit 2). `summary.txt` 는 `--changed` 로 건너뛴 게이트의 `[SKIP]` 줄만 더한다.
- **T-09 · 목록 자리의 문자열**: `hooks.code_paths` · `verify.heavy_processes` 에 문자열을 주면 글자로 쪼개져 받아들여졌다(`"src"` → `s` · `r` · `c`). 이제 다른 목록 키처럼 설정 오류다(사용자 결정 2026-12-07). 문자열이 아닌 원소(`[1]`)도 설정 오류다. CHANGELOG 0.2.1 R4 의 «문자열 목록이 아닌 값도 거부한다» 가 이제 맞다.
- **T-13 · 모르는 키**: 표마다 읽는 키를 두고, 모르는 키(최상위 표 · `[docs]` 등 · `[[gates]]` 마다)와 표 자리의 표가 아닌 값(`[[hooks]]` · `guard = false`)을 하네스 명령이 stderr 에 ℹ 로 알린다. 훅은 알리지 않는다. 옛 설정 호환을 위해 오류로 막지 않는다(사용자 결정 2026-12-07). `[docs] state_column` · `done_regex` 에는 «[plan] 에 둔다» 를 붙인다.
- **게이트 이름**: 문자열이 아닌 `name`(날짜 · 배열 등)은 읽을 때 글자로 바꾼다. 0.2.2 가 로그 이름 · 출력에 쓰던 글자와 같다. 옛 게이트 오류 문구 셋에 `path=` 를 붙였다(`--tree` 는 설정을 둘 읽는다).
- **시험**: 78 → 101. 기존 시험의 기대값은 바꾸지 않았다. 판정 순서와 사유 · 새 칸 검사 · T-09 · T-13 · README 설정 표의 모든 키 · 설정 틀 예시 · `--changed` · `summary.json` · `--tree` + `needs_git` · 호출자 GIT 환경 · 저장소 안 `--out` 의 격리 · CLI 의 `--overlay` · `--eol` · HEAD 가 아닌 rev 의 `--overlay` · `--overlay`(`git rm --cached` · 폴더를 파일로) · 하위 폴더 설정 루트 · 저장소 전체 지문(`diff.relative`) · 지문 실패 · 지문 시간 초과 · 잠긴 summary.json · 묵은 summary.json · tar 오류 · 인자 오류를 임시 git 저장소로 본다. 옛 하네스(S2 · `3e75141`)와 새 하네스를 옛 틀 설정에 돌려 명령 출력 열둘 · 판정이 갈리는 게이트 아홉의 출력 · 로그를 대 봤다. 모두 같다.
- **운용 영향 · 롤백**: 옛 설정의 게이트 판정 · 명령 출력은 그대로이고, `summary.json` 이 새로 생긴다. 바뀐 출력은 새 ℹ 뿐이다(`cld.py tree` 의 오류 문구도 같다). `code_paths` · `heavy_processes` 에 문자열을 둔 설정과 꼴이 틀린 새 게이트 칸은 이제 설정 오류다. 하네스 명령은 exit 2 이고, 가드는 기본 규칙(`git_write = true` · `extra_deny` 꺼짐)으로 돈다. 롤백은 이 커밋을 되돌린다. 새 칸을 쓴 설정을 0.2.2 하네스로 돌리면 0.2.2 는 그 칸을 오류 없이 버린다(`reject` · `count` 가 없는 게이트가 된다).

### S2 — 문서 셋 여럿 · 커밋 단계 id · doctor

한 저장소에서 프로젝트 여럿을 나란히 돌리면 `[docs]` 하나로는 하네스가 따라가지 못했다(ETALS 에서 세 프로젝트가 `[docs]` 밖에서 돌았다). 인수인계의 `## P4 C2.` 꼴 항목은 하네스가 읽지 못했다. 복사 설치는 판을 올려도 사본이 낡은 채 남았다. 새 설정 키는 모두 선택이고, 단일 `[docs]` 설정은 그대로 돈다.

- **문서 셋 여럿**: `[docsets.<이름>]` 표로 셋을 더 둔다(`master_plan` · `session_prompts` · `handover` 필수, `state_column` · `done_regex` · `active` 선택). `[docs]` 는 기본 셋이고 `name`(기본 «main») · `active` 를 받는다. `tasks_dir` · `changelog` 는 저장소 공통이라 셋에 두면 설정 오류다. 모르는 키 · 겹치는 이름도 설정 오류다. 명령 앞의 `--set <이름>` 이 셋을 고른다(`status` · `prompt build` · `handover new|check`). 모르는 셋은 exit 2 와 셋 목록을 낸다.
- **status · 훅**: `status` 는 `--set` 이 없으면 활성 셋을 모두 셋마다 한 묶음으로 보인다. 셋이 하나뿐인 설정은 옛 꼴(셋 머리 없음)로 낸다. 세션 시작 훅도 활성 셋을 모두 보이고 4,000자에서 자른다. 멈출 때 훅은 활성 셋의 인수인계 가운데 하나라도 바뀌었으면 알리지 않는다. 기본 셋이 비활성인데 `--set` 없이 `prompt` · `handover` 를 돌리면 stderr 로 알린다.
- **저장소 밖 문서 경로**: 문서 경로에 절대 경로를 정식으로 받는다(README · 설정 틀). 멈출 때 훅은 저장소 밖 인수인계를 git 대신 mtime 으로 본다. 바뀐 코드 파일 가운데 가장 이른 mtime 보다 뒤면 고친 것이다. 0.2.2 는 저장소 밖 인수인계를 늘 «그대로» 로 봤다.
- **규칙은 경로 대신 설정을 가리킨다**: `rules/cld-process.md` 의 마스터 플랜 · 세션 프롬프트 · 인수인계 경로를 «활성 문서 셋의 …(경로는 `cld.py status` 가 보인다)» 로 바꿨다. 셋을 바꿔도 복사본 규칙이 낡지 않는다. 마스터 세션 할 일 9번을 «문서 셋을 여닫는다» 로 고쳤다. `tasks_dir` · `changelog` 는 저장소 공통이라 그대로 렌더한다.
- **커밋 단계 id**: 절 id 문법을 `<토큰>( C<숫자><영숫자>)?` 로 넓혔다. `## P4 C2.` 의 id 는 `P4 C2` 이고, 빈칸은 하나로 정규화해 비교한다(`--phase "P4  C2"` 도 같다). `handover new` 는 하네스가 다시 읽지 못할 id(`P4.1` 등)를 거부한다. 인수인계 규칙을 «커밋 단계마다 항목 하나 · 같은 커밋 단계를 다시 하면 그 항목을 고친다» 로 바꿨다(틀 · `cld-handover` · `cld-implement`). `status` 의 프롬프트 절 확인은 전체 id 로 먼저 찾고 없으면 첫 토큰으로 찾는다.
- **못 읽는 머리 경고**: 인수인계 표식 뒤의 `## ` 머리 가운데 id 를 읽지 못한 것을 `status` · `handover check` 가 수와 앞의 셋으로 경고한다. 틀의 끝 절 `## 변경 이력` 은 세지 않는다.
- **상태 판정**: `[plan] done_regex`(기본 `^\W*(완료|done|✅)` · 셋마다 덮어쓴다)를 둔다. 상태 칸에 «완료» 가 있는데 끝난 행으로 세지 않은 행은 `status` 가 ℹ 로 알린다.
- **doctor**: `cld.py doctor` 는 읽기만 하고 표를 낸다(설정을 읽으면 경고가 있어도 exit 0 · 설정이 없거나 깨지면 다른 명령처럼 exit 2). 행은 하네스 판(실행 · 사본) · 복사본(스킬 · 에이전트 — 같음 · 다름(줄 수 차) · 없음, 줄 끝 무시) · 규칙(지금 설정으로 렌더한 원본과) · 훅(matcher 가 PowerShell · fork 에 맞는가 — 없음 · `*` 는 모두, 정규식은 부분 일치 · Stop 훅이 있는가 · cld 묶음의 hooks 가 목록인가, 플러그인이면 켜졌는가 — local > project > user) · 문서 셋마다 세 문서와 못 읽는 머리 · Python 이다. 도구(플러그인 · 클론)의 `harness/cld.py` 로 돈다. 대상 저장소의 사본으로 돌면 복사본 · 규칙 행은 «원본 없음» 이다(사용자 결정 2026-12-07).
- **복사본 갱신**: `cld.py init --target <저장소> --upgrade-copies` 는 원본과 다른 스킬 · 에이전트 사본만 바꾸고 `.cldbak` 을 남긴다(다른 내용의 백업이 이미 있으면 `.cldbak.2` … — 앞 백업을 덮지 않는다 · 출력에 실제 백업 이름을 적는다). 사본이 깔린 저장소면 빠진 사본 파일과 빠진 사건의 cld 훅도 더한다. 옛 판이 깐 훅 matcher 는 고치고 사용자가 바꾼 matcher 는 둔다. 규칙은 `--force-rules` 일 때만 바꾼다. 복사본 · cld 훅이 없는 저장소(플러그인 설치)에는 아무것도 더하지 않는다. settings.json 을 못 읽으면 하네스 · 사본을 바꾸기 전에 멈춘다. 대상 하네스 사본이 도구보다 새 판이면 `--upgrade-copies` · `--upgrade-harness` 는 거부한다(낡은 도구로 내리지 않는다). 대상의 `.cld/harness` 사본 자신으로 `--upgrade-harness` 를 돌리면 트레이스백 대신 exit 2 다. `--upgrade-harness` 와 함께 줄 수 있다. 훅 합치기 코드는 `scripts/install.py` 에서 `harness/cldlib/copies.py` 로 옮겼다.
- **T-01 · 남의 훅 matcher**: cld 훅이 남의 훅과 한 matcher 묶음에 있으면 묶음 전체의 matcher 를 넓혔다. 이제 cld 훅만 새 matcher 의 새 묶음으로 떼고 남의 훅은 그대로 둔다. 0.2.1 의 «남의 훅은 그대로 둔다» 가 이제 맞다.
- **T-07 · 다시 설치해도 하네스가 오르지 않음**: `scripts/install.py` 를 다시 돌리면 하네스 사본 판이 도구보다 낮을 때만 올린다(«갱신(0.2.2 → …)»). 같거나 높으면 그대로 둔다. 스킬 · 에이전트 사본은 덮지 않고, 원본과 다른 사본 수와 `--upgrade-copies` 안내를 낸다(사용자 결정 2026-12-07). 설정이 이미 있는 저장소에서 다시 돌리면 문서 틀 · tasks · 규칙 · 설정을 다시 깔지 않는다. `--cursor` 는 처음 고른 규칙(깔린 `.claude/rules`)과 지금 설정 값으로만 다시 만든다. 0.2.x 는 날짜가 바뀌면 새 이름의 문서 틀을, 도입 저장소에서는 고르지 않은 규칙까지 깔았다.
- **T-03 · Phase id `0` · `1`**: 세션 프롬프트 틀의 `## 0. 쓰는 법` · `## 1. 공통 블록` 과 부딪쳐 `prompt build` 가 거부하고 `status` 의 프롬프트 절 경고가 빠졌다. 이제 Phase 절은 `cld-body` 블록을 가진 절로 찾는다(사용자 결정 2026-12-07 · ETALS 는 Phase `0` 을 쓴다).
- **T-06 · `git_write` 의 거짓 값**: `""` · `[]` · `0` 이 오류 없이 가드를 껐다. 이제 참 · 거짓이 아니면 설정 오류이고, 가드는 0.2.1 R3 경로로 기본 규칙으로 돈다.
- **T-02 · 설정 틀 예시**: `extra_deny` 주석 예시가 TOML 리터럴 문자열에 백슬래시를 둘 썼다. 그대로 넣으면 아무것도 막지 않았다. 하나로 고쳤다.
- **문서 · 경로 견고성**: 한 셋의 문서가 UTF-8 이 아니어도 그 셋 묶음 안의 경고(경로와 «UTF-8 이 아니다»)로 머문다. 0.2.2 는 경로 없이 exit 2 였고, 셋이 여럿이면 세션 시작 문맥에서 모든 셋이 사라졌다. `init --adopt` 는 백슬래시 경로(`docs\x.md` · `C:\…`)를 `/` 로 적는다. 0.2.2 는 TOML 로 읽히지 않는 설정을 rc 0 으로 깔았다. 셋 이름은 글자 · 숫자 · `_` 로 시작하고 `.` · `-` 를 섞는 낱말이다(한글 가능 · 빈칸 · `|` · 앞 `-` 는 설정 오류 — `--set` · 프롬프트 안내 줄 · doctor 표에 그대로 들어간다). `[docs]` 아래의 하위 표는 설정 오류다(셋이 되지 않고 조용히 버려졌다). 멈출 때 훅은 `git status --porcelain -z` 로 읽고, 이름 바꿈에서 새 경로를 쓴다. `status` 는 다음 Phase 절의 울타리가 닫히지 않았거나 앞 절의 울타리가 그 머리를 삼켰으면 «절이 없다» 대신 그 사실을 알린다. 프롬프트 절 경고에는 하네스가 읽을 수 있는 머리(`## P5.`)를 보이고, 읽을 수 있는 꼴이 없으면 id 꼴을 안내한다. «완료» ℹ 는 «미완료» 만 세지 않는다(«구현완료» 는 센다).
- **시험**: 47 → 78. 기대값을 바꾼 시험은 하나다. `TestAdopt.test_no_docs_and_rules_chosen` 의 «렌더한 규칙에 인수인계 경로가 있다» 를 «없다 · `cld.py status` 를 가리킨다» 로 뒤집었다. 계획 §S2 가 정한 동작 변경이다(사용자 승인 2026-12-07). 나머지 46개는 옛 단일 `[docs]` 설정에서 고치지 않고 통과한다.
- **운용 영향 · 롤백**: 기존 설정 · 문서는 그대로 돈다. 단일 `[docs]` 설정의 출력 차이는 새 경고 · ℹ · 하네스 안내 줄(`--set` · `doctor`)과 프롬프트 절 경고 문구다. UTF-8 이 아닌 문서가 있으면 `status` 가 exit 2 로 멈추던 것이 이제 경고를 내고 exit 0 이다. `./docs/…` 처럼 `./` 로 시작하는 인수인계 경로에서 Stop 이 인수인계를 고쳐도 내던 거짓 알림이 멈췄다(V2 L4-6). 하네스가 이제 읽는 `## P4 C2.` 머리는 인수인계 맨 위 항목이 될 수 있다. `git_write` 에 참 · 거짓이 아닌 값을 둔 설정은 이제 설정 오류다. 롤백은 이 커밋을 되돌린다. 저장소 밖 문서 · 설정 이전은 없다. 다만 커밋 단계 머리(`## P4 C2.`) · `[docsets]` · `active` · `done_regex` 를 쓰기 시작한 저장소를 0.2.2 하네스로 내리면, 0.2.2 는 이 값들을 오류 없이 버린다. 커밋 단계 머리도 읽지 못해 그 아래 항목을 맨 위로 보고 검사한다.
- **대상 저장소가 할 일**(0.3.0 출하 때): `doctor` 로 무엇이 낡았는지 본 뒤 `init --upgrade-harness --upgrade-copies` 를 돈다. 손으로 고친 규칙은 `doctor` 의 «다름» 을 보고 사람이 합친다. 나란히 도는 프로젝트는 `[docsets.<이름>]` 로 등록하고, 끝난 셋은 `active = false` 로 둔다.

## [0.2.2] - 2026-12-07

0.2.1 출하 뒤 독립 검증(V1)이 찾은 🔴 둘을 고친다. 둘 다 0.2.0 부터 있던 결함이고, 둘 다 git 가드가 닫혀야 할 때 열렸다. 새 명령 · 새 설정 키는 없다.

- **UTF-8 이 아닌 설정에서도 git 가드**: `.cld/config.toml` 이 cp949 · UTF-16 이면 설정 읽기가 ConfigError 가 아닌 UnicodeDecodeError 를 냈다. 두 인코딩은 Windows PowerShell 5.1 의 `Set-Content` · `Out-File` 기본값이다. 훅은 그 예외를 삼켜 가드를 열었고, 세션 시작 훅도 알리지 않았다. 0.2.1 R3 가 덮지 못한 꼴이다. 이제 설정 읽기가 그 오류를 설정 오류로 바꾸고 «설정은 UTF-8 로 저장한다» 를 붙인다. 정수 칸의 `inf`(OverflowError)와 반복 수가 너무 크거나 중첩이 너무 깊은 `extra_deny` 정규식도 설정 오류다. 훅은 설정 읽기가 낸 예상 밖 예외도 설정 오류로 받아 기본 규칙으로 가드를 돈다.
- **여러 줄 명령의 git 쓰기**: 토큰을 자를 때 줄바꿈이 공백으로 사라져, 둘째 줄부터 오는 git 쓰기(`cd x` ↵ `git commit` · PowerShell 여러 줄 스크립트)를 놓쳤다. 이제 줄바꿈은 구분자이고, 명령 전체와 함께 줄 하나하나도 본다. 줄마다 보는 까닭은 주석 속 `'`(Let's · Don't)가 짝을 이뤄 따옴표로 읽히면 그 사이 줄이 인자 하나로 묶이기 때문이다. 줄 끝의 `\` · `` ` `` 는 줄 이음일 수도, 줄 끝 글자(PowerShell 경로 끝 `\` · bash 치환을 닫는 `` ` ``)일 수도 있다. 그래서 이은 판과 끊은 판을 모두 본다. 어느 하나라도 걸리면 거부한다. 대가로 heredoc · here-string · 따옴표 안 여러 줄 글의 줄이 git 쓰기로 시작하면 거부될 수 있다(닫히는 쪽 · README «한계 · 주의»). 0.2.1 이 `git branch` ↵ `git status` 처럼 목록 보기 뒤에 줄을 이은 명령을 거부하던 것은 풀렸다.
- **실측(2026-12-07)**: 0.2.1 을 플러그인(`--plugin-dir`)과 복사 설치로 깐 임시 저장소에서 Claude Code 하위 세션(CLI 2.1.233)을 열어 두 결함을 재현했다. 두 경우 모두 Bash · PowerShell 도구의 `git commit` 을 훅이 거부하지 않았다.
- **시험**: 메서드 수는 47 그대로다. 가드 표에 여러 줄 · 줄 이음 · 주석 속 `'` · 줄 끝 `\` 2000개 꼴 열셋(거부)과 넷(허용)을 더했다. 깨진 설정 시험에 cp949 · UTF-16 · `inf` 셋을, 정규식 시험에 반복 수 넘침 하나를 더했다. 기존 기대값은 바꾸지 않았다. 더한 단언은 0.2.1 코드에서 실패한다.
- **대상 저장소가 할 일**: 하네스 사본만 바뀌었다. `python "<closed-loop-dev 0.2.2>/harness/cld.py" init --target <저장소> --upgrade-harness` 를 돌린다. 플러그인 설치면 먼저 `claude plugin marketplace update closed-loop-dev` · `claude plugin update closed-loop-dev@closed-loop-dev` 로 플러그인을 올린다. 훅 · 스킬 · 규칙 · 틀은 바뀌지 않았다.

## [0.2.1] - 2026-12-07

0.2.0 하네스의 결함 일곱(R0 ~ R6)과 Claude Code 공식 문서와 어긋난 곳 여섯(P1 ~ P6)을 고친다. 새 명령은 없다. 새 설정 키는 `[verify] required_lenses` 하나이고 선택이다.

- **판 표기(R0)**: `cldlib.__version__` 이 0.1.1 에 머물러 있었다. 판 표기 다섯 곳(`VERSION` · CHANGELOG · `plugin.json` · `marketplace.json` · `harness/cldlib/__init__.py`)을 함께 올린다. 시험이 다섯 곳이 같은지 본다. 저장소 CLAUDE.md 의 판 올림 목록에 `__init__.py` 를 더했다.
- **숫자 Phase id(R1)**: `handover new --phase 0`(또는 `1`)이 인수인계 틀의 `## 0.` · `## 1.` 절과 부딪쳐 거부됐다. 중복 검사를 표식 뒤 항목으로 좁혔다. 표식 뒤의 같은 id 는 여전히 거부한다.
- **머리와 모드(R2)**: `--mode` 로 고른 모드와 문서 `cld-head` 첫 줄의 모드가 다르면 한 프롬프트에 두 모드 지시가 섞였다. 이제 `prompt build` 가 첫 줄의 첫 모드 이모지를 고른 모드로 바꾸고, 첫 줄 끝에 «모드 변경» 문구를 붙인다. 🔴 에서 낮출 때는 첫 줄 앞의 울트라코드 낱말도 뗀다. 바꾼 사실은 stderr 로 알린다. 첫 줄에 모드 이모지가 없으면 손대지 않는다(뒤 줄의 🔴 멈춤 조건 표시는 모드가 아니다). 조립을 거부하지 않는다. 모드는 권고이고, 토큰 사정으로 모드를 낮추는 일이 문서 수정에 막히면 안 되기 때문이다(사용자 결정 2026-12-07 · 계획의 «거부» 를 바꿨다).
- **깨진 설정에서도 git 가드(R3)**: 설정 읽기 오류를 «설정 없음» 으로 다뤄 가드가 꺼졌다. 이제 `.cld/config.toml` 이 있는데 읽지 못하면 기본 규칙(`git_write = true` · `extra_deny` 없음)으로 가드를 돈다. 거부 사유 끝에 «설정 오류: …» 를 붙인다. 세션 시작 훅은 같은 오류를 문맥으로 알리고, 멈출 때 훅은 조용히 넘어간다. 값 꼴 오류(정수 칸에 글자 등)도 설정 오류로 다룬다.
- **틀린 `extra_deny` 정규식(R4)**: 훅이 조용히 건너뛰었다. 이제 설정 읽기가 정규식을 컴파일해 보고, 틀리면 하네스 명령이 exit 2 와 그 패턴을 낸다. 가드는 R3 경로로 계속 돈다. 문자열 목록이 아닌 값도 거부한다.
- **필수 검증 관점(R5)**: 관점 glob 이 하나라도 맞으면 «게이트가 타지 않는 입구» 가 제안에서 빠졌다. 새 키 `[verify] required_lenses` 를 두었다. 기본은 «게이트가 타지 않는 입구» · «출력 값 밖» · «환경 · 툴체인 변화» 셋이다. 제안 관점은 «필수 + glob 적중» 이고, 적중이 없으면 «필수 + 기본 넷» 이다. 이름(«—» 앞)이 같은 관점은 한 번만 낸다. `required_lenses = []` 면 0.2.0 과 같다.
- **울타리 안의 모드 줄(R6)**: 모드 줄 파서가 울타리를 열고 닫는 토글로 세어, 네 개 울타리 안의 예시 `권고 모드: 🔴` 를 읽었다. 절 파서의 규칙(같은 문자 · 같거나 긴 길이 · 정보 문자열 없음)을 도우미 `mdtext.unfenced` 로 떼어 두 파서가 함께 쓴다.
- **PowerShell 도구 가드(P1)**: PreToolUse matcher 를 `Bash|PowerShell` 로 바꿨다. 실행 파일 이름은 `/` 와 `\` 를 모두 경로 구분자로 보고 `.exe` 를 뗀다. 토큰 앞의 `(` · `$(` · `{` 와 끝의 `)` · `}` 는 떼어 구분자로 본다. `bash` · `sh` 의 `-c`(`-lc` 같은 묶음 포함), `pwsh` · `powershell` 의 `-c` · `-Command`, `cmd` 의 `/c` · `/k`, `Invoke-Expression` · `iex` 의 인자는 명령으로 다시 검사한다. 그 밖의 인자 문자열(`python -c` 등)은 보지 않는다.
- **분기 세션(P2)**: SessionStart matcher 에 `fork` 를 더했다.
- **복사 설치의 훅 갱신(P1 · P2)**: 다시 설치하면 0.2.0 이 깐 matcher(`Bash` · `startup|resume|clear|compact`)를 새 값으로 고친다. 항목은 늘지 않고 `.cldbak` 백업을 남긴다. 사용자가 바꾼 matcher 와 남의 훅은 그대로 둔다.
- **멈출 때 알림 문구(P3)**: `systemMessage` 는 사용자에게만 보인다. 문구를 사용자에게 말하는 꼴로 바꿨다(세션당 한 번은 그대로).
- **`cld-init` 자동 호출 막기(P4)**: 스킬 머리에 `disable-model-invocation: true` 를 넣었다. README 설치 절에 `/closed-loop-dev:cld-init` 로 부른다고 적었다.
- **가드 거부 문구(P5)**: 대상 저장소에 `.claude/rules/cld-git.md` 가 없으면 «closed-loop-dev git 가드 · 설정 guard.git_write» 를 가리킨다.
- **마스터 플랜 틀의 절 순서(P6)**: §2.1 공통 게이트 · §2.2 일정 · §2.3 바깥 대기 순으로 물리 배열을 바꿨다. 번호는 그대로다.
- **검증 에이전트 규칙**: «git 출력으로 파일을 가를 때는 `-c core.quotepath=false` 를 쓴다» 한 줄을 더했다.
- **실측(2026-12-07)**: PowerShell 도구의 PreToolUse 입력은 `tool_name = "PowerShell"` 이고 명령은 `tool_input.command` 에 있다. Bash 도구와 같은 필드라 가드는 도구를 가르지 않는다. 측정은 PowerShell 도구를 켠 하위 세션(Claude Code CLI 2.1.233 · `CLAUDE_CODE_USE_POWERSHELL_TOOL=1`)에서 stdin 을 파일로 떨구는 임시 훅으로 했다.
- **시험**: 34 → 47. 판 표기 다섯 곳 일치, 울트라코드 영문 낱말 금지(`skills/` · `rules/` · `agents/` · `templates/` · 설정 틀의 `ultracode_keyword` 줄만 예외), 위 항목마다 회귀 시험을 더했다. 기존 시험의 기대값은 바꾸지 않았다(단언만 더했다).
- **대상 저장소가 할 일**:
  - 하네스 사본: `python "<closed-loop-dev 0.2.1>/harness/cld.py" init --target <저장소> --upgrade-harness`. 플러그인 설치면 먼저 `claude plugin marketplace update closed-loop-dev` · `claude plugin update closed-loop-dev@closed-loop-dev` 로 플러그인을 올린다.
  - 복사 설치: `scripts/install.py --target <저장소> --name <이름>` 을 다시 돌려 훅 matcher 를 갱신한다. 스킬 사본은 있으면 덮지 않는다. 0.2.1 에서 바뀐 스킬은 `cld-init` 하나이므로 `.claude/skills/cld-init/SKILL.md` 를 새 판으로 바꾼다.
  - 확인: `cld.py status` 가 설정을 읽는지 본다. 0.2.0 이 조용히 받던 설정(틀린 `extra_deny` 정규식 · 문자열 목록이 아닌 값)은 이제 exit 2 다. `verify scope` 는 필수 관점 셋을 앞에 붙인다. 0.2.0 출력을 원하면 `[verify]` 에 `required_lenses = []` 를 둔다.

## [0.2.0] - 2026-11-05

세션 역할과 검증 빈도를 바꾼다. 첫 적용 저장소에서 커밋마다 독립 검증을 열자 일정의 절반이 검증이 됐다(약 3 주에 판 13 개 · 독립 검증 커밋 25 · 밖으로 나가는 출력을 바꾼 판은 둘). 고침 판이 다시 검증을 부르는 되돌이가 주 원인이었다.

- **마스터 세션**(새 역할 · 스킬 `cld-master`): 프롬프트 없이 연 세션이다. 주 역할은 마스터 플랜의 일정을 지키는 것이다. 모든 디벨롭 · 검증 세션에 프롬프트를 내고, 결정 · 바깥 대기 · 출하 · 문서 셋 전환 · 동시 세션 충돌을 맡는다. 개발은 하지 않는다. 할 일 열하나는 규칙 `cld-process` «마스터 세션이 하는 일».
- **독립 검증은 필요할 때만 · 출하 직전 필수**: 커밋마다 열지 않는다. 출하 전에는 밖으로 나가는 출력 · 안전 경로를 바꾼 커밋 위에 다음 단계가 쌓일 때 · 디벨롭 세션이 못 본 경로를 다음 단계가 쓸 때 · 사용자 요청 때만 연다. 범위는 직전 독립 검증 뒤 전부다. 디벨롭 세션이 인수인계에 판정(«지금 필요» · «출하 전으로 미룸»)을 적고 마스터 세션이 확정한다. 고침만을 위한 검증 세션은 열지 않는다.
- **지금 고치는 결함은 🔴 뿐**: 🔴(운용 · 안전 · 데이터 손실)은 찾은 세션이 고친다(검증 세션이면 고침 커밋 하나 · 반증 한 번으로 닫음). 🟡 · ⚪ 는 과제로 넘기고 다음 단계에 싣지 않는다. 0.1.x 의 «코드 결함은 이월 목록 → 다음 커밋이 고친다» 를 바꾼다.
- **마스터 플랜 틀**: §2.2 일정 표(예정 세션 · 목표일 · 실제 · 차이) · §2.3 바깥 대기 표. 두 표의 머리에는 «Phase» 와 «상태» 를 함께 두지 않는다(Phase 표 판별).
- **이름**: 구현 세션 → 디벨롭(구현) 세션. «이번 세션» · 다음 프롬프트 · 루프 닫기는 검증 세션이 아니라 마스터 세션이 한다(틀 · 스킬 `cld-close` · `cld-prompt` · `cld-implement` · `cld-verify` · `cld-plan`).
- **세션 시작 훅 문구**: 마스터 → 디벨롭 → 검증(필요할 때 · 출하 직전) → 마스터, 프롬프트 없이 연 세션은 마스터 세션.
- 도입한 저장소는 규칙 · 스킬 · 훅 사본을 새 판으로 바꾼다. 하네스 코드는 훅 문구 한 줄만 바뀌었다(`cld.py init --upgrade-harness`).

## [0.1.1] - 2026-09-30

기존 문서가 있는 저장소에 붙이는 «도입» 방식. 첫 적용 대상은 계획 · 세션 프롬프트 · 인수인계가 이미 있던 저장소다.

- **도입**: `cld.py init --adopt --master-plan … --session-prompts … --handover …` · `install.py --adopt …` — 문서 틀 · tasks · CHANGELOG 를 만들지 않고 설정이 기존 문서를 가리킨다. 인수인계에 삽입 표식이 없으면 알린다. 도입할 문서가 없으면 멈춘다.
- **규칙 고르기**: `--rules process,git,verification,writing`(기본 전부). 기존 규칙과 겹치는 것을 뺀다. Cursor 변환도 고른 것만.
- **계획 표 상태 열**: `[plan] state_column`(기본 «상태»). 상태가 «내용» 칸 머리에 있는 표도 읽는다.
- **status**: 세션 프롬프트 문서가 아직 cld 블록 형식이 아니면 안내(ℹ)만 한다(경고 아님).
- **Stop 알림**: 세션당 한 번(세션 id 표식 — 응답마다 뜨지 않는다).
- **규칙 머리**: 규칙 넷에 `description` · `alwaysApply: true` 머리(Cursor · 규칙 동기화 도구 호환 — Claude Code 는 무시). Cursor 변환이 그 머리를 쓴다.
- **시험**: 34.

## [0.1.0] - 2026-09-30

첫 판. 실제 제품 개발(2026-09)의 폐루프 절차를 프로젝트와 무관한 형태로 떼어 냈다.

- **플러그인**: `.claude-plugin/plugin.json` · 로컬 마켓플레이스 `marketplace.json`(`claude plugin validate` 통과).
- **스킬 일곱**: `cld-init` · `cld-plan` · `cld-prompt` · `cld-implement` · `cld-handover` · `cld-verify` · `cld-close`.
- **에이전트 둘**: `cld-reviewer`(관점 하나 · 읽기 전용) · `cld-refuter`(반증).
- **훅 셋**: SessionStart(상태 주입) · PreToolUse Bash(에이전트 git 쓰기 거부 — 가드레일) · Stop(인수인계 누락 알림 — 막지 않음). 설정 없는 저장소에서는 아무것도 하지 않는다.
- **규칙 넷**(`init` 이 대상 `.claude/rules/` 로): 프로세스 · git · 검증 · 문체.
- **문서 틀**: 마스터 플랜 · Phase 세션 프롬프트 · 인수인계 · tasks 인덱스 · 과제 서식 · CHANGELOG · 설정.
- **하네스** `harness/cld.py`(표준 라이브러리 · Python 3.11+): `init` · `status` · `prompt build` · `handover new|check` · `gates list|run` · `patch` · `tree` · `verify scope` · `hook`.
- **복사 설치** `scripts/install.py`: 스킬 · 에이전트를 `.claude/` 로 · 훅을 `settings.json` 에 합침(보존 · 백업 · 멱등) · `--cursor` 로 `.mdc`.
- **시험**: `tests/test_harness.py` 29(git 커밋이 없으면 1 건너뜀).
- **라이선스**: MIT.
