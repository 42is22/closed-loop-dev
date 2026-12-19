# -*- coding: utf-8 -*-
"""Claude Code 훅 진입점 — stdin 으로 사건 JSON 을 받고 stdout 으로 JSON 을 낸다.

    session-start : 설정이 있으면 활성 문서 셋마다 폐루프 상태를 추가 문맥으로 넣는다(``CONTEXT_MAX`` 자 안쪽).
                    설정을 못 읽으면 그 오류를 넣고 사용자 화면(systemMessage)에도 띄운다(T-40 ③).
    pre-bash      : Bash · PowerShell 도구에서 에이전트의 git 쓰기(commit · push · tag 만들기 · reset …)를 거부한다
                    (설정 guard.git_write). gh 로 하는 머지도 거부한다. 설정이 연 커밋 · 푸시(allow_commit · push_branches)는
                    ``gitallow`` 가 명령 전체를 다시 읽어 통과시킨다(0.6.0). EnterWorktree 도구와 isolation 이 worktree · remote 인 Agent 호출도
                    거부한다(T-47). 설정이 깨졌으면 기본 규칙(git_write=true · 커밋 · 푸시 닫힘 · extra_deny 없음)으로 돈다.
    stop          : 코드가 바뀌었는데 활성 셋의 인수인계가 하나도 안 바뀌었으면 사용자에게 알린다(막지 않는다).
                    추적 중인 인수인계는 git status 로, 추적하지 않거나 저장소 밖인 인수인계는 mtime 으로 본다
                    (바뀐 코드 파일 가운데 가장 이른 mtime 보다 뒤면 고쳤다). 설정을 못 읽으면 세션마다 한 번 알린다.

    pre-compact   : 설정이 있으면 압축 요약에 남길 것(``COMPACT_INSTRUCTIONS``)을 stdout 글로 낸다.
                    Claude Code 는 PreCompact 훅의 stdout 을 압축 요약의 지시로 쓴다(exit 0 · 10,000자 안).

🔴 git 가드는 실수 방지 가드레일이지 보안 경계가 아니다. 명령 문자열을 토큰으로 볼 뿐이다.
``bash -c`` · ``pwsh -Command``(약어 · 위치 인자 포함) · ``cmd /c`` · ``Invoke-Expression`` 의 인자와
``$(…)`` · ``@(…)`` · 백틱 치환의 안은 명령으로 다시 보지만, 명령 글을 데이터로 넘기는 꼴(``python -c …`` · 스크립트 파일 ·
``-EncodedCommand`` · 변수 · 표준 입력 · ``[scriptblock]::Create``)과 셸 이스케이프로 꾸민 낱말(PowerShell 백틱 · cmd 캐럿)은
지나간다(README «보지 않는 것»). 규칙(.claude/rules/cld-git.md)이 우선이다.
사건 cwd 와 ``CLAUDE_PROJECT_DIR`` 어디에서도 설정 파일을 못 찾으면 네 훅 모두 아무것도 하지 않는다(exit 0 · 출력 없음).
"""
from __future__ import annotations

import bisect
import itertools
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from typing import Literal, Optional

from . import config as cfgmod
from . import gitallow
from . import status as statusmod

# 에이전트가 하지 않는 git 하위 명령(작업 트리 · 이력 · 원격을 바꾼다)
GIT_WRITE = {"commit", "push", "reset", "clean", "checkout", "restore", "stash", "rebase", "merge", "cherry-pick",
             "switch", "revert", "am", "apply", "pull", "worktree", "filter-branch", "gc", "prune", "update-ref"}
GIT_GLOBAL_OPT_WITH_ARG = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--exec-path", "--config-env", "--attr-source"}
SEPARATORS = {"&&", "||", ";", "|", "&", "\n"}
# shlex 앞에서 구분자를 띄운다. 홀 & 도 띄운다(bash 배경 · cmd 구분자 — «sleep 0&git push» · «git config edit&» · T-22 ③).
# &> · >& · |& 의 & 는 리다이렉션 · 파이프의 일부라 띄우지 않는다
# >| 의 | 는 리다이렉션(덮어쓰기)이라 파이프로 자르지 않는다
SPACE_RE = re.compile(r"(&&|\|\||;|(?<!>)\||\n|(?<![&<>|])&(?![&>]))")
# 닫는 괄호 · 리다이렉션이 붙은 빈 따옴표 인자(«(git config k '')» · «git config k ''>/dev/null»). shlex 가 «'')» 를 «)» 하나로
# 읽어 빈 인자가 사라지므로 띄운다(T-22 ①)
EMPTY_CLOSE_RE = re.compile(r"(?<![^\s(;|&])(''|\"\")(?=[)}]+(?:[\s<>;|&]|$)|\d*[<>])")
# bash 의 ANSI-C 따옴표 $'…' · 로캘 따옴표 $"…"(T-22 ⑤ — «$'git' push»). 이스케이프를 풀어 보통 따옴표 글로 바꾼 판도 본다
ANSI_C_RE = re.compile(r"(?<!\\)\$'((?:[^'\\]|\\.)*)'", re.S)
ANSI_C_ESC_RE = re.compile(r"\\(x[0-9A-Fa-f]{1,2}|u[0-9A-Fa-f]{1,4}|U[0-9A-Fa-f]{1,8}|[0-7]{1,3}|.)", re.S)
ANSI_C_SIMPLE = {"n": "\n", "t": "\t", "r": "\r", "a": "\a", "b": "\b", "e": "\x1b", "E": "\x1b", "f": "\f", "v": "\v"}
LOCALE_Q_RE = re.compile(r"(?<!\\)\$(?=\")")
# 이 글자가 나온 줄 뒤로는 줄 머리 # 를 주석으로 단정하지 않는다(_mask_comments). 따옴표(굽은 것 포함) · 백틱 · \ · heredoc ·
# here-string · ${ · 산술 (( · $[ · [[ · PowerShell 블록 주석
COMMENT_UNSURE_RE = re.compile(r"['\"`\\‘’‚‛“”„]|<<|@['\"]|\$\{|\(\(|\$\[|\[\[|<#|#>")
# 토큰 앞에 붙으면 떼어 구분자로 본다($( · @( · <( · >( 를 ( 보다 먼저 본다). & 는 PowerShell 호출 연산자(&git · &{ … })다.
# 셸 낱말의 인자는 뗀 토큰이 아니라 shlex 가 자른 날 토큰으로 모은다(_scan) — 따옴표 인자 "& { git push }" 가 잘리지 않게
OPENERS = ("$(", "@(", "<(", ">(", "&", "(", "{")
CLOSERS = (")", "}")                 # 토큰 끝에 붙으면 떼어 구분자로 본다
BREAKS = SEPARATORS | set(OPENERS) | set(CLOSERS)
HEAD_PREFIX = ("sudo", "env", "command", "exec", "time")
# -c 뒤 글을 명령으로 도는 셸(S10 재검토 — zsh · dash · ksh 도 bash 처럼 본다)
BASH_LIKE = {"bash", "sh", "zsh", "dash", "ksh", "mksh", "ash", "yash", "fish", "csh", "tcsh"}
# 인자 글을 sh -c 로 도는 명령(watch 'git push' · su -c · script -qc · flock f -c · runuser -c). 매개변수가 아닌 인자마다 후보다.
# npx(와 npm exec · npm x)는 -c · --call 값을 셸로 돈다(S10 셋째 반증 — Windows 는 cmd, 그 밖은 sh 라 셸을 모름으로 본다)
STRING_RUNNERS = {"watch", "script", "su", "runuser", "flock", "npx"}
SHELL_WORDS = BASH_LIKE | STRING_RUNNERS | {"pwsh", "powershell", "cmd", "invoke-expression", "iex", "eval"}   # 인자를 명령으로 다시 본다
# 셸 낱말이 부르는 셸의 종류. "bash" 는 \ 가 이스케이프다. "ps"(PowerShell · cmd)는 \ 가 글자다. ""(모름)는 둘 다로 본다
SHELL_KIND = {**{s: "bash" for s in BASH_LIKE | STRING_RUNNERS | {"eval"}},
              "pwsh": "ps", "powershell": "ps", "invoke-expression": "ps", "iex": "ps", "cmd": "ps", "npx": ""}
# T-05: 머리 자리에서 건너뛰는 앞말 — 셸 키워드(bash 의 if · then · do · !)와 감싸는 명령(인자로 명령을 돌린다).
# . · return · throw · exit 는 PowerShell(점 원천 호출 · 값을 내는 문), call 은 cmd, coproc 는 bash 다(S10). 셸 키워드는
# PowerShell · cmd 로 읽을 때 대소문자를 가리지 않고, bash 로 읽을 때와 줄마다 판에서는 가린다(S10 셋째 반증 — heredoc 본문의
# «If git tag fails» 를 bash 가 돌리지 않는데 거부했다). 감싸는 명령은 실행 파일 이름이라 늘 접는다(_exe · S12)
KEYWORDS = {"if", "then", "do", "else", "elif", "while", "until", "!", ".", "return", "throw", "call", "exit", "coproc"}
# noglob · nocorrect · repeat 는 zsh 의 앞말이다(macOS 의 Bash 도구는 $SHELL 이 zsh 면 zsh 로 돈다 · S10). zsh 의 «-» 는 넣지
# 않는다 — 마크다운 글머리(«- git tag … 는 사용자가 단다»)와 가를 수 없다(S10 셋째 반증 · README «보지 않는 것»).
# winpty 부터는 S10 재검토가 찾은 감싸는 명령이다(start 는 cmd 의 start 와 PowerShell 의 Start-Process 별칭 · saps 도 별칭)
WRAPPERS = {"sudo", "doas", "env", "command", "exec", "time", "nohup", "timeout", "xargs", "nice", "ionice", "stdbuf", "builtin",
            "noglob", "nocorrect", "repeat", "winpty", "wsl", "setsid", "start", "strace", "caffeinate", "chronic", "unbuffer",
            "torsocks", "proxychains", "proxychains4", "systemd-run", "uv", "conda", "busybox", "start-process", "saps"}
# 여러 줄 명령을 줄마다 다시 볼 때(_reason_in 의 strict)도 위 앞말 · 감싸는 명령 · 셸 낱말을 모두 본다(T-55 사실 1 · S12). 줄마다 판은
# 주석 속 따옴표가 짝을 이뤄 줄을 묶는 꼴을 보려는 것이다. 다만 줄마다 판은 PowerShell 로 읽어도 위 KEYWORDS 의 대소문자를 접지
# 않고(«Then git push …» · «If git tag …» 같은 글 줄) 위치 인자 후보 상한을 거부로 보지 않는다(파이썬 글 «… 'watch', h.get('watch') …»).
# 감싸는 명령 · 셸 낱말은 실행 파일 이름이라 늘 대소문자를 접는다(_exe) — «Start git push …» 글 줄은 거부한다(S12 검토 · README).
# S10 이 0.4.0 낱말로 줄였던 까닭(heredoc · here-string 글의 오거부)은 KEYWORDS 접기와 «-» 글머리였다
CMD_GLUED_RE = re.compile(r"(?i)((?:.*\\)?cmd(?:\.exe)?)(/.+)", re.S)   # cmd 는 이름 뒤 / 에서 스위치를 읽는다(cmd/c git push)
# 어디에 있든 다음 토큰이 명령 머리다(PowerShell 대입 · 복합 대입 · find -exec)
AFTER_ANY = {"=", "+=", "-=", "*=", "/=", "%=", "??=", "-exec", "-execdir", "-ok", "-okdir"}
ASSIGN_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=")       # bash 의 앞 대입(GIT_EDITOR=true git …)
PS_ASSIGN_RE = re.compile(r"(\$[\w:]+)((?:[-+*/%]|\?\?)?=)(.*)", re.S)   # PowerShell 의 붙여 쓴 대입($x=git · $x+=git …)
# PowerShell 의 그 밖의 대입 앞말(${x}=git · $x.y=git · $a,$b=git · @{a=git …} · $x =git). 뒤가 git · 셸 낱말일 때만 가른다(_tokenize)
PS_EQ_RE = re.compile(r"(.*)((?:[-+*/%]|\?\?)?=)(.+)", re.S)
# 낱말의 일부인 묶음 — _space_groups 가 띄우지 않는다(안의 명령은 치환으로 다시 본다)
WORD_GROUPS = {"$(": ")", "@(": ")", "<(": ")", ">(": ")", "${": "}"}
# PowerShell 블록 주석은 지운 판도 본다(«<#x#>git push» · «git <#x#>push» — PowerShell 은 주석을 공백으로 읽는다 · S10).
# 정규식(<#.*?#>)이 아니라 find 로 짝을 잇는다 — 닫히지 않은 <# 가 거듭되면 정규식은 길이의 제곱으로 돈다(S10 재검토)
PS_COMMENT_AFTER = " \t\r\n;|({"     # 이 글자 뒤(또는 글 머리)의 <# 만 블록 주석이다. 낱말 중간의 <# 는 글자다(a<#$(git push)#>)
# bash 의 중괄호 펼침(git {push,origin} · git pu{sh,}) — 하위 명령 자리에 있으면 셸이 하위 명령을 만든다. 안쪽 묶음만 찾고
# , · .. 는 글자로 본다(길이에 비례 · S10 재검토 — «\{[^{}]*(?:,|\.\.)[^{}]*\}» 는 닫히지 않은 { 뒤에서 제곱이었다)
BRACE_GROUP_RE = re.compile(r"\{([^{}]*)\}")
PS_COLON_ARG_RE = re.compile(r"(-[A-Za-z]+):(.*)", re.S)   # PowerShell 의 «-이름:값» 매개변수(iex -Command:'git push')
SUBST_ARG = "\0치환"         # git 하위 명령 뒤 인자 자리의 치환 · 괄호(값을 모른다 — _git_reason)
LITERAL = "\x01"             # 글자로 읽을 토큰의 머리 표식(따옴표 안 연산자 · 닫는 괄호에 붙은 나머지 — _tokenize · S10 재검토)
QUOTE_NEEDED_RE = re.compile(r"[\s(){}'\"`;&|<>]")      # _join 이 큰따옴표로 감싼 판도 내는 인자
PS_DQ = "\x02"               # PowerShell 의 `" (글자 따옴표) 자리표시 — _tokenize 가 shlex 앞에서 바꾸고 날 토큰에서 되돌린다
PS_SQ = "\x03"               # PowerShell 의 `' (글자 작은따옴표) 자리표시 — PS_DQ 와 같다(S10 셋째 반증)
# PowerShell 은 굽은 따옴표를 곧은 따옴표와 같게 읽는다(‘ ’ ‚ ‛ 는 ' · “ ” „ 는 "). 한 글자를 한 글자로 바꿔 자리가 그대로다
PS_CURLY = str.maketrans({"‘": "'", "’": "'", "‚": "'", "‛": "'", "“": '"', "”": '"', "„": '"'})
# shlex 가 따옴표를 닫지 못할 때(줄 안 주석의 don't)의 폴백 토큰 — 짝이 맞는 따옴표는 한 토큰으로 둔다(공백 있는 경로 ·
# T-55 사실 5 · 6). 짝 안에 구분자(; & | 줄바꿈)나 «공백 뒤 #»(주석 머리)가 있거나 짝이 없는 따옴표는 글자 하나다(0.4.0 처럼
# 공백으로 자른다). 짝 안의 공백은 빈칸 · 탭 · \r 뿐이다(\s 의 다른 공백 — \xa0 · 　 · \v · \f — 도 짝을 끊는다).
# 주석 머리를 넘는 짝은 러너 인자의 닫는 따옴표와 주석의 don't 를 이어 «push # dont» 한 토큰을 만들었다
# (bash -c 'cd x && git push' # don't · S12 재검토). 대신 « #» 이 든 값(A=' #')은 짝을 잃고, 그 닫는 따옴표가 뒤 따옴표와
# 어긋난 짝을 지어 git 을 한 토큰에 숨긴다 — 그래서 _reason_in 이 짝 멈춤 자르기(_fallback_split)와 공백 자르기도 함께
# 본다(FallbackCut · S12 반증 guard-A1 · guard2-F1). 열쇠는 \ 가 이스케이프인가
FALLBACK_TOKEN_RE = {True: re.compile(r"""(?:\\[^ \t\r]|"(?:\\[^\n;&|]|[^"\\\n;&|\s]|[ \t\r](?!#))*"|'(?:[^'\n;&|\s]|[ \t\r](?!#))*'|[^ \t\r])+""", re.S),
                     False: re.compile(r"""(?:"(?:[^"\n;&|\s]|[ \t\r](?!#))*"|'(?:[^'\n;&|\s]|[ \t\r](?!#))*'|[^ \t\r])+""", re.S)}
# 짝 멈춤 자르기(_fallback_split)의 짝 — 구분자(; & | 줄바꿈)만 짝을 끊는다(« #» · 다른 공백은 짝 안에 둔다). 열쇠는 \ 가
# 이스케이프인가
FALLBACK_PAIR_RE = {True: {'"': re.compile(r'"(?:\\[^\n;&|]|[^"\\\n;&|])*"'), "'": re.compile(r"'[^'\n;&|]*'")},
                    False: {'"': re.compile(r'"[^"\n;&|]*"'), "'": re.compile(r"'[^'\n;&|]*'")}}
