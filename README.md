# closed-loop-dev

**Phase 단위 폐루프 개발 프로세스를 Claude Code 스킬 · 에이전트 · 훅 · 하네스로 재현하는 도구다.**
마스터 세션 하나가 마스터 플랜의 일정을 지키며 Phase 마다 프롬프트를 낸다. 디벨롭 세션이 그 프롬프트로 구현하고, 독립 검증은 필요할 때와 출하 직전에만 다른 세션이 한다. 확인하지 않은 사실이 다음 Phase 를 막으면 분석 세션이 그 사실을 잰다. 결과는 다시 마스터 세션으로 돌아간다.
세션 사이의 기억은 문서 셋(마스터 플랜 · 세션 프롬프트 · 인수인계)에만 있다.

실제 제품 개발(2026-09)에서 굳은 절차를 프로젝트와 무관한 형태로 떼어 냈다.

## 루프 한 바퀴

```mermaid
flowchart LR
  M[마스터 세션<br/>일정 · 프롬프트 · 결정] --> B[Phase 세션 프롬프트<br/>하네스가 조립]
  B --> C[디벨롭 세션<br/>독립 세션 · 한 Phase]
  C --> D[인수인계 작성<br/>네 칸 · 검증 판정]
  D -->|출하 전으로 미룸| M
  D -->|지금 필요 · 출하 직전| E[독립 검증 세션<br/>깨끗한 트리 · 관점 에이전트]
  E --> F[인수인계 보강<br/>🔴 고침 · 🟡 ⚪ 과제]
  F --> M
  M -.->|여는 조건에 걸릴 때만| A[분석 세션<br/>질문 하나 · 리포트 · 재현 스크립트]
  A -.->|인수인계 · 리포트| M
```

| 단계 | 스킬 | 하네스 | 누가 |
|---|---|---|---|
| 틀 깔기 | `cld-init` | `cld.py init` | 한 번 |
| 일정 · 진행 관리 | `cld-master` | `cld.py status` · `ship check` | 마스터 세션(프롬프트 · 작업 배정 없이 연 세션 · 오래 간다) |
| 계획 · Phase 나누기 | `cld-plan` | `cld.py status` | 마스터 세션 |
| 세션 프롬프트 | `cld-prompt` | `cld.py prompt build <id>` | 마스터 세션 |
| 구현 | `cld-implement` | `cld.py gates plan` · `gates run --changed HEAD` · `handover new` · `handover check` · `check` | 디벨롭 세션 |
| 인수인계 | `cld-handover` | `cld.py handover new` · `handover check` | 디벨롭 · 검증 · 분석 세션 |
| 독립 검증 | `cld-verify` | `cld.py verify scope` · `tree` · `gates run` · `patch` · `verify record` | 검증 세션(필요할 때 · 출하 직전 필수) |
| 분석 | `cld-analyze` | `cld.py tree`(실행자 사본) · `verify scope`(실행자 규칙 문장) · `handover new` · `handover check` | 분석 세션(마스터 세션이 열 때만) |
| 루프 닫기 | `cld-close` | `cld.py prompt build`(조립 확인) | 마스터 세션 |
| 머지 충돌 풀기 | `cld-merge` | `cld.py merge check` · `gates run` | 충돌을 맡은 세션(머지는 사용자가 시작한다) |
| 이슈 접수 | `cld-issue` | `cld.py status`(접수 저장소 표시) | 마스터 세션(설정 `[issues] repo` 가 있을 때만) |
| 심각도 판정 | `cld-severity` | `cld.py verify scope`(에이전트 규칙 문장에 행렬 요약) | 발견에 등급을 다는 세션 · 검토 · 반증 에이전트 |

마스터 세션의 주 역할은 마스터 플랜의 일정(§2.2 일정 표 · §2.3 바깥 대기 표)을 지키는 것이다. 모든 디벨롭 · 검증 · 분석 세션은 마스터 세션이 준 프롬프트로 열고, 마스터 세션은 개발과 측정을 하지 않는다. 할 일 목록은 규칙 `cld-process` 의 «마스터 세션이 하는 일» 이다.

에이전트 둘: `cld-reviewer`(관점 하나 · 읽기 전용 검토) · `cld-refuter`(반증 담당).
훅 넷: 세션 시작 때 상태 주입 · 에이전트의 git 쓰기와 `gh` 머지 거부(Bash · PowerShell 도구 · worktree 를 만드는 도구 · 가드레일 · 설정이 연 커밋과 푸시는 지나간다) · 코드가 바뀌었는데 인수인계가 그대로면 멈출 때 알림 · 압축 직전 요약 지시(PreCompact).

## 분석 세션 — 확인하지 않은 사실이 다음 Phase 를 막을 때

분석 세션은 질문 하나를 재서 분석 리포트와 재현 스크립트로 돌려주는 세션이다. 마스터 세션이 여는 조건에 걸릴 때만 연다. 제품 코드 · 시험 · 게이트 정의는 고치지 않는다.

| 여는 조건(하나에 걸리면 연다) | 열지 않는 경우(하나에 걸리면 열지 않는다) |
|---|---|
| ⓐ 다음 Phase 의 설계나 완료 기준이 확인하지 않은 사실에 달려 있다. 그 사실은 측정 · 재현 · 실험으로만 얻는다 | 마스터 세션이 읽기만으로 답할 수 있다 |
| ⓑ 고친 증상이 다시 나온다 | 디벨롭 세션이 자기 Phase 안에서 잴 수 있다 |
| ⓒ 사용자가 요청한다 | 결론이 어느 쪽이든 다음 일이 같다 |

- 디벨롭 · 검증 세션은 인수인계에 «분석: 필요» 줄을 적을 수 있다. 여는 판단은 마스터 세션이 한다.
- id 는 `A<번호>` 다. 마스터 세션이 Phase 표의 다음 대기 행 바로 앞에 행을 더하고, 세션 프롬프트 문서에 `## A<번호>.` 절을 쓴다. 꼴은 세션 프롬프트 틀의 «A1» 예시다.
- 절차는 스킬 `cld-analyze` 의 여덟 단계다. 질문 고정 · 관찰 고정(재현 검산) · 경쟁 가설 · 측정 전 판정 기준 등록 · 실행 · 판정 · 고르는 결론 · 끝내기다. 판정 값은 확정 · 잠정 · 기각 · 가르지 못함이다. 확정은 등록한 기각 결과에 걸리지 않고 반증 담당(`cld-refuter`)이 CONFIRMED 로 본 결론뿐이다. 반증 담당은 모드와 상관없이 띄운다.
- 🔴 · 🟡 분석 세션은 경쟁 가설 하나를 실행자 에이전트 하나에 맡긴다. 실행자는 `cld.py tree` 로 푼 사본에서 잰다. `EnterWorktree` 도구와 Agent 도구 · 워크플로의 worktree 격리(isolation)는 쓰지 않고, 에이전트는 격리 없이 띄운다. git 가드는 `EnterWorktree` 와 격리를 건 Agent 호출을 거부하지만(0.4.1), 워크플로의 격리는 Agent 도구를 거치지 않아 가드가 보지 못한다.
- 리포트와 재현 스크립트의 자리는 분석 프롬프트가 준다. 둘 다 저장소 안이다. 하네스는 리포트를 읽지 않으므로 설정 키가 없다.
- 분석 세션은 게이트와 `check` 를 돌지 않고 CHANGELOG 를 고치지 않는다. 끝내기 점검은 `handover check` 와 계획 행이다. 인수인계 판정 줄은 늘 «독립 검증: 출하 전으로 미룸» 이다. 분석 스크립트는 저장소에 남고 다음 출하 직전 검증의 범위에 든다.
- 재발 분석(ⓑ)의 리포트는 효과 확인 전까지 «갱신중» 이다. 효과 확인을 맡은 디벨롭 세션이 결과를 적고 «종결» 로 닫는다. 마스터 세션이 그 세션 프롬프트에 싣는다.
- 🔴 을 찾으면 고치지 않고 멈춰 사용자에게 알린다. 고침은 마스터 세션이 바로 내는 디벨롭 세션이 한다.
- 곁 파일 넷(`report-template.md` · `measurement.md` · `recurrence.md` · `executor-brief.md`)은 스킬 폴더에 있다. Cursor 복사 설치(`--cursor`)는 `SKILL.md` 만 `.mdc` 로 옮긴다. 곁 파일은 `.claude/skills/cld-analyze/` 에서 읽는다.

## GitHub 이슈 접수 — 바깥에서 온 일을 받을 때

현장 펀치 · 버그 제보처럼 바깥에서 온 일은 GitHub 이슈로 받을 수 있다. 선택 기능이다. 설정의 `[issues]` 표 아래 줄에 `repo = "<owner>/<name>"` 을 적으면 켜지고, 적지 않으면 아무것도 달라지지 않는다. `gh` 명령과 로그인이 필요하다.

- 이슈는 접수함이다. 과제 문서를 대신하지 않는다. 제보 원문 · 대화 · 담당 · 열림과 닫힘은 이슈에, 확인된 사실 · 트리거 · 판정은 과제 문서에 둔다.
- 마스터 세션이 스킬 `cld-issue` 로 열린 이슈를 읽고 등급과 간 곳을 정한다. 결과는 과제 인덱스의 «이슈 접수» 표에 적는다. 작은 펀치는 과제 문서를 만들지 않고 이슈로만 끝낸다.
- GitHub 에 쓰는 일(이슈 만들기 · 답글 · 라벨 · 닫기 · PR 만들기)은 초안을 보이고 사용자 확인을 받은 뒤에만 한다.
- 커밋 메시지 끝의 `Closes #N` · `Refs #N` 이 커밋과 이슈를 잇는다(규칙 `cld-git`). 누가 커밋하고 푸시하는지는 다음 절이다.
- 이미 깐 저장소는 하네스와 스킬을 함께 올리고(`--upgrade-harness --upgrade-copies`), 과제 인덱스에 «이슈 접수» 절을 손으로 더한다. 스킬만 올리면 하네스 사본이 옛 판이라 `[issues]` 를 읽지 않는다. 규칙 `cld-process` · `cld-git` 은 `doctor` 의 «다름» 을 보고 합친다.

## 브랜치 쓰기 — 에이전트에게 커밋과 이슈 브랜치 푸시를 맡길 때

기본은 사용자가 커밋하고 푸시하는 것이다. 설정 키 둘을 켜면 에이전트가 요청받은 커밋을 하고, 이슈 브랜치를 푸시하며 초안 확인을 받아 PR 을 만든다. 키가 없는 저장소의 가드 판정은 달라지지 않는다. 예외는 `gh` 로 하는 머지 하나다. 이것은 키와 상관없이 가드가 거부한다.

| 일 | 기본 | 키를 켰을 때 |
|---|---|---|
| 커밋 | 사용자 | `allow_commit = true` 면 에이전트. 사용자가 요청할 때만 한다 |
| 이슈 브랜치 만들기 · 옮겨 타기 | 사용자 | 사용자나 워크트리를 만드는 도구. 가드는 에이전트의 `git switch` · `git checkout` · `git branch <이름>` 을 막는다 |
| 이슈 브랜치의 푸시 · PR 만들기 | 사용자 | `push_branches` 에 맞는 브랜치면 에이전트(PR 만들기는 초안 확인 뒤) |
| 기본 브랜치 푸시 · 머지 · 태그 | 사용자 | 사용자 |

```toml
[guard]
git_write = true
allow_commit = true
push_branches = ["feat/*", "fix/*", "*/orca-task-*"]   # 원격 브랜치 이름의 glob(fnmatch · 대소문자를 가린다 · * 는 / 도 맞는다)
```

켜는 순서다.

1. 하네스와 규칙 `cld-git` · `cld-process` 를 이 판으로 올린다(«판 올리기» · 규칙은 `--force-rules`). 플러그인으로 쓰면 플러그인도 올린다. 가드는 플러그인의 하네스로 돈다. 규칙을 빼고 깐 저장소는 `rules/cld-git.md` 를 먼저 깐다. 누가 무엇을 하는지는 그 규칙이 정한다.
   저장소에 남은 금지 문장은 손으로 고친다. 세션 프롬프트 문서의 «git commit · push · tag 를 실행하지 않는다» 줄(틀은 `templates/session-prompts.md`)과 `CLAUDE.md` · `AGENTS.md` · 다른 규칙의 «커밋은 사용자가 한다» 다. 남겨 두면 에이전트가 반대되는 지시 둘을 받는다.
2. `python .cld/harness/cld.py githook install` 로 `pre-push` 훅을 깐다.
3. 설정에 두 키를 적는다.
4. Claude Code 의 `permissions.deny` 에 `git commit` · `git push` 가 있으면 그 줄을 사용자가 뺀다. deny 는 훅의 판정보다 앞선다.
5. GitHub 저장소면 기본 브랜치 보호를 켠다. 에이전트가 사용자의 로그인을 함께 쓰므로 관리자에게도 걸리게 한다.

**가드가 지나가게 하는 꼴**은 닫힌 목록이다. 아는 꼴이 아니면 막고, 까닭과 되는 꼴을 거부 문구에 적는다.

- 커밋: `git commit -F <메시지 파일>` 이나 `-m`. 함께 되는 옵션은 `-a` · `-s` · `-q` · `-v` · `-o` · `-i` 와 경로다. 앞에 `cd <폴더>` 와 `git add` 를 둘 수 있다. heredoc · 변수 · 치환으로 만든 메시지는 막는다. 메시지를 파일에 쓰고 `-F` 로 준다.
- 푸시: `git push -u <원격> <브랜치>` 나 `<원격> HEAD:refs/heads/<브랜치>`. 원격과 브랜치를 명령에 적는다. `git push` 만 쓰면 어느 브랜치로 가는지 명령에 없어 막는다.
- 늘 막는 것: 강제 푸시 · 원격 브랜치 지우기 · 태그 · `--all` · `--mirror` · `--no-verify` · `--amend` · 파괴적 명령. `main` · `master` · 원격의 기본 브랜치(`refs/remotes/<원격>/HEAD`)는 `push_branches` 에 맞아도 막는다.
- 자리: 설정이 있는 작업 폴더만 된다. 예외는 설정의 문서 자리(`[docs]` · `[docsets.<이름>]` · 검증 장부)가 든 다른 저장소의 커밋이다. 그 저장소의 푸시는 열지 않는다. 딸린 워크트리는 그 워크트리의 설정으로 열린다.
- 저장소의 push 설정(`push.followTags` · `push.default = upstream` · `remote.<이름>.push` · 하위 모듈)이 도착지나 보내는 것을 바꾸면 막고, 무엇을 적어야 하는지 알린다.

### 로컬 `pre-push` 훅

가드는 Claude Code 의 명령만 본다. `pre-push` 훅은 git 이 직접 돌리므로 그 클론에서 푸시하는 모든 도구와 사람에게 듣는다. 원격 쪽 ref 가 `main` · `master` · 원격의 기본 브랜치면 막는다. 이슈 브랜치와 태그는 막지 않는다.

```
python .cld/harness/cld.py githook install      # 깔기. 저장소마다 한 번이면 된다(워크트리끼리 함께 쓴다 · core.hooksPath 가 상대 경로면 아래 예외)
python .cld/harness/cld.py githook status       # 깔림 · 없음 · 다름 · 남의 훅 · hooksPath
python .cld/harness/cld.py githook remove       # 지우기(되돌리는 법)
git -c cld.push=main push origin main           # 사용자가 기본 브랜치를 푸시할 때. 그 명령 한 번에만 듣는다
```

- 이미 다른 `pre-push` 훅이 있거나 `core.hooksPath` 를 쓰는 저장소는 건드리지 않고 알린다(exit 1). 함께 쓰는 법은 아래다.
- 훅은 POSIX sh 글 하나다. 하네스나 Python 이 깨져도 막는다. 지우기는 파일 하나를 지우는 것이므로 하네스 없이 `.git/hooks/pre-push` 를 지워도 된다.
- 저장소 설정에 남긴 `cld.push` 와 환경 변수로 준 값(`GIT_CONFIG_COUNT`)은 듣지 않는다. 셸에 남은 값은 뒤에 연 에이전트가 물려받기 때문이다.
- 지나가는 값은 git 2.26 이상에서 듣는다. 그보다 낮은 git 은 사용자의 기본 브랜치 푸시까지 막으므로 깔지 않는다.
- 원격의 기본 브랜치는 `refs/remotes/<원격>/HEAD` 로 안다. `git clone` 은 이 ref 를 만들고 `git remote add` 는 만들지 않는다. 없으면 훅과 가드는 `main` · `master` 만 막는다. `git fetch <원격>` 뒤에 `git remote set-head <원격> -a` 로 만든다. 서버의 기본 브랜치를 바꿨으면 클론마다 같은 명령을 다시 돈다. 낡은 값은 `doctor` 가 알지 못한다.
- `doctor` 의 «pre-push» 행이 상태를 보인다. `push_branches` 를 켰는데 훅이 없거나, 깔았는데 원격의 기본 브랜치를 모르면 ⚠ 다.

**남의 훅과 함께 쓰기**(Git LFS 등). 훅은 푸시할 ref 를 표준 입력으로 한 번만 받는다. 한 파일에 이어 붙이면 뒤의 검사가 빈 입력을 받아 조용히 지나간다. 파일을 나눈다.

1. 있던 훅의 이름을 `pre-push-other` 로 바꾼다.
2. `githook install` 을 돌고, 깔린 `pre-push` 의 이름을 `pre-push-cld` 로 바꾼다. `core.hooksPath` 를 쓰는 저장소에서는 `install` 이 거부한다. 그 값을 잠시 빼고 돈 뒤, 깔린 `.git/hooks/pre-push` 를 훅 폴더의 `pre-push-cld` 로 옮기고 값을 되돌린다.
   훅 폴더가 도구가 다시 쓰는 폴더면 거기에 두지 않는다. 도구가 다시 쓸 때 합친 훅이 사라지고 `main` 푸시가 지나간다. 도구가 부르는 자리에 세 파일을 둔다. Husky 9 은 `core.hooksPath` 가 `.husky/_` 이고, 부르는 자리는 `.husky/` 다.
3. 같은 폴더에 아래 글을 `pre-push` 로 둔다(macOS · Linux 는 `pre-push` 와 `pre-push-other` 에 실행 권한도 준다). 처음부터 `pre-push` 가 없던 폴더면 1 을 건너뛰고, 아래 글 대신 `#!/bin/sh` 줄과 `sh "$(dirname "$0")/pre-push-cld" "$@"` 줄만 둔다. `status` 와 `doctor` 는 «다른 훅이 있다» 로 보인다.

```sh
#!/bin/sh
refs=$(cat)
dir=$(dirname "$0")
[ -n "$refs" ] || exec "$dir/pre-push-other" "$@" < /dev/null   # 보낼 것이 없는 푸시
printf '%s\n' "$refs" | sh "$dir/pre-push-cld" "$@" || exit 1
printf '%s\n' "$refs" | "$dir/pre-push-other" "$@"
```

- `core.hooksPath` 가 상대 경로면(`.githooks` · Husky) git 은 훅 폴더를 작업 트리마다 따로 찾는다. `install` 이 내는 «모든 워크트리에 듣는다» 는 기본 자리(`.git/hooks`)의 말이다. 위 1 ~ 3 으로 만든 파일이 없는 워크트리에서는 훅이 돌지 않고 `main` 푸시가 지나간다. 그 파일을 모두 커밋하고, 앞서 갈라진 브랜치에는 그 커밋을 들여온다. Husky 처럼 git 이 부르는 폴더를 도구가 만들면, 새 워크트리마다 그 도구를 먼저 돌린다.
- 워크트리에서 훅이 도는지는 사용자가 터미널에서 `git push --dry-run <원격> HEAD:refs/heads/master` 로 본다. `[cld]` 로 시작하는 거부 글이 나와야 한다. `--dry-run` 도 훅을 돌린다. 원격에 `master` 가 있으면 `main` 으로 바꾼다. 원격에 이미 있는 브랜치로는 가리지 못할 때가 있다. 원격이 앞서 있으면 훅이 없어도 거부되고, 보낼 것이 없으면 훅이 있어도 지나간다.
- cld 훅을 깐 뒤에 Git LFS 를 처음 들이면 LFS 의 `pre-push` 가 깔리지 않는다. `git lfs track` 은 그 사실을 알리지 않고, 그 뒤의 푸시는 큰 파일의 내용 없이 포인터만 보낸다. `.git/hooks` 에 cld 훅만 깐 저장소면 `githook remove` 와 `git lfs install` 을 차례로 돈 뒤 위 1 ~ 3 을 한다. 이미 합친 훅이나 `core.hooksPath` 를 쓰는 저장소에서는 `githook remove` 가 거부한다. 그때는 LFS 의 훅도 남의 훅으로 보고 손으로 합친다. 이미 포인터만 푸시했으면 그 브랜치가 로컬에 있는 클론에서 `git lfs push --all <원격>` 을 한 번 돈다. `git lfs update --force` 는 cld 훅을 덮으므로 쓰지 않는다.
- 훅을 다루는 다른 도구를 뒤에 들여도 다시 확인한다. 도구가 cld 훅을 덮거나, Husky 처럼 `core.hooksPath` 를 바꾸면 cld 훅이 돌지 않는다.

### 새 워크트리에 `.cld` 와 `.claude` 깔기

`.cld/` · `.claude/` 를 git 이 추적하지 않는 저장소에서는 새 워크트리에 하네스 · 규칙 · 스킬 · 훅이 없다. 그 폴더에서 연 세션은 가드 없이 돈다. 세션을 열기 전에 주 작업 폴더의 하네스로 깐다.

