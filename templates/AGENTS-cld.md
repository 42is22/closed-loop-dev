<!-- cld:agents-begin · 이 표식 사이는 closed-loop-dev 가 고친다. 저장소 고유 내용은 표식 밖에 적는다 -->
## cld 스킬 (모든 에이전트 공통)

cld 는 이 저장소가 쓰는 폐루프 개발 도구 closed-loop-dev 의 줄임말이다. 세션 사이의 기억을 문서 셋(마스터 플랜 · 세션 프롬프트 · 인수인계)에 둔다. 스킬 본문은 `.claude/skills/cld-*/SKILL.md` 하나다. `.agents/skills/cld-*` 는 본문을 가리키는 안내 파일이다.

| 상황 | 스킬 |
|---|---|
| 세션 프롬프트(`cld-head` 블록)나 작업 배정 없이 연 세션 · 진행이나 일정을 묻는 요청 | `cld-master` |
| 계획을 세우거나 Phase 를 나누는 일 | `cld-plan` |
| 다음 세션의 프롬프트 만들기 | `cld-prompt` |
| 돌아온 결과와 사용자 결정을 문서에 반영하기 | `cld-close` |
| GitHub 이슈를 읽고 거르기 | `cld-issue` |
| 세션 프롬프트로 시작한 디벨롭(구현) 세션 | `cld-implement` |
| 머지 충돌 풀기 · 머지 결과 점검 | `cld-merge` |
| 분석 프롬프트(`A<번호>` 절)로 시작한 세션 | `cld-analyze` |
| 독립 검증 · 출하 전 검증 | `cld-verify` |
| 인수인계 쓰기 · 검사 | `cld-handover` |
| 발견의 등급(🔴 · 🟡 · ⚪) 정하기 | `cld-severity` |
| 다른 저장소에 이 틀을 새로 깔기(사용자가 요청할 때만) | `cld-init` |

작업 배정은 다른 에이전트나 도구가 준 지시다. 배정으로 시작한 세션은 마스터 세션이 아니다. 배정받은 범위만 하고 결과를 배정한 쪽에 돌려준다.

Claude Code 는 규칙과 훅을 자동으로 받는다. 다른 에이전트는 아래를 직접 한다.

- 시작할 때 `python .cld/harness/cld.py status` 로 상태를 본다. 이어서 `.claude/rules/cld-*.md` 를 읽는다.
- 스킬 · 규칙 · 문서는 BOM 없는 UTF-8 이다. Windows PowerShell 5.1 의 `Get-Content` 는 그냥 읽으면 한글이 깨진다. `Get-Content -Encoding UTF8` 로 읽는다.
- cld 의 git 가드 훅은 Claude Code 용이다. 훅이 막아 주지 않는다고 보고, 규칙이 금지한 git 명령은 스스로 실행하지 않는다. 요청받지 않은 커밋도 하지 않는다. 누가 커밋하고 푸시하는지는 규칙 `cld-git` 이 정한다.
- 스킬이 부르는 서브에이전트 `cld-reviewer` · `cld-refuter` 의 지시문은 `.claude/agents/` 에 있다. 같은 이름의 서브에이전트가 없으면 그 파일을 읽어 지시문으로 쓴다.
- 스킬에 나오는 Claude Code 도구 이름은 자기 도구의 같은 기능으로 바꿔 읽는다. 같은 기능이 없으면 그 단계를 하지 못했다고 적는다.

본문 · 안내 파일 · 이 절은 closed-loop-dev 클론의 `harness/cld.py init --target <저장소> --upgrade-copies` 가 그 판의 원본으로 맞춘다. 이 저장소에서 고친 스킬 본문도 원본으로 바뀐다. 옛 글은 `.cldbak` 에 남으므로 고친 것은 그 뒤에 다시 합친다.
<!-- cld:agents-end -->