# 폴백 토큰의 따옴표 벗기기 — 짝의 바깥 따옴표만 벗기고 안쪽의 다른 따옴표는 남긴다. 셸 낱말 인자를 다시 자를 때 안쪽 짝이
# 한 낱말로 남는다(bash -c 'git -C "a b" push' # don't · S12 재검토). 짝 없는 따옴표 글자는 지운다(0.4.0 처럼)
FALLBACK_UNQUOTE_RE = re.compile(r"""'([^']*)'|"((?:\\.|[^"\\])*)"|['"]""")
# 폴백 자르기 — pair: shlex 를 먼저 거치고 실패하면 짝 정규식(FALLBACK_TOKEN_RE) · stop: 짝 멈춤(_fallback_split) ·
# plain: 빈칸 · 탭 · \r 로만 자르고 따옴표 글자를 지운다(39d9a0d 의 폴백). 짝 정규식은 치환 안에서 새로 열리는 따옴표
# ("$(echo "it's")" · ${B:-"it's"})를 바깥 짝으로 묶어 git 을 숨긴다 — 그래서 셋을 함께 본다(S12 반증 guard2-F1)
FallbackCut = Literal["pair", "stop", "plain"]
CAST_RE = re.compile(r"\[[\w.]+\](?=[($@&{])")          # PowerShell 의 형 변환 앞말([void](git push))
HEREDOC_RE = re.compile(r"<<-?[ \t]*(['\"]?)([A-Za-z_][\w.-]*)\1")    # bash heredoc 시작 — _spans 가 따옴표 · 주석 밖에서만 본다
HERESTRING_END = {"'": re.compile(r"\r?\n[ \t]*'@"), '"': re.compile(r"\r?\n[ \t]*\"@")}   # PowerShell here-string 끝
# 리다이렉션(2>/dev/null · 2>&1 · &>f · > f · <<< x · bash 의 {fd}>f · PowerShell 의 *>f) — 명령 이름도 git 의 인자도 아니다
# (T-22 ④ — «2>/dev/null git push»). 대상이 치환이면(2>"$(mktemp)") 짝이 맞을 때까지 대상으로 본다(_skip_redirect)
REDIRECT_RE = re.compile(r"(\{[A-Za-z_]\w*\}|\d*|&|\*)?(<<<|<<-?|<>|>>?\|?|<)(&\d*-?)?")
NAMED_FD_RE = re.compile(r"\{[A-Za-z_]\w*\}[<>]")       # bash 의 {fd}> — 앞 { 를 여는 괄호로 떼지 않는다
MAX_WORD_TOKENS = 256        # 짝이 맞지 않은 낱말(옵션 값 · 리다이렉션 대상)을 이만큼 넘게 따라가면 거부한다(닫히는 쪽 · 시간)
MAX_REST = 64                # git 하위 명령 뒤 인자를 이만큼만 모은다. 넘으면 config 는 쓰기로 본다(닫히는 쪽 · 시간 · S10)
MAX_HEAD_ARGS = 50_000       # 한 판에서 셸 낱말 머리들이 훑는 인자 합 상한. 넘으면 거부한다(닫히는 쪽 — 감싸는 명령 뒤
                             # 셸 낱말 수천 개(env sh sh …)가 머리마다 끝까지 훑어 시간이 제곱으로 늘던 꼴 · S10 재검토)
# 셸을 거치지 않고 git worktree 를 만드는 도구(T-47). EnterWorktree 는 늘, Agent 는 isolation 이 AGENT_ISOLATION 일 때 거부한다
# (remote 는 원격 환경을 못 쓰면 worktree 로 떨어진다). 매처(hooks.json · copies.NEEDED_MATCHERS)와 함께 고친다
AGENT_TOOLS = {"Agent"}
AGENT_ISOLATION = ("worktree", "remote")
GH_VALUE_OPTS = {"-R", "--repo", "--hostname"}      # 하위 명령 앞에 올 수 있는 gh 의 값 옵션
GH_METHOD_RE = re.compile(r"(?:-[A-Za-z]*X|--method)=?(.*)", re.S)
GH_FIELD_RE = re.compile(r"-[fF]|--(?:raw-)?field|--input")
GH_MERGE_PATH_RE = re.compile(r"(?:^|/)(?:pulls/[^/\s]+/merge|merges)/?(?:\?\S*)?[)}]*$")
GH_MERGE_SUBST_RE = re.compile(r"(?:^|[/\s])pulls/(?:\$\(.*\)|`.*`)/merge(?![\w/-])", re.S)   # 번호 자리의 치환은 빈칸에서 여러 토큰으로 잘린다
GH_MERGE_MUTATION_RE = re.compile(r"\b(?:mergePullRequest|enablePullRequestAutoMerge|enqueuePullRequest|mergeBranch)\b")
CONFIG_WRITE_SUB = {"edit", "set", "unset", "rename-section", "remove-section"}   # git 2.46+ 의 config 하위 명령
PS_NO_VALUE = {"-noprofile", "-nop", "-noninteractive", "-noni", "-nologo", "-nol", "-noexit", "-noe", "-sta", "-mta", "-login", "-l"}
PS_MAX_CANDIDATES = 8                # PowerShell 위치 인자 후보 상한. 넘으면 거부한다(닫히는 쪽 · 후보마다 남은 글을 다시 보는 시간을 막는다)
MAX_DEPTH = 16                       # 셸 낱말 · 치환을 펼치는 깊이 상한. 넘으면 거부한다(닫히는 쪽 · RecursionError · 시간 초과로 열리지 않게)
# 한 명령에서 셸 낱말 · 치환으로 새로 펼쳐 다시 보는 글의 합(자) 상한. 넘으면 거부한다(닫히는 쪽 · T-20 — 감싸는 명령 뒤 셸 낱말마다
# 남은 글을 다시 봐 시간이 제곱으로 늘던 꼴). 같은 글은 메모가 한 번만 센다
MAX_EXPANDED_CHARS = 200_000
# 한 명령을 판정하며 잘라 본 글의 합(자) 상한. 판(줄 이음 · ${…} · <#…#> · 치환 몸을 비운 판)과 치환 깊이가 곱해져 32,000자
# 명령 하나가 28초 걸렸다(S10 셋째 반증 — 훅 시간 10 s 를 넘겨 가드가 열린다). 넘으면 거부한다(닫히는 쪽). 긴 명령은 길이에
# 비례해 더 받는다(WORK_PER_CHAR · 명령 길이에는 상한을 두지 않는다 — 사용자 결정 2026-12-11). 판 하나마다 고정 비용을
# WORK_PER_CALL 자로 센다(짧은 줄 수천 개)
MAX_WORK_CHARS = 1_200_000
WORK_PER_CHAR = 40
WORK_PER_CALL = 64
# 줄 이음 꼴: bash 의 \ · PowerShell 의 ` 바로 뒤 줄바꿈. bash 는 \ 만 본다(S10 재검토 — bash 의 `…` 치환을 닫는 백틱을 줄 이음으로
# 읽어 짝을 깨뜨렸다). PowerShell 은 0.4.0 처럼 둘 다 본다(경로 끝 \ 를 줄 이음으로 본 판도 막는다 · 닫히는 쪽)
CONTINUATION_RE = {"": re.compile(r"[\\`]\r?\n"), "bash": re.compile(r"\\\r?\n"), "ps": re.compile(r"[\\`]\r?\n")}
CONTEXT_MAX = 4000                            # 세션 시작 문맥 상한(자). Claude Code 의 additionalContext 상한은 10,000자다
# PreCompact 훅이 내는 압축 요약 지시(계획 §S5). Claude Code 의 상한은 훅마다 10,000자다
COMPACT_INSTRUCTIONS = ("압축 요약에 반드시 남긴다: 이 세션의 역할(마스터 · 디벨롭 · 검증 · 분석) · 문서 셋 이름 · 지금 Phase 또는 커밋 단계 · "
                        "사용자에게 아직 묻지 않은 결정과 이미 받은 답(날짜) · 고친 파일 · 게이트 증거 경로 · 인수인계에 아직 적지 않은 것.")


def _read_event() -> dict:
    """사건 JSON 을 읽는다. Claude Code 는 UTF-8 로 쓴다 — 로캘 코드 페이지(cp949 등)로 읽으면 비 ASCII cwd 가 깨져
    설정을 못 찾고 훅이 조용히 꺼진다(0.1.0 부터 · S5 검토 🔴). 그래서 바이트를 UTF-8 로 푼다."""
    try:
        stream = getattr(sys.stdin, "buffer", None)      # 프로세스 안에서 바꿔 넣은 글 stdin(시험)에는 buffer 가 없다
        raw = stream.read().decode("utf-8", "replace") if stream is not None else sys.stdin.read()
        return json.loads(raw) if raw.strip() else {}
    except (json.JSONDecodeError, OSError):
        return {}


def _emit(obj: dict) -> None:
    sys.stdout.write(json.dumps(obj, ensure_ascii=False))
    sys.stdout.flush()


def _space_groups(command: str, ps: bool, esc: str, qesc: str = "") -> str:
    """맨 괄호를 띄운다 — bash · PowerShell 의 ``( )`` 와 PowerShell 의 ``{ }`` 는 붙여 써도 토큰을 끊는다(S10 —
    ``if($?){git push}`` · ``1|%{git push}`` · ``(git push).Count`` · bash ``then(git push)``).

    여는 괄호는 앞뒤를, ``)`` 는 앞만, ``}`` 는 앞뒤를 띄운다(``(pwd).Path`` 는 날 토큰 ``(`` · ``pwd`` · ``).Path`` 로 한 낱말의
    짝이 맞는다). ``WORD_GROUPS``(``$(`` · ``@(`` · ``<(`` · ``>(`` · ``${``)로 연 묶음은 낱말의 일부라 그 여는 괄호는 띄우지
    않는다(``--work-tree=$(pwd)`` — 안의 명령은 치환으로 다시 본다). 묶음 안의 맨 여는 괄호는 띄운다(S10 재검토 — ``${x:-(}`` 가
    스택을 어긋내 뒤의 ``then(git push)`` 를 붙여 두지 않게). 닫는 ``)`` 는 늘 앞을 띄운다. ``esc`` 로 이스케이프한 글자는 띄우지 않는다.
    따옴표 안(shlex 가 읽는 대로 · ``qesc`` 가 shlex 의 이스케이프 글자)은 건드리지 않는다 — 셸 낱말의 인자로 넘길 글이 바뀌지
    않고(S10 재검토 — PowerShell 판이 ``bash -c 'git pu{sh,}'`` 의 ``{`` 를 띄워 안쪽 bash 판정이 놓쳤다), 따옴표 안의 ``$(`` 가
    스택을 어긋내지 않는다(``Write-Host '$('; if($?){git push}``). 토큰 경계는 그대로다 — 따옴표 안은 shlex 가 한 토큰으로 묶는다.

    Args:
        command: 명령 글.
        ps: 참이면 PowerShell 로 읽는다(``{ }`` 도 띄운다).
        esc: 이스케이프 글자(bash ``\\`` · PowerShell 백틱 · 없으면 빈 문자열).
        qesc: shlex 의 이스케이프 글자(``\\`` · 없으면 빈 문자열). 따옴표를 shlex 와 똑같이 읽는 데 쓴다.
    """
    opens = "({" if ps else "("
    out: list[str] = []
    stack: list[tuple[str, bool]] = []      # (닫는 글자, 띄웠나)
    quote = ""                              # shlex 가 연 따옴표
    i, n = 0, len(command)
    while i < n:
        c = command[i]
        if quote:                           # shlex: 큰따옴표 안의 이스케이프는 다음 글자를 먹는다. 작은따옴표 안에는 이스케이프가 없다
            step = 2 if quote == '"' and qesc and c == qesc else 1
            if step == 1 and c == quote:
                quote = ""
            out.append(command[i:i + step])
            i += step
            continue
        if (qesc and c == qesc) or (esc and c == esc):
            out.append(command[i:i + 2])
            i += 2
            continue
        if c in "'\"":
            quote = c
            out.append(c)
            i += 1
            continue
        two = command[i:i + 2]
        if ps and two == "$$":              # PowerShell 의 $$ 는 변수다 — 뒤 ( 는 낱말 묶음이 아니라 새 식이다(S10 셋째 반증)
            out.append(two)
            i += 2
            continue
        if two in WORD_GROUPS:
            stack.append((WORD_GROUPS[two], False))
            out.append(two)
            i += 2
            continue
        if c == "(" and not ps and _array_assign_before(command, i):   # bash 배열 대입 a=(git push) 은 명령이 아니다(S10 재검토)
            stack.append((")", False))
            out.append(c)
        elif c in opens:
            stack.append((")" if c == "(" else "}", True))
            # bash 에서 git 에 붙은 ( (git("log") · 파이썬 글)은 띄우지 않는다 — 함수 정의 · 문법 오류라 셸이 git 을 돌리지
            # 않는다. 0.4.0 처럼 한 낱말로 읽는다. 짝 ) 는 띄운다(S12 · 띄운 git (echo push) 는 그대로 막는다)
            out.append(c if c == "(" and not ps and _git_call_before(command, i) else f" {c} ")
        elif c in ")}" and (c == ")" or ps or (stack and stack[-1][0] == "}")):
            if stack and stack[-1][0] == c:
                spaced = stack.pop()[1]
            else:
                spaced = all(s for _, s in stack)
            # ) 는 늘 앞을 띄운다 — 낱말 묶음을 닫아도(«@(git branch -a).Count» 의 -a 를 «-a).Count» 로 잇지 않게).
            # bash 에서 맨 괄호 · 짝 없는 ) 는 뒤도 띄운다 — ) 는 메타 글자다(S10 셋째 반증 — «(true)then git push» · case
            # «x)git push»). PowerShell 은 붙여 둔다(«(pwd).Path» 의 멤버는 한 낱말이다)
            out.append((" ) " if spaced and not ps else " )") if c == ")" else (" } " if spaced else c))
        else:
            out.append(c)
        i += 1
    return "".join(out)


def _array_assign_before(s: str, i: int) -> bool:
    """``s[i]``(``(``) 바로 앞이 bash 배열 대입 앞말(낱말 머리의 ``이름=`` · ``이름+=``)인가."""
    k = i - 1
    if k < 0 or s[k] != "=":
        return False
    k -= 1 if k >= 1 and s[k - 1] == "+" else 0
    end = k
    while k > 0 and (s[k - 1].isalnum() or s[k - 1] == "_") and end - k < 128:
        k -= 1
    return k < end and not s[k].isdigit() and (k == 0 or s[k - 1] in " \t\n;&|(")


def _git_call_before(s: str, i: int) -> bool:
    """``s[i]``(``(``) 바로 앞에 붙은 낱말이 git 인가(``git(`` · ``/usr/bin/git(`` · S12). 낱말은 공백 · bash 메타 글자에서 끊는다."""
    k = i
    while k > 0 and s[k - 1] not in " \t\r\n|&;()<>":
        k -= 1
    return k < i and _exe(s[k:i]) == "git"


def _shlex(spaced: str, escape: bool) -> list[str]:
    """shlex 로 자른 날 토큰. 따옴표를 닫지 못하면 ValueError."""
    lex = shlex.shlex(spaced, posix=True)
    lex.whitespace = " \t\r"          # 줄바꿈은 공백이 아니라 구분자다(shlex.split 은 줄바꿈을 공백으로 먹는다)
    lex.whitespace_split = True
    lex.commenters = ""               # shlex.split 과 같게 # 를 주석으로 보지 않는다
    if not escape:
        lex.escape = ""
    return list(lex)


def _blank_substitutions(command: str, ps: bool, comments: bool = False) -> str:
    """바깥 치환(``$( … )`` · ``@( … )`` · ``<( … )`` · ``>( … )`` · bash 백틱)의 몸을 ``_`` 로 비운 글. 몸은 ``_substitutions`` 가
    따로 본다. 치환 안은 따옴표 문맥이 새로 열린다(bash ``"$(printf '"')"``) — shlex 는 이것을 몰라 따옴표를 닫지 못한다.
    몸은 ``_spans`` 가 낸 자리로 비운다. 글로 맞춰 바꾸면(``str.replace``) 짧은 몸을 품은 긴 몸이 홀 따옴표째 남거나(S12 셋째
    반증 guard3-A1), 작은따옴표 글 속 같은 글자를 비우거나(넷째 반증 P1ov), 몸 64 개 상한 뒤가 남는다(T-55 ⑩). 비운 글의
    shlex 가 성공해 폴백이 돌지 않으면 주석 속 아포스트로피가 줄을 건너 짝을 짓는다 — 줄마다 판도 비운 판을 보는 까닭이다
    (``_reason_in`` · 넷째 반증 guard4-A1 · 사용자 결정 2026-12-12). ``comments`` 가 참이면 낱말 머리 ``#`` 주석과
    ``<# … #>``(PowerShell)도 지운다. 주석 속 치환 사본 · 아포스트로피가 비운 글의 짝을 어긋내 폴백으로 보내면, 폴백이 줄을 건너
    여러 줄 따옴표 값을 이어 git 과 하위 명령을 가른다(다섯째 반증 guard5-A1). 비운 판(``_cut`` · ``_fallback_text`` 의
    ``blank``)만 지운다 — 비우지 않은 판은 원래 글과 그 폴백을 그대로 본다(사용자 결정 2026-12-12)."""
    where: list[tuple[int, int]] = []
    notes: list[tuple[int, int]] = []
    _spans(command, quotes=True, ps=ps, where=where, notes=notes)
    out: list[str] = []
    last = 0
    for a, b, rep in sorted([(a, b, "_") for a, b in where] + [(a, b, "") for a, b in (notes if comments else [])]):
        if a < last:                      # 바깥 몸만 담으므로 겹치지 않는다 — 겹치면 앞 것을 둔다
            continue
        out += [command[last:a], rep]
        last = b
    out.append(command[last:])
    return "".join(out)


def _ps_quotes(command: str) -> str:
    """PowerShell 따옴표를 shlex 가 읽는 꼴로 바꾼다(S10 셋째 반증). 굽은 따옴표는 곧은 따옴표로 바꾸고(``PS_CURLY``), 백틱이 가린
    따옴표(`` `" `` · `` `' ``)는 자리표시(``PS_DQ`` · ``PS_SQ``)로 바꾼다. 백틱은 왼쪽부터 다음 글자 하나를 가린다 — ``` `` ``` 뒤의
    ``"`` 는 닫는 따옴표다. 작은따옴표 안의 백틱은 글자다(``'a`'`` 는 ``a``` 로 닫힌다). 한 글자를 한 글자로 바꿔 자리가 그대로다."""
    command = command.translate(PS_CURLY)
    if "`" not in command:
        return command
    out: list[str] = []
    quote = ""
    subs: list[int] = []      # 큰따옴표 안 $( 마다 그 안에서 연 괄호 수 — 치환 안은 따옴표 문맥이 새로 열린다(T-55 사실 4)
    i, n = 0, len(command)
    while i < n:
        c = command[i]
        if quote == "'":
            quote = "" if c == "'" else quote
        elif c == "`" and i + 1 < n:
            d = command[i + 1]
            out += [c, PS_DQ if d == '"' else PS_SQ if d == "'" else d]
            i += 2
            continue
        elif quote == '"' and command.startswith("$(", i):
            subs.append(0)
            quote = ""
            out.append("$(")
            i += 2
            continue
        elif not quote and subs and c in "()":
            if c == "(":
                subs[-1] += 1
            elif subs[-1]:
                subs[-1] -= 1
            else:
                subs.pop()
                quote = '"'
        elif c in "'\"":
            quote = "" if quote == c else (quote or c)
        out.append(c)
        i += 1
    return "".join(out)