```
python "<주 작업 폴더>/.cld/harness/cld.py" worktree setup --target <새 워크트리> [--dry-run]
```

| 옮기는 것 | 두고 오는 것 |
|---|---|
| `.cld/config.toml` · `.cld/harness/` | `.claude/settings.local.json`(개인 설정 · 있으면 알린다) |
| `.claude/settings.json` · `skills/` · `agents/` · `rules/` · `commands/` · `hooks/` | 백업(`.cldbak` · `.bak`) · 캐시 · 게이트 증거 · 왼쪽에 없는 모든 것 |

- 이미 있는 파일은 덮지 않는다. 주 작업 폴더에서 바꾼 설정 · 하네스 · 규칙 · 스킬은 이미 깐 워크트리에 저절로 가지 않는다. 판을 올렸으면 워크트리마다 새 판 도구로 `init --target <워크트리> --upgrade-harness --upgrade-copies --force-rules` 를 돈다.
- git 이 추적하는 파일은 옮기지 않는다. 둘 다 추적하는 저장소에서는 할 일이 없다고 알린다. 가지를 딴 뒤에 들어온 파일이 워크트리에 없으면 ⚠ 로 이름을 알린다.
- 링크는 따라가지 않고 알린다. 설정을 하위 폴더에 둔 저장소는 `--from <설정 루트>` 를 준다.
- 깐 뒤에도 설정 · 하네스 · 가드 훅이 빠져 가드가 돌지 않을 상태면 ⚠ 와 exit 1 이다(cld 를 들이기 전에 갈라진 가지가 그렇다). 훅이 있는지만 본다. 훅의 matcher 가 옛 꼴인지는 워크트리에서 `doctor` 로 본다. 워크트리의 게이트에 주 작업 폴더의 절대 경로가 있으면 ⚠ 로 알린다.
- 상대 경로로 적은 문서 자리가 워크트리에 없으면 ⚠ 로 알린다.
- bare 저장소에 워크트리만 둔 배치는 지원하지 않는다. 베낄 주 작업 폴더가 없다. 그 워크트리에 `scripts/install.py` 로 깐다.
- 워크트리를 만드는 도구에 준비 명령을 거는 자리가 있으면 이 명령을 건다. 에이전트가 그 명령이 끝난 뒤에 뜨는지 확인한다.

### 무엇을 막지 못하나

가드와 훅은 실수를 막는 장치이지 보안 경계가 아니다.

- **요청 없는 커밋은 가리지 못한다.** 가드는 명령만 본다. 사용자가 커밋을 요청했는지 모른다. 규칙 `cld-git` 이 정하고, 커밋은 되돌릴 수 있다.
- 에이전트가 커밋까지 하고 멈추면 «인수인계가 그대로» 알림이 나오지 않는다. 멈춤 훅은 커밋하지 않은 변경만 본다. 빠진 인수인계는 커밋 전에 도는 `cld.py check` 가 ✗ 로 낸다.
- `--no-verify` · 훅을 깔지 않은 클론 · GitHub API 로 바꾸는 것은 `pre-push` 훅이 보지 못한다. GitHub 의 브랜치 보호가 마지막 층이다.
- 브랜치 보호는 사용자의 로그인으로 하는 PR 머지를 막지 않는다. 승인을 요구하지 않는 저장소에서는 Claude Code 밖의 도구가 부르는 `gh pr merge` 를 규칙 문장만 막는다.
- 가드가 보는 `gh` 명령은 머지뿐이다(`gh pr merge` · `gh api` 의 `…/pulls/<번호>/merge` · `…/merges` · GraphQL 머지 변이). `gh api` 로 `git/refs` · `contents` 를 쓰는 것, `gh repo sync`, 파일로 준 GraphQL 질의는 지나간다. `merge` 앞에 둔 `-R` 의 값이 따옴표 없는 치환인 꼴(`gh pr -R $(…) merge`)도 지나간다. `git_write = false` 면 머지 거부도 꺼진다. 거꾸로 값 안에 머지 경로가 든 `gh api` 쓰기(댓글 본문의 `…/pulls/3/merge`)와 머지 변이의 이름이 든 GraphQL 질의는 머지가 아니어도 막는다. 그때는 `gh issue comment` 처럼 하위 명령을 쓴다.
- `remote.<이름>.pushurl` · `url.<주소>.pushInsteadOf` 로 푸시가 다른 저장소로 가는 것은 보지 않는다.

## 머지 충돌 — 두 브랜치가 같은 문서를 고쳤을 때

문서 셋 · CHANGELOG · 과제 인덱스 · 판 표기는 세션마다 고친다. 그래서 브랜치 둘이 나란히 가면 이 문서들에서 충돌이 난다. 스킬 `cld-merge` 가 문서마다 푸는 법을 정하고, `cld.py merge check` 가 양쪽 글이 남았는지 본다. 머지는 사용자가 시작한다. 가드는 에이전트의 `git merge` 를 계속 막는다.

```
python .cld/harness/cld.py merge check                  # 충돌을 푸는 중이면 작업 트리를, 머지 커밋 위면 그 커밋을 본다
python .cld/harness/cld.py merge check <머지 커밋>      # 뒤에 커밋이 더 쌓였을 때
```

머지 앞의 두 쪽(우리 쪽 · 들어온 쪽)과 결과를 대 본다. 파일을 고치지 않는다. ✗ 가 있으면 exit 1 이고, 볼 머지가 없으면 exit 2 다.

| `merge check` | ✗ | ⚠ |
|---|---|---|
| 1 충돌 표시 | 표시가 남은 파일(UTF-8 이 아닌 파일도 본다) · git 이 아직 충돌로 보는 파일 | 푸는 중에 고치고 `git add` 하지 않은 파일(커밋에 들지 않는다) |
| 2 인수인계 항목 · 3 Phase 행 · 7 세션 프롬프트 절 | 같은 id 가 두 쪽보다 많다 · 한쪽에 있던 id 가 없다 · (2 · 7) 한쪽이 새로 쓴 항목의 글이 한 항목에 모두 있지 않다 · (2) 표식이 하나가 아니다 | (2 · 7) 한쪽이 한 절에 둔 글이 다른 절에 있다 |
| 4 과제 | 같은 `T-번호` 의 문서나 정의 행이 둘이다 · 빠진 번호 · 빠진 과제 문서와 그 글 | 한쪽은 지우고 다른 쪽은 고친 문서 |
| 5 검증 장부 | 같은 `V-번호` 가 둘이다 · 빠진 줄 | |
| 6 판 표기 | 판 파일에 줄이 둘이다 · 한쪽만 올린 판이 빠졌다 · 같은 판 절이 둘이거나 빠졌다 | 양쪽이 판 파일을 고쳤다 · 한쪽의 `[Unreleased]` 글이 그쪽이 끊지 않은 판 절에 들어갔다 |
| 8 문서의 글 | 한쪽만 손댄 자리의 줄이 없다 · 양쪽이 그대로 둔 줄이 없다 · 같은 긴 줄(40자 이상)이나 표의 행이 겹쳤다 · 결과를 읽지 못한 문서 | 양쪽이 고친 자리에서 버린 줄 · 한쪽이 지운 글이 되살아났다 |
| 9 그 밖의 파일 | 한쪽만 고친 파일이 기점 그대로다 | 한쪽 판을 통째로 골랐다 · 양쪽이 고친 파일이 결과에 없다 · 빠지거나 겹치거나 되살아난 줄 |

- 번호를 다시 매긴 것은 빠진 글로 보지 않는다. `T-` · `V-` 번호와 표 · 목록의 순번이다. `archive/` 로 옮긴 과제 문서는 이름으로 짝짓는다.
- Phase id 를 새로 준 것은 빠진 글로 본다. 옛 id 가 든 일정 행과 본문 줄이 ✗ 로 나온다. 바꾼 줄이 맞으면 까닭을 적고 지나간다.
- 바르게 풀어도 ✗ 가 나는 꼴이 더 있다(과제 T-71). 양쪽이 같은 새 Phase 를 «무엇» 이나 예정 세션만 달리 적어 한 행으로 합친 것, 한쪽이 과제 문서의 이름(번호 뒤)을 바꾸고 다른 쪽이 그 문서의 글을 고친 것, 다른 저장소를 하위 폴더로 들인 `git subtree` 의 머지다. 첫째는 버린 행의 사실을 합친 행에 담았는지 본다. 나머지 둘은 그 글이 새 이름의 문서나 하위 폴더에 있는지 본다. 맞으면 까닭을 적고 지나간다.
- 설정 루트 밖의 문서와 git 이 추적하지 않는 문서는 ℹ 다. 문서가 다른 저장소에 있으면 그 저장소에도 설정을 두거나 눈으로 본다.
- `.gitattributes` 의 union 병합은 권하지 않는다. 충돌 없이 끝나지만 같은 Phase 행이 둘이 되고 `VERSION` 에 판이 두 줄 남는다. 새 인수인계 항목 둘이 한 항목으로 섞이기도 한다. `merge check` 는 이 결과들을 ✗ 로 낸다.
- 보통 1 ~ 3초 걸린다. 파일을 수백 개 고친 머지나 2만 줄쯤의 생성 파일을 양쪽이 고친 머지는 수십 초 걸린다.

**찾지 못하는 것**이 있다. 일부는 출력의 «한계» 줄도 알린다.

- 풀면서 고쳐 쓴 글의 뜻이 맞는가. 줄이 남았는지만 본다.
- 글자가 없는 줄(숫자만 든 표 행 · CSV 행). 양쪽이 그대로 둔 행이 빠지거나 값이 바뀌어도, 한쪽이 지운 행이 되살아나도 4(과제 문서) · 8 · 9 가 ✓ 일 수 있다. 측정 표는 두 쪽과 눈으로 대 본다(과제 T-71).
- 번호를 바꾼 뒤 옛 번호를 그대로 가리키는 글. 한쪽이 순번이나 `T-` · `V-` 번호만 고친 줄이 기점대로 돌아간 것도 모른다.
- 첫 칸이 날짜나 이슈 번호인 행(결정 기록 · «이슈 접수» 표)을 양쪽이 고쳤는데 둘 다 남은 것. 겹친 행은 첫 칸에 글자가 있을 때만 센다. 두 표는 눈으로 본다.
- 표 밖의 한 줄(과제의 상태 줄 · 설정 상수)을 양쪽이 다르게 고쳤는데 둘 다 남은 것.
- 이름과 글이 같은 새 파일 둘(빈 `__init__.py` 등)이 폴더째 옮겨졌는데 하나만 남은 것. 9 는 둘 다 «자리를 옮긴 새 파일» 로 본다.
- 다른 파일로 옮긴 글. 빠진 줄로 나온다.
- 여러 번 나오는 같은 줄(네 칸 머리 · 표 머리 · «없음»)이 기점에 있던 항목 사이에서 자리를 바꾼 것. 문서 안의 수만 센다. 양쪽이 같은 줄을 저마다 더했으면(CHANGELOG 두 묶음의 같은 롤백 줄) 하나가 빠져도 모른다. 새로 쓴 항목은 한 항목에 다 있는지 본다. 다만 바로 아래 꼴은 그것도 보지 못할 때가 있다. 한 항목 안에서 칸끼리 바뀐 글도 모른다.
- 한쪽이 옛 항목을 빼면서 새 항목을 넣고, 다른 쪽이 그 옛 항목의 흔한 줄(«없음» · 판정 줄)을 고친 머지. git 은 충돌 없이 합치며 옛 항목의 글을 새 항목에 넣는다. 옛 항목을 빼는 변경은 머지와 따로 한다.
- 인수인계와 세션 프롬프트의 id 절 밖에서 글이 다른 절로 간 것. 예를 들어 마스터 플랜의 결정 행이 리스크 표에 들어가도 모른다.
- 한쪽이 이름을 바꾼 문서. 지금 설정이 적은 이름으로만 짝짓는다. 이름을 바꾸기 전의 머지를 나중에 볼 때도 같다. 옛 이름은 9 의 ⚠ 로 나오고, 새 이름의 문서는 바르게 합쳐도 8 에서 «겹친 글» ✗ 가 날 수 있다.
- sparse-checkout 이 뺀 문서. 푸는 중에는 결과에 없다고 ✗ 가 난다. 커밋한 뒤에는 바르게 본다.
- 코드의 뜻. 문서가 아닌 파일에서 빠지거나 겹친 줄은 ⚠ 다. 합친 코드는 게이트와 사람이 본다.
- squash · rebase 로 합친 커밋과 부모가 셋 이상인 머지. 두 쪽을 알 수 없어 exit 2 다.
- 공통 조상이 둘 이상인 머지(엇갈린 머지)는 첫째만 기점으로 쓴다. 머리 줄이 ⚠ 로 알린다. 빠진 줄이 실제보다 많이 나올 수 있다.

## 왜 이렇게 하나 — 원칙 여섯

1. **세션은 기억을 물려받지 못한다.** 그래서 인수인계가 모든 세션 프롬프트의 «먼저 읽을 것» 1번이다.
2. **안 읽히는 문서는 없는 것보다 나쁘다.** 인수인계는 네 칸 고정(깨지기 쉬운 것 · 되돌리는 법 · 믿지 말 것 · 다음 사람에게)이고 항목 하나가 한 쪽을 넘지 않는다.
3. **검증은 구현과 다른 세션이 하되, 필요할 때와 출하 직전에만 한다.** 커밋마다 검증하면 일정의 절반이 검증이 된다. 출하 직전에는 반드시 한 번 하고, 그 전에는 밖으로 나가는 출력 · 안전 경로가 바뀐 위에 다음 단계가 쌓일 때만 연다. 지금 고치는 결함은 🔴(결과 치명 × 도달 일반 · 스킬 `cld-severity`)뿐이고 🟡 · ⚪ 는 과제로 넘긴다. 평문 게이트가 원리상 못 보는 경로(난독화 · 패키징 · 설치 · 외부 장비)는 산출물로 다시 시험한다. 같은 검사는 그 결과가 권위를 갖는 세션에서 한 번 돈다. 디벨롭 세션은 변경이 닿는 게이트만 커밋 전에 돈다. 판을 끊는 Phase 의 풀빌드와 산출물 시험은 출하 직전 검증이 한다.
4. **값 불변 주장은 흔든 입력으로 증명한다.** 기본값이 우연히 같아 가려지는 결함이 있다.
5. **프롬프트는 짧게, 모드는 근거와 먼저.** 🔴 울트라코드 · 🟡 검토 워크플로 한 번 · 🟢 MAX. 권고는 기준 ⓐ ~ ⓓ(변경면 · 게이트가 못 보는 위험 · 되돌리기 어려움 · 독립 질문)로 고른다. 어느 기준에도 걸리지 않으면 🟢 다. 머리는 열 줄 안쪽.
6. **결정은 사용자, 기록은 날짜와 함께. 일정은 마스터 세션이 지킨다.** 세션은 결정을 다시 묻지 않는다. Phase 와 커밋 단계를 늘리지 않는다 — 합치기부터 검토한다. 늘어날 기미는 마스터 세션이 먼저 알린다.

## 장치마다의 가정 — 언제 걷나

하네스의 장치는 모두 «모델이 혼자서는 못 한다» 는 가정을 담는다. 모델이나 플랫폼이 바뀌면 그 가정을 다시 본다. 걷는 조건은 그 장치를 줄이거나 뺄지 다시 볼 사건이다. 효과는 대부분 이 저장소에서 시험하지 않았다.

| 장치 | 가정 | 근거 | 걷는 조건 |
|---|---|---|---|
| 문서 셋 · 인수인계 네 칸 | 세션은 기억을 물려받지 못한다 | Anthropic «Effective harnesses for long-running agents»(2025-11) | 세션 사이 기억을 플랫폼이 보장하고, «믿지 말 것» 칸이 여러 판 동안 빈다 |
| 인수인계 한 쪽 상한(줄 · 글자) | 긴 항목은 건너뛰어 읽힌다 | ETALS 항목 101개 가운데 92개가 3,000자를 넘었다(2026-12-07 실측) | 상한 경고가 늘 무시된다 |
| 되읽기 블록 | 받는 쪽이 잘못 읽어도 드러날 자리가 없다 | I-PASS(Starmer 2014). 묶음 전체의 효과이고 되읽기 단독 몫은 재지 않았다 | 되읽기 ⑤(프롬프트와 인수인계의 차이)가 여러 판 동안 나오지 않는다 |
| 독립 검증 세션 | 구현 세션은 자기 경로 밖을 돌리지 않는다. 자기 검토는 후하다 | ETALS 7-4 C3 🔴. 자기 검토 뒤에도 독립 검증이 구현 세션이 돌리지 않은 경로에서 결함을 찾았다 | 출하 직전 검증이 여러 판 연속 🔴 0 이다. 그러면 범위 · 관점 수를 다시 본다(0.2.0 이 한 번 줄였다) |
| 다른 모델 검토자(선택) | 같은 모델은 맹점을 함께 가진다 | Panickssery 2024(평가자가 자기 출력을 높게 본다) | 다른 모델 검토자가 여러 번 새 발견을 내지 못한다 |
| 판정 기준 변경 ⚠(`check` 6) | 에이전트는 막히면 시험을 고친다 | ImpossibleBench(2025-10). Claude 계열 부정행위의 79 % 이상이 시험 수정이었다 | 시험을 읽기 전용으로 두는 장치가 생긴다 |
| `check` · `ship check` | 끝낼 때 · 출하 때 목록 대조를 빠뜨린다 | WHO 수술 안전 체크리스트(Haynes 2009 · 전후 비교). 하네스는 직전 검증이 어느 커밋인지 몰랐다 | 항목이 늘 ✓ 이고 빠뜨린 사례가 없다. 반대로 ✗ 를 넘기는 습관이 보이면 항목을 고친다 |
| 게이트 증거 `summary.json` | «다 통과» 라는 말은 증거가 아니다 | Claude Code best practices · ETALS 방법론 §6(증거가 임시 폴더에만 남았다) | 게이트를 CI 가 커밋에 묶어 돌리고 그 기록을 남긴다 |
| git 가드 | 에이전트는 규칙을 알아도 git 쓰기를 실행할 수 있다 | V1 🔴 B(실제 하위 세션의 여러 줄 명령에서 가드가 열렸다) | 플랫폼 권한 규칙이 하위 셸 · 치환까지 펼쳐 본다 |
| 로컬 `pre-push` 훅 | Claude Code 의 가드는 다른 도구의 푸시를 보지 못한다 | Codex · Antigravity 는 Claude Code 의 훅을 돌리지 않는다 | 원격의 브랜치 보호가 모든 도구와 사람에게 걸린다 |
| 마스터 세션 | 일정 · 결정 · 범위를 한 곳이 쥐어야 단계가 늘지 않는다 | 근거가 약하다. ETALS 0.2.0 에서 일정은 병목이 아니었고 마스터성 문서 커밋이 47 % 였다 | 마스터 일이 표 칸 채우기에 머문다. 그러면 칸 자동 채우기를 검토한다 |
| 분석 세션 · 측정 전 등록 | 결과를 본 뒤 기준을 고르면 원하는 답이 나온다. 구현 세션 안의 즉석 측정은 재현되지 않는다 | ETALS 에서 재현되지 않는 수치가 두 달 동안 인용됐다. 상관으로 세운 가설이 개입 실험에서 반증됐다 | 분석 세션이 여러 번 열렸는데 등록 정정 · 등록 뒤 주가 판정을 바꾼 일이 없다. 그러면 등록 절차를 줄인다 |
| 고친 곳 반증 두 바퀴 · 멈추고 묻는 셋 | 상한 없는 고침 · 반증 고리는 수렴하지 않을 수 있다. 심각도를 보지 않는 멈춤은 🟡 · ⚪ 에도 세션을 세운다 | S12(2026-12-12). 가드 고침과 반증이 수렴하지 않아 6차 반증에서 끊었다. 세션은 약 10 시간 45 분 걸렸다 | 두 바퀴 안에 🟡 가 자주 남는다. 그러면 상한을 다시 본다 |
| PreCompact 지시 | 압축 요약은 역할 · 미결 결정 · 기록 전 사실을 잃을 수 있다 | 규칙 `cld-process` «마스터 세션도 압축되면 기억을 잃는다». 측정은 없다(추정) | 압축 요약이 이것들을 늘 남기는 것을 확인한다 |

## 설치

### A. 플러그인(권장 — Claude Code CLI · Desktop)

```
claude plugin marketplace add 42is22/closed-loop-dev
claude plugin install closed-loop-dev@closed-loop-dev
```

클론해 둔 폴더를 쓰려면 `claude plugin marketplace add <클론 경로>` 다.

세션 안에서는 `/plugin marketplace add …` · `/plugin install closed-loop-dev@closed-loop-dev` 이고, 설치 뒤 `/reload-plugins` 또는 새 세션.
스킬은 `/closed-loop-dev:cld-plan` 처럼 부른다(설명이 맞으면 자동으로도 불린다). `cld-init` 은 저장소에 파일을 까므로 모델이 스스로 부르지 않는다.

그다음 대상 저장소 루트에서 `/closed-loop-dev:cld-init` 로 부르거나 직접:

```
python "<closed-loop-dev>/harness/cld.py" init --target . --name "<프로젝트>" --slug <ascii>
```

⚠ VS Code 확장에서 플러그인 스킬이 보이지 않으면 B(복사 설치)를 쓴다. 복사 설치는 스킬을 저장소의 `.claude/skills/` 에 둔다.

### B. 복사 설치(플러그인 없이 · Cursor · Codex)

```
python "<closed-loop-dev>/scripts/install.py" --target <저장소> --name "<프로젝트>" --slug <ascii> [--cursor] [--codex] [--dry-run]
```

