# 변경 이력 (Changelog)

형식은 [Keep a Changelog](https://keepachangelog.com/ko/1.1.0/)를 기반으로 한다.

## [Unreleased]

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