def _lex(text: str, escape: bool) -> Optional[tuple[list[str], list[str]]]:
    """shlex(posix · whitespace_split · 공백 `` \\t\\r`` · 주석 없음)와 같은 토큰과, 토큰 글자마다 어디서 왔는지(가림표)를 낸다.

    가림표 글자는 ``B``(따옴표 밖) · ``D``(큰따옴표 안) · ``S``(작은따옴표 안 · 이스케이프한 글자)다. shlex 가 ValueError 를 낼
    글(닫히지 않은 따옴표 · 끝의 이스케이프)이면 None 이다. 부르는 쪽은 토큰이 shlex 와 같을 때만 가림표를 쓴다.
    """
    esc = "\\" if escape else ""
    toks: list[str] = []
    masks: list[str] = []
    tok: list[str] = []
    mk: list[str] = []
    started = False
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c in " \t\r":
            if started:
                toks.append("".join(tok))
                masks.append("".join(mk))
                tok, mk, started = [], [], False
            i += 1
            continue
        started = True
        if esc and c == esc:
            if i + 1 >= n:
                return None
            tok.append(text[i + 1])
            mk.append("S")
            i += 2
            continue
        if c in "'\"":
            j = i + 1
            while True:
                if j >= n:
                    return None
                d = text[j]
                if d == c:
                    break
                if c == '"' and esc and d == esc:      # shlex: 큰따옴표 안에서는 " 와 이스케이프 글자만 이스케이프된다
                    if j + 1 >= n:
                        return None
                    if text[j + 1] not in (esc, '"'):
                        tok.append(d)
                        mk.append("D")
                    tok.append(text[j + 1])
                    mk.append("S")
                    j += 2
                    continue
                tok.append(d)
                mk.append("S" if c == "'" else "D")
                j += 1
            i = j + 1
            continue
        tok.append(c)
        mk.append("B")
        i += 1
    if started:
        toks.append("".join(tok))
        masks.append("".join(mk))
    return toks, masks


def _live(mk: str, off: int, p: str) -> bool:
    """``mk[off:off+len(p)]`` 글자(여는 괄호 ``p``)가 셸이 읽는 괄호인가 — 따옴표 밖이거나, 큰따옴표 안의 ``$(``(치환)다."""
    seg = mk[off:off + len(p)]
    return all(ch == "B" for ch in seg) or (p == "$(" and all(ch in "BD" for ch in seg))


def _mark(t: str, mk: str) -> str:
    """구분자 · 괄호 · 리다이렉션 꼴 토큰인데 그 연산자 글자가 따옴표 안이면 앞에 ``LITERAL`` 을 붙인다 — 글자로 읽는다(S10 재검토 —
    ``git config core.commentChar ">"`` · ``git tag '>x'`` · ``git config user.name '}'`` 를 리다이렉션 · 닫는 괄호로 읽어 값을 놓쳤다)."""
    r = REDIRECT_RE.match(t)
    if r:
        k = r.end()
    elif t in BREAKS:
        k = len(t)
    else:
        k = 1 if t[:1] in ("(", ")", "{", "}", "&") else 0
    return LITERAL + t if k and any(ch != "B" for ch in mk[:k]) else t


def _fallback_split(text: str, qesc: bool) -> list[str]:
    """짝 멈춤 자르기 — 왼쪽부터 따옴표 짝(``FALLBACK_PAIR_RE``)을 짓다가 짝을 짓지 못한 따옴표가 나오면 그 뒤로는 짝을 짓지 않고
    빈칸 · 탭 · \\r 로만 자른다(0.4.0 처럼). 짝이 한 번 어긋나면 뒤의 짝이 모두 어긋나기 때문이다(S12 반증 guard-A1 —
    ``env A=' #' git push 'origin' # don't``). 대신 짝이 깨진 뒤의 공백 경로(윗줄 주석의 ``it's`` 뒤 ``& 'C:\\Program Files\\…\\git.exe'``)
    는 못 읽는다. 그래서 부르는 쪽이 ``FALLBACK_TOKEN_RE`` 판과 함께 본다.

    Args:
        text: 띄운 명령 글.
        qesc: 참이면 ``\\`` 가 뒤 글자 하나를 이스케이프한다.

    Returns:
        따옴표 글자를 남긴 토큰(벗기기는 부르는 쪽이 한다).
    """
    pairs = FALLBACK_PAIR_RE[qesc]
    toks: list[str] = []
    cur: list[str] = []
    i, n, broken = 0, len(text), False
    while i < n:
        ch = text[i]
        if ch in " \t\r":
            if cur:
                toks.append("".join(cur))
                cur = []
            i += 1
            continue
        if qesc and ch == "\\" and i + 1 < n and text[i + 1] not in " \t\r":
            cur.append(text[i:i + 2])
            i += 2
            continue
        if ch in "'\"" and not broken:
            m = pairs[ch].match(text, i)
            if m:
                cur.append(m.group())
                i = m.end()
                continue
            broken = True
        cur.append(ch)
        i += 1
    if cur:
        toks.append("".join(cur))
    return toks


def _tokenize(command: str, escape: bool = True, ps: bool = False, quoted: bool = True, blank: bool = False,
              strict: bool = False) -> tuple[list[str], list[int], list[str], list[str], bool]:
    """명령을 토큰으로 자른다. (토큰, 토큰마다 그것이 나온 날 토큰 번호, 날 토큰, 날 토큰의 따옴표 밖 글자, 폴백으로 잘랐는가)를
    돌려준다.

    날 토큰은 shlex 가 자른 그대로다(셸 낱말의 인자를 모을 때 쓴다). 구분자(&& · ; · | · 줄바꿈 · 홀 ``&``)는 따로 떼어
    토큰으로 둔다(``SPACE_RE``). 맨 괄호도 띄운다(``_space_groups``). 토큰 앞의 ``(`` · ``$(`` · ``@(`` · ``<(`` · ``&`` · ``{`` 와
    끝의 ``)`` · ``}`` 도 떼어 따로 둔다(PowerShell ``(git push)`` · ``&git push`` · ``&{ git push }`` 꼴). ``&>``(리다이렉션) ·
    ``{fd}>``(bash 의 이름 붙은 fd)는 떼지 않는다. 따옴표 안의 괄호는 떼지 않는다(큰따옴표 안의 ``$(`` 는 치환이라 뗀다).
    앞의 ``)`` 를 뗀 나머지(``).Count`` · bash ``$(pwd)git``)는 앞 낱말에 붙은 글이라 ``LITERAL`` 을 붙여 명령 머리로 읽지 않는다
    (S10 재검토). 연산자 꼴인데 연산자 글자가 따옴표 안이면 ``LITERAL`` 을 붙인다(``_mark``).
    PowerShell 의 붙여 쓴 대입 ``$x=git`` · ``$x+=git`` 은 ``$x`` · ``=`` · ``git`` 으로 가르고, 형 변환 ``[void](`` ·
    ``[string]$x=`` 은 뗀다. ``ps`` 면 그 밖의 대입 앞말(``${x}=git`` · ``$x.y=git`` · ``a=git``)도 뒤가 git · 셸 낱말일 때 가른다
    (``PS_EQ_RE`` · ``set`` 의 인자는 가르지 않는다 — ``cmd /c "set X=git push"``). 빈 인자(``''``)는 닫는 괄호가 붙어도(``'')``)
    빈 토큰으로 남긴다(``EMPTY_CLOSE_RE``). 따옴표 안의 줄바꿈은 인자 글자로 남는다. shlex 가 따옴표를 닫지 못하면 공백으로 자르고
    따옴표 글자를 지운다(S10 재검토 — ``Write-Host "a`"b"; & "…\\git.exe" push`` 의 ``"…\\git.exe"`` 가 git 으로 읽히게).
    ``strict``(줄마다 판)면 짝이 맞지 않는 따옴표가 든 토큰만 따옴표 글자를 남긴다 — 여러 줄 따옴표 인자의 한 줄(``$x = 'git push``)을
    명령으로 읽지 않게(S10 셋째 반증). 짝이 맞는 토큰(``'git push'``)은 바깥 따옴표를 벗긴다. 남기면 셸 낱말 인자가 따옴표째
    넘어가 ``bash -c 'git push' # don't`` 를 놓친다(S12 검토). 안쪽의 다른 따옴표는 남긴다(``FALLBACK_UNQUOTE_RE`` ·
    ``bash -c 'git -C "a b" push' # don't`` · S12 재검토). PowerShell 따옴표는 ``_ps_quotes`` 로 먼저 바꾼다. 폴백으로 잘랐으면
    다섯째 값이 참이다. ``_reason_in`` 은 이 함수 대신 ``_cut`` · ``_shape`` 를 불러 다른 폴백 자르기(``_fallback_raw``)도 본다.

    Args:
        command: 명령 글.
        escape: 거짓이면 ``\\`` 를 이스케이프로 보지 않는다(PowerShell — 따옴표 없는 ``C:\\Git\\cmd\\git.exe``).
        ps: 참이면 PowerShell 로 읽는다(``{ }`` 를 띄우고 대입 앞말을 가른다 · 백틱이 이스케이프다).
        quoted: 거짓이면 가림표를 쓰지 않는다 — 따옴표 안 괄호도 떼고 연산자 꼴을 표식 없이 둔다(셸을 모를 때의 옛 판).
        blank: 참이면 치환 몸을 비운 글(``_blank_substitutions``)부터 자른다. 치환 안은 따옴표 문맥이 새로 열린다(bash
            ``"$(printf '"')"``). shlex 는 이것을 몰라 바깥 따옴표를 어긋나게 잇는다 — 짝이 우연히 맞아도 그렇다(S10 셋째 반증).
            그래서 부르는 쪽이 원래 글의 판과 함께 본다. 폴백도 비운 글을 자른다(S12 반증 guard2-F1).
        strict: 참이면 shlex 가 실패할 때 짝이 맞지 않는 따옴표가 든 토큰의 따옴표 글자를 지우지 않는다(줄마다 판).
    """
    raw, masks, rest = _cut(command, escape, ps, quoted, blank, strict)
    return (*_shape(raw, masks, ps), rest is not None)


def _cut(command: str, escape: bool, ps: bool, quoted: bool, blank: bool,
         strict: bool) -> tuple[list[str], list[str], Optional[str]]:
    """``_tokenize`` 의 앞 단계 — (날 토큰, 날 토큰마다 가림표, 폴백이 자른 띄운 글)을 돌려준다. shlex 가 잘랐으면 셋째 값은
    ``None`` 이다. 인자는 ``_tokenize`` 와 같다.

    ``_reason_in`` 이 폴백의 다른 자르기를 같은 띄운 글로 자르고, 다듬기(``_shape``) 전에 날 토큰으로 대 보려고 뗐다. 띄우기와
    다듬기가 판정 시간의 대부분이다(S12 반증 guard2-F3 — 96,000자 here-string 13 s).
    """
    if ps:                                # PowerShell 의 굽은 따옴표 · `" · `' (S10 재검토 · 셋째 반증)
        command = _ps_quotes(command)
    esc, qesc = ("`" if ps else ("\\" if escape else "")), ("\\" if escape else "")
    raw: list[str] = []
    masks: list[str] = []
    rest: Optional[str] = None
    for second in (True,) if blank else ((False,) if strict else (False, True)):                  # 둘째 판: 치환 몸을 비운 글 — 치환 안의 따옴표가 바깥 따옴표를 어긋낸다(S10 재검토)
        text = _blank_substitutions(command, ps, blank) if second else command
        if second and text == command:
            if blank:                     # 비울 몸 · 지울 주석이 없다 — 비우지 않은 판이 같은 글 · 같은 폴백을 본다(S12 다섯째 반증 E1)
                return [], [], None
            continue
        spaced = _space_groups(SPACE_RE.sub(r" \1 ", EMPTY_CLOSE_RE.sub(r"\1 ", text)), ps, esc, qesc)
        try:
            raw = _shlex(spaced, escape)
        except ValueError:
            continue
        lexed = _lex(spaced, escape)
        masks = lexed[1] if lexed is not None and lexed[0] == raw else ["B" * len(t) for t in raw]
        break
    else:                                 # 따옴표를 모르는 띄우기로 다시 잘라 따옴표 글자를 지운다(0.4.0 처럼 괄호를 띄운다)
        rest = _fallback_text(command, ps, esc, blank)
        raw = _fallback_raw(rest, escape, strict, "pair")
        masks = ["B" * len(t) for t in raw]
    if PS_DQ in command or PS_SQ in command:
        raw = [t.replace(PS_DQ, '"').replace(PS_SQ, "'") for t in raw]
    if not quoted:
        masks = ["B" * len(t) for t in raw]
    return raw, masks, rest


def _fallback_text(command: str, ps: bool, esc: str, blank: bool) -> str:
    """폴백이 자를 띄운 글 — 구분자와 맨 괄호를 따옴표를 모르고 띄운다(0.4.0 처럼). ``blank`` 면 치환 몸을 비운 글을 띄운다.
    원래 글은 치환 안에서 새로 열리는 따옴표가 바깥 짝을 어긋낸다(S12 반증 guard2-F1). ``command`` 는 ``_ps_quotes`` 를 거친
    글이다(``ps`` 일 때)."""
    text = _blank_substitutions(command, ps, True) if blank else command
    return _space_groups(SPACE_RE.sub(r" \1 ", EMPTY_CLOSE_RE.sub(r"\1 ", text)), ps, esc, "")


def _fallback_raw(spaced: str, escape: bool, strict: bool, cut: FallbackCut) -> list[str]:
    """폴백 자르기 하나(``FallbackCut``)로 띄운 글(``_fallback_text``)을 날 토큰으로 자른다.

    Args:
        spaced: 띄운 글.
        escape: 참이면 ``\\`` 가 따옴표 짝 안팎에서 뒤 글자를 가린다(``pair`` · ``stop``).
        strict: 참이면 짝이 맞지 않는 따옴표가 든 토큰의 따옴표 글자를 지우지 않는다(줄마다 판 · ``plain`` 은 모든 토큰).

    Returns:
        날 토큰. PowerShell 자리표시(``PS_DQ`` · ``PS_SQ``)는 따옴표 글자로 되돌린다.
    """
    if cut == "plain":                    # 39d9a0d 의 폴백 — 빈칸 · 탭 · \r 로만 자르고 따옴표 글자를 지운다
        raw = [s for s in (t if strict else re.sub(r"['\"]", "", t) for t in re.split(r"[ \t\r]+", spaced)) if s]
    else:
        parts = _fallback_split(spaced, escape) if cut == "stop" else FALLBACK_TOKEN_RE[escape].findall(spaced)
        raw = [s for s in (t if strict and (t.count("'") % 2 or t.count('"') % 2)
                           else FALLBACK_UNQUOTE_RE.sub(lambda m: m.group(1) or m.group(2) or "", t)
                           for t in parts) if s]
    if PS_DQ in spaced or PS_SQ in spaced:
        raw = [t.replace(PS_DQ, '"').replace(PS_SQ, "'") for t in raw]
    return raw


def _shape(raw: list[str], masks: list[str], ps: bool) -> tuple[list[str], list[int], list[str], list[str]]:
    """``_tokenize`` 의 뒤 단계 — 날 토큰을 다듬어 (토큰, 토큰마다 그것이 나온 날 토큰 번호, 날 토큰, 날 토큰의 따옴표 밖
    글자)를 돌려준다. 인자는 ``_cut`` 의 결과와 ``_tokenize`` 의 ``ps`` 다."""
    out: list[str] = []
    origin: list[int] = []
    for r, t in enumerate(raw):
        start = len(out)
        mk, off = masks[r], 0
        if t == "":
            out.append("")
        else:
            c = CAST_RE.match(t)
            if c:
                t, off = t[c.end():], off + c.end()
            m = PS_ASSIGN_RE.fullmatch(t)
            if m:
                out += [m.group(1), m.group(2)]
                t, off = m.group(3), off + m.start(3)
            e = (PS_EQ_RE.fullmatch(t) if ps and "=" in t and not t.startswith("-") and not (out and out[-1].lower() == "set")
                 else None)
            if e and (_exe(e.group(3)) == "git" or _exe(e.group(3)) in SHELL_WORDS):
                out += [e.group(1), e.group(2)] if e.group(1) else [e.group(2)]
                t, off = e.group(3), off + e.start(3)
            while t.startswith(OPENERS) and not t.startswith("&>") and not NAMED_FD_RE.match(t):
                p = next(o for o in OPENERS if t.startswith(o))
                if not _live(mk, off, p):
                    break
                out.append(p)
                t, off = t[len(p):], off + len(p)
            glued = False
            while len(t) > 1 and t.startswith(CLOSERS) and mk[off:off + 1] == "B":   # «).Count» — 닫는 괄호 뒤 멤버(S10)
                out.append(t[0])
                t, off, glued = t[1:], off + 1, True
            tail: list[str] = []
            while t.endswith(CLOSERS) and mk[off + len(t) - 1:off + len(t)] == "B":
                tail.append(t[-1])
                t = t[:-1]
            if t:
                out.append(LITERAL + t if glued else _mark(t, mk[off:off + len(t)]))
            out.extend(reversed(tail))
        origin += [r] * (len(out) - start)
    bare = ["".join(ch for ch, k in zip(t, mk) if k == "B") for t, mk in zip(raw, masks)]
    return out, origin, raw, bare


def _tokens(command: str, escape: bool = True, ps: bool = False) -> list[str]:
    """``_tokenize`` 의 토큰만."""
    return _tokenize(command, escape, ps)[0]


def _exe(token: str) -> str:
    """토큰의 실행 파일 이름(소문자 · ``.exe`` · ``.cmd`` · ``.bat`` 를 뗀다). ``/`` 와 ``\\`` 를 모두 경로 구분자로 본다.
    앞의 ``=`` 는 뗀다(zsh 의 ``=git`` 은 git 의 경로로 펼쳐진다 · S10). 앞의 ``.`` 도 뗀다(PowerShell 의 붙여 쓴 점 원천
    ``.'git' push`` 를 shlex 가 ``.git`` 으로 잇는다 · S10). 앞의 ``@`` 도 뗀다(cmd 의 메아리 끄기 ``@git push`` · S10 재검토)."""
    base = re.split(r"[\\/]", token.lstrip("=.@") or token)[-1].lower()
    return base[:-4] if base.endswith((".exe", ".cmd", ".bat")) else base   # npx.cmd · npm.cmd(T-55 사실 7)