| 넣는 곳 | 무엇 |
|---|---|
| `.claude/skills/cld-*` · `.claude/agents/cld-*.md` | 스킬 · 에이전트(플러그인과 같은 파일) |
| `.claude/settings.json` | 훅 넷을 합친다(있는 설정 보존 · `.cldbak` 백업 · 다시 돌려도 한 번만 · 옛 판이 깐 matcher 와 맨 `$CLAUDE_PROJECT_DIR` 명령 · 꼬리 없는 PreToolUse 명령은 새 판으로 고친다 · 남의 훅과 한 묶음이면 cld 훅만 새 묶음으로 뗀다 · 빠진 사건의 cld 훅은 더한다 — 0.2.x 사본의 PreCompact) |
| `.cursor/rules/cld-*.mdc` | `--cursor` 일 때 — 규칙은 항상 적용, 스킬은 요청 시. `doctor` 가 대 보고 `init --upgrade-copies` 가 갱신한다(규칙은 `--force-rules` 때만 · 0.4.1) |
| `.agents/skills/cld-*/SKILL.md` · `AGENTS.md` 의 «cld 스킬» 절 | `--codex` 일 때. 안내 파일은 절차 없이 `.claude/skills` 의 본문을 가리킨다. 절은 표식 `<!-- cld:agents-begin … -->` 와 `<!-- cld:agents-end -->` 사이에만 쓴다. 표식 밖의 글은 건드리지 않는다. 표식 없이 손으로 쓴 «cld 스킬» 절이 있으면 알리기만 한다. 그 절의 앞뒤를 표식으로 감싸고 `--upgrade-copies` 를 돌면 그 자리에서 틀로 바뀐다 |
| 나머지 | A 의 `init` 과 같다 |

다시 돌리면(설정이 이미 있으면) 판 올리기로 본다. 문서 틀 · tasks · 규칙 · 설정은 다시 깔지 않는다. 하네스 사본(`.cld/harness`)은 판이 이 도구보다 낮을 때만 올린다. 있는 스킬 · 에이전트 사본은 덮지 않고, 원본과 다른 사본 수만 알린다. 하네스 사본을 깔거나 올릴 때 이 판이 설정을 읽지 못하면 아무것도 바꾸지 않고 exit 2 다(아래 «판 올리기»). `--force` 는 설정을 틀로 덮으므로 이 검사를 하지 않는다.

⚠ 복사 설치의 훅(git 가드 · 세션 시작 문맥 · 멈춤 알림)은 설치한 폴더(`--target` · 보통 저장소 최상위)에서 연 세션에만 실린다. 하위 폴더에서 연 세션에는 훅이 없고, 없다는 알림도 없다(«한계 · 주의»). `install.py` 도 끝에 이 줄을 낸다(0.4.1).

### 판 올리기 — 이미 깐 저장소

```
python "<새 closed-loop-dev>/harness/cld.py" --root <저장소> doctor                      # 무엇이 낡았나(읽기만)
python "<새 closed-loop-dev>/harness/cld.py" init --target <저장소> --upgrade-harness --upgrade-copies [--force-rules]
```

- `doctor` 는 하네스 판 · 복사본(스킬 · 에이전트) · 규칙 · Cursor 변환 · Codex 안내 파일 · 훅 matcher · `pre-push` 훅 · `code_paths` · 문서 셋 · Python 을 표로 낸다. 줄 끝 차이는 무시한다. Cursor 행은 `--cursor` 로 깐 `.cursor/rules/cld-*.mdc` 를 지금 원본 · 설정 값으로 변환한 것과 대 본다(0.4.1). `code_paths` 행은 항목마다 HEAD 의 추적 파일에 맞는지 보고, 맞지 않는 항목을 ⚠ 로 알린다(0.4.1). glob 항목(`*` · `?` · `[` 가 든 것)은 보지 않는다. `git ls-tree` 는 glob 을 글자로 맞추기 때문이다. 훅 matcher 는 `hooks/hooks.json` 의 낱말 모두(PreToolUse 의 `Bash` · `PowerShell` · `EnterWorktree` · `Agent`, SessionStart 의 `startup` · `resume` · `clear` · `compact` · `fork`)에 맞아야 ✓ 다. Claude Code 는 matcher 정규식을 JavaScript RegExp 로 본다. 그래서 Python re 와 뜻이 갈리는 알려진 구문(`(?i)` · `(?P<…>` · `\A` · `\U` · `\a` · `[]` · `[^]` · 소유 수량자 · 역참조 `\1` · BMP 밖 글자 · 수량자 붙은 전후방 탐색 등)을 쓴 matcher, Python 이 읽지 못하는 matcher(큰 반복 수 · 깊은 괄호), 문자열이 아닌 matcher(목록)는 ✗ 로 알린다(0.4.1 · 0.4.0 까지는 `Bash` · `startup` 이 빠져도 ✓ 였고, 큰 반복 수 · 깊은 괄호에서 `doctor` 가 트레이스백으로 끝났다). Claude Code 가 설정 파일을 통째로 버리는 꼴(사건 값이 목록이 아님 · 객체가 아닌 항목 · `"matcher": null`)도 «(손으로)» ✗ 다. 알려지지 않은 차이까지 JavaScript 와 같게 본다고 보장하지는 않는다. 행의 문제마다 `--upgrade-copies` 가 고치지 않는 것에는 «(손으로)» 를 붙인다.
- `--upgrade-copies` 는 원본과 다른 스킬 · 에이전트 사본만 바꾸고 `<파일>.cldbak` 을 남긴다(다른 내용의 백업이 이미 있으면 `.cldbak.2` …). Cursor 변환이 깔린 저장소면 스킬 `.mdc` 도 같이 바꾸고 빠진 것을 더한다. 규칙 `.mdc` 는 `--force-rules` 를 줄 때만 바꾼다(0.4.1). Codex 안내 파일이 깔린 저장소면 안내 파일과 `AGENTS.md` 의 표식 사이도 맞춘다. 사본이 깔린 저장소면 빠진 사본 파일과 빠진 사건의 cld 훅도 더한다. 옛 판이 깐 훅 matcher(0.4.0 까지의 `Bash` · `Bash|PowerShell`)와 옛 꼴 명령(맨 `$CLAUDE_PROJECT_DIR` · 꼬리 `; exit $LASTEXITCODE` 없는 PreToolUse)은 고치고, 사용자가 바꾼 matcher 는 두므로 손으로 고친다. 0.4.1 의 PreToolUse matcher 는 `Bash|PowerShell|EnterWorktree|Agent` 다. 규칙은 손으로 고친 흔적이 흔하므로 `--force-rules` 를 줄 때만 바꾼다.
- 둘 다 도구(플러그인 · 클론)의 `harness/cld.py` 로 돈다. 대상 저장소의 `.cld/harness` 사본에는 원본(skills · agents · rules)이 없다. 대상 사본이 도구보다 새 판이면 `init --upgrade-*` 는 거부한다(낡은 도구로 내리지 않는다).
- 갱신 전에 새 도구로 `doctor` 나 `status` 를 돌아 설정을 읽는지 본다. 새 판은 옛 판이 받던 설정 꼴을 설정 오류로 볼 수 있다(0.3.1 의 문자열이 아닌 `expect`(목록 · 수 등)와 틀린 정규식 `expect`). 그런 설정으로 올리면 가드가 기본 규칙으로 돌아 `extra_deny` 가 꺼진다. 세션 시작 훅은 이것을 모델 문맥과 사용자 화면에 알린다(0.4.1 · 0.4.0 까지는 모델 문맥뿐이었다). 알림은 올린 뒤에야 오므로 새 판이 설정을 못 읽으면 `init --upgrade-harness` · `--upgrade-copies` · 하네스를 올리는 `install.py` 재실행은 갱신을 거부한다(exit 2 · 사본 그대로). 플러그인 갱신은 하네스가 막지 못한다. 플러그인 사용자는 플러그인을 올리기 전에 새 판 클론의 `harness/cld.py` 로 이 확인을 한다.
- 갱신 도구는 훅과 같은 python 으로 돈다. 판이 다른 Python 은 같은 `expect` 정규식을 다르게 읽을 수 있다.
- 설정은 자동으로 고치지 않는다. 문서 셋을 더하려면 `[docsets.<이름>]` 을 손으로 적는다(아래 «설정»).

### 0.2.x 에서 0.3.0 으로 옮기기

0.3.0 의 새 명령 · 설정 키는 모두 선택이다. 키가 없으면 0.2.x 와 같게 돈다. 예외는 0.2.x 가 받아 주던 꼴 몇 가지다. 목록 키의 문자열 · `git_write` 의 참 · 거짓이 아닌 값 · `[docs]` 아래의 하위 표 · 게이트 `expect` 의 목록 · 수 · 틀린 정규식(0.3.1)은 이제 설정 오류(exit 2)다(«설정»). 옮기기 전에 새 판으로 `status` 를 돌아 설정을 읽는지 본다. 0.3.0 이 더한 것은 아래와 같다.

| 더한 것 | 무엇 | 쓰는 세션 |
|---|---|---|
| `--set <셋>` · `[docsets.<이름>]` | 한 저장소에 문서 셋 여럿 | 마스터 |
| `doctor` · `init --upgrade-copies` | 설치 진단 · 사본 갱신 | 사용자 · 마스터 |
| `gates run --changed` · `--tree` · `--overlay` · 게이트 칸 `reject` · `count` · `watches` · `needs_git` · `summary.json` | 게이트 고르기 · 깨끗한 트리 · 증거 | 디벨롭 · 검증 |
| `check` | 끝내기 점검 | 디벨롭 |
| `verify record` · 검증 장부 · `ship check <판>` | 검증 기록 · 출하 점검 | 검증 · 마스터 |
| PreCompact 훅 | 압축 요약 지시 | 모든 세션(저절로 돈다) |
| `[docs] decisions` · 결정 표의 «다시 열 조건» · «상태» | 결정 기록 | 마스터 |
| 세션 프롬프트 공통 블록의 «되읽기» | 받는 쪽 되읽기 | 디벨롭 · 검증 |

옮기는 순서다.

1. 새 판 도구로 `doctor` 를 돈다. 그다음 `init --target <저장소> --upgrade-harness --upgrade-copies` 로 하네스 · 스킬 · 에이전트 사본과 훅을 올린다. 복사 설치는 이때 PreCompact 훅이 더해지고, cld 훅 명령이 중괄호 꼴(`${CLAUDE_PROJECT_DIR}`)로 고쳐진다. 플러그인 설치는 플러그인을 갱신한다.
2. 규칙은 `doctor` 의 «다름» 목록을 보고 손으로 합친다. 손으로 고친 흔적이 없으면 `--force-rules` 로 바꾼다(`.cldbak` 백업).
3. 진행 중인 문서 셋을 `[docsets.<이름>]` 으로 등록한다. 끝난 셋은 `active = false` 로 둔다. 상태 칸이 «완료» · done · ✅ 로 시작하지 않는 셋(«검증함» · «끝» 등)은 그 셋에 `done_regex` 를 준다. 주지 않으면 `status` 의 «다음» 이 끝난 행을 가리킨다.
4. 검증 장부를 시작한다. 첫 줄은 마지막 출하 직전 검증을 손으로 적는다. 머리 꼴은 «문서 형식의 약속» 이고, head 는 커밋 해시나 태그다. `ship check` 4 와 `status` 는 `[hooks] code_paths` 안의 변경만 미검증 코드로 센다. 빌드 · 배포가 싣는 출하물(설정 · 모델 · 프런트 빌드 · 매니페스트 등)까지 `code_paths` 를 넓힌다.
5. 게이트에 `watches` 를 단다(`src/*` 꼴 — `code_paths` 처럼 폴더 이름만 적으면 맞지 않는다). 손으로 고르던 선택표가 있으면 옮긴다. 공허 통과를 긴 `expect` 로 막던 게이트는 `count` · `reject` 로 나눈다. 항목이 있는지는 `expect` 에 남기고, 0 · UNK 같은 금지 값만 `reject` 로 옮긴다. 게이트마다 `count` 는 하나다. 나누기 전에 그 `expect` 를 다른 코드(설치본 점검 스크립트 등)가 읽는지 본다. 읽으면 그 점검이 조용히 약해진다.
6. 틀이 새로 쓰는 것은 손으로 옮긴다. `[handover] require_verdict = true`(판정 줄 필수) · 세션 프롬프트 공통 블록의 «되읽기» 와 «끝낼 때» 의 게이트 · `check` 줄 · «쓰는 법» 의 모드 기준 문구 · 마스터 플랜 결정 표의 두 칸이다. unittest 게이트가 있으면 «게이트» 절의 지금 틀(`-v` 와 통과 줄 `expect` · `reject` · 줄 머리 `count` · `count_min` · `env` 의 `PYTHON_COLORS = "0"`)도 옮긴다. 틀은 새로 까는 저장소에만 들어간다.
7. `gates run --tree` 를 쓰면 git 을 읽는 게이트에 `needs_git = true` 를 단다. `--tree` 는 게이트 환경에서 저장소 지정 변수를 지우고 트리 위로 `.git` 을 찾아 올라가지 못하게 한다. 그래서 git 을 읽는 게이트는 저장소를 찾지 못해 실패한다. `gates run --tree HEAD` 를 한 번 돌아 그렇게 실패하는 게이트만 고른다. 모든 게이트에 달지 않는다. `needs_git` 게이트는 저장소의 `.git` 을 함께 쓰므로 그만큼 깨끗한 트리 격리가 풀린다(«한계 · 주의»).

### 0.3.x 에서 0.4.0 으로 옮기기

0.4.0 은 디벨롭 세션과 출하 직전 검증이 같은 검사를 두 번 도는 것을 걷는다. 그리고 분석 세션을 더한다. 새 명령 · 인자는 모두 선택이다. HEAD 에서 전부 돈 실행 하나로 출하 점검을 하던 흐름은 그대로 된다.

| 더한 것 | 무엇 | 쓰는 세션 |
|---|---|---|
| `gates plan [--only a,b \| --changed <base>]` | 돌지 않고 고른 것 · 뺀 것 · 이유를 표로 | 디벨롭 |
| `--changed` 의 watches 0 개 ⚠ | 단 게이트가 없어 전부 고른다고 알린다 | 디벨롭 |
| `summary.json` 의 `changed_base` · `--only` 실행의 `skipped[]` | 증거 칸 | 검증 · 마스터 |
| `ship check <판> --base-gates <폴더>` | 장부 head 에서 전부 돈 실행과 HEAD 의 `--changed` 실행을 짝으로 받는다 | 검증 · 마스터 |
| 스킬 `cld-analyze` · 세션 프롬프트 틀의 «A1» 예시 | 분석 세션(«분석 세션» 절) | 분석 · 마스터 |

옮기는 순서다.

1. 하네스 · 사본을 올린다(0.3.0 옮기기 1 과 같다). 복사 설치는 `--upgrade-copies` 가 빠진 사본 파일로 `cld-analyze` 폴더를 더한다. 갱신은 `.cursor/rules` 를 건드리지 않는다. Cursor 복사 설치는 `scripts/install.py --cursor` 를 다시 돌려 빠진 `cld-analyze.mdc` 를 더하고, 바뀐 규칙 · 스킬의 `.mdc` 는 손으로 옮긴다.
2. 게이트에 `watches` 를 단다. 단 뒤 `gates plan --changed HEAD` 로 고르는 모양을 본다. 하나도 달지 않으면 `--changed` 가 늘 전부 고르고 ⚠ 를 낸다.
3. 틀이 새로 쓰는 것을 손으로 옮긴다. 세션 프롬프트는 «쓰는 법» 5, 공통 블록의 «게이트» · «빌드» 줄, «끝낼 때» 의 게이트 줄, Phase 블록의 전용 시험 자리표시다. 마스터 플랜은 §2 원칙의 빌드 · 산출물 자리 문장, §2.1 공통 게이트 문단과 ⚠ 줄, 일정 · 대기 표 안내다. 인수인계는 «쓰는 법» 의 독립 검증 두 줄(이월 목록 · 검증 장부)이다. 분석 세션을 쓰려면 세션 프롬프트 «쓰는 법» 3 의 분석 줄과 6, «A1» 예시 절, 인수인계 «쓰는 법» 의 분석 세션 문단도 옮긴다.
4. 판을 끊는 Phase 의 풀빌드 · 산출물 시험 · 산출물 화면 확인을 출하 직전 검증 행으로 옮긴다.
5. 규칙(cld-process · cld-verification)은 0.3.0 옮기기 2 처럼 손으로 합치거나 `--force-rules` 로 바꾼다. `cld-process` 에는 분석 세션의 행 · 여는 조건 · 루프 자리 · 🔴 예외가 더해졌다.

### 0.4.0 에서 0.4.1 으로 옮기기

0.4.1 은 고침 판이다. 새 명령 · 설정 키는 없고, 0.4.0 의 설정과 문서는 그대로 읽힌다. 막는 쪽 변화가 있다. git 가드가 worktree 를 만드는 도구(`EnterWorktree` · 격리한 Agent 호출)와 0.4.0 이 놓치던 꼴을 거부한다(«한계 · 주의» · CHANGELOG [0.4.1]). 심각도는 새 스킬 `cld-severity` 의 결과 × 도달 행렬로 가른다.

| 바뀐 것 | 무엇 | 옮기는 순서 |
|---|---|---|
| 스킬 `cld-severity` | 결과 × 도달 행렬. 규칙 · 에이전트 · 스킬 · 틀의 옛 심각도 정의는 이 스킬을 가리킨다 | 1 · 2 |
| PreToolUse 훅 | matcher `Bash\|PowerShell\|EnterWorktree\|Agent` · 명령 끝 꼬리 `; exit $LASTEXITCODE` | 1 · 2 |
| 규칙 `cld-process` · `cld-verification` · `cld-git` | 심각도 · 고친 곳 반증 두 바퀴 · 멈추고 묻는 셋 · 금지 목록 · worktree 도구 | 3 |
| 틀 | unittest 게이트 예 · 세션 프롬프트의 멈춤 줄과 고리 상한 · 인수인계의 미확정 | 4 · 5 |
| 하네스 사본 | 0.4.1 `cld.py` 는 `__pycache__` 를 만들지 않는다 | 6 |

옮기는 순서다.

1. 하네스 · 사본 · 훅을 올린다. 새 판 도구로 `doctor` 를 돈 뒤 `init --target <저장소> --upgrade-harness --upgrade-copies` 를 돈다. 복사 설치는 이때 빠진 사본 파일로 `.claude/skills/cld-severity/` 가 더해지고, 옛 matcher(`Bash` · `Bash|PowerShell`)와 꼬리 없는 PreToolUse 명령이 고쳐진다. 사용자가 바꾼 matcher 는 두므로 `doctor` 의 훅 행을 보고 손으로 고친다. Cursor 복사 설치는 같은 명령이 스킬 `.mdc` 를 다시 만들고 빠진 `cld-severity.mdc` 를 더한다. 0.4.0 의 갱신은 `.cursor/rules` 를 건드리지 않았다.
2. 플러그인 설치는 플러그인을 올린 뒤 하네스 사본도 올린다(플러그인 · 클론의 `harness/cld.py init --target <저장소> --upgrade-harness`). 스킬 · 훅은 플러그인에서 오지만 `.cld/harness` 는 대상 저장소의 사본이다. 플러그인만 올리면 사본이 0.4.0 으로 남는다. 그러면 스킬이 부르는 하네스 명령(`gates` · `check` · `tree` · `verify` · `ship check`)이 0.4.0 으로 돈다. 그 명령들에는 S12 의 하네스 고침이 닿지 않고, 6 의 `__pycache__` 도 다시 생긴다. 가드 · 훅은 플러그인 판으로 돈다. `verify scope` 가 검토 · 반증 에이전트에 주는 공통 규칙 문장에는 옛 심각도 정의가 나간다.
3. 규칙은 `doctor` 의 «다름» 목록을 보고 손으로 합친다. 손으로 고친 흔적이 없으면 `--force-rules` 로 바꾼다(`.cldbak` 백업). Cursor 의 규칙 `.mdc` 도 `--force-rules` 를 줄 때만 바뀐다.
4. 깔린 unittest 게이트를 손으로 옮긴다. 설정 틀은 새로 까는 저장소에만 들어간다. 0.4.0 까지의 틀(`expect = "OK"` 와 `skipped=\1` 꼴 `reject`)은 요약 줄로 판정하므로 모두 건너뛴 묶음을 PASS 로 낼 수 있다. «게이트» 절의 지금 틀(`-v` · 통과 줄 `expect` · `reject = 'Ran 0 tests'`)로 바꾼다.
5. 틀이 새로 쓰는 문장을 손으로 옮긴다. 세션 프롬프트는 Phase 머리의 멈춤 줄(🔴 발견 · 계획 밖 설계 · 판정 기준 변경일 때만 멈춘다)과 다중 에이전트 블록의 고리 상한 두 줄이다. 인수인계는 «쓰는 법» 의 이월 목록 줄이다(미확정도 번호로 적고 과제로 넘긴다).
6. 하네스 사본의 `__pycache__` 를 지운다. 0.4.0 까지의 사본 명령이 만든 `.cld/harness/cldlib/__pycache__/` 는 갱신이 지우지 않는다. `__pycache__/` 를 무시하지 않는 저장소에서는 그 pyc 가 작업 트리를 더럽혀 `verify record` · `ship check` 3 · 5 가 ✗ 다. 손으로 지운다. 이미 커밋했으면 `git rm -r --cached .cld/harness/cldlib/__pycache__` 로 추적에서 빼고 커밋한다. 0.4.0 `cld-init` 의 커밋 명령(`git add … .cld …`)은 그 pyc 를 함께 올린다. `__pycache__/` 를 무시하는 저장소는 할 일이 없다.