def _ps_flag(a: str) -> str:
    """PowerShell 매개변수 꼴(``-x`` · ``--x`` · ``/x``)이면 ``-x`` 소문자로, 아니면 빈 문자열."""
    return "-" + a.lower().lstrip("-/") if len(a) > 1 and a[0] in "-/" else ""


def _join(args: list[str], quoted: bool = False) -> list[str]:
    """인자를 명령 글로 다시 잇는다. 빈 인자가 있으면 두 판을 낸다(T-22 ②).

    셸마다 빈 인자의 운명이 다르다. cmd 는 ``""`` 로 넘겨 git 이 빈 값을 받고(``cmd /c git config k ''`` 은 값 쓰기다),
    powershell ``-Command`` · eval 은 인자를 공백으로 이어 빈 인자가 사라진다(``powershell -Command '' git push`` 는 push 다).
    그래서 빈 인자를 ``''`` 로 남긴 판과 지운 판을 모두 낸다(닫히는 쪽). ``shlex.join`` 은 쓰지 않는다 — ``$( … )`` 를
    작은따옴표로 감싸 치환을 숨긴다. ``quoted``(cmd)면 공백 · 괄호 · 따옴표가 든 인자를 큰따옴표로 감싼 판도 낸다(S10 재검토 — cmd 는 PowerShell 이
    넘긴 ``"git -C `cd a; pwd` push"`` 를 한 인자로 bash 에 넘긴다. 따옴표를 버리면 ``;`` 가 그 인자를 자른다).
    """
    kept = " ".join(a if a else "''" for a in args)
    out = [kept, " ".join(a for a in args if a)] if "" in args else [kept]
    if quoted and any(QUOTE_NEEDED_RE.search(a) for a in args):
        out.append(" ".join('"' + a.replace("\\", "\\\\").replace('"', '\\"') + '"' if QUOTE_NEEDED_RE.search(a) else (a or "''")
                            for a in args))
    return out


def _inner_commands(shell: str, args: list[str]) -> tuple[list[str], bool]:
    """셸을 부르는 낱말의 인자 가운데 명령으로 돌 문자열들과, 후보가 너무 많아 다 보지 않았는가.

    bash · sh 는 ``-c``(``-lc`` 같은 묶음 포함) 뒤에서 옵션(``-e`` · ``-o 이름`` · ``+o 이름`` · ``--``)을 건너뛴 곳부터, cmd 는 ``/c`` ·
    ``/k`` · ``/r``(붙여 쓴 ``/cgit`` · Git Bash 의 ``//c`` 포함) 뒤, Invoke-Expression · iex 는 인자 전부(앞의 ``-Command`` 와 그 약어 ·
    ``-Command:값`` 꼴은 뗀다), eval 은 인자 전부(앞의 ``--`` 는 뗀다)다. pwsh · powershell 은 ``-Command`` 와 그 약어
    (``-c`` · ``-Com`` — 고유 접두어를 받는다) 뒤를 먼저 낸다. 위치를 가리지 않고 찾는다(0.2.x 와 같다).
    위치 인자도 명령 후보다(powershell.exe 의 기본은 -Command). 첫 위치 인자 앞이 값을 받을 수 있는 매개변수
    (``-ExecutionPolicy Bypass``)면 다음 위치 인자부터의 판도 낸다. ``PS_MAX_CANDIDATES`` 를 넘으면 참을 돌려준다(거부).
    ``-Command`` · ``-File`` 뒤의 위치 인자는 위치 후보가 아니다. PowerShell 의 멈춤 토큰 ``--%`` 는 뗀다(S10).
    S10 재검토: Invoke-Expression 은 ``-`` 로 시작하지 않는 인자마다 그 뒤 글도 후보로 낸다(``iex -ErrorAction Stop 'git push'``).
    ``-c`` 묶음과 그 뒤 옵션 묶음 안의 ``o`` · ``O`` 는 글자 수만큼 다음 인자를 값으로 먹는다(``bash -co pipefail 'git push'``).
    cmd 는 ``/`` 로 시작하는 토큰 안 어디의 ``/c`` · ``/k`` · ``/r`` 도 본다(``cmd /d/c git push``). ``STRING_RUNNERS``(watch · su ·
    script · flock · runuser · npx)는 ``-`` 로 시작하지 않는 인자마다 그 인자 하나와 그 뒤 글을 후보로 낸다(``--command=`` ·
    ``--call=`` · ``--session-command=`` 값과 붙여 쓴 ``-c`` 값도 — ``su -c'git push'`` · S10 셋째 반증).
    bash 꼴 셸은 fish 의 ``--command`` · ``--init-command`` · ``-C`` 값도 후보로 낸다(다른 셸에서는 글자 인자다 · 닫히는 쪽).
    """
    args = [a for a in args if a != "--%"]
    if shell in ("invoke-expression", "iex"):
        out: list[str] = []
        if args:
            m = PS_COLON_ARG_RE.fullmatch(args[0])
            flag = _ps_flag(m.group(1) if m else args[0])
            if len(flag) >= 2 and "-command".startswith(flag):
                out = _join(([m.group(2)] if m else []) + args[1:])
        starts = [j for j, a in enumerate(args) if not (len(a) > 1 and a[0] == "-")]
        return (out or _join(args)) + [c for j in starts[:PS_MAX_CANDIDATES] if j for c in _join(args[j:])], \
            _lead_starts(args, starts, "-") > PS_MAX_CANDIDATES
    if shell in STRING_RUNNERS:
        out = []
        starts = []
        for j, a in enumerate(args):
            glued = re.fullmatch(r"-[A-Za-z]*c(.+)", a, re.S)     # su -c'git push' · script -qc'…'(getopt 의 붙인 값 · S10 셋째 반증)
            if a.lower().startswith(("--command=", "--call=", "--session-command=")):
                out.append(a.split("=", 1)[1])
            elif glued:
                out.append(glued.group(1))
            elif not (len(a) > 1 and a[0] in "-+"):
                starts.append(j)
                if j and re.fullmatch(r"-[A-Za-z]*c|--(?:command|call|session-command)", args[j - 1], re.I):
                    out.append(a)          # -c 값은 후보 상한 밖에서도 본다(S12)
        return out + [c for j in starts[:PS_MAX_CANDIDATES] for c in [args[j], *_join(args[j:])]], \
            _lead_starts(args, starts, "-+") > PS_MAX_CANDIDATES
    if shell == "eval":
        return _join(args[1:] if args[:1] == ["--"] else args), False
    extra: list[str] = []                 # fish 의 --command · --init-command · -C 값(S10 셋째 반증 · 다른 셸에는 글자 인자다)
    if shell in BASH_LIKE:
        for j, a in enumerate(args):
            if a.lower().startswith(("--command=", "--init-command=")):
                extra.append(a.split("=", 1)[1])
            elif (a == "-C" or a.lower() in ("--command", "--init-command")) and j + 1 < len(args):
                extra.append(args[j + 1])
    if shell in ("pwsh", "powershell"):
        out: list[str] = []
        for j, a in enumerate(args):
            flag = _ps_flag(a)
            if flag and "-command".startswith(flag) and len(flag) >= 2:
                out += _join(args[j + 1:])
                break
        starts: list[int] = []
        for j, a in enumerate(args):
            flag = _ps_flag(a)
            if flag and len(flag) >= 2 and ("-command".startswith(flag) or "-file".startswith(flag)):
                break
            if not flag:
                starts.append(j)
                prev = _ps_flag(args[j - 1]) if j else ""
                if not prev or prev in PS_NO_VALUE or len(starts) > PS_MAX_CANDIDATES:
                    break                 # 이 위치 인자가 명령의 시작이다 — 앞이 값을 받는 매개변수가 아니다
        return out + [c for j in starts[:PS_MAX_CANDIDATES] for c in _join(args[j:])], len(starts) > PS_MAX_CANDIDATES
    for j, a in enumerate(args):
        low = a.lower()
        if shell in BASH_LIKE and re.fullmatch(r"-[A-Za-z]*c[A-Za-z]*", a):
            k = j + 1 + a.count("o") + a.count("O")       # -co pipefail · -oc pipefail · -cO extglob
            while k < len(args) and re.fullmatch(r"[-+][A-Za-z]+|--", args[k]):   # bash -c -e 'git push' · -c -oe pipefail '…'
                k += 1
                if args[k - 1] == "--":
                    break
                k += args[k - 1].count("o") + args[k - 1].count("O")
            return extra + _join(args[k:]), False
        m = re.search(r"/{1,2}[ckr]", low) if shell == "cmd" and low.startswith("/") else None   # //c: Git Bash 가 /c 로 바꿔 넘긴다
        if m:
            return _join(([a[m.end():]] if len(a) > m.end() else []) + args[j + 1:], quoted=True), False
    return extra, False


def _lead_starts(args: list[str], starts: list[int], flags: str) -> int:
    """명령 시작이 될 수 있는 위치 인자 수(S12). 첫 위치 인자부터 세고, 앞 인자가 옵션 꼴(``flags`` 로 시작 · 값을 받을 수
    있다)인 동안 다음 위치 인자로 넘어간다. 앞이 위치 인자면 그 인자에서 멈춘다 — 명령은 늦어도 거기서 시작한다
    (pwsh 의 0.4.0 규칙과 같다). 파이썬 글 «script = script + […]» 는 1 이다."""
    for k, j in enumerate(starts):
        if not j or not (len(args[j - 1]) > 1 and args[j - 1][0] in flags):
            return k + 1
    return len(starts)


def _ps_braced_end(text: str, i: int) -> int:
    """PowerShell 의 ``${…}`` 변수(``text[i]`` 가 ``$``)가 끝난 다음 자리. 안의 글자는 첫 ``}``(백틱으로 가리지 않은 것)까지
    변수 이름이다(따옴표도 글자). 닫히지 않으면 -1."""
    j = i + 2
    while j < len(text):
        if text[j] == "`":
            j += 2
            continue
        if text[j] == "}":
            return j + 1
        j += 1
    return -1


def _ps_braced(command: str) -> str:
    """PowerShell 의 ``${…}`` 변수 이름 안 글자 가운데 낱말 글자가 아닌 것을 ``_`` 로 바꾼 판(S10 재검토 — ``${'} ; git push ; ${'}``
    의 ``'`` 를 shlex 가 따옴표로 읽어 ``git push`` 를 숨겼다). 작은따옴표 안의 ``${`` 도 바꾸므로 원래 글과 함께 본다(닫히는 쪽)."""
    out: list[str] = []
    i = 0
    while True:
        k = command.find("${", i)
        end = _ps_braced_end(command, k) if k >= 0 else -1
        if end < 0:
            out.append(command[i:])
            return "".join(out)
        out += [command[i:k + 2], re.sub(r"[^\w:]", "_", command[k + 2:end - 1]), "}"]
        i = end


def _strip_ps_comments(command: str, aware: bool) -> str:
    """PowerShell 블록 주석 ``<# … #>`` 을 공백으로 바꾼 판. find 로 짝을 이어 길이에 비례한다(S10 재검토).

    ``aware`` 가 거짓이면 따옴표 · 낱말 자리를 보지 않고 모든 ``<#`` 를 연다(0.4.0 이후의 판). 참이면 PowerShell 따옴표
    (``''`` · ``""`` 짝 · 큰따옴표 안 백틱) 안과 줄 주석을 건너뛰고, 낱말 머리(``PS_COMMENT_AFTER`` 뒤)의 ``<#`` 만 연다
    (S10 재검토 — ``Write-Host '<#'; git <#x#>push``).
    """
    out: list[str] = []
    i, n, last = 0, len(command), 0
    while i < n:
        c = command[i]
        if aware and c in "'\"":
            j = i + 1
            while j < n:
                if command[j] == c:
                    if command[j + 1:j + 2] == c:
                        j += 2
                        continue
                    break
                j += 2 if c == '"' and command[j] == "`" else 1
            i = j + 1
            continue
        if aware and c == "#" and (i == 0 or command[i - 1] in PS_COMMENT_AFTER):
            j = command.find("\n", i)
            i = n if j < 0 else j
            continue
        if c == "<" and command[i + 1:i + 2] == "#" and (not aware or i == 0 or command[i - 1] in PS_COMMENT_AFTER):
            j = command.find("#>", i + 2)
            if j < 0:
                break
            out += [command[last:i], " "]
            i = last = j + 2
            continue
        i += 1
    out.append(command[last:])
    return "".join(out)


def _spans(text: str, quotes: bool = True, ps: bool = False, ticks: bool = True,
           comments: bool = True, where: Optional[list[tuple[int, int]]] = None,
           notes: Optional[list[tuple[int, int]]] = None) -> tuple[list[str], bool]:
    """바깥쪽 치환의 안 글과, 끝에서 따옴표 · 괄호가 맞았는가.

    치환은 ``$( … )`` · ``@( … )`` · ``<( … )`` · ``>( … )`` 와 bash 의 백틱이다(``ticks`` 가 거짓이면 백틱은 보지 않는다 —
    여러 줄 명령의 줄마다 볼 때 · 마크다운 인라인 코드와 겹친다). ``ps`` 가 참이면 PowerShell 로 읽는다:
    백틱은 이스케이프이고 ``\\`` 는 글자다. 거짓이면 bash 로 읽는다: ``\\`` 가 이스케이프이고 백틱은 치환이다.
    ``quotes`` 가 참이면 작은따옴표 안 · 낱말 머리 ``#`` 주석 · ``<# … #>``(PowerShell)은 펼치지 않는다. 큰따옴표 안은 펼친다.
    따옴표 · 주석 밖의 heredoc(bash · ``<<'EOF'`` 은 본문을 펼치지 않고 ``<<EOF`` 는 따옴표를 글자로 보고 펼친다)과
    here-string(PowerShell · ``@' … '@`` 은 펼치지 않고 ``@" … "@`` 은 펼친다)도 가린다. 안쪽 치환은 부른 쪽이 다시 펼친다.
    S10 재검토: 낱말 머리 ``#`` 는 bash 에서 홀 CR 뒤를 낱말 머리로 보지 않는다(bash 는 CR 을 공백으로 읽지 않는다). ``comments`` 가
    거짓이면 ``#`` 를 주석으로 보지 않는다(bash ``((`` 산술 · ``for ((`` 안의 ``#$(…)``). PowerShell 의 ``<#`` 는 낱말 머리에서만
    주석이다. PowerShell 의 ``${…}`` 는 변수 이름이라 안을 글자로 건너뛴다(``${'}``). bash 5.3 의 ``${ 명령; }`` · ``${| 명령; }`` 는
    치환이다. 큰따옴표 안에서 연 ``${`` · ``$[`` 안의 ``'`` 는 글자다(바깥 문맥이 큰따옴표면 작은따옴표를 열지 않는다).
    S10 셋째 반증: 이스케이프한 글자(``a\\ #``) 뒤의 ``#`` 는 낱말 머리가 아니다. heredoc 은 끝말과 똑같은 줄에서만 닫는다(``<<-`` 는
    앞 탭을 뗀다 · 따옴표 heredoc 은 끝의 CR 도 받는다 — Git Bash 가 닫는다). bash 의 ``$'…'`` 안에서는 ``\\'`` 가 따옴표를 닫지
    않는다. 치환 안 ``case`` 의 패턴 ``)`` 는 치환을 닫지 않는다(``esac`` 까지). bash 5.3 치환 ``${ … }`` 의 ``{`` · ``}`` 는 명령
    자리(``;`` · 줄바꿈 · ``&`` 뒤)에서만 묶음을 열고 닫는다(``${ echo }; git push; }``). PowerShell 은 굽은 따옴표를 곧은
    따옴표로 읽는다(``PS_CURLY``). ``where`` 를 주면 바깥 치환 몸의 자리(``text`` 기준 시작 · 끝)를 더한다 — ``$( … )`` ·
    ``@( … )`` · ``<( … )`` · ``>( … )`` · 백틱 · heredoc 과 ``@" … "@`` 안의 치환이다. bash 5.3 ``${ … }`` 와 닫지 못한 ``case``
    몸은 더하지 않는다(``_blank_substitutions`` 가 비우지 않는다 · S12 넷째 반증). ``notes`` 를 주면 건너뛴 주석의 자리(낱말 머리
    ``#`` 부터 줄 끝 앞까지 · ``<#`` 부터 ``#>`` 뒤까지)를 더한다(S12 다섯째 반증 guard5-A1).
    """
    if ps:
        text = text.translate(PS_CURLY)
    out: list[str] = []
    stack: list[tuple[str, int]] = []        # ("'" · '"' · "(" 치환 · "p" 치환 안 보통 괄호 · "`" · "{" · "[" · "f" bash 5.3 치환 ·
    pending: list[tuple[str, bool, bool]] = []   # "b" 그 안 중괄호 · "a" $'…', 시작 위치) · 이 줄 끝에서 읽을 heredoc(끝말, 따옴표, <<-)
    cases: dict[int, int] = {}               # 치환 칸(시작 위치) → 닫히지 않은 case 수
    esc = "`" if ps else "\\"
    word_end = " \t\r\n;" if ps else " \t\n;"
    escaped = -1                             # 바로 앞에서 이스케이프로 건너뛴 글자의 다음 자리
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        nxt = text[i + 1] if i + 1 < n else ""
        top = stack[-1][0] if stack else ""
        if c == "\n" and pending and not top:
            i += 1
            for delim, quoted, dash in pending:
                start, body = i, None
                while i < n:
                    j = text.find("\n", i)
                    end = n if j < 0 else j
                    line = text[i:end].lstrip("\t") if dash else text[i:end]
                    if line == delim or (quoted and line == delim + "\r"):
                        body, i = text[start:i], end
                        break
                    i = n if j < 0 else j + 1
                if not quoted:
                    inner: Optional[list[tuple[int, int]]] = None if where is None else []
                    out.extend(_spans(text[start:] if body is None else body, quotes=False, ps=ps, where=inner)[0])
                    if where is not None:
                        where.extend((a + start, b + start) for a, b in inner)
            pending = []
            continue
        if top == "'":
            if c == "'":
                stack.pop()
            i += 1
            continue
        if top == "a":                         # bash 의 $'…' — \ 가 다음 글자를 가린다(\' 는 글자다)
            if c == "'":
                stack.pop()
            i += 2 if c == "\\" else 1
            continue
        if c == esc:
            i += 2
            escaped = i
            continue
        if c == "$" and nxt == "$":            # $$ 는 변수다 — 뒤 { 를 ${ 로 읽지 않는다(S10 재검토 — "$${'")
            i += 2
            continue
        if quotes and not top:
            if comments and c == "#" and (i == 0 or (text[i - 1] in word_end and i != escaped)):
                j = text.find("\n", i)
                if notes is not None:
                    notes.append((i, n if j < 0 else j))
                i = n if j < 0 else j
                continue
            if ps and c == "<" and nxt == "#" and (i == 0 or text[i - 1] in PS_COMMENT_AFTER):
                j = text.find("#>", i + 2)
                if notes is not None:
                    notes.append((i, n if j < 0 else j + 2))
                i = n if j < 0 else j + 2
                continue
            if not ps and c == "<" and nxt == "<" and text[i + 2:i + 3] != "<" and (i == 0 or text[i - 1] != "<"):
                m = HEREDOC_RE.match(text, i)
                if m:
                    pending.append((m.group(2), bool(m.group(1)), m.group(0).startswith("<<-")))
                    i = m.end()
                    continue
            if ps and c == "@" and nxt in "'\"" and text[i + 2:i + 3] in ("\n", "\r"):
                m = HERESTRING_END[nxt].search(text, i + 2)
                if nxt == '"':
                    inner = None if where is None else []
                    out.extend(_spans(text[i + 2:m.start() if m else n], quotes=False, ps=True, where=inner)[0])
                    if where is not None:
                        where.extend((a + i + 2, b + i + 2) for a, b in inner)
                i = m.end() if m else n
                continue
        # 작은따옴표는 바깥 문맥(${ · $[ 칸을 건너뛴 위)이 큰따옴표가 아닐 때만 연다(S10 재검토 — "${'}" 가 뒤 "$(git push)" 를 숨겼다).
        # PowerShell 의 ${…} 안은 변수 이름이라 따옴표가 글자다(${'} ; git push ; ${'}). 안의 $( 는 닫히는 쪽으로 펼친다
        outer = next((k for k, _ in reversed(stack) if k not in "{["), "")
        if ps and top == "{" and c in "'\"":
            pass
        elif quotes and not ps and c == "$" and nxt == "'" and outer != '"':   # bash ANSI-C 따옴표(S10 셋째 반증 — $'it\'s')
            stack.append(("a", i))
            i += 2
            continue
        elif quotes and c == "'" and outer != '"':
            stack.append(("'", i))
        elif quotes and c == '"':
            if top == '"':
                stack.pop()
            else:
                stack.append(('"', i))
        elif c in "$@<>" and nxt == "(":
            stack.append(("(", i + 2))
            i += 2
            continue
        elif not ps and c == "$" and nxt == "{" and text[i + 2:i + 3] in (" ", "\t", "\n", "|"):   # bash 5.3 ${ 명령; }
            stack.append(("f", i + 2 + (text[i + 2] == "|")))
            i += 2
            continue
        elif c == "$" and nxt in "{[":       # ${ … } · $[ … ] — 안의 # 는 주석이 아니다(S10 — «${x:-\n\t#$(git push)\n}»)
            stack.append(("{" if nxt == "{" else "[", i))
            i += 2
            continue
        elif c in "{}" and top in ("f", "b"):
            k = _prev_char(text, i, stack[-1][1])
            if c == "{" and nxt in (" ", "\t", "\n") and (k < stack[-1][1] or text[k] in ";\n&|({"):
                stack.append(("b", i))       # 명령 자리의 { 만 묶음을 연다(인자 { 는 글자다)
            elif c == "}" and k >= stack[-1][1] and text[k] in ";\n&":
                kind, start = stack.pop()    # 명령 자리의 } 만 닫는다(«${ echo }; git push; }» 의 첫 } 는 인자다)
                if kind == "f" and not any(k2 in ("(", "`", "f") for k2, _ in stack):
                    out.append(text[start:i])
        elif (c == "}" and top == "{") or (c == "]" and top == "["):
            stack.pop()
        elif not ps and top in ("(", "p") and c in "ce" and text.startswith(("case", "esac"), i) and \
                text[i + 4:i + 5] in ("", " ", "\t", "\n", ";", ")") and \
                ((k := _prev_char(text, i, stack[-1][1])) < stack[-1][1] or text[k] in ";\n&|({"):
            key = stack[-1][1]               # 치환 안 case … esac — 패턴 ) 가 치환을 닫지 않게 센다(S10 셋째 반증)
            cases[key] = max(0, cases.get(key, 0) + (1 if c == "c" else -1))
            i += 4
            continue
        elif c == "(" and top in ("(", "p"):
            stack.append(("p", i))
        elif c == ")" and top in ("(", "p") and cases.get(stack[-1][1], 0):
            pass                             # case 의 패턴 ) — 치환을 닫지 않는다
        elif c == ")" and top in ("(", "p"):
            kind, start = stack.pop()
            if kind == "(" and not any(k in ("(", "`", "f") for k, _ in stack):
                body = text[start:i]
                # $(( … )) 산술의 안은 명령이 아니라 # 가 주석이 아니다 — 안쪽 치환을 주석으로 숨기지 않게 지운다(S10)
                out.append(body.replace("#", " ") if body.startswith("(") else body)
                if where is not None:
                    where.append((start, i))
        elif c == "`" and not ps and ticks:   # bash 는 큰따옴표 안의 백틱도 펼친다
            if top == "`":
                _, start = stack.pop()
                if not any(k in ("(", "`", "f") for k, _ in stack):
                    out.append(text[start:i])
                    if where is not None:
                        where.append((start, i))
            else:
                stack.append(("`", i + 1))
        i += 1
    for kind, start in stack:                # case 를 세다 닫지 못한 치환 — 남은 글 전체를 몸으로 본다(닫히는 쪽)
        if kind in ("(", "p") and cases.get(start):
            out.append(text[start:])
            break
    return out, not stack


def _prev_char(text: str, i: int, start: int) -> int:
    """``text[i]`` 앞에서 공백 · 탭을 건너뛴 글자의 자리. ``start`` 앞까지 가면 ``start - 1``."""
    k = i - 1
    while k >= start and text[k] in " \t":
        k -= 1
    return max(k, start - 1)


def _substitutions(command: str, shell: str = "") -> list[str]:
    """명령에서 펼칠 치환의 안 글(바깥쪽만 · 겹친 것은 한 번).

    셸이 bash 면 bash 로, ps 면 PowerShell 로, 모르면 둘 다로 읽는다(``_spans``). 끝에서 따옴표 · 괄호가 맞지 않으면
    가려 읽지 못한 글이므로 따옴표를 무시하고 한 번 더 펼친다(닫히는 쪽).
    """
    out: list[str] = []
    for ps in {"bash": (False,), "ps": (True,)}.get(shell, (False, True)):
        found, balanced = _spans(command, quotes=True, ps=ps, comments=ps or "((" not in command)
        out += found
        if not balanced:
            out += _spans(command, quotes=False, ps=ps)[0]
    return list(dict.fromkeys(out))


def _line_substitutions(command: str, shell: str = "") -> list[str]:
    """여러 줄 명령의 줄마다 ``$( … )`` · ``@( … )`` 치환의 안 글(S10).

    명령 전체로 보면 따옴표 heredoc · 작은따옴표 here-string 본문은 펼치지 않는다. 그런데 본문을 셸에 먹이면(``bash <<'EOF'`` ·
    ``@'…'@ | iex``) 본문 줄의 ``"$(git push)"`` 가 돈다. 그래서 줄마다 한 번 더 본다. 백틱은 보지 않는다 — heredoc 으로
    쓰는 마크다운의 인라인 코드와 겹친다(사용자 결정 2026-12-11 · README «보지 않는 것»).
    """
    if "\n" not in command and "\r" not in command:
        return []
    out: list[str] = []
    for ps in {"bash": (False,), "ps": (True,)}.get(shell, (False, True)):   # bash 는 \n 에서만 줄을 끊는다(홀 CR 은 낱말 글자)
        comments = ps or "((" not in command                                # (( 산술 안의 # 는 주석이 아니다(S10 재검토)
        out += [s for line in dict.fromkeys(command.splitlines() if ps else command.split("\n"))
                for s in _spans(line, quotes=True, ps=ps, ticks=False, comments=comments)[0]]
    return out


def _mask_comments(command: str) -> str:
    """줄 머리 ``#`` 주석 줄을 빈 줄로 바꾼다(T-22 ⓪(2) · 사용자 결정 2026-12-11 «줄 머리 주석만»).

    셸이 틀림없이 주석으로 읽는 줄만 가린다. 첫 글자(공백 · 탭 뒤)가 ``#`` 이고, 그 앞의 주석 아닌 줄이 모두 ``COMMENT_UNSURE_RE``
    (따옴표 · 굽은 따옴표 · 백틱 · ``\\`` · heredoc · here-string · ``${`` · ``((`` · ``[[`` · ``<#``) 없이 끝나야 한다. 그런 글자가 한 번
    나오면 그 뒤로는 가리지 않는다 — 따옴표 · heredoc · 산술 안의 줄을 주석으로 잘못 읽어 뒤 명령을 숨기지 않게. heredoc ·
    here-string 본문과 줄 안 주석은 가리지 않는다(본문을 셸에 먹이면 돌고, 줄 안 ``#`` 은 이스케이프 · ``${…}`` 에 따라 주석이 아니다).
    줄 끝이 아닌 자리의 ``\\r``(홀 CR)이 든 줄에서도 멈춘다 — PowerShell 은 홀 CR 을 줄 끝으로 읽어 ``# c\\rgit push`` 의
    ``git push`` 를 돌린다(S10).
    """
    lines = command.split("\n")
    for k, line in enumerate(lines):
        if "\r" in (line[:-1] if line.endswith("\r") else line):
            break
        if line.lstrip(" \t").startswith("#"):
            lines[k] = ""
        elif COMMENT_UNSURE_RE.search(line):
            break
    return "\n".join(lines)


class _Walk:
    """한 명령을 판정하는 동안의 공유 상태(T-20).

    메모 열쇠에 깊이를 넣지 않는다 — 같은 글은 깊이가 달라도 판정이 같다(다 본 글이다). 깊이 상한에 걸린 사유도 그대로 쓴다
    (닫히는 쪽). 깊이마다 같은 줄을 다시 자르던 시간을 없앤다(S10 셋째 반증 — 치환 8겹 32,000자 28초).

    Attributes:
        memo: (글, 셸) → 사유. ``git_write_reason`` 이 같은 글을 한 번만 본다. 다 본 뒤에 적는다.
        lines: (판 · 줄, 셸, 줄마다 판인가) → 사유. ``_reason_in`` 이 같은 줄(빈 줄 수천 개)을 한 번만 본다.
        expanded: 셸 낱말 · 치환으로 새로 펼쳐 다시 본 글의 합(자). ``MAX_EXPANDED_CHARS`` 를 넘으면 거부한다.
        work: 판마다 잘라 본 글의 합(자 · 판 하나에 ``WORK_PER_CALL`` 을 더한다). ``budget`` 을 넘으면 거부한다.
        budget: ``work`` 상한. 명령 길이에 비례해 늘린다(``MAX_WORK_CHARS`` · ``WORK_PER_CHAR``).
    """
    __slots__ = ("memo", "lines", "expanded", "work", "budget")

    def __init__(self, length: int = 0) -> None:
        self.memo: dict[tuple[str, str], Optional[str]] = {}
        self.lines: dict[tuple[str, str, bool], Optional[str]] = {}
        self.expanded = 0
        self.work = 0
        self.budget = max(MAX_WORK_CHARS, WORK_PER_CHAR * length)


def _ansi_c(command: str) -> str:
    """bash 의 ``$'…'`` 를 이스케이프를 푼 작은따옴표 글로, ``$"…"`` 를 ``"…"`` 로 바꾼다(T-22 ⑤ — ``$'git' push`` ·
    ``$'\\x67it' push``). 따옴표 안의 ``$'`` 처럼 셸이 풀지 않는 자리도 바꾸므로 원래 글과 함께 본다(닫히는 쪽)."""
    def one(e: re.Match) -> str:
        s = e.group(1)
        try:
            if s[0] in "xuU":
                return chr(int(s[1:], 16))
            if s[0] in "01234567":
                return chr(int(s, 8))
        except (ValueError, OverflowError):   # 유니코드 범위 밖 — 글자 그대로 둔다
            return "\\" + s
        return ANSI_C_SIMPLE.get(s, s)        # \\ · \' · \" 는 그 글자
    def dec(m: re.Match) -> str:
        return "'" + ANSI_C_ESC_RE.sub(one, m.group(1)).replace("'", "'\"'\"'") + "'"
    return LOCALE_Q_RE.sub("", ANSI_C_RE.sub(dec, command))


def git_write_reason(command: str, depth: int = 0, shell: str = "", _walk: Optional[_Walk] = None) -> Optional[str]:
    """명령 안에 에이전트가 하지 않는 git 쓰기가 있으면 그 사유를, 없으면 None.

    줄 끝의 ``\\`` · ``` ` ``` 는 줄 이음(bash · PowerShell)일 수도, 줄 끝 글자(PowerShell 경로 끝 ``\\`` ·
    bash 치환을 닫는 ``` ` ``)일 수도 있다. 토큰만으로는 가를 수 없어 이은 판과 끊은 판을 모두 본다.
    여러 줄이면 명령 전체와 함께 줄 하나하나도 본다. 주석 속 ``'``(Let's · Don't)가 짝을 이뤄 따옴표로 읽히면
    그 사이 줄이 인자 하나로 묶이기 때문이다. 치환(``$( … )`` · ``@( … )`` · ``<( … )`` · 백틱)의 안도 명령으로 본다
    (셸이 펼치는 자리만 — ``_substitutions`` · 여러 줄이면 줄마다의 ``$( … )`` 도 — ``_line_substitutions``).
    어느 하나라도 걸리면 낸다(닫히는 쪽). ``$'…'`` 가 있으면 푼 판도 본다(``_ansi_c``). 도구 명령 자체(깊이 0)이고 셸을 알면
    줄 머리 ``#`` 주석 줄을 먼저 가린다(``_mask_comments``).
    같은 (명령 · 셸)은 한 번만 본다 — 판이 둘로 갈려도 깊이마다 갑절로 늘지 않게(S5 재검토). 같은 줄도 한 번만 본다.
    펼쳐 새로 본 글이 합쳐 ``MAX_EXPANDED_CHARS`` 를 넘거나, 판마다 잘라 본 글이 합쳐 상한(``_Walk.budget``)을 넘으면 다 보지
    못하므로 거부 사유를 낸다(T-20 · S10 셋째 반증).
    S10 셋째 반증: 원래 글을 먼저 보고, 치환을 작은 것부터 본 뒤, 나머지 판과 줄을 본다 — 판이 많은 긴 명령에서도 짧은
    ``"$(git push)"`` 를 먼저 찾는다. 줄마다 판은 줄 이음 판에서만
    내고 셸 키워드 앞말의 대소문자를 접지 않고 본다(``_reason_in`` 의 strict · T-55 사실 1 · 감싸는 명령 · 셸 낱말은 접는다).

    Args:
        command: 명령 글.
        depth: 셸 낱말 · 치환을 펼친 깊이. ``MAX_DEPTH`` 를 넘으면 펼쳐 보지 못하므로 거부 사유를 낸다.
        shell: 명령을 돌리는 셸. ``"bash"`` 면 ``\\`` 를 이스케이프로만 본다. ``"ps"``(PowerShell · cmd)나 ``""``(모름)이면
            ``\\`` 를 글자로 본 판도 본다(따옴표 없는 ``C:\\Git\\cmd\\git.exe``).
    """
    if depth > MAX_DEPTH:
        return f"명령(셸 낱말 · 치환이 {MAX_DEPTH}겹 넘게 중첩되어 펼쳐 보지 못한 것)"
    if depth == 0 and shell in ("bash", "ps") and "#" in command:   # 도구 명령 자체만 — 안쪽은 cmd 일 수 있다(# 가 주석이 아니다)
        command = _mask_comments(command)
    walk = _Walk(len(command)) if _walk is None else _walk
    key = (command, shell)
    if key in walk.memo:
        return walk.memo[key]
    if depth:
        walk.expanded += len(command)
        if walk.expanded > MAX_EXPANDED_CHARS:
            return f"명령(셸 낱말 · 치환으로 펼칠 글이 {MAX_EXPANDED_CHARS:,}자를 넘어 다 보지 못한 것)"
    variants = [command]
    lined = [command]                        # 줄마다 볼 판
    cont = CONTINUATION_RE.get(shell, CONTINUATION_RE[""])
    if cont.search(command):                 # 재귀하지 않는다 — 줄 끝 \ 가 수천 개여도 판은 셋이다. 원래 글도 본다
        variants = [command, cont.sub(" ", command), cont.sub(lambda m: m.group(0)[1:], command)]   # (따옴표 안 줄 끝 글자 · S10 재검토)
        lined = variants[1:]
    if "$'" in command or '$"' in command:
        variants += [_ansi_c(v) for v in variants]
    if shell != "bash" and "${" in command:  # PowerShell ${…} 변수 이름 안의 따옴표 · 괄호(S10 재검토)
        variants += [_ps_braced(v) for v in variants]
    if shell != "bash" and "<#" in command:  # 블록 주석 — 모든 <# 를 연 판 · 따옴표와 낱말 자리를 본 판(S10 재검토)
        variants += [s for v in variants for s in (_strip_ps_comments(v, False), _strip_ps_comments(v, True))]
    reason = _reason_in(command, depth, shell, walk)
    subs = [] if reason else list(dict.fromkeys(_substitutions(command, shell) + _line_substitutions(command, shell)))
    for inner in sorted(subs, key=len):      # 바깥쪽 치환만 · 작은 것부터 — 안쪽은 한 겹 깊이에서 다시 펼친다
        reason = reason or (git_write_reason(inner, depth + 1, shell, walk) if inner.strip() else None)
    for v in list(dict.fromkeys(variants))[1:]:
        reason = reason or _reason_in(v, depth, shell, walk)
    for line in dict.fromkeys(ln for v in lined if "\n" in v or "\r" in v for ln in v.splitlines()):
        reason = reason or _reason_in(line, depth, shell, walk, strict=True)
    walk.memo[key] = reason
    return reason