### 0.4.1 에서 0.5.0 으로 옮기기

0.5.0 은 기능을 더한 판이다. 새 설정 키는 `[issues] repo` 하나이고 선택이다. 0.4.1 의 설정과 문서는 그대로 읽힌다. git 가드의 판정과 훅 설정(`hooks/hooks.json`)은 바뀌지 않았다.

| 바뀐 것 | 무엇 | 옮기는 순서 |
|---|---|---|
| 스킬 `cld-issue` · 설정 `[issues] repo` | GitHub 이슈를 접수함으로 읽고 거른다. 설정이 없으면 꺼져 있다 | 1 · 3 |
| `status` · 세션 시작 안내 | «위치» 줄(브랜치 · 딸린 워크트리면 주 작업 폴더) | 1 |
| 규칙 `cld-process` · `cld-git` | 마스터 세션 판별 넷 · 마스터 세션 할 일 13 · 이슈의 SSOT 행 · 커밋 메시지의 `Closes #N` · `Refs #N` 기준 · 원격을 바꾸는 `gh` 명령 금지 | 2 |
| 틀 | 과제 인덱스의 «이슈 접수» 절 · 과제 서식의 «이슈» 줄 | 3 |
| `install.py --codex` · `doctor` 의 Codex 행 | `.agents/skills/cld-*` 안내 파일과 `AGENTS.md` 의 «cld 스킬» 절 | 4 |

옮기는 순서다.

1. 하네스와 사본을 올린다. 새 판 도구로 `doctor` 를 돈 뒤 `init --target <저장소> --upgrade-harness --upgrade-copies` 를 돈다. 복사 설치는 이때 `.claude/skills/cld-issue/` 가 더해진다. 플러그인 설치는 플러그인을 올린 뒤 하네스 사본도 올린다(`--upgrade-harness`).
2. 규칙은 `doctor` 의 «다름» 목록을 보고 손으로 합친다. 손으로 고친 흔적이 없으면 `--force-rules` 로 바꾼다. 저장소의 다른 문서에 «프롬프트(`cld-head`) 없이 연 세션은 마스터 세션이다» 를 옮겨 적었으면 그 문장도 고친다. 작업 배정을 받은 세션은 마스터 세션이 아니다(`cld-process` «세션 종류»).
3. 이슈를 받으려면 설정에 `[issues]` 표를 더하고 그 아래 줄에 `repo = "<owner>/<name>"` 을 적는다. 한 줄로 붙여 쓰면 설정 오류다. 과제 인덱스의 «이슈 접수» 절(틀은 `templates/tasks-README.md`)과 과제 서식의 «이슈» 줄(틀은 `templates/task-TEMPLATE.md`)은 손으로 더한다. `gh auth status` 로 로그인을 확인한다. 쓰지 않으면 할 일이 없다.
4. Codex 처럼 `.agents/skills` 와 `AGENTS.md` 를 읽는 도구를 함께 쓰면 복사 설치 저장소에서 `install.py --target <저장소> --codex` 를 돈다. 훅 없이 깐 저장소는 `--no-hooks` 도 준다. `.agents/skills/cld-*` 를 손으로 만들어 둔 저장소는 1 이 그 파일을 원본 꼴로 바꾸고(`.cldbak`), 빠진 안내 파일과 `AGENTS.md` 의 «cld 스킬» 절도 더한다. `.agents/skills` 를 `.claude/skills` 로 잇는 폴더 링크로 둔 저장소는 1 앞에 링크를 끊는다(«한계 · 주의»). 손으로 쓴 «cld 스킬» 절은 앞뒤를 표식으로 감싸고 `--upgrade-copies` 를 돌면 그 자리에서 틀로 바뀐다. 플러그인 설치 저장소에서는 쓰지 않는다. `install.py` 는 스킬 사본과 훅도 함께 깔아 플러그인과 겹친다.

### 0.5.0 에서 0.6.0 으로 옮기기

0.6.0 은 브랜치와 워크트리로 일하는 저장소를 위한 판이다. 새 설정 키 둘(`[guard] allow_commit` · `push_branches`)은 선택이고, 적지 않으면 커밋과 푸시는 전처럼 막힌다. 0.5.0 의 설정과 문서는 그대로 읽힌다. 훅 설정(`hooks/hooks.json`)은 바뀌지 않았다.

| 바뀐 것 | 무엇 | 옮기는 순서 |
|---|---|---|
| git 가드 | `gh` 로 하는 머지(`gh pr merge` · `gh api` 의 머지)를 키와 상관없이 거부한다. 나머지 판정은 같다 | 1 |
| `check` 5 | 문서만 바꿔 고른 게이트가 0 개인 `--changed HEAD` 실행을 받는다. 같은 저장소의 다른 워크트리에서 돈 증거도 받는다 | 1 · 3 |
| `check --base` · `merge check` · 스킬 `cld-merge` | 커밋한 일의 끝내기 점검 · 머지 점검 · 충돌 푸는 법 | 1 |
| 규칙 `cld-git` · `cld-process` | «누가 무엇을 하나» 표 · 머지 충돌을 푸는 세션 · 고른 게이트가 0 일 때의 문장 | 2 |
| 틀 | 세션 프롬프트와 마스터 플랜의 게이트 · 커밋 문장 | 2 |
| `[guard] allow_commit` · `push_branches` · `githook install` | 요청받은 커밋과 이슈 브랜치 푸시를 에이전트에게 연다 | 4 |
| `worktree setup` | 새 워크트리에 `.cld` 와 `.claude` 를 깐다 | 5 |

옮기는 순서다.

1. 하네스와 사본을 올린다. 새 판 도구로 `doctor` 를 돈 뒤 `init --target <저장소> --upgrade-harness --upgrade-copies` 를 돈다. 복사 설치는 이때 `.claude/skills/cld-merge/` 가 더해진다. Codex 안내 파일을 깐 저장소는 안내 파일과 `AGENTS.md` 의 표도 맞춰진다. 플러그인 설치는 플러그인도 함께 올린다. 가드는 플러그인의 하네스로 돌고, 스킬이 부르는 것은 `.cld/harness` 의 사본이다.
2. 규칙은 `doctor` 의 «다름» 목록을 보고 손으로 합친다. 손으로 고친 흔적이 없으면 `--force-rules` 로 바꾼다. 저장소의 문서에 남은 게이트 문장도 새 틀의 글로 바꾼다. 세션 프롬프트 문서의 공통 블록에서는 «전부 돌기(--changed 없이)는 … 때만이다» 와 «고른 게이트가 0 이면 --changed 없이 돈다» 둘이다(틀은 `templates/session-prompts.md`). 마스터 플랜의 게이트 절에서는 «전부 돌기는 프롬프트가 이유와 함께 요구할 때와 검증 세션이다» 하나다(틀은 `templates/master-plan.md`). 남겨 두면 문서만 고친 세션이 긴 게이트를 전부 돌고, 머지 충돌을 푼 세션은 규칙과 프롬프트에서 반대되는 지시를 받는다.
3. `[hooks] code_paths` 를 본다. 문서만 바꿨는지는 이 값으로 가른다. `doctor` 의 `code_paths` 행이 ✓ 이고, 게이트가 지키는 코드가 모두 그 안에 있어야 한다. 비어 있으면 고른 게이트가 0 개인 실행은 전처럼 ✗ 다.
4. 에이전트에게 커밋과 이슈 브랜치 푸시를 맡기려면 «브랜치 쓰기» 의 켜는 순서를 따른다. 저장소에 남은 금지 문장을 고치고, `githook install` 을 돌고, 두 키를 적고, `permissions.deny` 의 `git commit` · `git push` 를 사용자가 뺀다. deny 는 훅의 판정보다 앞서므로 남아 있으면 키를 켜도 막힌다. 맡기지 않으면 할 일이 없다. `pre-push` 훅만 깔아도 된다.
5. 딸린 워크트리를 쓰고 `.cld` 와 `.claude` 를 커밋하지 않는 저장소는 워크트리마다 1 과 2 를 돈다. `worktree setup` 은 있는 파일을 덮지 않으므로 이미 깐 워크트리의 하네스와 규칙을 올리지 않는다. 규칙을 손으로 고친 흔적이 없으면 `init --target <워크트리> --upgrade-harness --upgrade-copies --force-rules` 한 번이다. 4 의 두 키도 그 워크트리의 `.cld/config.toml` 에 적는다. 두 폴더를 커밋하는 저장소는 올린 커밋을 워크트리의 브랜치로 들여오면 된다.

### C. 기존 문서가 있는 저장소(도입)

이미 계획 · 세션 프롬프트 · 인수인계 문서가 있으면 새 문서를 만들지 않고 붙인다(병렬 문서를 만들지 않는다).

```
python "<closed-loop-dev>/scripts/install.py" --target <저장소> --name "<프로젝트>" --adopt \
    --master-plan <계획.md> --session-prompts <프롬프트.md> --handover <인수인계.md> \
    [--tasks-dir tasks] [--changelog CHANGELOG.md] [--plan-state-column 상태] [--rules process,verification]
```

- 규칙은 기존 규칙과 겹치지 않는 것만 고른다(예: git · 문체 규칙이 이미 있으면 `--rules process,verification`).
- 인수인계의 «쓰는 법» 절 뒤, 맨 위 항목 앞에 `<!-- cld:handover-insert -->` 한 줄을 넣는다(설치가 없으면 알린다). 그러면 `status` · `handover check` 가 된다.
- 계획 Phase 표의 상태가 «상태» 열이 아니면 `--plan-state-column` 으로 그 열 이름을 준다.
- 세션 프롬프트 문서는 공통 블록을 ```` ```cld-common ```` 으로, Phase 본문을 ```` ```cld-body ```` 로 옮긴 뒤부터 `prompt build` 가 된다. 옮기기 전에는 `status` 가 안내만 한다.

### 깔리는 것(A · B 공통 — C 는 문서 · tasks · CHANGELOG 를 빼고)

| 경로 | 무엇 |
|---|---|
| `docs/PLN-<slug>_master_plan-<날짜>.md` | 마스터 플랜 — 목표 · 완료 기준 · 하지 않는 것 · Phase 표 · 일정 · 바깥 대기 · 게이트 · 결정 · 리스크 |
| `docs/GDE-<slug>_phase_session_prompts-<날짜>.md` | 세션 프롬프트 — 공통 블록 · 다중 에이전트 블록 · Phase 절 |
| `docs/GDE-<slug>_phase_handover-<날짜>.md` | 인수인계 — 네 칸 · 최신이 위 |
| `tasks/README.md` · `tasks/TEMPLATE.md` | 과제 인덱스(자원 · 의존 대기표) · 과제 서식 |
| `.claude/rules/cld-*.md` | 규칙 — 프로세스 · git · 검증 · 문체(`--no-writing-rule` 로 뺀다) |
| `.cld/config.toml` | 문서 경로 · 게이트 · 가드 · 훅 · 검증 관점 |
| `.cld/harness/` | 하네스 사본 — 스킬 · 게이트가 설치 방식과 무관하게 같은 경로를 부른다 |
| `CHANGELOG.md` | 없을 때만 |

있는 파일은 덮지 않는다(`--force` 일 때만). 하네스만 새 판으로 올리려면 `cld.py init --upgrade-harness`.

## 하네스

Python 3.11+ 표준 라이브러리만 쓴다. 대상 저장소에서 `python .cld/harness/cld.py <명령>`.

| 명령 | 하는 일 |
|---|---|
| `--set <셋>` (명령 앞) | 문서 셋을 고른다. `status` · `prompt` · `handover` · `check` 가 쓴다. 없으면 기본 셋(`[docs]`) — `status` 는 활성 셋 전부 |
| `status [--short]` | 위치(브랜치 · 딸린 워크트리면 주 작업 폴더) · 셋마다 Phase 표(완료 · 다음) · 긴 꼴은 문서 자리(결정 기록 포함) · 인수인계 맨 위 항목과 그 판정 줄 · 다음 Phase 의 프롬프트 절 유무 · 못 읽는 머리 · 일정 표의 목표일 지남(⚠) · 바깥 대기 표의 처리 전 건수와 가장 오래된 요청. 셋 묶음 뒤에 이슈 접수 저장소(설정 `[issues] repo` 가 있을 때)와 검증 장부 한 줄(«직전 V-NN 뒤 커밋 N개(코드 M개)» · 장부가 없으면 ℹ) |
| `prompt build <id> [--mode 🔴\|🟡\|🟢] [--out f]` | 머리 + 공통 블록 + Phase 블록(+ 🔴 · 🟡 면 다중 에이전트 블록). 머리 열 줄 초과 · 🟢/🟡 의 울트라코드 낱말 · 블록 누락을 막는다. 머리 첫 줄의 모드 이모지가 고른 모드와 다르면 첫 줄을 고른 모드로 맞추고 알린다. 기본 셋이 아니면 기본 머리에 셋 안내 줄을 넣는다. 조립본이 `total_warn_lines` 를 넘거나 그 셋의 세 문서에 커밋 안 된 변경이 있으면(문서가 든 git 저장소 기준) stderr 로 경고한다 |
| `handover new --phase <id> --title <t>` · `handover check [--phase id]` | 맨 위에 네 칸 틀 · 네 칸 유무 · 순서 · 빈 칸 · 자리표시 · 판정 줄(`require_verdict`) · 필수 줄(`required_lines`) · 줄 수 · 글자 수 · 머리 길이 · 못 읽는 머리. 커밋 단계는 `--phase "P4 C2"` |
| `check [--phase id] [--gates d] [--base <rev>]` | 끝내기 점검(읽기만) — 아래 «끝내기 · 출하 점검». `--base` 를 주면 HEAD 대신 그 커밋과 대 본다. ✗ 가 있으면 exit 1 |
| `merge check [<머지 커밋>]` | 머지 점검(읽기만) — «머지 충돌». 인자가 없으면 풀고 있는 머지, 그것도 없으면 HEAD 의 머지 커밋이다. ✗ 가 있으면 exit 1, 볼 머지가 없으면 exit 2 |
| `ship check <판> [--gates d [--base-gates d]]` | 출하 점검(읽기만) — 아래 «끝내기 · 출하 점검». 태그는 달지 않고 명령만 보인다 |
| `doctor` | 설치 진단(읽기만) — 하네스 판 · 복사본 · 규칙 · Cursor 변환 · Codex 안내 파일 · 훅 matcher · `pre-push` 훅 · `code_paths` · 문서 셋 · Python. 설정을 읽으면 경고가 있어도 exit 0. 도구의 `cld.py` 로 돈다 |
| `githook install\|remove\|status` | 로컬 `pre-push` 훅 깔기 · 지우기 · 상태(«브랜치 쓰기»). 남의 훅과 `core.hooksPath` 는 건드리지 않고 exit 1. `status` 는 깔려 있을 때만 exit 0 |
| `worktree setup [--target d] [--from d] [--dry-run]` | 딸린 워크트리에 주 작업 폴더의 `.cld` · `.claude` 깔기(«브랜치 쓰기»). 주 작업 폴더의 `cld.py` 로 돈다. 딸린 워크트리가 아니면 exit 2 |
| `init --target <저장소> --upgrade-harness` · `--upgrade-copies [--force-rules]` | 하네스 사본 · 스킬 · 에이전트 사본 · Cursor 스킬 `.mdc` · Codex 안내 파일 · 훅 matcher(· 규칙 · Cursor 규칙 `.mdc`)를 새 판으로(`.cldbak` 백업). 복사 설치면 빠진 사건의 cld 훅도 더하고(0.2.x 사본의 PreCompact) 옛 꼴 명령을 고친다(맨 꼴을 중괄호 꼴로 · PreToolUse 에 꼬리). 도구의 `cld.py` 로 돈다. 대상 사본이 도구보다 새 판이거나 도구가 설정을 읽지 못하면 거부한다 |
| `gates list` · `gates plan [--only a,b \| --changed <base>]` · `gates run [--out d] [--only a,b \| --changed <base>] [--tree <rev> [--eol repo\|checkout] [--overlay]]` | `plan` 은 돌지 않고 고른 것 · 뺀 것 · 이유를 표로 낸다(`run` 과 같은 선택). `run` 은 `[[gates]]` 를 group 순서로(같은 group 은 동시) · 로그 · `summary.txt` · `summary.json`(증거) · 하나라도 실패면 exit 1. 아래 «게이트» |
| `patch <spec.json> [--check]` | 정확한 자리 치환 — 자리는 정확히 N번 · 줄 끝(CRLF · LF) 보존 · 전부 또는 전무 |
| `tree <rev> --out d [--subst T:]` | 커밋을 깨끗한 트리로(`git archive` · 추적 파일만) · Windows 긴 경로면 짧은 드라이브 |
| `verify scope [<base> [<head>]] [--out f]` | 커밋 · 바뀐 파일 · 제안 관점 · 에이전트 공통 규칙 문장. `base` 가 없으면 검증 장부 마지막 줄의 head(장부가 없거나 비었으면 exit 2), `head` 기본은 `HEAD`. `[verify] evidence_dir` 가 있으면 기본 `--out` 은 `<evidence_dir>/V-NN_<head>/scope.md` |
| `verify record --base r --head r --gates d --red N --yellow N --white N --lenses N [--carry T-12,T-13] [--evidence p] [--date d]` | 검증 장부에 한 줄을 붙인다(ID `V-NN` · 범위 `abc1234..def5678` · 게이트 `41/41`). `--gates` 는 head 커밋의 증거여야 한다 — 아래 «끝내기 · 출하 점검». 장부 파일이 없으면 만든다 |
| `hook session-start\|pre-bash\|stop\|pre-compact` | 훅 진입점(stdin JSON). `pre-compact` 는 압축 요약에 남길 것을 글로 낸다(Claude Code 가 그 stdout 을 요약 지시로 쓴다). 사건 `cwd` 와 `CLAUDE_PROJECT_DIR` 어디에서도 설정을 못 찾으면 아무것도 하지 않는다 |

문서 셋을 둘 이상 둔 설정의 예:

```toml
[docs]                    # 기본 셋(옛 형식 그대로) + 저장소 공통
name = "jobchange"
master_plan = "docs/PLN-a.md"
session_prompts = "docs/GDE-a_prompts.md"
handover = "docs/GDE-a_handover.md"
tasks_dir = "tasks"
changelog = "CHANGELOG.md"
active = false            # 끝난 셋

[docsets.autocal]
master_plan = "docs/PLN-b.md"
session_prompts = "docs/GDE-b_prompts.md"
handover = "C:/notes/b_handover.md"   # 저장소 밖 문서도 된다
```

`cld.py status` 는 활성 셋(`autocal`)을, `cld.py --set jobchange status` 는 그 셋을 보인다.

`patch` 스펙:

```json
{"edits": [{"path": "docs/X.md", "old": "바꿀 자리(정확히)", "new": "새 글", "count": 1}]}
```

### 게이트

판정은 시간 초과 · exit 코드 · `reject` · `expect` · `count` 순서다. 앞에서 실패하면 그 사유를 쓴다. 정규식 칸은 출력 전체(stdout + stderr)에 `re.search` 로 대 보고 플래그를 붙이지 않는다. 그래서 `^` · `$` 는 출력의 맨 앞 · 맨 끝이다. 줄마다 대 보려면 `(?m)` 을 앞에 붙인다.

| 칸(선택) | 판정 |
|---|---|
| `reject` | 정규식이 출력에 있으면 실패 «금지 문구: <첫 일치>». 공허 통과 문구(`Ran 0 tests`)를 막는다 |
| `expect` | 정규식이 출력에 없으면 실패 «기대 문구 없음» |
| `count` · `count_min` · `count_eq` | `count` 정규식의 마지막 일치에서 첫 그룹을 정수로 뽑는다. 못 뽑으면 «수 없음», 어기면 «수 <n>, 기대 ≥<m>» · «= <m>». `count_min` · `count_eq` 는 `count` 와 함께 쓴다 |
| `watches` | glob 목록(fnmatch · `[verify.lenses]` 와 같다 — `*` 는 `/` 도 넘는다). `--changed <base>` 때 바뀐 파일이 하나라도 맞으면 돈다. 없는 게이트는 늘 돈다. 단 게이트가 하나도 없으면 `--changed` 는 전부 고르고, `gates plan` · `gates run` 이 ⚠ «watches 를 단 게이트가 없어 전부 고른다 …» 를 낸다. `[hooks] code_paths` 와 달리 폴더 이름(`src` · `src/`)만으로는 아무 파일에도 맞지 않는다. `src/*` 로 쓴다 |
| `needs_git` | `--tree` 때 이 게이트에 `GIT_DIR`(저장소의 git 폴더) · `GIT_WORK_TREE`(풀린 트리) · `CLD_TREE_REV`(풀린 커밋 해시)를 넣는다 |

`expect` · `reject` · `count` 는 정규식 문자열이다. 목록 · 수 · 틀린 정규식은 읽을 때 설정 오류다.

unittest 의 요약 줄로는 모두 건너뜀을 가르지 못한다. 건너뛴 시험도 `Ran N` 에 센다. `setUpClass` · `setUpModule` 의 `SkipTest` 는 `Ran` 에 없이 `skipped` 에 하나로 센다. `subTest` 의 건너뜀은 하나씩 센다. 그래서 요약 줄이 같은데 답이 반대인 묶음이 있다(`Ran 2 tests … OK (skipped=3)`). 설정 틀의 예는 `-v` 의 통과 줄을 본다(0.4.1 · T-41).

```toml
[[gates]]
name = "unit"
cmd = ["python", "-m", "unittest", "discover", "-s", "tests", "-v"]   # -v 는 discover 뒤에
expect = '(?m)(?: \.\.\. |^)ok\r?$'   # 통과 줄 — 하나도 없으면(모두 건너뜀) 실패
reject = 'Ran 0 tests'                  # 0개(3.11 은 exit 0)
count = '(?m)^Ran (\d+) tests? in '      # 줄 머리의 unittest 요약만(시험이 찍은 «Ran 99 tests» 는 세지 않는다)
count_min = 1
env = { PYTHONIOENCODING = "utf-8", PYTHON_COLORS = "0" }
```

`PYTHON_COLORS = "0"` 은 색을 끈다. Python 3.14 는 `FORCE_COLOR` 가 있으면 파일로 보낸 출력에도 색 부호를 넣는다. 그러면 통과 줄의 `ok` 에 색 부호가 붙어 `expect` 가 거짓 실패한다. `\r?` 는 Windows 로그의 CRLF 다. 빼면 Windows 에서 모든 통과 줄이 맞지 않는다.

이 예는 세 경우에 모두 건너뛴 묶음을 통과시킨다. 건너뛴 시험이 `ok` 로 끝나는 줄을 찍는 경우, 시험이 줄 전체가 `ok` 인 줄을 찍는 경우, import 때 단 로그 처리기가 그런 줄을 찍는 경우다. 시험이 줄 머리에 `Ran N tests in …` 전체 꼴을 찍으면 그 줄이 마지막 일치가 되어 `count` 를 바꾼다. `expectedFailure` 만 있는 묶음은 통과한 시험이 없어 실패한다. 0.4.0 까지의 틀(`expect = "OK"` · `skipped=\1` 꼴 `reject`)은 `setUpClass` 건너뜀과 데코레이터 건너뜀이 섞인 묶음과 `subTest` 를 모두 건너뛴 묶음을 통과시켰다(Python 3.11 · 3.13 · 3.14 실측 · S12). 틀은 새로 까는 저장소에만 들어가므로 깔린 설정은 손으로 옮긴다.

pytest 는 `count = '(\d+) passed'` · `count_min = 1` 이면 된다. 모두 건너뜀은 «passed» 가 없어 «수 없음» 으로 실패한다.

`gates plan` 은 `--changed <base>` · `--only` 를 `gates run` 과 같은 뜻으로 받는다. 게이트를 돌지 않고 고른 것 · 뺀 것 · 이유를 설정 순서의 표로 낸다(exit 0). 선택은 `gates run` 과 같은 함수(`gates.select`)다. `summary.json` 을 쓰지 않고 앞 실행의 증거도 지우지 않는다. `--tree` · `--eol` · `--overlay` · `--out` 은 받지 않는다(exit 2). `gates run --tree` 는 커밋된 설정과 `base..<rev>` 로 고르므로 선택이 다를 수 있다. 그 실행의 선택은 `skipped[]` 와 `[SKIP]` 줄로 본다. 디벨롭 세션은 `gates plan --changed HEAD` 로 선택을 보인 뒤 `gates run --changed HEAD` 로 돈다.

실행 인자는 넷이다.

- `--changed <base>` 의 바뀐 파일은 `base` 대비 작업 트리(추적 파일)와 추적 안 된 파일이다. `--tree` 와 함께면 `base..<rev>` 이고, `--overlay` 면 작업 트리 변경을 더한다. 이름 바꿈은 옛 경로와 새 경로를 둘 다 넣는다. 고른 게이트가 0 이면 ⚠ 와 함께 exit 0 이다. 그 실행이 끝내기 증거가 되는지는 `check` 5 가 가른다(아래). `watches` 를 단 게이트가 하나도 없으면 ⚠ 를 낸다(위 `watches`). 기점은 커밋으로 풀어 `summary.json` 의 `changed_base` 에 남긴다. 커밋으로 풀지 못하면(트리 객체 등) stderr ⚠ 와 함께 null 이다. `--only` 와는 함께 쓰지 않는다.
- `--tree <rev>` 는 `<out>/tree` 에 깨끗한 트리를 풀고 그 트리를 루트로 돈다. 설정도 트리 안의 `.cld/config.toml` 을 쓴다. 그 설정은 커밋된 것이고, `--overlay` 면 작업 트리의 것이다. 트리에 설정이 없으면 설정 오류다. 모든 게이트의 환경에서 호출자의 저장소 지정 변수(`GIT_DIR` · `GIT_WORK_TREE` · `GIT_INDEX_FILE` 등)를 지우고, 트리 위 폴더로 `.git` 을 찾아 올라가지 않게 `GIT_CEILING_DIRECTORIES` 를 둔다. 풀린 트리는 `git archive` 결과다. 그래서 `.gitattributes` 의 `export-ignore` 파일은 빠지고 `export-subst` 는 치환된다(`--overlay` 면 치환하지 않는다).
- `--eol repo`(기본)는 `core.autocrlf` 만 끄고 푼다. `.gitattributes` 의 `text` · `eol` 규칙은 git 이 그대로 적용한다. 그래서 `eol=crlf` 파일은 CRLF 이고, `text=auto` 파일은 `core.eol`(Git for Windows 기본 CRLF)을 따른다. 저장된 바이트와 다를 수 있다. `--eol checkout` 은 체크아웃과 같은 줄 끝이다(`git archive` 는 `core.autocrlf` 와 `.gitattributes` 를 따른다 · 2026-12-07 Windows 실측).
- `--overlay` 는 `--tree HEAD` 와만 쓴다. HEAD 위에 작업 트리의 바뀐 파일(HEAD 대비 · 추적 안 된 파일 포함 · `.gitignore` 제외)을 올린다. HEAD 대비 지운 경로는 뺀다. 작업 트리에서 지운 파일과 `git rm --cached` 로 추적을 끊은 파일이 여기 든다. 커밋 전 깨끗한 트리 시험에 쓴다. 임시 인덱스에서 git 이 커밋할 때처럼 정규화하므로 줄 끝이 섞이지 않는다.

경로는 설정 루트 기준이다. 설정 루트가 git 최상위의 하위 폴더면 풀린 트리 · 바뀐 파일 · 덧씌우기가 모두 그 폴더로 한정된다.

`summary.json` 은 증거다. 시작 때 `--out` 의 앞 실행 `summary.json` 을 지운다. 게이트를 돌기 전에 `finished: null` 로 먼저 쓰고 끝나면 바꿔 단다. 필드는 아래와 같다.

| 필드 | 뜻 |
|---|---|
| `harness` · `root` · `source_root` | 하네스 판 · 게이트를 돈 루트(`--tree` 면 풀린 트리) · 게이트를 부른 설정 루트 |
| `git_common_dir` · `git_prefix` | 부른 설정 루트의 git 공통 폴더 · 저장소 최상위 기준 자리(최상위면 빈 글). 둘이 같으면 다른 워크트리의 증거도 받는다(0.6.0). git 이 아니면 null 이다. 받지 않은 하위 모듈 · sparse-checkout 이 뺀 파일 · `assume-unchanged` 로 변경을 숨긴 파일이 있는 폴더에서 `--tree` 없이 돌거나 `--overlay` 로 돈 실행도 null 이다. 작업 트리 지문이 그것을 보지 못하므로 그 폴더의 증거로만 쓴다. 하위 모듈 안의 상태(미커밋 변경 · 받지 않은 안쪽 모듈)는 가리지 못한다. 하위 모듈을 쓰면 점검하는 폴더에서 게이트를 돈다. 무시된 파일(`.gitignore`)과 체크아웃 필터(Git LFS)가 폴더마다 다른 것도 지문에 없다. 게이트가 그것을 읽으면 점검하는 폴더에서 돈다 |
| `tree` · `eol` · `overlay` | `--tree` 로 푼 커밋 · 줄 끝 · 덧씌움(없으면 null · null · false) |
| `head` · `dirty` · `dirty_digest` | 저장소 HEAD · 작업 트리가 HEAD 와 다른가 · `git diff HEAD --binary` 와 추적 안 된 파일의 목록 · 크기 · 수정 시각(링크는 대상 글)의 sha256(저장소 전체). git 이 아니면 셋 다 null. `--tree` 여도 저장소의 상태다 |
| `state_error` | HEAD 는 읽었는데 지문을 읽지 못한 사유(객체 손상 등). 이때 `dirty` · `dirty_digest` 는 null 이고 게이트는 돈다 |
| `started` · `finished` | ISO 시각. 중간에 멈추면 `finished` 가 null 이다 |
| `selected_by` | `all` · `only:<이름들>` · `changed:<base>`(`<base>` 는 친 글자 그대로) |
| `changed_base` | `--changed` 의 기점을 푼 커밋(전체 해시). `--changed` 가 아니거나 커밋으로 풀지 못하면 null. `ship check` 5 의 짝이 장부 head 와 대 본다 |
| `changed_files` | `--changed` 가 고를 때 본 바뀐 파일(설정 루트 기준 경로 목록). `--changed` 가 아니면 null. 고른 게이트가 0 일 때 `check` 5 가 본다(0.6.0) |
| `gates_digest` | 이 실행이 쓴 설정(`--tree` 면 풀린 트리의 설정 · 커밋된 것이고 `--overlay` 면 작업 트리의 것)의 게이트 정의 전부(고른 것만이 아니다)의 sha256. 칸은 `name` · `cmd` · `cwd` · `env` · `expect` · `reject` · `count` · `count_min` · `count_eq` · `needs_git` 이다. `group` · `timeout` · `watches` 와 게이트 순서 · 줄 끝 · TOML 철자는 지문을 바꾸지 않는다. 다만 `name` 이 없는 게이트는 자리 번호로 이름(`gate1` · `gate2`)을 받으므로 순서를 바꾸면 지문이 바뀐다. `check` 5 · `ship check` 5 · `verify record` 가 지금 설정의 지문과 대 보고 다르면 ✗ 다(0.4.1 · 그 앞 증거에는 없다) |
| `gates[]` | `name` · `ok` · `exit` · `seconds` · `note` · `count` · `selected_reason` |
| `skipped[]` | `name` · `reason`(`--changed` · `--only` 로 건너뛴 게이트) |

### 끝내기 · 출하 점검

`check` 와 `ship check` 는 do-confirm 이다. 일을 먼저 하고 멈춰서 목록과 대 본다. 아무것도 고치지 않고, 항목마다 ✓ · ✗ · ⚠ · ℹ 를 찍는다. ✗ 가 하나라도 있으면 exit 1 이다. «HEAD 판» 은 그 문서가 든 git 저장소의 HEAD 다. 저장소 밖 문서가 다른 git 저장소에 있으면 그 저장소의 HEAD 와 대 본다. git 밖 문서와 HEAD 에 없는 문서는 ✓ 가 아니라 ℹ «대 보지 못했다» 다.

| `check` | 판정 |
|---|---|
| 1 인수인계 항목 | `--phase` 항목(없으면 맨 위)이 `handover check` 를 통과하고, HEAD 판의 같은 id 항목과 다르다(빈 줄 · 줄 끝 공백 · 구간 끝 구분선(`---` · `***` · `___` 꼴 · 같은 글자 셋 이상 · 사이 빈칸 허용)만 다르면 같다 · 두 판 모두 문서의 첫 표식 줄이 그 구간 안에 있으면 그 앞에서 자르고, 항목 안의 다른 표식 줄은 본문으로 본다). 같으면 ✗ «이번 세션의 항목이 아니다» 다. 커밋 단계 세션이 `handover new` 를 빠뜨리면 앞 단계 항목이 맨 위라 여기서 걸린다. HEAD 판에 그 id 절이 없으면(새 항목) ✓, HEAD 판과 대 보지 못하면(git 밖 · HEAD 에 없는 문서) ℹ 다. HEAD 판에서 항목으로 읽지 못하면(표식이 없다 · 그 절이 표식 위에 있다) 표식과 상관없이 같은 id 절 모두와 대 본다. 이 대조에는 한계가 있다. HEAD 판에서 표식이 항목 아래에 있었고 이번 변경이 표식 줄만 항목 위로 옮겼다면, 두 꼴에서는 항목을 고치지 않아도 ✓ 다. 하나는 HEAD 판의 표식과 다음 `##` 사이에 구분선이 아닌 줄(주석 등)이 있는 꼴이다. 다른 하나는 HEAD 판의 표식이 항목 가운데 있는 꼴이다(T-44). 두 꼴의 HEAD 판은 이미 `handover check` 가 거부하는 문서다. 맨 표식 줄이 둘인 문서(위쪽 절에 인용한 표식이 첫 표식)에서 표식 줄만 옮긴 꼴도 ✓ 다. 그런 문서에는 `handover new` 가 항목을 넣지 않는다. 판정은 커밋 시점에 매인다. 다른 세션(마스터 · 검증)이 앞 항목을 고치고 아직 커밋하지 않았으면 ✓ 다(3 도 같다). 인수인계가 다른 git 저장소(연구 폴더 등)에 있으면 판정이 그 저장소의 커밋 시점에 매인다. 앞 세션 항목을 그 저장소에 커밋하지 않았으면 ✓ 이고, 세션 도중 그 저장소를 커밋하면 이번 항목도 ✗ 다. 판정 줄은 2 가 본다 |
| 2 판정 줄 | 항목의 «다음 사람에게» 칸에 `독립 검증: 지금 필요` 또는 `독립 검증: 출하 전으로 미룸` 이 있다 |
| 3 계획 행 | 마스터 플랜 Phase 표에서 그 Phase 행(전체 id 먼저, 없으면 첫 토큰, 그래도 없으면 하이픈 커밋 단계 `P1-C1` 의 `P1`)의 상태 칸이 HEAD 판과 다르다. HEAD 판에서 하이픈 폴백은 지금 판이 그 폴백으로 행을 찾았을 때만 쓴다(새로 더한 정확한 행 `P1-C1` 은 «새 행» 이다) |
| 4 CHANGELOG | `## [Unreleased]` 절에 HEAD 판에 없던 글이 있다(빈 줄만 바꾸거나 지우기만 한 것은 ✗). 판을 끊어 판 절(`## [<숫자로 시작하는 판 — 앞 v 허용>]`)이 늘었으면 `[Unreleased]` 와 이름 수가 바뀐 판 절의 글만 줄 다중 집합으로 HEAD 판과 대 본다. 옮긴 글 · 옮기며 바꾼 순서 · 판 절 이름 바꿈은 더한 글이 아니고, 그대로인 옛 판 절(검증 한 줄 · 끝의 링크 정의)의 고침도 세지 않는다(T-17 · 옮기기만 한 판 커밋은 ✗) |
| 5 게이트 증거 | `--gates` 의 `summary.json` 이 지금의 작업 트리 것이다. 끝난 실행이고, 고른 게이트가 1 이상이며 전부 PASS 다. `--only` 실행은 ✗ 다(`--changed` 는 된다). 디벨롭 세션의 기본은 `--changed HEAD` 다. `--base` 를 주면 `--changed` 의 기점이 그 커밋이어야 한다. 주지 않으면 게이트가 하나라도 돈 실행의 기점은 보지 않는다. `--changed HEAD` 로 돈다(과제 T-73). 고른 게이트가 0 이면 문서만 바꿨을 때만 ✓ 다(0.6.0 · 아래). `head` 가 HEAD 이고 `dirty_digest` 가 지금과 같다. `--tree` 실행이면 그 rev 가 HEAD 이고, 작업 트리가 HEAD 와 다르면 `--overlay` 여야 한다. `source_root`(게이트를 부른 설정 루트)가 지금 설정 루트다(같은 폴더인지는 실체로 본다). 같은 저장소 · 같은 자리의 다른 워크트리도 된다(`git_common_dir` · `git_prefix` · 0.6.0). 그때는 추적하지 않는 파일이 있으면 지문이 달라 ✗ 다. 게이트를 건너뛴 `--changed` 증거도 다른 워크트리 것이면 ✗ 다(`watches` 는 정의 지문에 없어 워크트리마다 다를 수 있다). ✓ 줄이 어느 폴더에서 돌았는지 보인다. `gates_digest` 가 있으면 지금 설정의 게이트 정의와 같다(0.4.1). `--gates` 가 없으면 ✗ |
| 6 판정 기준 변경 | HEAD 대비 바뀐 파일이 `criteria_paths` 에 맞거나, `.cld/config.toml` 의 `[[gates]]` 가 HEAD 판과 다르거나(이름 · 칸), 마스터 플랜의 «완료 기준» 절이 바뀌었으면 ⚠ «판정 기준을 건드렸다. 판정 줄을 «지금 필요»로 할지 검토한다». 바뀐 것이 없어도 대 보지 못한 것(추적하지 않는 설정 · «완료 기준» 절 없음)이 있으면 ✓ 가 아니라 ℹ 다 |
| 7 크기 | 인수인계 항목의 줄 수 · 글자 수 · 머리 길이, 이번 변경이 CHANGELOG 에 더한 글(4 와 같은 수)의 글자 수가 상한을 넘으면 ⚠. CHANGELOG 상한은 `max_section_chars` 다 |

5 는 문서까지 다 쓴 뒤 마지막으로 돈 게이트만 통과로 센다. 게이트 뒤에 저장소 안 문서(인수인계 · CHANGELOG)를 고치면 지문이 달라져 ✗ 다.

**고른 게이트가 0 개인 `--changed` 실행**은 문서만 바꿨을 때 ✓ 다(0.6.0). 아래를 모두 채워야 한다. 하나라도 어긋나면 ✗ 와 까닭을 내고, 그때는 `--changed` 없이 돈다.

- 바뀐 파일이 하나 이상이고 모두 `[hooks] code_paths` 밖이다. 추적하지 않는 새 파일, 지운 파일, `git add` 만 해 둔 변경도 센다. `code_paths` 가 설정 루트 밖을 가리키면 그 파일도 본다.
- `code_paths` 가 비지 않았고, 항목마다 맞는 추적 파일이 있다. 철자가 틀린 경로면 코드를 문서로 보기 때문이다. git 이 거부하는 항목이 있어도 ✗ 다.
- `code_paths` 와 대소문자나 `**` 만 다르게 맞는 파일이 바뀌지 않았다. 코드인지 가릴 수 없다.
- `.cld/config.toml` 이 바뀌지 않았다. 무엇이 코드이고 게이트인지를 정하는 파일이다. 추적하지 않는 설정은 바뀌었는지 볼 수 없어 ✓ 줄에 그 사실을 적는다.
- `--changed` 의 기점이 대 보는 판(HEAD 나 `--base`)과 같다.

`--base` 없이 돈 `check` 는 HEAD 뒤의 변경만 본다. 코드를 먼저 커밋하고 문서만 남긴 세션도 ✓ 다. 그때는 `check --base <시작 커밋>` 으로 본다. 어느 게이트도 보지 않는 코드가 섞였고 고른 게이트가 0 개면 ✗ 다. 문서 게이트가 하나라도 골라지면 0 개가 아니므로 이 판정을 하지 않는다(과제 T-59). `verify record` 와, 짝이 아닌 `ship check` 는 0 개인 실행을 받지 않는다.

**`check --base <rev>`** 는 이미 커밋한 일을 점검한다(0.6.0). 1 · 3 · 4 · 6 · 7 이 HEAD 판 대신 `<rev>` 의 판과 대 본다. 주지 않으면 HEAD 와 대 본다.

- `<rev>` 는 이 세션이 시작한 커밋이다. 기본 브랜치를 주면 같은 브랜치에 쌓인 앞 세션의 글도 이번 변경으로 세어, 문서를 안 고친 세션이 통과할 수 있다.
- `<rev>` 가 HEAD 의 조상이 아니면 둘이 갈라진 커밋과 대 본다. 무엇과 대 보는지를 출력 머리의 «기준» 줄이 보인다. `<rev>` 를 커밋으로 풀지 못하거나 이력이 이어지지 않으면 exit 2 다.
- 그 사이의 머지가 `<rev>` 에 없던 글을 들여왔으면 그 글도 이번 변경으로 센다. 머리 줄이 ⚠ 로 알린다. 들어온 쪽 커밋을 기준으로 주면 들어온 글을 세지 않는다. 이때 머리 줄은 «기준이 머지로 들어온 쪽이다» ℹ 를 낸다. 내 브랜치가 PR 로 머지된 뒤 그 머지까지 빨리 감았으면 들어온 쪽이 내 커밋이고, 첫 부모 쪽은 남의 글이다. 머지 뒤에 이어서 한 일을 볼 때는 머지 커밋을 기준으로 준다. 그 PR 에 든 내 일을 볼 때는 머지의 첫 부모(`<머지 커밋>^1`)를 기준으로 준다. 빨리 감기(fast-forward)와 squash 로 들어온 글은 ⚠ 없이 이번 변경으로 센다.
- `--phase` 가 없으면 인수인계의 맨 위 항목을 본다. 머지한 뒤 들어온 항목이 위에 있으면 `--phase <이 브랜치의 항목 id>` 를 준다.
- 게이트는 `gates run --changed <rev>` 로 돈다. 돌기 전에 `git status --short` 에 커밋하지 않은 코드가 없는지 본다. 문서만 남은 것은 괜찮다. `<rev>` 가 조상이 아니면 «기준» 줄이 보인 커밋을 준다. 전부 돈 실행도 된다.
- 5 는 증거를 지금 작업 트리와 대 본다. 커밋하지 않은 코드가 섞여 있어도 돈 게이트가 모두 통과했으면 ✓ 이고 알리지 않는다. `git add` 를 빠뜨려 커밋이 깨졌어도 점검은 통과한다(과제 T-73). 무시된 파일(`.gitignore`)은 `git status` 에도 나오지 않는다. 커밋만 시험하려면 `gates run --tree HEAD` 를 점검용 실행과 따로 돈다.
- 다른 저장소나 다른 워크트리에 있는 문서는 그쪽 HEAD 와 대 본다. 그 문서를 이미 커밋했으면 바뀐 것을 볼 수 없어 ✗ 다. 문서 저장소를 커밋하기 전에 돈다.