def _heads(toks: list[str], ps: bool = True, strict: bool = False) -> set[int]:
    """앞말 뒤의 명령 머리 자리(T-05). ``_scan`` 의 옛 머리 판정(구분자 · HEAD_PREFIX 바로 뒤)에 더한다.

    구분자 · ``AFTER_ANY`` 뒤에서 bash 대입(``A=B``) · 셸 키워드(``KEYWORDS`` — ``then`` · ``!``) · 리다이렉션(``2>/dev/null`` · ``> f`` —
    T-22 ④)을 건너뛴 첫 토큰이 머리다.
    그 머리가 감싸는 명령(``timeout`` · ``xargs`` · ``sudo -u x`` …)이면 옵션 꼴을 가리지 않고, 그 뒤 같은 명령 안의
    git · 셸 낱말 토큰을 모두 머리로 본다(닫히는 쪽 — ``xargs echo git push`` 는 거부된다).
    S10 재검토: PowerShell · cmd 로 읽을 때(``ps``) 앞말은 대소문자를 가리지 않는다. ``if`` 뒤도 감싸는 명령처럼 본다 — cmd 의 조건 꼴
    (``if 1==1`` · ``if not exist x`` · ``if /i a==b``)이 여럿이다. PowerShell ``foreach ($x in <파이프라인>)`` 의 ``in`` 뒤는 머리다.
    S10 셋째 반증: bash 로 읽을 때는 ``KEYWORDS`` 앞말의 대소문자를 가린다. ``strict``(줄마다 판)면 PowerShell 로 읽어도
    가린다. 감싸는 명령 · 셸 낱말은 ``_exe`` 가 늘 접는다(실행 파일 이름 · S12 검토). 낱말 집합은 줄마다 판도 같다(T-55 사실 1 · S12).
    """
    keywords, wrappers, words = KEYWORDS, WRAPPERS, SHELL_WORDS
    fold = ps and not strict
    out: set[int] = set()
    expect, wrap, skip = True, False, 0
    for i, t in enumerate(toks):
        low = t.lower()
        word = low if fold else t
        if t in BREAKS or t in AFTER_ANY or (low == "in" and i >= 3 and toks[i - 2] == "(" and toks[i - 3].lower() == "foreach"):
            expect, wrap, skip = True, False, 0
            continue
        if skip:
            skip -= 1
            continue
        if wrap:
            if _exe(t) in ("git", "gh") or _exe(t) in words:
                out.add(i)
            continue
        if expect and _redirect_span(t):
            skip = _redirect_span(t) - 1
            continue
        if not expect or ASSIGN_RE.match(t) or word in keywords:
            wrap = wrap or (fold and expect and word == "if")
            continue
        out.add(i)
        wrap, expect = _exe(t) in wrappers, False
    return out


def _skip_word(toks: list[str], origin: list[int], bare: list[str], j: int, nested: bool) -> int:
    """``toks[j]`` 에서 시작하는 셸 낱말 하나를 건너뛴 다음 토큰 자리. 낱말이 ``MAX_WORD_TOKENS`` 날 토큰을 넘으면 -1.

    같은 날 토큰에서 나온 토큰을 모두 건너뛴다. ``nested`` 가 참이면 날 토큰의 따옴표 밖 글자(``bare``)에서 괄호 짝과 백틱
    홀짝이 맞을 때까지 다음 날 토큰도 건너뛴다(따옴표 없는 ``$(git rev-parse --show-toplevel)`` 은 날 토큰 셋 · ``${REPO:-$(…)}`` ·
    ``([IO.Path]::Combine($PWD, 'sub'))`` · ``user.email=`git config --get user.email``` 도 한 낱말이다). 여는 쪽은 ``(`` · ``${`` ·
    ``@{`` · 날 토큰 하나인 ``{``(bash 묶음 · PowerShell 블록 — 띄운 것)이고 닫는 쪽은 ``)`` · ``}`` 다. 낱말에 붙은 맨 ``{`` 는 bash 에서
    글자다(``$(printf %s {)``). S10 셋째 반증: 0.4.1 작업본은 날 토큰 ``{`` 를 세지 않아 ``git -C $(cd sub && { pwd; }) push`` 의
    낱말을 ``}`` 에서 끝냈다.
    git 전역 옵션의 값 · 리다이렉션 대상의 안 토큰을 하위 명령으로 읽지 않게 한다 — v0.4.0 까지는 토큰 하나만 건너뛰어
    ``git -C "$(pwd)" commit`` 을 허용했다(S10 🔴). 따옴표 안 글자 괄호는 세지 않는다(S10 재검토 — ``-c core.commentChar='('``).
    가림표를 못 얻으면(shlex 와 토큰이 다르면) 날 토큰 전체로 세므로 부르는 쪽이 두 판을 모두 본다(``_scan``).
    끝까지 짝이 맞지 않으면 -1 이다(닫히는 쪽 — 낱말의 끝을 모르면 하위 명령도 모른다 · S10 셋째 반증).
    """
    r = origin[j]
    end = r + 1
    if nested:
        level = tick = 0
        for k in range(r, len(bare)):
            if k - r >= MAX_WORD_TOKENS:
                return -1
            t = bare[k]
            level += t.count("(") + t.count("${") + t.count("@{") + (t == "{") - t.count(")") - t.count("}")
            tick ^= t.count("`") & 1
            end = k + 1
            if level <= 0 and not tick:
                break
        else:
            return -1
    return bisect.bisect_left(origin, end)


def _redirect_span(tok: str) -> int:
    """리다이렉션 토큰이면 건너뛸 토큰 수(대상이 붙었으면 1 · 연산자만이면 다음 대상 토큰까지 2), 아니면 0."""
    r = REDIRECT_RE.match(tok)
    if not r:
        return 0
    return 2 if r.end() == len(tok) and r.group(3) in (None, "&") else 1


def _reason_in(command: str, depth: int = 0, shell: str = "", walk: Optional[_Walk] = None,
               strict: bool = False) -> Optional[str]:
    """한 판(명령 전체 또는 줄 하나)에서 git 쓰기를 찾는다. 같은 (판, 셸, strict)는 한 번만 본다(T-20).

    ``\\`` 가 있고 셸이 bash 가 아니면 PowerShell 처럼 이스케이프 없이 자른 판도 본다. bash 에서 그 판을 보면
    ``"{\\"t\\":\\"git commit\\"}"`` 같은 JSON 글의 ``\\"`` 가 따옴표를 닫아 글 속 git 을 머리로 잘못 본다(S5 검토).
    셸이 ps 면 PowerShell 로, bash 면 bash 로, 모르면 둘 다로 자른다(``_cut`` 의 ``ps``). 치환이 있으면 치환 몸을 비운
    판도 본다(``_cut`` 의 ``blank`` · S10 셋째 반증). shlex 가 실패한 판은 짝 멈춤 · 공백 자르기(``_fallback_raw`` 의 ``cut``)도
    본다(S12 반증). ``strict`` 는 줄마다 판이다 — 대소문자를 접지 않는다(``_heads``). 줄마다 판도 치환 몸을
    비운 판을 본다(0.4.0 처럼 · S12 넷째 반증 guard4-A1 — S10 이 뺐다). 잘라 볼 글을 ``walk.work`` 에 더하고 상한을 넘으면 거부 사유를 낸다(닫히는 쪽).
    """
    walk = _Walk(len(command)) if walk is None else walk
    key = (command, shell, strict)
    if key in walk.lines:
        return walk.lines[key]
    modes = {"bash": (False,), "ps": (True,)}.get(shell, (False, True))
    escapes = [True, *([False] if "\\" in command and shell != "bash" else [])]
    quoteds = (True,) if shell else (True, False)      # 셸을 모르면 가림표 없는 옛 판도 본다(닫히는 쪽 · S10 재검토)
    subst = any(o in command for o in ("$(", "@(", "<(", ">(", "`"))
    walk.work += len(modes) * len(escapes) * len(quoteds) * (1 + subst) * (len(command) + WORK_PER_CALL)
    if walk.work > walk.budget:
        return f"명령(판마다 잘라 본 글이 합쳐 {walk.budget:,}자를 넘어 다 보지 못한 것)"
    reason: Optional[str] = None
    for ps in modes:
        for escape in escapes:
            for quoted in quoteds:
                for blank in (False, True) if subst else (False,):
                    if reason:
                        break
                    raw, masks, rest = _cut(command, escape, ps, quoted, blank, strict)
                    reason = _scan(*_shape(raw, masks, ps), depth, shell, walk, ps, strict)
                    if reason or rest is None:
                        continue
                    # 폴백이면 다른 자르기도 본다 — 어긋난 짝이 git 을 한 토큰에 숨긴다(합집합 · S12 반증 guard-A1 ·
                    # guard2-F1). 공백 자르기는 비우지 않은 판에서만 본다(${…} 는 비우지 않는다 · 몸을 다 비우면 비운 판에서
                    # 더 잡는 것이 없었다 — guard3-A1). 앞 자르기와 같은 토큰이면 다시 보지 않는다(작업량 · guard2-F3)
                    seen = [raw]              # 폴백의 가림표는 모두 B 다 — 날 토큰이 같으면 다듬은 토큰도 같다
                    for cut in ("stop",) if blank else ("stop", "plain"):
                        raw = _fallback_raw(rest, escape, strict, cut)
                        if raw in seen:
                            continue
                        seen.append(raw)
                        masks = ["B" * len(t) for t in raw]
                        walk.work += len(command) + WORK_PER_CALL
                        if walk.work > walk.budget:
                            return f"명령(판마다 잘라 본 글이 합쳐 {walk.budget:,}자를 넘어 다 보지 못한 것)"
                        reason = _scan(*_shape(raw, masks, ps), depth, shell, walk, ps, strict)
                        if reason:
                            break
    walk.lines[key] = reason
    return reason


def _git_options(rest: list[str], spec: "_OptSpec") -> tuple[set[str], list[str]]:
    """git 의 parse-options 처럼 인자를 읽는다 — (본 옵션의 긴 이름 집합, 위치 인자).

    짧은 옵션은 묶음(``-dr``)을 풀고, 값을 받는 짧은 옵션(``spec.short_val``)은 묶음의 나머지나 다음 인자를 값으로 먹는다
    (``-m -l`` 의 ``-l`` 은 값이다). 긴 옵션은 고유 접두 줄임(``--del``)을 받고, 값을 받는 긴 옵션은 ``=값`` 이 없으면 다음 인자를
    먹는다. 줄임이 여럿에 맞으면 모두 본 것으로 센다(git 은 거부한다 · 닫히는 쪽). ``--no-이름`` 은 끈 것이라 세지 않는다
    (``spec.longs`` 에 따로 적은 ``no-contains`` 같은 옵션은 센다). ``--`` 뒤는 모두 위치 인자다. ``spec.stop`` 이면 첫 위치 인자에서
    옵션 읽기를 멈춘다(``git config`` 의 옛 꼴 — ``git config user.name evil --get`` 의 ``--get`` 은 값 패턴이다).
    """
    opts: set[str] = set()
    pos: list[str] = []
    i = 0
    while i < len(rest):
        a = rest[i]
        i += 1
        if a == "--":
            pos += rest[i:]
            break
        if len(a) < 2 or a[0] != "-":
            pos.append(a)
            if spec.stop:
                pos += rest[i:]
                break
            continue
        if a.startswith("--"):
            name, eq, _ = a[2:].partition("=")
            hits = [x for x in spec.longs if x == name] or [x for x in spec.longs if x.startswith(name)]
            if not hits and name.startswith("no-"):       # --no-<옵션>(줄임 포함)은 앞서 센 옵션을 끈다(나중 옵션이 이긴다 · T-55 사실 2)
                opts.difference_update([x for x in spec.longs if x.startswith(name[3:])])
                continue
            opts.update(hits)
            if not eq and any(x in spec.long_val for x in hits) and i < len(rest):
                i += 1
            continue
        for k, ch in enumerate(a[1:], 1):
            if not ch.isalnum():                             # git 에 없는 짧은 옵션 — git 이 여기서 멈춰 아무것도 하지 않는다
                break                                        # (git branch --list '- x' · 앞 글자는 센다 · 닫히는 쪽)
            opts.add(spec.shorts.get(ch, ch))
            if ch in spec.short_val:
                if k == len(a) - 1 and i < len(rest):        # 묶음 끝이면 다음 인자가 값이다
                    i += 1
                break
            if ch in spec.short_opt:                         # 붙인 값만 받는다(-n5 · -tdirect)
                if re.fullmatch(r"\s*-(?:0[xX]0*1|0*1)", a[k + 1:]):   # -n-1 은 git 의 기본값이라 목록이 아니다(T-55 사실 2 · 3)
                    opts.discard(spec.shorts.get(ch, ch))
                break
    return opts, pos


@dataclass(frozen=True)
class _OptSpec:
    """git 하위 명령 하나의 옵션 표(``_git_options``).

    Attributes:
        shorts: 짧은 옵션 글자 → 긴 이름.
        short_val: 값을 받는 짧은 옵션 글자.
        short_opt: 붙인 값만 받는 짧은 옵션 글자.
        longs: 긴 옵션 이름 전부(줄임을 푼다).
        long_val: 값을 받는 긴 옵션 이름.
        stop: 첫 위치 인자에서 옵션 읽기를 멈추나.
    """
    shorts: dict[str, str]
    short_val: str
    short_opt: str
    longs: frozenset[str]
    long_val: frozenset[str]
    stop: bool = False


# git 2.53 의 tag · branch · config 옵션 표(S10 셋째 반증 — 묶음 · 줄임 · 값을 받는 옵션을 몰라 쓰기를 놓치거나 읽기를 막았다)
TAG_SPEC = _OptSpec(
    shorts={"l": "list", "d": "delete", "v": "verify", "a": "annotate", "m": "message", "F": "file", "e": "edit", "s": "sign",
            "u": "local-user", "f": "force", "i": "ignore-case"},
    short_val="mFu", short_opt="n",
    longs=frozenset({"list", "delete", "verify", "annotate", "message", "file", "trailer", "edit", "no-edit", "sign", "cleanup",
                     "local-user", "force", "create-reflog", "column", "contains", "no-contains", "merged", "no-merged", "sort",
                     "points-at", "format", "color", "ignore-case", "omit-empty"}),
    long_val=frozenset({"message", "file", "trailer", "cleanup", "local-user", "sort", "format", "contains", "no-contains",
                        "merged", "no-merged", "points-at"}))
BRANCH_SPEC = _OptSpec(
    shorts={"v": "verbose", "q": "quiet", "t": "track", "u": "set-upstream-to", "r": "remotes", "a": "all", "d": "delete",
            "D": "delete-force", "m": "move", "M": "move-force", "c": "copy", "C": "copy-force", "l": "list", "f": "force",
            "i": "ignore-case"},
    short_val="u", short_opt="t",
    longs=frozenset({"verbose", "quiet", "track", "no-track", "set-upstream-to", "unset-upstream", "color", "remotes", "contains",
                     "no-contains", "abbrev", "all", "delete", "move", "omit-empty", "copy", "list", "show-current",
                     "create-reflog", "edit-description", "force", "merged", "no-merged", "column", "sort", "points-at",
                     "ignore-case", "recurse-submodules", "format"}),
    long_val=frozenset({"set-upstream-to", "contains", "no-contains", "merged", "no-merged", "sort", "points-at", "format"}))
CONFIG_SPEC = _OptSpec(
    shorts={"f": "file", "l": "list", "e": "edit", "z": "null"},
    short_val="f", short_opt="",
    longs=frozenset({"global", "system", "local", "worktree", "file", "blob", "get", "get-all", "get-regexp", "get-urlmatch",
                     "replace-all", "add", "unset", "unset-all", "rename-section", "remove-section", "list", "edit", "get-color",
                     "get-colorbool", "type", "bool", "int", "bool-or-int", "bool-or-str", "path", "expiry-date", "null",
                     "name-only", "show-origin", "show-scope", "includes", "default", "comment", "fixed-value"}),
    long_val=frozenset({"file", "blob", "type", "default", "comment"}), stop=True)
TAG_LIST = {"list", "n", "contains", "no-contains", "merged", "no-merged", "points-at", "verify"}
BRANCH_LIST = {"list", "show-current", "contains", "no-contains", "merged", "no-merged", "points-at", "all", "remotes"}
# -D · -M · -C 는 긴 이름이 없어 --no-delete · --no-move · --no-copy 가 끄지 않는다(git 의 OPT_BIT 둘째 비트 · S12 검토)
BRANCH_WRITE_OPTS = {"delete", "delete-force", "move", "move-force", "copy", "copy-force", "set-upstream-to", "unset-upstream",
                     "edit-description", "force", "track", "no-track", "create-reflog"}
CONFIG_READ_ACT = {"get", "get-all", "get-regexp", "get-urlmatch", "list", "get-color", "get-colorbool"}
CONFIG_WRITE_ACT = {"replace-all", "add", "unset", "unset-all", "rename-section", "remove-section", "edit"}


def _config_writes(rest: list[str]) -> bool:
    """``git config`` 의 인자(리다이렉션 뺌)가 값 쓰기인가. 이름 하나뿐이면 읽기다(``git config user.name``).

    옛 꼴은 첫 위치 인자에서 옵션 읽기를 멈춘다(``CONFIG_SPEC`` · S10 셋째 반증). 쓰기 동작(``--unset`` · 줄임 ``--unset-a`` …)이면
    쓰기, 읽기 동작(``--get`` · ``--get-regexp`` · ``-l`` …)이면 읽기다. 값을 받는 옵션(``-f`` · ``--file`` · ``--type`` · ``--default`` ·
    ``--comment``)의 값은 이름이 아니다. 동작이 없으면 하위 명령(``get`` · ``list`` 는 읽기 · ``CONFIG_WRITE_SUB`` 는 쓰기)이나
    위치 인자 수로 가른다 — 하나면 읽기, 둘 넘으면 쓰기(빈 값 ``''`` 포함 · ``--`` 뒤는 모두 이름 · 값으로 센다).
    """
    opts, pos = _git_options(rest, CONFIG_SPEC)
    if opts & CONFIG_WRITE_ACT:
        return True
    if opts & CONFIG_READ_ACT:
        return False
    if SUBST_ARG in rest:              # 이름 · 값 자리의 치환은 인자 수를 모른다(S10 재검토 — git config $(echo user.name) evil)
        return True
    if pos[:1] in (["get"], ["list"]):
        return False
    return len(pos) != 1 or pos[0] in CONFIG_WRITE_SUB