| `ship check <판>` | 판정 |
|---|---|
| 1 판 파일 | `[ship] version_file`(기본 `VERSION`)의 값(UTF-8 · 앞 BOM 은 뗀다)이 `<판>` 이나 `v<판>` 이다. `<판>` 인자의 앞 v(`v0.2.0`)는 떼고 1 · 2 · 6 에 쓴다(0.4.1). 파일이 없으면 ℹ, 있는데 못 읽으면(UTF-16 등) ✗ |
| 2 CHANGELOG | `## [<판>]` 이나 `## [v<판>]` 절이 있다. `[Unreleased]` 가 비지 않았으면 ℹ 를 더한다 |
| 3 작업 트리 | 깨끗하다(저장소 전체) |
| 4 검증 | 검증 장부 마지막 줄의 head 와 HEAD 의 코드(`code_paths` · 비었으면 장부 파일 밖 전부) 내용이 같다. 그 사이 커밋이 문서만 바꿨거나 squash · rebase 로 같은 코드를 다시 쓴 경우다. 다르면 ✗ — HEAD 가 자손이면 «미검증 코드 커밋 N개» 와 목록, 아니면 «앞 커밋이다» · «자손이 아니다». head 는 커밋 해시나 태그여야 한다(HEAD · 브랜치는 ✗). 이 저장소에 그 커밋이 없으면(squash 로 지운 가지를 받지 않은 클론) ✗ 다 — head 를 태그로 묶거나 squash 커밋을 head 로 하는 줄을 더한다. `code_paths` 가 추적 파일에 하나도 맞지 않으면 ✗ 다. 일부 항목만 HEAD 와 장부 head 어디에도 맞지 않으면(철자 · 대소문자) 판정은 그대로 두고 그 항목을 ⚠ 로 알린다(0.4.1 · 그 경로의 커밋은 코드로 세지 않았다). glob 항목은 이 ⚠ 에서 보지 않는다. 저장소 안 장부 파일은 코드에서 늘 뺀다. 장부 파일이 없으면 ℹ(옛 저장소) |
| 5 게이트 증거 | HEAD 의 증거다. 둘 가운데 하나를 받는다. (가) `--gates` 하나: HEAD 커밋에서 전부 돈 실행이다. 시험한 커밋(`--tree` 면 그 rev, 아니면 `head`)이 HEAD 이고, `--overlay` 가 아니며, `--tree` 가 아니면 `dirty` 가 false 다. `source_root` 가 지금 설정 루트이거나 같은 저장소 · 같은 자리의 다른 워크트리다(0.6.0 · ✓ 줄이 어느 폴더인지 보인다). `--only` · `--changed` 없이 돌았고 전부 PASS 다. (나) 짝: `--base-gates` 는 검증 장부 마지막 줄의 head 에서 (가)의 조건으로 전부 돈 실행이다. `--gates` 는 HEAD 에서 `--changed <그 head>` 로 돈 실행이다. 커밋 조건 · 전부 PASS · `source_root` 는 (가)와 같고, 고른 게이트 0 개도 받는다. 다만 게이트를 건너뛴 실행은 지금 설정 루트에서 돈 것만 받는다. 장부 head 의 실행이 일부 실행이면 ✗ 다. `changed_base` 가 없거나 장부 head 가 아니면 ✗ 다. 장부 head 와 HEAD 의 코드(`code_paths`) 내용이 다르면 ✗ 다(4 와 같은 기준). `--gates` 가 전부 돈 실행이면 (가)로 보고 `--base-gates` 는 보지 않는다(ℹ). 받는 증거는 모두 `gates_digest` 가 지금 설정의 게이트 정의와 같아야 한다(다르면 ✗ · 0.4.1). 지문이 없는 옛 증거와 추적하지 않는 설정은 ℹ 를 더한다 |
| 6 태그 | `v<판>` 이 HEAD 를 가리키면 ✓, 다른 커밋이면 ⚠, 없으면 ℹ 와 `git tag -a v<판> -m "…"`(태그는 사용자가 단다) |

출하 흐름: 검증 세션이 기록(CHANGELOG 의 검증 한 줄 등)을 쓰고 그것이 커밋되면 HEAD 가 검증한 head 뒤로 간다. 4 는 그 사이가 문서 커밋뿐이면 ✓ 지만, 5 는 HEAD 의 증거를 요구한다. 그래서 검증 세션은 커밋 뒤 깨끗한 HEAD 에서 `gates run --changed <장부 head>` 를 돈다. 그 폴더를 `--gates` 로, 장부 줄의 증거(장부 head 에서 전부 돈 실행)를 `--base-gates` 로 함께 `ship check` 에 준다. HEAD 에서 전부 돈 실행 하나를 `--gates` 로 주는 흐름도 그대로 된다. 마스터 세션은 게이트를 돌지 않고, 그 두 폴더로 `ship check` 를 다시 볼 수만 있다. 그래서 두 폴더는 지워지지 않는 자리에 둔다.

`verify record` 의 `--gates` 도 5 와 같은 «커밋의 증거» 여야 한다(시험한 커밋이 `--head` · 게이트 정의 지문이 있으면 지금 설정과 같다 · 지문이 없는 0.4.0 증거는 알림 없이 받는다). 다만 일부만 돈 실행도 받고, 게이트 칸에 고른 방법을 붙인다(`3/3 · changed:abc1234`). 일부만 돈 실행을 장부 증거로 두면 `ship check` 5 의 짝(나)에 쓰지 못한다. 그때는 HEAD 에서 전부 돈 실행 하나를 준다. FAIL 이 있는 실행은 받지 않는다. 범위가 거꾸로(`--head` 가 `--base` 의 조상)면 거부한다. 장부에 줄이 있으면 `--base` 는 마지막 head 이거나 그 앞이어야 한다(코드 내용이 같으면 된다 — squash 뒤). 빈 구간을 만들지 않기 위해서다. `--date` 는 `YYYY-MM-DD` 다.

## 문서 형식의 약속

- 절은 `## <id>. <제목>` 이다. id 는 공백 · 마침표가 없는 토큰(`P1` · `7E` · `4M-C1`)이다. 커밋 단계는 토큰 뒤에 빈칸과 `C<숫자><영숫자>` 를 붙인다(`## P4 C2.` · `## P5 C1b.` — id 는 `P4 C2`). id 는 빈칸 하나로 정규화해 비교한다.
- 세션 프롬프트의 조각은 정보 문자열 붙은 울타리 블록이다: `cld-common`(하나) · `cld-multi`(하나) · Phase 절 안의 `cld-head`(선택) · `cld-body`. Phase 절은 `cld-body` 를 가진 절이다(그래서 Phase `0` · `1` 이 틀의 `## 0.` · `## 1.` 절과 부딪치지 않는다). 모드는 Phase 절의 `권고 모드: 🔴|🟡|🟢` 한 줄이다.
- 인수인계 새 항목은 `<!-- cld:handover-insert -->` 표식 바로 아래(맨 위)에 들어간다. 커밋 단계마다 항목 하나를 두고, 같은 커밋 단계를 다시 하면 그 항목을 고친다. 표식 뒤의 `## ` 머리 가운데 id 를 읽지 못한 것(`## 변경 이력` 빼고)은 `status` · `handover check` 가 경고한다.
- 마스터 플랜 Phase 표는 머리에 `Phase` 와 `상태` 열이 있는 첫 표다. Phase 칸 앞의 순번 기호(`①` · `⑴` · `❶` 등)는 떼고 읽는다(`⑤ P5 C2` 는 `P5 C2`). 칸 전체가 읽히는 id 면(`④` · `④ C2`) 떼지 않는다. Phase 칸이 표의 첫 칸이면 뗀 기호를 순번으로 쓴다. 인수인계의 하이픈 커밋 단계(`## P1-C1.` — id 는 토큰 하나 `P1-C1`)는 `check` 3 이 정확한 행이 없을 때만 `P1` 행으로 찾는다. 상태 칸(볼드 뗌)이 `done_regex`(기본: «완료» · done · ✅ 로 시작 · 대소문자 무시)에 맞으면 끝난 행이다. «완료» 가 있는데 끝난 행으로 세지 않은 행은 `status` 가 ℹ 로 알린다.
- 마스터 플랜 일정 표는 머리에 `목표일` 이 있는 첫 표다. `실제` 로 시작하는 칸이 있어야 하고(없으면 판정하지 않는다), 그 칸이 비었는데 목표일(두 자리 `YYYY-MM-DD` · `MM-DD` — `MM-DD` 는 오늘과 가장 가까운 해 · «1-2일» · «10-12일» 같은 기간은 날짜가 아니다)이 오늘보다 앞이면 `status` 가 ⚠ «목표일 지남 N일: <단계>» 를 낸다. 단계는 `단계` · `Phase` 칸(없으면 첫 칸)이다. 바깥 대기 표는 머리에 `막는 단계` 가 있는 첫 표다. `처리` 칸이 빈 행 수와 `요청` 으로 시작하는 칸의 가장 오래된 날짜를 낸다. 칸이 모두 빈 행(틀의 빈 줄)은 세지 않는다.
- 인수인계 항목의 판정 줄은 «다음 사람에게» 칸 안의 `독립 검증: 지금 필요` · `독립 검증: 출하 전으로 미룸` 이다(이유를 뒤에 붙인다). 자리표시가 남은 줄 · 두 값을 함께 든 줄 · 울타리 안 줄은 판정이 아니다. `require_verdict` 가 참이면 `handover new` 가 그 자리표시를 넣는다.
- 마스터 플랜의 완료 기준 절은 번호를 뗀 제목이 «완료 기준» 인 첫 절이다(틀: `### 0.2 완료 기준`). 없으면 머리에 «완료 기준» 이 든 첫 절이다. `check` 6 이 이 절의 변경을 본다.
- 마스터 플랜의 결정 기록 표는 `| 날짜 | 결정 | 근거 · 버린 대안 | 다시 열 조건 | 상태 |` 다(틀 §4). 상태는 «유효» 또는 «대체됨(날짜 · 무엇으로)» 이고, 뒤집힌 결정은 지우지 않는다. 하네스는 이 표를 읽지 않는다. 머리에 `Phase` 를 쓰지 않는다(Phase 표로 읽힌다). 결정 기록을 다른 문서에 두면 `[docs] decisions` 에 그 경로를 적는다.
- 검증 장부(`[verify] ledger`)는 머리가 `| ID | 날짜 | 범위 | 게이트 | 🔴 | 🟡 | ⚪ | 관점 | 이월 | 증거 |` 인 표 하나다. 범위 칸은 `<base>..<head>` 이고 마지막 줄의 head 가 «검증된 마지막 커밋» 이다. head 는 커밋 해시나 태그로 적는다(HEAD · 브랜치는 움직여서 거부한다). 줄은 `verify record` 가 표 끝에 붙인다. 도입 전 마지막 검증은 손으로 적어도 된다.

## 설정 `.cld/config.toml`

| 표 | 키 | 뜻 |
|---|---|---|
| `[project]` | `name` · `lang` | 프로젝트 이름 · 언어 |
| `[docs]` | `master_plan` · `session_prompts` · `handover` · `tasks_dir` · `changelog` · `name`(«main») · `active`(true) · `decisions`(`""`) | 기본 문서 셋과 저장소 공통 경로. 경로는 저장소 루트 기준 상대 경로이거나 절대 경로(저장소 밖 문서)다. `decisions` 는 결정 기록 문서다. 비면 마스터 플랜 안의 «결정 기록» 절이고, 자리는 `status` 긴 꼴이 보인다 |
| `[docsets.<이름>]` | `master_plan` · `session_prompts` · `handover`(필수) · `state_column` · `done_regex` · `active` · `decisions` | 더 두는 문서 셋. `decisions` 는 `[docs]` 의 것을 물려받지 않는다(셋의 마스터 플랜에 제 결정 절이 있다). `tasks_dir` · `changelog` 는 두지 않는다(저장소 공통). 끝난 셋은 `active = false`. 셋 이름(과 `[docs] name`)은 글자 · 숫자 · `_` 로 시작하고 `.` · `-` 를 섞는 낱말이다(한글 가능 · 빈칸 없음). 한글이나 `.` 이 든 이름은 TOML 머리에서 따옴표로 감싼다(`[docsets."가"]` · `[docsets."v1.2"]`). 감싸지 않으면 TOML 오류나 엉뚱한 «모르는 키» 오류다 |
| `[plan]` | `state_column`(«상태») · `done_regex`(`^\W*(완료\|done\|✅)`) | Phase 표에서 상태를 읽는 열 · 끝난 행 판정(대소문자 무시 · 칸 어디든 search) |
| `[prompt]` | `header_max_lines`(10) · `ultracode_keyword` · `total_warn_lines`(200) | 머리 상한 · 🔴 에만 들어가는 낱말 · 조립본 줄 수 경고 |
| `[handover]` | `max_section_lines`(80) · `max_section_chars`(3000) · `max_head_chars`(200) · `require_verdict`(키가 없으면 false · 틀은 true · 참 · 거짓만) · `required_lines`(정규식 목록 · `[]`) | 항목 줄 수 · 글자 수 · 머리 길이 권고 상한(넘으면 경고 · 3000 · 200 은 제안값이고 시험 전) · 판정 줄이 없으면 실패 · 있어야 하는 줄(없으면 실패) |
| `[guard]` | `git_write`(true · 참 · 거짓만) · `allow_commit`(false · 참 · 거짓만) · `push_branches`(브랜치 이름 glob 목록 · `[]`) · `extra_deny`(정규식 목록) | PreToolUse 가드(셸 도구의 git 쓰기 · `gh` 머지 · worktree 도구). `allow_commit` 과 `push_branches` 는 에이전트에게 연 커밋과 푸시다(«브랜치 쓰기» · 0.6.0). `extra_deny` 는 셸 명령에만 듣고, 연 커밋 · 푸시에도 듣는다 |
| `[hooks]` | `session_start` · `stop_reminder` · `code_paths`(문자열 목록) | 훅 켜고 끄기 · «코드» 경로(`status` · `ship check` 의 코드 커밋도 이 경로). 고른 게이트가 0 개일 때 문서만 바꿨는지도 이 값으로 가른다(`check` 5 · 0.6.0). 시험 · 스크립트 · 빌드 입력도 넣는다 |
| `[verify]` | `heavy_processes`(문자열 목록) · `required_lenses` · `[verify.lenses]`(glob = 관점) · `ledger`(`docs/cld-verify-ledger.md`) · `evidence_dir`(`""`) · `criteria_paths`(`["tests/**", "**/test_*.py", "test_*.py", "baseline/**"]`) | 에이전트 금지 프로세스 · 늘 내는 필수 관점(기본 셋 · `[]` 면 끈다) · 관점 제안(필수 + glob 적중, 적중이 없으면 필수 + 기본 넷 · 이름 겹침은 필수 관점과 뒤 관점 사이에서만 지운다) · 검증 장부(비지 않은 경로) · `verify scope` 의 기본 `--out` 폴더 · `check` 6 의 판정 기준 경로(fnmatch — `**/x` 는 `/` 가 하나 이상 있어야 맞는다) |
| `[ship]` | `version_file`(`VERSION`) | `ship check` 1 의 판 파일 |
| `[issues]` | `repo`(`""` · `<owner>/<name>` 꼴 · GitHub Enterprise 면 앞에 `<host>/`) | 이슈 접수 저장소(스킬 `cld-issue`). 비면 쓰지 않는다. 꼴이 틀리면 설정 오류다 |
| `[[gates]]` | `name` · `cmd`(인자 목록) · `group` · `expect`(정규식) · `timeout` · `cwd` · `env` · `reject` · `count` · `count_min` · `count_eq` · `watches` · `needs_git` | 게이트(«게이트» 절) |

목록 키(`code_paths` · `heavy_processes` · `extra_deny` · `push_branches` · `required_lenses` · `watches` · `criteria_paths` · `required_lines`)에 문자열 하나를 주면 설정 오류다. 0.2.2 까지는 `code_paths = "src"` 가 글자(`s` · `r` · `c`)로 쪼개져 받아들여졌다. 위 표에 없는 키 · 표와 표 자리의 표가 아닌 값(`[[hooks]]` · `guard = false`)은 읽지 않는다. 하네스 명령은 그것을 stderr 에 ℹ 로 알리고, 훅은 알리지 않는다. 오타 키(`[[gates]] rejct`)도 그렇게 드러난다. `[docsets.<이름>]` 의 모르는 키와 `[docs]` 아래의 하위 표는 ℹ 가 아니라 설정 오류다(S2).

## 한계 · 주의