def _scan(toks: list[str], origin: list[int], raw: list[str], bare: list[str], depth: int, shell: str = "",
          walk: Optional[_Walk] = None, ps: bool = True, strict: bool = False) -> Optional[str]:
    """토큰에서 git 쓰기를 찾는다. 셸을 부르는 낱말의 인자(날 토큰)는 그 셸의 종류로 git_write_reason 에서 다시 본다.

    git 의 하위 명령은 전역 옵션(값 포함 · ``_skip_word``) · 리다이렉션을 건너뛴 첫 토큰이다. 그 자리가 치환(``$(`` · ``@(`` ·
    ``(`` · 백틱)이면 셸이 하위 명령을 만드는 꼴이라 거부한다(T-22 ⑤ — ``git $(echo push)``). 변수(``git $sub``)는 보지 않는다
    (README «보지 않는 것»). 날 토큰만 건너뛴 판이 치환 묶음 안에서 멈췄는데 괄호 짝을 맞춘 판이 그 뒤의 보통 낱말에 닿았으면
    앞 판의 «치환으로 만든 하위 명령» 은 보지 않는다(S10 재검토 — ``git -C $(dirname $(pwd)) log`` 를 거부했다).

    감싸는 명령 뒤에서는 git · 셸 낱말 꼴 토큰이 모두 머리다(``_heads``). 그런 토큰이 수천 개면 머리마다 끝까지 걸어 시간이
    제곱으로 는다(S10 재검토 — 32,000자 ``env -/git … ; git push`` 가 17초로 훅 시간을 넘겨 열렸다). 그래서 하위 명령 자리는
    자리마다 한 번만 걷고(``subs``) 한 번만 판정한다(``seen``). 셸 낱말 머리가 훑는 인자는 합쳐 ``MAX_HEAD_ARGS`` 까지다.
    cmd 는 이름 뒤 ``/`` 에서 스위치를 읽는다(``cmd/c git push`` · S10 재검토). ``npm exec`` · ``npm x`` 는 npx 다(S10 셋째 반증).
    ``ps`` · ``strict`` 는 머리 판정(``_heads``)에 넘긴다. ``strict``(줄마다 판)면 후보 상한을 넘어도 거부하지 않는다(T-55 사실 1).
    """
    heads = _heads(toks, ps, strict)
    words = SHELL_WORDS
    subs: dict[tuple[int, bool], int] = {}    # (걷기 시작 자리, 판) → 하위 명령 자리(_git_sub)
    seen: set[int] = set()                    # 이미 판정한 하위 명령 자리(사유 없음)
    budget = MAX_HEAD_ARGS
    i = 0
    while i < len(toks):
        t = toks[i]
        name = _exe(t)
        at_head = i == 0 or toks[i - 1] in BREAKS or toks[i - 1] in HEAD_PREFIX or i in heads
        glued = CMD_GLUED_RE.fullmatch(t) if at_head and name not in words and "/" in t else None
        if glued:
            name = "cmd"
        if at_head and name == "npm" and _npm_exec(toks, i):
            name = "npx"
        if at_head and name in words:
            args: list[str] = [glued.group(2)] if glued else []
            for k in range(origin[i] + 1, len(raw)):   # 자르기(raw[r:])는 머리마다 남은 글을 베낀다 — 자리로 돈다
                if raw[k] in SEPARATORS or len(args) > budget:
                    break
                args.append(raw[k])
            budget -= len(args)
            if budget < 0:
                return f"명령(셸 낱말 머리 뒤 인자가 합쳐 {MAX_HEAD_ARGS:,}개를 넘어 다 보지 못한 것)"
            inners, too_many = _inner_commands(name, args)
            if too_many and not strict:
                return f"명령({name} 의 위치 인자 후보가 {PS_MAX_CANDIDATES}개를 넘어 펼쳐 보지 못한 것)"
            for inner in inners:
                reason = git_write_reason(inner, depth + 1, SHELL_KIND[name], walk) if inner else None
                if reason:
                    return reason
        if name == "gh" and at_head:
            reason = _gh_reason(raw[origin[i] + 1:origin[i] + 1 + MAX_REST])
            if reason:
                return reason
        if name == "git" and at_head:
            # 날 토큰만 건너뛴 판 · 괄호 짝을 맞춘 판 — 어느 쪽이든 걸리면 낸다(닫히는 쪽). 자리가 같으면 한 번만 본다(T-20)
            flat, deep = (_git_sub(toks, origin, bare, i, nested, subs) for nested in (False, True))
            if 0 <= flat < len(toks) and _subst_sub(toks[flat]) and 0 <= deep < len(toks) and _plain_word(toks[deep]):
                flat = deep              # 평평한 판이 옵션 값의 치환 묶음 안에서 멈췄다(git -C $(dirname $(pwd)) log)
            for j in dict.fromkeys((flat, deep)):
                if j in seen:
                    continue
                seen.add(j)
                reason = _git_reason(toks, origin, bare, j, ps)
                if reason:
                    return reason
        i += 1           # 하위 명령 자리도 다시 본다 — 감싸는 명령의 «sudo -u git git push» 에서 둘째 git 이 머리다
    return None


def _npm_exec(toks: list[str], i: int) -> bool:
    """``toks[i]``(npm)의 명령이 exec(줄임 ``exe`` · 별칭 ``x``)인가(T-55 사실 7). 앞 옵션(``--yes`` · ``-y``)을 건너뛴다.
    ``=`` 없는 옵션 뒤 낱말은 그 값일 수도 명령일 수도 있어(``--prefix . exec``) 다음 낱말도 본다(닫히는 쪽)."""
    value = False
    for t in toks[i + 1:]:
        if t in BREAKS:
            return False
        if t.startswith("-"):
            value = "=" not in t
            continue
        if t.lower() in ("x", "exe", "exec"):
            return True
        if not value:
            return False
        value = False
    return False


def _subst_sub(t: str) -> bool:
    """하위 명령 자리의 토큰이 치환 · 괄호로 연 묶음인가(셸이 하위 명령을 만든다)."""
    return t in ("$(", "@(", "(", "{") or t.startswith("`")


def _plain_word(t: str) -> bool:
    """명령 낱말 자리에 올 수 있는 보통 토큰인가(구분자 · 괄호 · 치환이 아니다)."""
    return bool(t) and t not in BREAKS and not _subst_sub(t) and not t.startswith(LITERAL)


def _git_sub(toks: list[str], origin: list[int], bare: list[str], i: int, nested: bool,
             memo: dict[tuple[int, bool], int]) -> int:
    """``toks[i]``(git)의 하위 명령 자리. 전역 옵션(붙여 쓴 값 · 따로 쓴 값 포함)과 리다이렉션(붙여 쓴 대상 · 따로 쓴 대상
    포함)을 낱말 단위로 건너뛴다(``_skip_word``). 낱말이 ``MAX_WORD_TOKENS`` 를 넘으면 -1.

    걷기는 걷는 자리에서만 정해진다. 그래서 지나간 자리마다 끝난 자리를 ``memo``(같은 토큰 목록 안에서만 쓴다)에 적고,
    적힌 자리에 닿으면 거기서 멈춘다 — 머리가 수천 개여도 걷기는 합쳐 한 번이다(S10 재검토)."""
    j = i + 1
    path: list[int] = []
    while 0 <= j < len(toks):
        if (j, nested) in memo:
            j = memo[(j, nested)]
            break
        path.append(j)
        t = toks[j]
        if t.startswith("-"):
            j = _skip_word(toks, origin, bare, j, nested)
            if 0 <= j < len(toks) and toks[j - 1] in GIT_GLOBAL_OPT_WITH_ARG:
                j = _skip_word(toks, origin, bare, j, nested)   # 값(-C "$(pwd)" · -C (Get-Location))
        elif _redirect_span(t) and t not in BREAKS:            # git 2>/dev/null push(T-22 ④) · git 2>"$(mktemp)" push
            span = _redirect_span(t)
            j = _skip_word(toks, origin, bare, j, nested)
            if span == 2 and 0 <= j < len(toks):               # «> 대상» — 따로 쓴 대상 낱말
                j = _skip_word(toks, origin, bare, j, nested)
        else:
            break
    for p in path:
        memo[(p, nested)] = j
    return j


def _git_rest(toks: list[str], origin: list[int], bare: list[str], j: int, nested: bool) -> tuple[list[str], bool]:
    """하위 명령 ``toks[j]`` 뒤의 인자(리다이렉션 뺌 · ``MAX_REST`` 개까지)와, 상한에 닿았는가.

    인자 자리의 치환 · 괄호는 값을 모르는 인자(``SUBST_ARG``)로 센다. 리다이렉션 대상은 낱말 단위로 건너뛴다(``nested`` 판 —
    S10 재검토: 날 토큰만 건너뛴 판은 ``git tag > $(mktemp) v1`` 의 대상 안 ``)`` 에서 멈춰 ``v1`` 을 놓쳤다). 대상을 다 읽지 못하면
    값을 모르는 인자로 센다(닫히는 쪽).
    """
    rest: list[str] = []
    k = j + 1
    while k < len(toks) and toks[k] not in SEPARATORS and toks[k] not in CLOSERS:
        t = toks[k]
        if len(rest) >= MAX_REST:
            return rest, True
        if t in OPENERS or t.startswith("`"):
            rest.append(SUBST_ARG)
            break
        span = _redirect_span(t)
        if span:                         # 리다이렉션은 인자가 아니다(git tag 2>/dev/null · git tag *>$null 은 목록 보기다)
            k = _skip_word(toks, origin, bare, k, nested)
            if span == 2 and 0 <= k < len(toks):         # «> f» 꼴이면 대상 낱말도 건너뛴다
                k = _skip_word(toks, origin, bare, k, nested)
            if k < 0:
                rest.append(SUBST_ARG)
                break
            continue
        rest.append(t)
        k += 1
    return rest, False


def _git_reason(toks: list[str], origin: list[int], bare: list[str], j: int, ps: bool = True) -> Optional[str]:
    """``toks[j]`` 를 git 의 하위 명령으로 보고 쓰기면 그 사유를, 아니면 None. ``j`` 가 -1 이면 옵션 값을 다 읽지 못했다.

    하위 명령 뒤 인자(``_git_rest``)는 리다이렉션 대상을 날 토큰만 건너뛴 판과 괄호 짝을 맞춘 판으로 모두 본다(tag · branch ·
    remote · config 만 · 어느 쪽이든 걸리면 낸다). 인자 자리의 치환 · 괄호(``git tag $(cat VERSION)`` · PowerShell
    ``git config k ('')``)는 값을 모르는 인자(``SUBST_ARG``)로 센다 — tag · branch · remote · config 는 쓰기로 본다(S10).
    """
    if j < 0:
        return f"git <옵션 값이 날 토큰 {MAX_WORD_TOKENS}개를 넘어 하위 명령을 읽지 못한 것>"
    if j >= len(toks):
        return None
    sub = toks[j]
    if sub[-4:].lower() == ".exe":
        sub = sub[:-4]   # Git for Windows 는 하위 명령 끝 .exe 를 떼고 돈다(git commit.exe · S10 셋째 반증). 대소문자는 가리지 않는다(닫히는 쪽)
    brace = any("," in g or ".." in g for g in BRACE_GROUP_RE.findall(bare[origin[j]]))
    if _subst_sub(sub) and (ps or sub != "{" or brace):   # bash 의 펼치지 않는 { 는 글자다(파이썬 f-글 "git {x}" · S12)
        return "git <치환으로 만든 하위 명령>"   # git $(echo push) · git `echo push` · PowerShell git (echo push)(T-22 ⑤)
    if brace:
        return "git <중괄호 펼침으로 만든 하위 명령>"   # git pu{sh,} · git {commit,-m,x}(S10)
    if sub in GIT_WRITE:
        rest = _git_rest(toks, origin, bare, j, False)[0]
        if not (sub in ("stash", "worktree") and rest[:1] in (["list"], ["show"])):
            return f"git {sub}"
        return None
    if sub not in ("tag", "branch", "remote", "config"):
        return None
    for nested in (False, True):
        reason = _rest_reason(sub, *_git_rest(toks, origin, bare, j, nested))
        if reason:
            return reason
    return None


def _gh_reason(args: list[str]) -> Optional[str]:
    """``gh`` 뒤 날 토큰이 머지면 그 사유(0.6.0). ``gh pr merge`` 와 ``gh api`` 의 머지만 본다 — 푸시 없이 기본 브랜치를 바꾼다.

    ``gh api`` 는 엔드포인트(``…/pulls/<번호>/merge`` · ``…/merges``)와 GraphQL 머지 변이를 본다. 읽기(GET)는 통과시킨다.
    방식을 적지 않으면 gh 는 값(``-f`` · ``-F`` · ``--input``)이 있을 때 POST 로 보낸다. 파일로 준 질의(``-F query=@f``)는 못 본다.
    값 안의 머지 경로(댓글 본문)도 막는다. 날 토큰으로는 엔드포인트 자리를 가리지 못한다(닫히는 쪽).
    """
    args = [a.strip("'\"") for a in itertools.takewhile(lambda a: a not in SEPARATORS, args)]
    words: list[str] = []
    skip = False
    for a in args:
        if skip:
            skip = False
        elif a.startswith("-"):
            skip = a in GH_VALUE_OPTS
        else:
            words.append(a.rstrip(")}"))
    if words[:2] == ["pr", "merge"]:
        return None if args[:3] in (["pr", "merge", "--help"], ["pr", "merge", "-h"]) else "gh pr merge(머지)"
    if words[:1] != ["api"]:
        return None
    if any(a.rstrip(")}").endswith("graphql") for a in args) and any(GH_MERGE_MUTATION_RE.search(a) for a in args):
        return "gh api(GraphQL 머지)"
    path = any(GH_MERGE_PATH_RE.search(a) for a in args) or GH_MERGE_SUBST_RE.search(" ".join(args))
    method = next((m.group(1) or (args[i + 1] if i + 1 < len(args) else "") for i, a in enumerate(args)
                   for m in [GH_METHOD_RE.fullmatch(a)] if m), "")
    write = method.upper() not in ("GET", "HEAD") if method else any(GH_FIELD_RE.match(a) for a in args)
    return "gh api(머지)" if write and path else None


def _rest_reason(sub: str, rest: list[str], full: bool) -> Optional[str]:
    """tag · branch · remote · config 의 인자가 쓰기면 그 사유.

    tag · branch 는 지우기 · 바꾸기 옵션이 있거나, 목록 옵션 없이 위치 인자(치환 포함)가 있으면 쓰기다(S10 재검토 — git 2.53 은
    ``git tag --sort=refname v1`` · ``git tag --column t1`` · ``git branch -v b1`` 에서 이름을 만든다). 옵션은 git 처럼 읽는다
    (``_git_options`` · S10 셋째 반증 — ``git tag -m -l v1`` 의 ``-l`` 은 메시지 · ``-dr`` 은 ``-d -r`` · ``--del`` 은 ``--delete`` ·
    ``--sort committerdate`` 의 값은 이름이 아니다). branch 의 ``-a`` · ``-r`` 은 종류 거르개다 — 위치 인자가 있으면 git 이 거부한다.
    치환(``SUBST_ARG``)은 옵션 값 자리에 있어도 위치 인자로 센다(``_git_rest`` 가 치환에서 읽기를 멈춰 뒤를 모른다 · 닫히는 쪽).
    remote 는 옵션을 건너뛴 첫 인자가 쓰기 하위 명령이면 쓰기다(``git remote -v add``). config 는 ``_config_writes`` 다.
    """
    if not rest:
        return None
    if sub in ("tag", "branch"):
        opts, pos = _git_options(rest, TAG_SPEC if sub == "tag" else BRANCH_SPEC)
        named = bool(pos) or SUBST_ARG in rest
        if sub == "tag" and ("delete" in opts or (named and not opts & TAG_LIST)):
            return "git tag(만들기 · 지우기)"
        if sub == "branch" and (opts & BRANCH_WRITE_OPTS or (named and not opts & BRANCH_LIST)):
            return "git branch(만들기 · 지우기 · 바꾸기)"
    elif sub == "remote":
        first = next((r for r in rest if not r.startswith("-")), "")
        if first in ("add", "remove", "rm", "rename", "set-url", "set-head", "set-branches", "prune", SUBST_ARG):
            return f"git remote {'<치환>' if first == SUBST_ARG else first}"
    elif full or _config_writes(rest):
        return "git config(값 쓰기)"
    return None


def _deny_extra(patterns: tuple[str, ...], command: str) -> Optional[str]:
    """``guard.extra_deny`` 정규식에 걸리면 그 사유. 정규식은 설정 읽기(config.load)가 이미 검사했다."""
    for pat in patterns:
        if re.search(pat, command):
            return f"설정 guard.extra_deny 에 걸렸다: {pat}"
    return None


def _config_for(ev: dict) -> tuple[Optional[str], Optional[cfgmod.Config], str]:
    """사건의 저장소 설정을 읽는다.

    설정은 사건 ``cwd`` 에서 위로 찾는다. 못 찾으면 세션을 연 폴더(``CLAUDE_PROJECT_DIR``)에서 한 번 더 찾는다(T-19 · 훅 넷 모두).
    Bash 도구의 ``cd`` 로 cwd 가 설정 있는 저장소 밖으로 나간 뒤 그 저장소를 겨눈 git 쓰기(``git -C`` · ``cd … &&``)가
    가드 없이 돌지 않게 한다. 대가로 설정 없는 다른 저장소의 git 쓰기도 세션 저장소의 설정으로 거부된다(닫히는 쪽).
    둘 다 없으면 프로세스 cwd 에서 찾는다.

    Returns:
        (저장소 루트, 설정, 오류 요약). 설정 파일이 없으면 ``(None, None, "")`` 이다.
        파일이 있는데 읽지 못하면 ``(루트, None, 오류 요약)`` 이다. ConfigError 가 아닌 예외도 같다.
    """
    starts = [s for s in (ev.get("cwd"), os.environ.get("CLAUDE_PROJECT_DIR")) if s] or [os.getcwd()]
    root = next((r for r in map(cfgmod.find_root, starts) if r is not None), None)
    if root is None:
        return None, None, ""
    try:
        return root, cfgmod.load(root), ""
    except cfgmod.ConfigError as e:
        return root, None, str(e).splitlines()[0][:300]
    except Exception as e:  # noqa: BLE001 — 설정 읽기의 예상 밖 예외에도 가드는 기본 규칙으로 돈다(fail-closed). 사유는 문구로 남긴다
        return root, None, f"{type(e).__name__}: {e}".splitlines()[0][:300]


def _open_refusal(ev: dict, root: str, cfg: cfgmod.Config, cmd: str, shell: str) -> Optional[str]:
    """설정이 연 커밋 · 푸시만 든 명령이면 None, 아니면 까닭(``gitallow.refuse``).

    세션을 연 폴더(``CLAUDE_PROJECT_DIR``)에 다른 설정이 있으면 열지 않는다 — cwd 가 다른 저장소나 다른 워크트리로 옮겨 가도
    그곳의 설정으로 커밋하지 않게 한다.
    """
    session = os.environ.get("CLAUDE_PROJECT_DIR") or root
    home = cfgmod.find_root(session)
    try:
        if home is not None and not os.path.samefile(home, root):
            return f"지금 폴더의 설정({root})이 세션을 연 폴더({home})의 것이 아니다 — 그 폴더로 돌아가서 한다"
    except OSError as e:
        return f"세션을 연 폴더를 읽지 못했다({e})"
    try:
        return gitallow.refuse(cmd, shell, ev.get("cwd"), cfg, lambda part: git_write_reason(part, shell=shell), session if home else None)
    except Exception as e:                    # cli 는 훅 예외를 exit 0 으로 삼킨다. 여기서 새면 막던 명령이 지나간다
        return f"허용 판정이 멈췄다({type(e).__name__}: {e})"


def _deny_text(reason: str, rule: str, cfg: Optional[cfgmod.Config], why: Optional[str]) -> str:
    """거부 문구의 앞부분. 커밋 · 푸시를 열지 않은 저장소의 문구는 0.5.0 과 같다."""
    opened = [] if cfg is None else (["사용자가 요청한 커밋(`git commit -F <메시지 파일>`)"] if cfg.guard_allow_commit else []) + (
        [f"브랜치 {' · '.join(cfg.guard_push_branches)} 의 푸시(`git push -u <원격> <브랜치>`)"] if cfg.guard_push_branches else [])
    if not opened:
        return (f"closed-loop-dev 가드: 에이전트는 {reason} 을 실행하지 않는다({rule}). "
                "읽기 전용 git(status · diff · log · show · blame)은 된다. 커밋 · 푸시 · 태그는 명령 초안만 사용자에게 준다.")
    return (f"closed-loop-dev 가드: 이 명령은 실행하지 않는다 — {reason}({rule})." + (f" 까닭: {why}." if why else "")
            + f" 이 저장소가 에이전트에게 연 것: {' · '.join(opened)}. 그 밖의 git 쓰기와 태그 · 머지는 명령 초안만 사용자에게 준다.")


def pre_bash() -> int:
    """PreToolUse 가드. 셸 도구(Bash · PowerShell)는 명령의 git 쓰기를, EnterWorktree 와 격리(``AGENT_ISOLATION``)를 건
    Agent 호출은 worktree 만들기를 거부한다(T-47). 격리가 아닌 Agent 호출은 설정을 읽기 전에 끝낸다(Agent 호출마다 훅이 돈다)."""
    ev = _read_event()
    tool = str(ev.get("tool_name") or "")
    tin = ev.get("tool_input") if isinstance(ev.get("tool_input"), dict) else {}
    iso = str(tin.get("isolation") or "")
    worktree = tool == "EnterWorktree" or (tool in AGENT_TOOLS and iso in AGENT_ISOLATION)
    if tool in AGENT_TOOLS and not worktree:
        return 0
    root, cfg, err = _config_for(ev)
    if root is None:
        return 0
    cmd = "" if worktree else str(tin.get("command") or "")
    # 설정을 못 읽었으면 기본 규칙으로 돈다(git_write 기본값 · extra_deny 없음). 가드만 fail-closed 다
    git_on = cfg.guard_git if cfg is not None else cfgmod.GUARD_GIT_DEFAULT
    extra = cfg.guard_extra_deny if cfg is not None else ()
    shell = {"Bash": "bash", "PowerShell": "ps"}.get(tool, "")   # 모르면 두 셸을 다 본다
    git_reason = why = None
    if worktree:
        reason = f"git worktree 만들기({tool} 도구{'' if tool == 'EnterWorktree' else f' · isolation={iso}'})" if git_on else None
    else:
        git_reason = git_write_reason(cmd, shell=shell) if git_on else None
        if git_reason and cfg is not None and (cfg.guard_allow_commit or cfg.guard_push_branches):
            why = _open_refusal(ev, root, cfg, cmd, shell)
            git_reason = git_reason if why else None
        reason = git_reason or _deny_extra(extra, cmd)
    if reason:
        rule = (".claude/rules/cld-git.md" if os.path.isfile(os.path.join(root, ".claude", "rules", "cld-git.md"))
                else "closed-loop-dev git 가드 · 설정 guard.git_write")
        text = _deny_text(reason, rule, cfg, why)
        if worktree:
            text += (" 격리된 사본이 필요하면 `python .cld/harness/cld.py tree <rev> --out <스크래치>` 로 만든 사본에서 돈다"
                     "(에이전트는 읽기 전용으로 띄운다).")
        elif git_reason and ("\n" in cmd or "\r" in cmd):
            # V6(사용자 결정 2026-12-13): 줄마다 판(줄은 \n · \r 로 나눈다)은 heredoc · here-string 본문의 글 줄도 명령으로
            # 읽어 닫히는 쪽으로 틀린다(T-55 사실 12 · 16 · 19). 화면만 보고 대안을 찾게 원인과 대안을 적는다(스킬 cld-severity 1 절)
            text += (" 여러 줄 명령이면 heredoc · here-string · 여러 줄 따옴표 인자의 글 줄을 명령으로 읽었을 수 있다. git 쓰기가 아닌 글"
                     "(문서 · 메시지 초안 · git 을 읽기만 하는 분석 스크립트)은 Write 도구로 파일에 쓰고, 스크립트는 그 파일로"
                     " 돌린다(`python a.py`). git 쓰기는 파일로 옮겨 돌리지 않는다.")
        if err:
            text += f" 설정 오류: {err}"
        _emit({"hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": text,
        }})
    return 0


def session_start() -> int:
    ev = _read_event()
    root, cfg, err = _config_for(ev)
    if root is None:
        return 0
    if cfg is None:         # 모델 문맥과 함께 사용자 화면에도 알린다(T-40 ③ — 0.4.0 까지는 모델 문맥뿐이었다)
        _emit({"systemMessage": _config_error_message(err), "hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": (
            f"[closed-loop-dev] 설정 오류: {err}\n  하네스 명령은 멈춘다. git 가드는 기본 규칙(guard.git_write=true · 커밋과 푸시를 열지 않음 · extra_deny 없음)으로 돈다. "
            ".cld/config.toml 을 고친다.")}})
        mark = _once_marker(ev, "config")
        if mark is not None:            # 이 세션의 Stop 훅이 같은 알림을 다시 띄우지 않게
            _touch(mark)
        return 0
    if not cfg.hook_session_start:
        return 0
    try:                    # 장부 줄은 따로 읽는다 — 장부 · git 오류가 셋의 상태 문맥까지 지우지 않게
        repo: Optional[str] = statusmod.collect_repo(cfg)
    except Exception as e:  # noqa: BLE001 — 훅은 세션을 막지 않는다. 사유는 그 줄에 남긴다
        repo = f"⚠ 검증 장부 줄을 읽지 못했다: {type(e).__name__}: {e}"
    try:                    # 위치 줄도 따로 읽는다 — 까닭은 장부 줄과 같다
        place: Optional[str] = statusmod.collect_place(cfg)
    except Exception as e:  # noqa: BLE001 — 훅은 세션을 막지 않는다. 사유는 그 줄에 남긴다
        place = f"⚠ 위치 줄을 읽지 못했다: {type(e).__name__}: {e}"
    try:                    # 장부 줄은 짧은 꼴의 맨 끝 줄이다(render_all) — 따로 붙여 자를 때도 남긴다(T-29)
        text = statusmod.render_all(cfg, statusmod.collect_all(cfg), short=True, place=place)
    except Exception as e:  # noqa: BLE001 — 훅은 세션을 막지 않는다. 사유는 문맥으로 남긴다
        text = f"[closed-loop-dev] 상태를 읽지 못했다: {type(e).__name__}: {e}"
    ledger_line = f"\n  {repo}" if repo else ""
    tail = ("\n  폐루프: 마스터 세션(일정 · 프롬프트 · 결정) → 디벨롭 세션(프롬프트로 연다 · 한 Phase) → 독립 검증 세션(필요할 때만 · 출하 직전 필수)"
            " → 마스터 세션. 분석 세션(마스터가 열 때만 · 질문 하나)은 확인하지 않은 사실을 재서 리포트로 마스터 세션에 돌려준다."
            " 프롬프트(cld-head)나 작업 배정(다른 에이전트 · 도구가 준 지시)으로 시작한 세션은 마스터 세션이 아니다. 받은 범위만 한다."
            " 둘 다 없이 주 작업 폴더에서 연 세션이 마스터 세션이다(스킬 cld-master). 규칙: .claude/rules/cld-*.md")
    if len(text) + len(ledger_line) + len(tail) > CONTEXT_MAX:
        cut = "\n  … 잘렸다 — 전체는 `python .cld/harness/cld.py status`"
        if len(ledger_line) > CONTEXT_MAX // 4:          # 장부 줄이 상한을 다 먹지 않게(실제 줄은 백여 자)
            ledger_line = ledger_line[:CONTEXT_MAX // 4 - 1] + "…"
        text = text[:max(0, CONTEXT_MAX - len(tail) - len(cut) - len(ledger_line))].rstrip() + cut
    _emit({"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": text + ledger_line + tail}})
    return 0


def _changed(cfg: cfgmod.Config) -> Optional[list[str]]:
    """바뀐 파일(설정 루트 기준 · ``/``). git 을 못 읽으면 None.

    ``git status --porcelain`` 의 경로는 늘 git 최상위 기준이다. 설정 루트가 최상위의 하위 폴더면 ``code_paths``
    (설정 루트 기준)와 맞지 않으므로 ``rev-parse --show-prefix`` 접두를 떼고, 설정 루트 밖 파일은 뺀다(T-15).
    루트가 최상위면 접두가 비어 그대로다. 접두의 대소문자는 ``core.ignorecase`` 에 따라 가린다(``cfgmod.strip_git_prefix``).
    """
    try:
        pre = subprocess.run(["git", "-C", cfg.root, "rev-parse", "--show-prefix"], capture_output=True, text=True,
                             encoding="utf-8", timeout=20)
        ic = subprocess.run(["git", "-C", cfg.root, "config", "--bool", "--default", "false", "--get", "core.ignorecase"],
                            capture_output=True, text=True, encoding="utf-8", timeout=20)
        r = subprocess.run(["git", "-C", cfg.root, "-c", "core.quotepath=false", "status", "--porcelain", "-z", "--untracked-files=all"],
                           capture_output=True, text=True, encoding="utf-8", timeout=20)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if pre.returncode != 0 or r.returncode != 0:
        return None
    # 따옴표 없는 UTF-8 · 끝 «/» (폴더 이름의 앞뒤 공백은 남긴다). 디스크의 대소문자로 낸다 — status 의 추적 파일은 색인 꼴이다
    prefix = pre.stdout.rstrip("\n")
    ignorecase = ic.stdout.strip() == "true"
    # -z: 항목은 NUL 로 끝나고 따옴표가 없다. 이름 바꿈 · 복사(R · C)는 «XY 새 경로» 다음 항목이 옛 경로다 —
    # 지금 있는 새 경로를 쓴다(mtime 판정이 그 파일을 읽는다)
    out: list[str] = []
    toks = r.stdout.split("\0")
    i = 0
    while i < len(toks):
        t = toks[i]
        i += 1
        if len(t) < 4:
            continue
        rel = cfgmod.strip_git_prefix(t[3:], prefix, ignorecase)
        if rel is not None:
            out.append(rel)
        if "R" in t[:2] or "C" in t[:2]:
            i += 1
    return out


def _config_error_message(err: str) -> str:
    """설정을 못 읽었을 때 사용자 화면(systemMessage)에 띄울 글(T-40 ③)."""
    return (f"[closed-loop-dev] 설정 오류: {err} — git 가드는 기본 규칙(guard.git_write=true · 커밋과 푸시를 열지 않음 · extra_deny 없음)으로 돈다. "
            "하네스 명령은 멈춘다. .cld/config.toml 을 고친다(`python .cld/harness/cld.py doctor`).")


def stop() -> int:
    ev = _read_event()
    if ev.get("stop_hook_active"):
        return 0
    root, cfg, err = _config_for(ev)
    if root is not None and cfg is None:
        # 설정을 못 읽는다 — 세션마다 한 번 사용자에게 알린다(T-40 ③). 세션 시작 뒤 cd 로 들어간 폴더의 깨진 설정도 여기서 보인다.
        # 세션 id 가 없으면 응답마다 알리게 되므로 알리지 않는다. 표식은 인수인계 알림과 따로 둔다(서로 삼키지 않게)
        mark = _once_marker(ev, "config")
        if mark is not None and not os.path.exists(mark):
            _emit({"systemMessage": _config_error_message(err)})
            _touch(mark)
        return 0
    if cfg is None or not cfg.hook_stop_reminder or not cfg.code_paths:
        return 0
    sets = [ds for ds in cfg.active_sets() if ds.handover]
    if not sets:
        return 0
    changed = _changed(cfg)
    if not changed:
        return 0
    norm = [c.replace("\\", "/") for c in changed]
    code = [c for c in norm if any(c == p.rstrip("/") or c.startswith(p.rstrip("/") + "/") for p in cfg.code_paths)]
    if code and not any(_handover_touched(cfg, ds.handover, norm, code) for ds in sets):
        mark = _once_marker(ev)
        if mark is not None and os.path.exists(mark):
            return 0      # 이 세션에서 이미 알렸다 — 응답마다 알리면 소음이 된다
        where = " · ".join(dict.fromkeys(ds.handover for ds in sets))     # 두 셋이 같은 인수인계를 가리키면 한 번
        _emit({"systemMessage": (f"[closed-loop-dev] 코드 {len(code)}개 파일이 바뀌었는데 인수인계({where})가 그대로입니다. "
                                 "디벨롭 세션이면 커밋 전에 맨 위 항목을 쓰게 하세요(`cld.py handover new` · `check`). "
                                 "이 세션에서는 한 번만 알립니다.")})
        if mark is not None:
            _touch(mark)
    return 0


def _touch(mark: str) -> None:
    """알림 표식 파일을 만든다. 못 만들면 다음 응답에 다시 알린다(훅은 세션을 막지 않는다)."""
    try:
        with open(mark, "w", encoding="utf-8") as f:
            f.write("1")
    except OSError:
        pass


def _handover_touched(cfg: cfgmod.Config, handover: str, changed: list[str], code: list[str]) -> bool:
    """인수인계가 고쳐졌는가.

    저장소 안의 추적 파일이면 git status 의 바뀐 파일(``changed`` — 설정 루트 기준 · ``/``)에 있는가로 본다.
    추적하지 않는 파일과 저장소 밖 파일은 mtime 이 바뀐 코드 파일(``code``) 가운데 가장 이른 mtime 보다 뒤인가로 본다.
    git 은 ``.gitignore`` 된 파일을 목록에 싣지 않고(늘 «그대로»), 아직 add 하지 않은 파일은 늘 ``??`` 로 싣기(늘 «고쳤다»)
    때문이다(T-12 · S10 — 추적 파일 판정은 그대로다). 추적 여부를 못 읽으면 git 목록으로 본다(0.4.0 과 같다).
    코드 파일의 mtime 을 하나도 못 읽으면(모두 지워졌다) 고치지 않은 것으로 본다(알림은 막지 않는다).
    """
    abs_ho = cfg.path(handover)
    try:
        rel = os.path.relpath(abs_ho, cfg.root).replace("\\", "/")
    except ValueError:            # Windows 에서 드라이브가 다르다
        rel = ".."
    if rel != ".." and not rel.startswith("../"):
        try:
            ls = subprocess.run(["git", "--literal-pathspecs", "-C", cfg.root, "ls-files", "-z", "--", rel], capture_output=True,
                                timeout=20)
        except (OSError, subprocess.TimeoutExpired):
            return rel in changed
        if ls.returncode != 0 or ls.stdout.strip(b"\0"):
            return rel in changed
    times = []
    for c in code:
        try:
            times.append(os.path.getmtime(os.path.join(cfg.root, c)))
        except OSError:
            continue
    try:
        return bool(times) and os.path.getmtime(abs_ho) >= min(times)
    except OSError:
        return False


def _once_marker(ev: dict, kind: str = "reminded") -> Optional[str]:
    """세션당 한 번 알림 표식 파일 경로(세션 id 가 없으면 None). ``kind`` 는 알림 종류(인수인계 «reminded» · 설정 오류 «config»)."""
    sid = re.sub(r"[^0-9A-Za-z_-]", "", str(ev.get("session_id") or ""))[:80]
    if not sid:
        return None
    return os.path.join(tempfile.gettempdir(), f"cld_stop_{kind}_{sid}")


def pre_compact() -> int:
    """압축 요약에 남길 것을 stdout 글로 낸다(JSON 아님). 설정 파일이 있으면 깨졌어도 낸다 — 지시는 설정 값을 쓰지 않는다."""
    root, _cfg, _err = _config_for(_read_event())
    if root is None:
        return 0
    sys.stdout.write(COMPACT_INSTRUCTIONS + "\n")
    sys.stdout.flush()
    return 0


def main(which: str) -> int:
    return {"pre-bash": pre_bash, "session-start": session_start, "stop": stop, "pre-compact": pre_compact}[which]()