- **git 가드는 실수 방지 가드레일이지 보안 경계가 아니다.** 명령 문자열을 토큰으로 볼 뿐이다. 규칙(`cld-git.md`)이 우선이다.
  - 다시 보는 것: `bash -c`(뒤의 `--` · 옵션 묶음 `-co` · `-O 이름` · `+o 이름` 포함) · `sh -c` · bash 꼴 셸(`zsh` · `dash` · `ksh` · `busybox sh` 등)의 `-c` · `su -c`(붙여 쓴 `-c'…'` 포함) · `watch` · `script -c` · `flock -c` · `npx -c`(`--call` · `npm exec -c`) · fish 의 `--command` · `-C` · `pwsh` · `powershell`(`-Command` 와 그 약어 `-c` · `-Com` — 위치를 가리지 않는다 · 위치 인자 · `-File` 뒤 위치 인자는 보지 않는다) · `cmd /c`(붙여 쓴 `/cgit` · Git Bash 의 `//c` 포함) · `Invoke-Expression` · `eval` 의 인자, `$( … )` · `@( … )` · `<( … )` · 백틱 치환의 안(큰따옴표 안 · 대입 오른쪽 · 중첩 · 따옴표 없는 heredoc 본문), PowerShell 의 `&git` · `&{ … }` · `{&"…\git.exe" …}` · `$x = git …` · `$x += git …`(`-=` · `??=` 등 포함) · `[void](git …)`, 따옴표 없는 백슬래시 경로(`C:\Git\cmd\git.exe` — PowerShell 도구 · 셸을 모를 때)다. 셸 낱말의 인자는 shlex 가 자른 그대로 모은다(따옴표 인자 `"& { git push }"` 가 잘리지 않는다).
  - 치환은 셸이 펼치지 않는 자리에서는 펼치지 않는다: 작은따옴표 안 · `#` 주석 · 따옴표 붙은 heredoc(`<<'EOF'` — 따옴표 · 주석 밖의 것만 · `<<<` 는 heredoc 이 아니다) · PowerShell 작은따옴표 here-string. Bash 도구는 bash 로(`\` 가 이스케이프 · 백틱이 치환), PowerShell 도구는 PowerShell 로(백틱이 이스케이프) 읽고, 셸을 모르면 둘 다로 읽는다. 따옴표 · 괄호 짝이 맞지 않으면 따옴표를 무시하고 한 번 더 펼친다(닫히는 쪽).
  - 여러 줄 명령은 줄마다 `$( … )` · `@( … )` 를 다시 본다(0.4.1). 그래서 따옴표 붙은 heredoc · here-string 본문의 `$(git …` 도 거부된다(닫히는 쪽). 본문의 백틱 치환은 보지 않는다(아래 «보지 않는 것»).
  - 주석: 줄 머리 `#` 주석 줄은 셸을 아는 도구(Bash · PowerShell)의 명령에서, 앞 줄들이 따옴표 · 이스케이프 · heredoc 없이 끝날 때만 가린다(0.4.1 · 사용자 결정 2026-12-11). 그 밖의 주석(줄 안 주석 `git status # $(git push)` · 따옴표 줄 뒤 · `bash -c` 인자 안)의 `$(git …` 은 거부된다(닫히는 쪽). 줄 끝이 아닌 자리의 CR(홀 `\r`)이 든 줄에서도 가리기를 멈춘다. PowerShell 은 홀 CR 을 줄 끝으로 읽어 `# c⏎git push`(⏎ 는 홀 CR)의 `git push` 를 돌린다. `${ … }` · `$[ … ]` · `$(( … ))` 안의 `#` 는 주석으로 보지 않는다. PowerShell 블록 주석 `<# … #>` 은 지운 판도 본다(`<#x#>git push`). 0.4.0 까지는 이 셋 안의 `$(git …` 과 블록 주석에 붙인 git 이 지나갔다(S10 검토).
  - 셸 낱말(PowerShell · `Invoke-Expression` · `watch` · `script` · `su` 등)의 위치 인자 후보가 8개를 넘으면 펼쳐 보지 않고 거부한다. 후보는 명령이 시작될 수 있는 위치 인자다. 첫 위치 인자부터 세고, 앞 인자가 옵션 꼴일 때만 다음 위치 인자로 넘어간다. 그래서 파이썬 글(`script = script + [ … ]`)은 위치 인자가 많아도 후보가 하나다(S12 · 고치기 전 0.4.1 작업본은 위치 인자를 모두 세어 그런 글을 거부했다). `-c` · `--command` 값은 상한과 상관없이 본다. 같은 명령 · 깊이 · 셸의 판정은 한 번만 한다. 셸 낱말 · 치환으로 새로 펼쳐 본 글이 합쳐 200,000자를 넘으면 다 보지 않고 거부한다(0.4.1 · 닫히는 쪽). 0.4.0 까지는 감싸는 명령 뒤에 셸 낱말(`sh -c` · `iex`)을 많이 겹친 명령이 10초 훅 시간 초과로 가드를 열었다(V2 실측: 셸 낱말 천여 개). 0.4.1 은 그 꼴을 1초 안에 거부한다(S10 실측: 함수 0.3초 · 훅 프로세스 0.5초). git 하위 명령 뒤 인자는 64개까지 모은다(넘으면 `git config` 는 쓰기로 본다). 옵션 값 · 리다이렉션 대상은 날 토큰 256개까지 괄호 짝을 맞춘다(넘으면 거부). 감싸는 명령 뒤에 git 낱말 수천 개를 둔 명령은 0.4.0 에서 24,000자에 4.9초였고, 고치기 전의 0.4.1 작업본에서는 10.9초였다(S10 검토). 지금은 0.2초다(32,000자 0.3초 · 함수 기준 S10 실측). 감싸는 명령 뒤에서는 git · 셸 낱말 꼴 토큰(`-/git` · `> /git` · `sh`)이 모두 머리다. 그런 토큰을 수천 개 둔 32,000자 명령은 0.4.0 에서 셸 낱말 꼴이 10 ~ 30초였다(훅 시간 초과로 가드가 열림). 0.4.1 은 하위 명령 자리를 자리마다 한 번만 걷고, 셸 낱말 머리가 훑는 인자를 한 판에 합쳐 50,000개까지 본다(넘으면 거부). 그런 꼴 21개가 모두 2초 안에 끝난다(S10 실측 · 셸 모름이 가장 느리다). 판(줄 이음 · `$'…'` · `${…}` · 블록 주석 · 치환 몸을 비운 판)마다 잘라 본 글은 합쳐 120만 자(명령 길이의 40배가 더 크면 그만큼)까지 본다(넘으면 거부 · 0.4.1 · 닫히는 쪽). 판과 치환 깊이가 곱해져 고치기 전의 0.4.1 작업본은 32,000자 PowerShell 명령 하나에 27.6초가 걸렸다(S10 셋째 반증). 지금은 같은 꼴이 아는 셸에서 1.7초 안이다. 명령 길이에는 상한을 두지 않는다(사용자 결정 2026-12-11). 이모지가 든 27만 자 따옴표 인자는 판정이 7.8초 걸린다(0.4.0 은 7.0초 · S10 실측). 표준 라이브러리 shlex 가 긴 따옴표 토큰을 길이의 제곱 시간으로 읽기 때문이다(0.4.0 부터 · 과제 T-55). 셸을 모르는 판정은 30초다. 훅은 Bash · PowerShell 도구의 명령만 보므로 셸을 늘 안다. 더 긴 인자는 10초를 넘을 수 있지만, Windows 에서는 명령 줄 상한(32,767자) 때문에 셸이 먼저 뜨지 못한다.
  - 리다이렉션(`2>/dev/null` · `2>&1` · `&>f` · `> f` · `>| f` · `<> f` · `<<< x` · bash 의 `{fd}>f` · PowerShell 의 `*>$null` · `*>&1`)은 명령 이름도 git 의 인자도 아니다. git 앞(`2>/dev/null git push`)과 git 뒤(`git 2>/dev/null push`)의 리다이렉션을 건너뛰고 본다(0.4.1). 대상이 치환 · 괄호면(`git 2>"$(mktemp)" push` · `git > (Join-Path $env:TEMP x) push`) 짝이 맞는 데까지를 대상으로 본다. 그래서 `git tag 2>/dev/null` · `git branch 2>&1` · `git tag *>$null` 은 목록 보기다. 하위 명령 뒤 인자 자리의 치환 · 괄호(`git tag $(cat VERSION)` · PowerShell `git tag (Get-Content VERSION)` · `git config k ('')`)는 값을 모르는 인자로 센다. 그래서 tag · branch · remote · config 는 쓰기로 본다. PowerShell 7 은 `('')` 의 빈 값을 git 에 넘긴다(S10 실측 · 5.1 은 지운다). 0.4.0 까지는 이 꼴들이 지나갔다. tag · branch · config 의 옵션은 git 처럼 읽는다(0.4.1): 묶음(`-dr`) · 붙인 값(`-uorigin/x`) · 줄인 긴 옵션(`--del` · `--unset-u`) · 값을 받는 옵션의 따로 쓴 값(`--sort committerdate` 의 값은 이름이 아니다 · `git tag -m -l v1` 의 `-l` 은 메시지다). config 는 쓰기 · 읽기 동작 옵션을 먼저 본다(`--get-regexp` · `--get-urlmatch` · `--get-color` · `-f 파일` 은 읽기다). 이름 · 값 뒤의 `--get` 꼴(`git config k v --get` — 값 패턴이다)은 쓰기다. `git config <이름>`(이름 하나뿐)과 `git config get` · `list` 는 값 읽기다. 빈 값(`''`) · `--` 뒤 값 · `edit` · `set` · `unset` 하위 명령은 쓰기다. 0.2.x 는 위의 읽기 셋을 거부했다.
  - 앞말 뒤의 git 도 머리로 본다: bash 대입(`GIT_EDITOR=true git …`) · 셸 키워드(`if` · `then` · `do` · `else` · `while` · `!`) · 감싸는 명령(`sudo` · `env` · `timeout` · `xargs` · `nohup` · `nice` · `stdbuf` · `command` · `exec` · `time` · zsh 의 `noglob` · `nocorrect` · `repeat` · cmd 의 `start` · PowerShell 의 `Start-Process` · `saps` · `wsl` · `winpty` · `setsid` · `strace` · `uv run` · `conda run` · `systemd-run` 등 · 0.4.1) · `find -exec` · `-execdir` · `-ok` · 배경 실행 `&` 뒤 · zsh 의 `=git`. Bash 도구는 `$SHELL` 이 zsh 면 zsh 로 돈다(Claude Code 2.1.233 확인). 감싸는 명령 뒤에서는 옵션 꼴을 가리지 않고 같은 명령 안의 git 을 모두 머리로 본다. 그래서 `xargs echo git push` 처럼 git 을 글자로 넘기는 명령도 거부된다(닫히는 쪽). PowerShell 대입의 `=` 도 그렇다(`echo a = git push`). bash 로 읽을 때 셸 키워드 앞말(`if` · `then` · `do` 등)은 대소문자를 가린다(heredoc 본문의 `If git tag fails` 는 명령이 아니다 · 0.4.1). 감싸는 명령 · 셸 낱말은 실행 파일 이름이라 대소문자를 가리지 않는다. 그래서 heredoc 본문의 `Start git push …` · `Time git push …` 줄은 거부한다. zsh 의 `-` 앞말(`- git push`)은 보지 않는다. 마크다운 글머리(`- git tag … 는 사용자가 단다`)를 heredoc 으로 쓰는 일과 가를 수 없다(0.4.0 과 같다).
  - PowerShell 의 굽은 따옴표(`‘ ’` · `“ ”`)와 백틱 따옴표(`` `' `` · `` `" ``)는 PowerShell 처럼 읽는다(0.4.1 · `git ‘push’` 도 막는다). bash 에서는 굽은 따옴표가 글자다. PowerShell 은 `{ } ( )` 를 붙여 써도 토큰을 끊는다. 가드도 맨 괄호를 띄워 본다(0.4.1): `if($?){git push}` · `1|%{git push}` · `try{git push}catch{}` · `(git push).Count` · `-Parallel{git push}` · `$x ?(git push):0` · `$null ??(git push)`. bash 의 `( )` 도 띄운다(`then(git push)`). 다만 bash 에서 git 에 붙은 `(`(`git("log")` · heredoc 안 파이썬 글)는 띄우지 않는다. bash 에서 그 꼴은 함수 정의 · 문법 오류라 git 을 돌리지 않는다(S12 · 고치기 전 0.4.1 작업본은 이것을 치환으로 만든 하위 명령으로 보고 거부했다). PowerShell 에서는 `git("push")` 가 git 을 돌리므로 띄운다. 그래서 PowerShell 로 읽는 here-string · 여러 줄 `python -c '…'` 인자 안 파이썬 글의 `git(…)` 도우미 줄(`out = git("log")` · `return git(…)`)은 «git <치환으로 만든 하위 명령>» 으로 거부한다(0.4.0 은 통과). 도우미 이름을 바꾸거나 Write 도구로 스크립트 파일을 쓴다. `$( … )` · `@( … )` · `${ … }` 는 낱말의 일부라 띄우지 않는다. 안의 명령은 치환으로 다시 본다(bash 5.3 의 `${ 명령; }` · `${| 명령; }` 도 · 0.4.1). 점 원천 `.`(`. git push` · `.{git push}`) · `return` · `throw` · cmd 의 `call` 뒤와 PowerShell 대입 앞말(`${x}=git` · `$x.y=git` · `[string]$x=git` · `@{a=git push}`) 뒤의 git 도 머리로 본다. 셸 낱말 인자에서는 `bash -c` 뒤 옵션(`-e` · `-o 이름`) · `eval --` · `cmd /r` · `iex -c` · `iex -Command:'…'` · 멈춤 토큰 `--%` 를 건너뛴다. 0.4.0 까지는 이 꼴들이 지나갔다(S10 검토 · PowerShell 7 실측).
  - 셸 낱말 · 치환이 16겹 넘게 중첩되면 펼쳐 보지 않고 거부한다.
  - 셸이 이름 · 하위 명령 · 옵션 값을 만드는 꼴도 거부한다(0.4.1): `$'git' push` · `$'\x67it' push`(ANSI-C 이스케이프를 푼다) · `git $(echo push)` · `` git `echo push` `` · `git {push,origin}` · `git pu{sh,}`(bash 중괄호 펼침) · `git -C "$(pwd)" commit` · `git -c "user.name=$(whoami)" commit`. 옵션 값은 괄호 짝과 백틱 홀짝이 맞는 데까지 한 낱말로 건너뛴다(`git -C ${REPO:-$(git rev-parse --show-toplevel)} commit` · `git -C ([IO.Path]::Combine($PWD, 'sub')) commit` · `--config-env` · `--attr-source` 의 값). 하위 명령 자리가 치환이면 무엇이든 거부한다(`git $(echo status)` 도 · 닫히는 쪽). Git for Windows 는 하위 명령 끝의 `.exe` 를 떼고 돈다(`git commit.exe`). 가드도 떼고 본다(0.4.1 · 0.4.0 까지는 지나갔다). 0.4.0 까지는 `eval` 의 인자 · 배경 실행 `&` 뒤 · git 앞뒤의 리다이렉션 · 이 꼴들이 지나갔다(`git -C "$(pwd)" commit` 은 S10 이 찾은 🔴 이다).
  - 보지 않는 것은 두 부류다. 이렇게 부르면 지나간다.
    - 명령 글을 데이터로 넘겨 다른 통로로 돌리는 꼴: `python -c` 같은 스크립트 인자 · 스크립트 파일 · `-EncodedCommand` · 변수 · 별칭 · 함수에 담은 명령(`$c = 'git'; & $c push` · `git $sub`) · 치환이 만든 명령 이름(`$(echo git) push`) · `Start-Process` 의 `-ArgumentList` 에 글로 넘긴 인자(`Start-Process git -ArgumentList 'push','origin'` · 0.4.1 은 `Start-Process git push` 를 막는다) · `env -S "git push"` · 표준 입력으로 셸에 먹이기(`echo git push | bash` · `bash <<< 'git push'` · `'git push' | iex` · `'git push' | pwsh -c -` · `echo push | xargs git`) · 문자열을 코드로 돌리는 API(`[scriptblock]::Create('git push')` · `$ExecutionContext.InvokeCommand.InvokeScript(…)` · `[powershell]::Create().AddScript(…)`) · heredoc 본문의 백틱 치환이다.
    - 셸의 이스케이프 · 따옴표로 낱말을 꾸민 꼴: PowerShell 낱말 안 백틱(`` g`it push ``) · cmd 캐럿(`g^it push`) · 유니코드 공백(NBSP 로 띄운 `git push`) · 따옴표를 붙인 호출(`& 'git'push`)이다.
  - 여러 줄 명령은 명령 전체와 함께 줄마다 본다. 그래서 heredoc · here-string · 따옴표 안 여러 줄 글의 줄이 git 쓰기로 시작하거나 `$(git …` 을 담으면 거부될 수 있다(닫히는 쪽으로 틀린다). 줄마다 판도 위의 앞말 · 감싸는 명령 · 셸 낱말을 모두 본다(S12). 다만 PowerShell 로 읽어도 셸 키워드 앞말의 대소문자를 가리고, 위치 인자 후보 상한을 거부로 보지 않는다. 그래서 글머리 `- git …` 와 `If git …` · `Then git …` 로 시작하는 줄은 거부하지 않는다. 감싸는 명령 · 셸 낱말로 시작하는 줄(`Start git push …` · `Watch git push …`)은 대소문자와 상관없이 거부한다. bash heredoc 본문 줄이 `. git <쓰기>` 로 시작하면 거부한다(bash 의 `.` 은 PATH 의 파일을 돌린다). 그런 글은 Write 도구로 쓴다.
  - S12 가 과제 T-55 의 다섯 꼴을 닫았다. 줄마다 판의 0.4.1 앞말(`setsid` · `eval` · `su -c` 등) 뒤 git 쓰기, 목록 옵션을 뒤에서 끄는 꼴(`git tag -fn-1 v9` · `git tag --poi=HEAD --no-poi v9` · `git tag -n-1 v9`), PowerShell 큰따옴표 안 `$('"')` 뒤의 백틱 따옴표 꼴, 줄 안 주석에 `'` · `’` 가 든 공백 경로 git 호출과 러너 따옴표 인자(안에 따옴표가 든 `bash -c 'git -C "a b" push' # don't` 도), `npm` 앞 옵션 · 줄임 · `npx.cmd` 꼴(`npm --yes exec -c 'git push'`)이다. shlex 가 따옴표를 닫지 못한 명령은 세 가지로 잘라 본다. 첫째는 짝이 맞는 따옴표를 한 토큰으로 두는 자르기다. 둘째는 짝을 한 번 못 지으면 그 뒤로는 공백으로만 자르는 짝 멈춤 자르기다. 셋째는 따옴표를 모르고 공백으로만 자르는 39d9a0d 의 자르기다. 하나라도 쓰기를 찾으면 거부한다. 첫째만 쓰면 « #» 이 든 값(`env A=' #' git push 'origin' # don't`)이 짝을 어긋내 git 을 한 토큰에 숨겼다(S12 반증). 첫째는 치환 안에서 새로 열리는 따옴표(`MSG="$(echo "it's")" git push`)도 바깥 짝으로 묶었다. 그래서 치환 몸을 비운 판은 비운 글을 자르고, 비우지 않는 `${…}` 안의 따옴표는 명령 전체의 짝이 깨질 때 셋째 자르기가 잡는다(S12 둘째 반증 · 짝이 맞는 꼴은 아래 V6 줄). 몸은 따옴표 문맥을 따라 읽은 자리로 비운다. 같은 글자를 찾아 바꾸면 짧은 몸을 품은 긴 몸이 홀 따옴표째 남거나 작은따옴표 글 속 같은 글자까지 비웠다(S12 셋째 · 넷째 반증). 줄마다 판도 비운 판을 본다(0.4.0 처럼). 보지 않으면 윗줄 주석의 `don't` 가 아랫줄 따옴표와 짝을 지어 git 을 숨겼다(S12 넷째 반증). 비운 판은 주석도 지운다. 주석 속 치환 사본은 비우지 않으므로 홀 따옴표째 남아 폴백을 부르고, 폴백이 줄을 건너 여러 줄 따옴표 값(`git -c "x.y=1<줄바꿈>" push`)을 이었다(S12 다섯째 반증). 비우지 않은 판은 원래 글을 그대로 본다. 둘째만 쓰면 윗줄 주석의 `it's` 뒤에 오는 공백 경로 git 호출을 못 읽는다. 앞 자르기와 같은 토큰을 내는 자르기는 다시 검사하지 않는다. 그래서 긴 마크다운 here-string 을 39d9a0d 만큼(약 24,000자) 읽는다. 남은 것은 T-55 의 읽기 오거부(`git config -t bool core.bare` · `git tag --with HEAD` · 윗줄 짝 없는 따옴표 뒤 `git config --file "my cfg.ini" --get a.b`) · 0.4.0 부터 지나가는 꼴(치환이 없는 명령의 따옴표 값 안 `;` · `|` · 백슬래시로 가린 공백 경로 · 러너 인자 안의 가린 큰따옴표) · 여러 줄 따옴표 값(`git -c "x.y=1⏎" push` · `git tag -m "a⏎b" v9`)과 주석 · heredoc 의 홀 아포스트로피가 겹친 꼴 · 산술 `(( … # … ))` 안이나 `--%` 뒤처럼 셸이 주석으로 읽지 않는 `#` 를 비운 판이 지우는 꼴 · PowerShell here-string 닫는 줄의 `'@ | git <쓰기>` 와 주석 아포스트로피가 겹친 꼴(T-55 사실 20 ~ 23) · shlex 의 긴 따옴표 토큰 제곱 시간 · `source git push` 와, 위 PowerShell `git(…)` 도우미 줄 거부(T-55 사실 12)다.
  - 위 문단 밖에 0.4.1 이 고치지 않은 가드 한계가 여섯 더 있다(0.4.1 뒤 과제). 실제 명령 말뭉치(52,419 개)에서 여섯 다 도달이 0 이다. 앞의 넷은 오거부 쪽이고, 뒤의 둘은 git 쓰기를 놓치는 쪽이다.
    - 감싸는 명령 낱말로 시작하는 글 줄(T-55 사실 16): heredoc · here-string 의 글 줄이 감싸는 명령 낱말(`Start` · `conda` · `wsl` 등)로 시작하고 홀 따옴표가 있으면, 따옴표 안의 git 쓰기 글을 거부한다(`Start 'the git push now' once it's reviewed`). 그 줄 하나만 홀 따옴표를 가져 명령 전체의 짝이 깨진 꼴은 S10 부터 거부한다. 다른 줄의 홀 따옴표가 짝을 맞춘 꼴은 S12 부터 거부한다. 0.4.0 은 둘 다 허용했다.
    - 치환 몸을 비운 뒤의 글 줄(T-55 사실 19): 치환 몸을 자리로 비운 판은 홀 아포스트로피 · 구분자 · git 쓰기가 함께 든 글 줄을 거부한다(`- the guard reads "$(printf '"')"; git push stays the user's`). bash heredoc 으로 싼 꼴은 S12 부터 거부한다. PowerShell here-string 으로 싼 꼴은 0.4.0 도 거부했다.
    - 글 줄 안 붙여 쓴 괄호(V6): heredoc · here-string · 파이썬 글의 글 줄에서 낱말에 붙여 쓴 괄호 안의 git 쓰기 글을 거부한다(`태그는 사용자가 단다(git tag -a v0.4.1).`). S10 부터다. 괄호 앞을 띄운 꼴은 0.4.0 도 거부한다. git 낱말을 백틱으로 감싸면 지나간다.
    - PowerShell 한 줄 블록 주석(V6): 첫 낱말이 git 쓰기인 블록 주석(`<# git push #> Write-Host x`)을 거부한다. S10 부터다. 여러 줄 블록 주석 안의 git 줄은 0.4.0 도 거부한다. 거부 문구가 이름 대는 낱말이 주석 안에만 있으므로 주석을 고치면 지나간다.
    - 여러 줄 명령을 git 가드가 거부하면 문구가 원인(글 줄을 명령으로 읽음)과 대안을 함께 적는다(V6 · 사용자 결정 2026-12-13). 대안은 git 쓰기가 아닌 글을 Write 도구로 파일에 쓰는 것이다. 위 PowerShell `git(…)` 도우미 줄 거부(T-55 사실 12)도 같다. 그래서 여러 줄 명령의 오거부(사실 12 · 16 · 19 · 붙여 쓴 괄호)는 결과가 보통이다. 한 줄 블록 주석은 문구가 이름 대는 낱말로 대안을 찾는다.
    - PowerShell 따옴표 규칙(과제 T-54 ③): here-string 안의 백틱, 큰따옴표 안 `""`(따옴표 두 번 쓰기), 큰따옴표 안 `$( )` 의 따옴표 문맥을 따로 보지 않는다. 이 꼴만으로 생긴 놓침 · 오거부는 S12 가 잰 손 꼴 · 퍼즈 표본 · 실제 PowerShell 명령에서 0 이다. 다른 구멍(T-55 사실 1 · 4)과 겹칠 때만 git 쓰기가 지나갔고, 그 둘은 S12 가 닫았다.
    - `${…}` 안 큰따옴표 값(V6): `${…}` 기본값 안에 큰따옴표와 아포스트로피가 있고 명령 전체의 아포스트로피 수가 짝수면 git 쓰기가 지나간다(`echo "${NAME:-"it's unset"}"; git push origin main # don't`). 0.4.0 부터다. 수가 홀수면 위 문단의 셋째 자르기가 잡는다.
    - 뒤의 둘은 결과가 치명이고 도달이 드묾이라 🟡 다.
  - 일부러 짠 꼴로만 닿는 구멍은 고치지 않고 한계로 둔다. 결과는 치명이지만 도달이 비현실이라 ⚪ 다(스킬 `cld-severity` 4 절 · T-55 사실 17 · 18 · 20 · 23). 위 문단이 적은 것 밖의 넷이다.
    - 판정 시간: 폴백이 많은 긴 명령은 판정이 `39d9a0d` 의 1.4 ~ 1.8 배다(약 10만 자에서 0.9 ~ 3.8초). 마크다운 PowerShell here-string 꼴은 약 12만 자부터 훅 상한 10초를 넘겨 가드가 열린다(`39d9a0d` 는 약 14만 자부터). Windows 는 명령 줄 상한(32,767자) 때문에 그 길이를 돌리지 못한다.
    - bash 큰따옴표 안의 거짓 몸: `_spans` 는 큰따옴표 안에서도 `<(` · `@(` · `>(` 를 치환으로 연다. bash 에서는 그 자리가 글자다. 그래서 `echo "<("'x")"'; git push # '` 가 지나간다. 따옴표 heredoc 본문의 치환 사본과 여러 줄 따옴표 값(`git -c "x.y=1⏎" push`)이 겹친 꼴도 지나간다(bash · `39d9a0d` 부터 · 0.4.0 은 막았다).
    - 비운 판의 주석 지우기: `cmd //c` 와 Windows `npx -c` 의 값에서도 `#` 를 주석으로 보고 지운다. 진짜 주석을 지워 아포스트로피 짝이 바뀌면 여러 줄 따옴표 값의 쓰기를 놓친다. 치환 속 따옴표 꼬임과 홀 아포스트로피가 함께 있어야 닿는다.
    - 같은 기제의 나머지: 홀 CR 뒤의 여러 줄 값 · 자리 비우기 뒤의 heredoc 꼬임과 줄에 걸친 옵션 값 · bash 큰따옴표 안의 `"@("` · PowerShell `@'` 뒤의 공백이다.
  - 훅은 사건의 `cwd`(도구를 부를 때의 현재 폴더)에서 위로 설정을 찾고, 못 찾으면 `CLAUDE_PROJECT_DIR`(세션을 연 폴더)에서 다시 찾는다(0.4.1 · 훅 넷 모두). 그래서 현재 폴더가 저장소 밖이어도 `git -C <저장소> push` · `cd <저장소> && git push` 가 거부된다. 대가로 설정이 없는 다른 저장소에서 하는 git 쓰기도 세션 저장소의 설정으로 거부된다(닫히는 쪽). 현재 폴더가 설정이 있는 다른 저장소면 그 설정을 쓴다. 다만 그 설정이 연 커밋 · 푸시는 세션을 연 폴더의 설정이 아니면 열리지 않는다(0.6.0). 0.4.0 까지는 저장소 밖 현재 폴더에서 두 명령이 지나갔다. Windows 에서 설정 파일 경로가 260자를 넘어도 `\\?\` 접두로 찾는다(0.4.0 까지는 긴 경로가 꺼진 Windows 에서 설정을 못 찾아 가드가 꺼졌다). 하네스 사본 폴더가 200자를 넘으면 `cld.py` 가 `\\?\` 접두 경로로 모듈을 읽는다. 0.4.0 까지는 저장소 경로가 228 ~ 239자면 모듈을 못 읽어 훅이 exit 1 로 끝났고, 가드가 열렸다(240자부터는 python 이 스크립트를 못 열어 exit 2 로 막는다). 장치 경로(`\\.\C:\…`)로 부르는 꼴은 덮지 않는다.
- git worktree 를 만드는 도구도 거부한다(0.4.1 · PreToolUse 매처 `Bash|PowerShell|EnterWorktree|Agent`). `EnterWorktree` 와, `isolation` 이 `worktree` · `remote` 인 Agent 호출이다(remote 는 원격 환경을 못 쓰면 worktree 로 떨어진다). 격리가 아닌 Agent 호출은 설정을 읽기 전에 끝난다. 거부 사유는 `cld.py tree` 사본을 안내한다. 도구 호출만 본다. 하위 에이전트 정의 파일의 `isolation: worktree`, 워크플로의 `agent({isolation: 'worktree'})`(Agent 도구를 거치지 않는다), `claude --worktree`, 백그라운드 세션의 worktree 격리는 훅 입력에 드러나지 않아 지나간다(Claude Code 2.1.233 확인). 규칙(`cld-git.md`)이 이것들을 막는다.
- `.cld/config.toml` 이 깨지면 하네스 명령은 멈추고(exit 2), git 가드는 기본 규칙(`git_write = true` · 커밋과 푸시를 열지 않음 · `extra_deny` 없음)으로 돈다. 세션 시작 훅이 그 오류를 모델 문맥과 사용자 화면(systemMessage)에 알린다. 세션 도중 깨지거나 `cd` 로 들어간 저장소의 설정이 깨졌으면 멈출 때 훅이 세션마다 한 번 사용자 화면에 알린다(0.4.1 · 0.4.0 까지는 모델 문맥뿐이었다). UTF-8 이 아닌 파일(Windows PowerShell 5.1 의 `Set-Content` · `Out-File` 기본값) · BOM 이 붙은 UTF-8(5.1 의 `-Encoding UTF8`)과 `git_write` 의 참 · 거짓이 아닌 값(`""` · `0`) · 목록 키의 문자열 · 꼴이 틀린 게이트 칸도 깨진 설정이다. 게이트의 `expect` 도 0.3.1 부터 읽을 때 꼴을 본다(문자열이 아닌 값(목록 · 수 등) · 틀린 정규식은 설정 오류). 0.3.0 까지는 목록 `expect` 가 글자 클래스 정규식이 되어 그 글자(빈칸 · 따옴표 등) 하나만 있어도 통과했고, 틀린 정규식은 트레이스백(exit 1)이었다. 깨진 설정에서는 `extra_deny` 가 돌지 않는다.
- 문서 셋이 여럿이면 세션 시작 훅은 활성 셋을 모두 보이고 4,000자에서 자른다. 잘리면 뒤쪽 셋이 빠진다. 검증 장부 줄과 꼬리 안내는 남긴다. 멈출 때 훅은 활성 셋의 인수인계 가운데 하나라도 바뀌었으면 알리지 않는다. 추적 중인 인수인계는 git status 목록으로 본다. 추적하지 않는 인수인계(`.gitignore` 된 것 · 아직 add 하지 않은 것)와 저장소 밖 인수인계는 mtime 으로 본다(바뀐 코드 파일 가운데 가장 이른 mtime 보다 뒤면 고쳤다). 그래서 인수인계를 코드보다 먼저 고친 세션과 코드를 지우기만 한 세션에도 알린다. 0.4.0 은 무시된 인수인계를 고쳐도 알렸고, add 하지 않은 인수인계는 고치지 않아도 알리지 않았다. 설정 루트가 git 최상위의 하위 폴더면 바뀐 파일은 설정 루트 기준이고 그 밖의 파일은 뺀다(0.4.1 · 0.4.0 은 최상위 기준이라 `code_paths` 에 맞지 않아 알리지 않았다). `core.ignorecase` 면 그 폴더의 디스크 대소문자가 색인과 달라도 맞춘다(`verify scope` 도 같다 · S10 검토). `gates --changed` · `gates plan` 도 0.4.1 부터 같다(T-53). 다만 `--tree` · `--overlay` · `cld.py tree` 는 그 폴더의 디스크 대소문자가 색인과 다르면 `git archive` 가 빈 트리를 내어 exit 2 다(«not a gzip file» · 원인을 가리키지 않는다).
- 하네스는 GitHub 에 접속하지 않는다. `status` 의 «이슈 접수» 줄은 설정 값만 보이고 열린 이슈 수를 모른다. git 가드는 `gh` 명령 가운데 머지만 거부한다(0.6.0 · «브랜치 쓰기»). `gh pr merge` 는 푸시 없이 기본 브랜치를 바꾼다. 더 막으려면 `[guard] extra_deny` 에 정규식을 적는다.
- `.agents/skills` 와 `.claude/skills` 가 폴더 링크(정션 · 심볼릭 링크)로 같은 곳이면 `init --upgrade-copies` 와 `install.py --codex --force` 가 스킬 본문을 안내 글로 덮는다(0.5.0 · 과제 T-67). `doctor` 는 원인을 알리지 않고 같은 명령을 다시 권한다. 올리기 전에 링크를 끊는다. 이미 덮였으면 링크를 끊고 `--upgrade-copies` 를 다시 돈다.
- `status` 는 git 출력을 임시 파일로 받는다. 쓸 수 있는 임시 폴더가 없으면 «No usable temporary directory» 로 끝나고 상태를 내지 않는다(과제 T-68). Codex 의 읽기 전용 샌드박스가 그렇다. 그때는 마스터 플랜의 Phase 표와 인수인계 맨 위 항목을 직접 읽는다.
- 훅은 `python` 을 부른다. PATH 에 Python 3.11+ 가 없으면 가드가 열린다. 훅 셸마다 보이는 것이 다르다. Git Bash 는 exit 127(막지 않는 오류 · 오류 표시)이다. PowerShell 은 PreToolUse 꼬리(`; exit $LASTEXITCODE`) 때문에 exit 0 이 되어 오류 표시도 없다(받아들인 한계 · 사용자 결정 2026-12-11). PowerShell 7.7 과 Windows PowerShell 5.1 이 같다(S10 실측). 세션 시작 · 멈춤 훅은 두 셸 모두 막지 않는 오류로 보인다. Windows 에서 훅은 Git Bash 가 있으면 Git Bash 로, 없으면 PowerShell 로 돈다. Claude Code 는 Git Bash 를 PATH 가 아니라 정한 자리(`CLAUDE_CODE_GIT_BASH_PATH` · `C:\Program Files\Git\bin\bash.exe` · `(x86)` · PATH 의 git 기준 `..\..\bin\bash.exe`)에서 찾고, PowerShell 은 pwsh 7 을 먼저 찾는다(Claude Code 2.1.229 ~ 2.1.233 에서 확인).
- 복사 설치에서 하네스 사본(`.cld/harness`)이 없으면 PreToolUse 훅은 두 셸 모두 exit 2(막는 오류)다(0.4.1). 셸 도구 · worktree 도구와 모든 Agent 호출(격리하지 않은 것도)이 막히고, 사유(파일을 못 연다)가 보인다. 격리하지 않은 Agent 호출을 일찍 끝내는 판정은 하네스가 열려야 돌기 때문이다. 0.4.0 까지 PowerShell 훅 셸은 그 exit 2 를 1(막지 않는 오류)로 바꿔 가드가 조용히 열렸다. PreToolUse 명령의 꼬리가 exit 코드를 그대로 전한다. 세션 시작 · 멈춤 훅에는 꼬리가 없다(막지 않는 오류로 보인다). `doctor` 의 하네스 판 행이 사본 없음을 알린다.
- 훅 명령의 경로는 중괄호 꼴(`${CLAUDE_PLUGIN_ROOT}` · `${CLAUDE_PROJECT_DIR}`)이다. Claude Code 는 PowerShell 훅에서 이 꼴을 `${env:…}` 로 바꿔 준다. 0.2.2 까지의 복사 설치는 맨 `$CLAUDE_PROJECT_DIR` 을 썼다. PowerShell 은 맨 꼴을 빈 값으로 읽는다. 그래서 Git Bash 가 없는 Windows 에서는 SessionStart · PreToolUse · Stop 훅이 막지 않는 오류로 조용히 실패하고 가드가 열렸다(0.1.0 부터 · V2 🔴). `--upgrade-copies` 나 `scripts/install.py` 를 다시 돌면 cld 훅 명령을 중괄호 꼴로 고친다. 0.4.1 부터는 PreToolUse 명령 끝에 꼬리 `; exit $LASTEXITCODE` 를 붙이고, 갱신이 맨 꼴과 꼬리를 함께 고친다. 맨 꼴에 꼬리만 붙으면 PowerShell 에서 모든 셸 도구가 막힌다. `doctor` 의 훅 행은 맨 꼴 · 꼬리 없는 cld 명령을 옛 꼴로 알린다.
- 복사 설치의 훅은 저장소 최상위에서 연 세션에만 실린다. Claude Code(2.1.233 확인)는 프로젝트 설정을 현재 폴더의 `.claude/` 에서만 읽고 위로 올라가지 않는다. 그래서 하위 폴더(예: `src`)에서 연 세션에는 cld 훅이 없다. git 가드 · 세션 시작 문맥 · 멈춤 알림이 모두 없고, 없다는 알림도 없다.
- POSIX(macOS · Linux) 실행은 시험하지 않았다. 대소문자를 가리는 파일 시스템은 Windows 의 폴더 단위 설정으로 시험 스위트만 돌렸다(V2).
- PreCompact 훅이 exit 2 를 내면 Claude Code 는 압축을 막는다. 0.2.x 하네스는 `hook pre-compact` 를 모르는 인자로 보고 exit 2 다(`--upgrade-copies` 만 돌린 복사 설치 · 하네스를 0.2.x 로 되돌린 경우). 그래서 PreCompact 훅 명령만 끝에 `; exit 0` 을 붙여 늘 exit 0 이다(bash · sh · PowerShell 모두 · `|| true` 는 Windows PowerShell 5.1 에서 구문 오류다). 그 경우 지시는 나오지 않는다. 하네스를 함께 올린다.
- `--changed` 의 선택은 `watches` 가 맞게 달렸다는 가정에 기댄다. `watches` 가 빠뜨린 의존(공용 모듈 · 설정 · 게이트가 읽는 문서)이 바뀌면 그 게이트는 돌지 않는다. 디벨롭 게이트가 놓친 것은 출하 직전 검증의 전부 돈 실행이 잡는다. `ship check` 5 의 짝은 장부 head 와 HEAD 의 코드 내용이 같을 때만 받는다. 그래서 짝이 놓칠 수 있는 것은 장부 head 뒤의 코드 밖 변경이다. 게이트 정의(`.cld/config.toml`) 변경은 0.4.1 부터 지문(`gates_digest`)이 잡는다. 장부 head 의 증거가 옛 정의로 돌았으면 짝은 ✗ 다. 그때는 HEAD 에서 전부 돈 실행 하나를 준다. 설정을 추적하지 않는 저장소는 지문을 지금 작업 트리의 설정과만 대 본다(ℹ). 게이트를 돈 설정과 점검하는 설정이 같으면, 그 설정이 저장소의 실제 게이트인지는 가려내지 못한다(T-25).
- 하위 모듈의 커밋이 바뀐 것을 작업 트리 지문 · `check` 5 · `ship check` 4 가 보지 못하는 설정이 있다. `.gitmodules` 의 `ignore = all` 과 git 설정 `diff.ignoreSubmodules = all` 이다(과제 T-73). `gates run --changed` 도 하위 모듈을 보는 게이트를 고르지 않는다. 그런 저장소에서 하위 모듈을 올렸으면, 올린 뒤에 게이트를 `--changed` 없이 돈다. 올린 커밋은 `git diff --ignore-submodules=none <앞 커밋> HEAD` 로 본다. 보통의 `git diff` 에는 나오지 않는다.
- `gates run --out` 은 저장소 밖에 둔다. 안에 두면 로그가 작업 트리를 더럽혀 다음 실행의 `dirty` 가 참이 된다. `--tree` 의 `needs_git` 게이트는 저장소의 `.git`(인덱스 · ref)을 함께 쓴다. 그런 게이트는 git 을 읽기만 한다(`rev-parse` · `log` · `describe`). 그 게이트가 읽는 `HEAD` 는 `--tree <rev>` 의 `<rev>` 가 아니라 저장소 HEAD 다. 시험한 커밋은 환경 변수 `CLD_TREE_REV`(풀린 커밋 해시)로 읽는다. 게이트 `cmd` 는 셸을 거치지 않으므로 이 변수는 스크립트나 셸 안에서 읽는다(예: 스크립트의 `os.environ["CLD_TREE_REV"]` · `["bash", "-c", "git show $CLD_TREE_REV:<경로>"]`). `<rev>` 가 HEAD 가 아니고 고른 게이트에 `needs_git` 이 있으면 돌기 전에 ⚠ 를 낸다. `--overlay` 의 `CLD_TREE_REV` 는 덧씌우기 전 HEAD 커밋이다. git 으로 읽는 내용에는 작업 트리 변경이 없으므로, 고른 게이트에 `needs_git` 이 있으면 이때도 ⚠ 를 낸다. ⚠ 는 `summary.json` 에 남지 않는다. `--overlay` 는 참조 없는 git 객체를 `.git/objects` 에 남긴다(gc 가 치운다). 저장소의 인덱스와 작업 트리는 건드리지 않는다. 설정 루트가 git 최상위의 하위 폴더면 `needs_git` 의 `GIT_WORK_TREE`(그 폴더만 푼 트리)가 저장소 최상위와 맞지 않는다. 그런 저장소의 `needs_git` 게이트는 `git rev-parse $CLD_TREE_REV` 처럼 작업 트리를 보지 않는 명령만 쓴다.
- 하네스는 문서 형식의 약속에 기댄다. 형식을 바꾸면 `templates/` 와 `harness/cldlib/` 의 읽는 곳(`mdtext.py` · `handover.py` · `status.py` 의 일정 · 대기 표 · `ledger.py` · `checks.py` 의 절 찾기)을 함께 고친다.
- 스킬 · 규칙은 한국어다.

## 라이선스

MIT — `LICENSE`.

### 출처 표기

스킬 `cld-analyze` 의 절차 · 측정 규칙 · 재발 분석 · 실행자 브리프는 아래 원천의 골격을 한국어로 다시 쓴 것이다. 문장을 옮기지 않았고 도메인 낱말을 뺐다. 주력 원천은 이 도구를 처음 쓴 제품 저장소(ETALS)의 측정 방법론 문서와 분석 리포트다.

| 원천 | 라이선스 | 저작권 | 가져온 것 |
|---|---|---|---|
| [K-Dense scientific-agent-skills](https://github.com/K-Dense-AI/scientific-agent-skills/tree/13385c7c4db02fdcc84a020752c07cce91ef780e/skills) | MIT | Copyright (c) 2025 K-Dense Inc. | 가설 · 실험 설계 · 통계 · 불확도 보고의 골격. 그 안의 arbor 스킬(Jin et al. 2026 의 HTR 방법)에서 실행자 계약과 선택 · 확인 데이터 분리 |
| [obra/superpowers](https://github.com/obra/superpowers/tree/22f0b463e7a5e579904dd6211a520321035526f7/skills) | MIT | Copyright (c) 2025 Jesse Vincent | 체계적 디버깅 · 원인 거슬러 오르기 · 병렬 위임이 맞지 않는 조건 |
| [LichAmnesia/lich-skills debug-hypothesis](https://github.com/LichAmnesia/lich-skills/blob/77d374ef417cb37ac0dcf54902904b41db35d92e/skills/debug-hypothesis/SKILL.md) | MIT | Copyright (c) 2026 Shen Huang (LichAmnesia) | 가설마다 찬반 근거 · 판별 시험 · 기록 |
| [anthropics/claude-cookbooks research_lead_agent](https://github.com/anthropics/claude-cookbooks/blob/66ab04adc6725c887aa1bafe5cd1fc75e98a47e4/patterns/agents/prompts/research_lead_agent.md) | MIT | Copyright (c) 2023 Anthropic | 하위 에이전트 브리프의 요소 |
| anthropics/claude-plugins-official 의 claude-for-manufacturing | Apache-2.0 | 저작권 줄 없음(작성자 Anthropic) | 재발 판정 넷 · 못 버틴 고침의 두 갈래(원인이 틀림 · 고침이 들어가지 않음) · 시각 맞추기 · 사건 창 밖 데이터를 근거로 쓰지 않기 · 원인 사슬 고리마다의 근거 · 점검 세 상태 · 후보마다 확인 시험과 기각 시험 · 가장 싼 판별 시험 · 고침마다 끊는 고리 · 계산 출력 인용. 생각만 다시 썼다 |

MIT 원천의 저작권 고지와 허락 고지 전문은 각 원천 저장소의 라이선스 파일에 있다. CC BY-NC-SA 4.0 인 원천(scientific-agent-skills 의 what-if-oracle)은 쓰지 않았다.

## 개발

```
python -m unittest discover -s tests -v      # 하네스 시험
claude plugin validate .                     # 마켓플레이스 매니페스트
claude plugin validate .claude-plugin/plugin.json
```

구조: `.claude-plugin/`(매니페스트) · `skills/` · `agents/` · `hooks/` · `rules/`(init 이 복사) · `templates/`(init 이 복사 · `AGENTS-cld.md` 는 `install.py --codex`) · `harness/`(`cld.py` + `cldlib/`) · `scripts/install.py` · `tests/`.

판은 다섯 곳에 적는다: `VERSION` · `CHANGELOG.md` 의 첫 판 절 · `.claude-plugin/plugin.json` · `.claude-plugin/marketplace.json` 의 `version` · `harness/cldlib/__init__.py` 의 `__version__`. 판을 끊을 때 다섯 곳을 함께 올린다(시험 `test_version_five_places_agree` 가 대 본다). `[Unreleased]` 의 글은 `## [<판>] - <날짜>` 절로 옮기고 빈 `## [Unreleased]` 를 위에 남긴다. 출하 직전 검증은 마켓플레이스 설치본을 본다(스킬 `cld-verify` «배포 경로 설치본»). 판마다 `git archive <head>` 로 푼 트리와 `--plugin-dir` 로 준 트리를 `diff -r --strip-trailing-cr -x __pycache__ -x .git -x .cld -x .claude` 로 대 본다. `.cld/` · `.claude/` 는 이 저장소의 자기 적용 폴더이고 `.gitignore` 에 있다. `git diff --stat v<직전 판>..<head> -- hooks/hooks.json` 이 비지 않은 판에서만 실제로 설치한다. 임시 프로젝트에서 `claude plugin marketplace add <깨끗한 트리>` 와 `claude plugin install closed-loop-dev@<마켓플레이스 이름> --scope local` 을 돈다(사용자 허락). 태그는 출하 직전 독립 검증을 통과한 뒤 사용자가 단다.
