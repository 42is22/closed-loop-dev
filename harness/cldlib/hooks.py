# -*- coding: utf-8 -*-
"""Claude Code 훅 진입점 — stdin 으로 사건 JSON 을 받고 stdout 으로 JSON 을 낸다.

    session-start : 설정이 있으면 활성 문서 셋마다 폐루프 상태를 추가 문맥으로 넣는다(``CONTEXT_MAX`` 자 안쪽).
                    설정을 못 읽으면 그 오류를 넣는다.
    pre-bash      : Bash · PowerShell 도구에서 에이전트의 git 쓰기(commit · push · tag 만들기 · reset …)를 거부한다
                    (설정 guard.git_write). 설정이 깨졌으면 기본 규칙(git_write=true · extra_deny 없음)으로 돈다.
    stop          : 코드가 바뀌었는데 활성 셋의 인수인계가 하나도 안 바뀌었으면 사용자에게 알린다(막지 않는다).
                    저장소 안 인수인계는 git status 로, 저장소 밖 인수인계는 mtime 으로 본다
                    (바뀐 코드 파일 가운데 가장 이른 mtime 보다 뒤면 고쳤다).

    pre-compact   : 설정이 있으면 압축 요약에 남길 것(``COMPACT_INSTRUCTIONS``)을 stdout 글로 낸다.
                    Claude Code 는 PreCompact 훅의 stdout 을 압축 요약의 지시로 쓴다(exit 0 · 10,000자 안).

🔴 git 가드는 실수 방지 가드레일이지 보안 경계가 아니다. 명령 문자열을 토큰으로 볼 뿐이다.
``bash -c`` · ``pwsh -Command``(약어 · 위치 인자 포함) · ``cmd /c`` · ``Invoke-Expression`` 의 인자와
``$(…)`` · ``@(…)`` · 백틱 치환의 안은 명령으로 다시 보지만, ``python -c …`` · 스크립트 파일 ·
``-EncodedCommand`` · 변수에 담은 명령으로 부르면 지나간다. 규칙(.claude/rules/cld-git.md)이 우선이다.
설정 파일이 없는 저장소에서는 네 훅 모두 아무것도 하지 않는다(exit 0 · 출력 없음).
"""
from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
from typing import Optional

from . import config as cfgmod
from . import status as statusmod

# 에이전트가 하지 않는 git 하위 명령(작업 트리 · 이력 · 원격을 바꾼다)
GIT_WRITE = {"commit", "push", "reset", "clean", "checkout", "restore", "stash", "rebase", "merge", "cherry-pick",
             "switch", "revert", "am", "apply", "pull", "worktree", "filter-branch", "gc", "prune", "update-ref"}
GIT_GLOBAL_OPT_WITH_ARG = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--exec-path"}
SEPARATORS = {"&&", "||", ";", "|", "&", "\n"}
# 토큰 앞에 붙으면 떼어 구분자로 본다($( · @( · <( · >( 를 ( 보다 먼저 본다). & 는 PowerShell 호출 연산자(&git · &{ … })다.
# 셸 낱말의 인자는 뗀 토큰이 아니라 shlex 가 자른 날 토큰으로 모은다(_scan) — 따옴표 인자 "& { git push }" 가 잘리지 않게
OPENERS = ("$(", "@(", "<(", ">(", "&", "(", "{")
CLOSERS = (")", "}")                 # 토큰 끝에 붙으면 떼어 구분자로 본다
BREAKS = SEPARATORS | set(OPENERS) | set(CLOSERS)
HEAD_PREFIX = ("sudo", "env", "command", "exec", "time")
SHELL_WORDS = {"bash", "sh", "pwsh", "powershell", "cmd", "invoke-expression", "iex"}   # 인자를 명령으로 다시 본다
# 셸 낱말이 부르는 셸의 종류. "bash" 는 \ 가 이스케이프다. "ps"(PowerShell · cmd)는 \ 가 글자다
SHELL_KIND = {"bash": "bash", "sh": "bash", "pwsh": "ps", "powershell": "ps", "invoke-expression": "ps", "iex": "ps", "cmd": "ps"}
# T-05: 머리 자리에서 건너뛰는 앞말 — 셸 낱말(bash 의 if · then · do · !)과 감싸는 명령(인자로 명령을 돌린다)
KEYWORDS = {"if", "then", "do", "else", "elif", "while", "until", "!"}
WRAPPERS = {"sudo", "doas", "env", "command", "exec", "time", "nohup", "timeout", "xargs", "nice", "ionice", "stdbuf", "builtin"}
# 어디에 있든 다음 토큰이 명령 머리다(PowerShell 대입 · 복합 대입 · find -exec)
AFTER_ANY = {"=", "+=", "-=", "*=", "/=", "%=", "??=", "-exec", "-execdir", "-ok", "-okdir"}
ASSIGN_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=")       # bash 의 앞 대입(GIT_EDITOR=true git …)
PS_ASSIGN_RE = re.compile(r"(\$[\w:]+)((?:[-+*/%]|\?\?)?=)(.*)", re.S)   # PowerShell 의 붙여 쓴 대입($x=git · $x+=git …)
CAST_RE = re.compile(r"\[[\w.]+\](?=[($@&{])")          # PowerShell 의 형 변환 앞말([void](git push))
HEREDOC_RE = re.compile(r"<<-?[ \t]*(['\"]?)([A-Za-z_][\w.-]*)\1")    # bash heredoc 시작 — _spans 가 따옴표 · 주석 밖에서만 본다
HERESTRING_END = {"'": re.compile(r"\r?\n[ \t]*'@"), '"': re.compile(r"\r?\n[ \t]*\"@")}   # PowerShell here-string 끝
REDIRECT_RE = re.compile(r"(\d*|&)?(>>?|<)(&\d*)?")       # 리다이렉션(2>/dev/null · 2>&1 · &>f · > f) — git 의 인자가 아니다
CONFIG_WRITE = {"--unset", "--unset-all", "--add", "--replace-all", "--rename-section", "--remove-section", "--edit", "-e"}
CONFIG_WRITE_SUB = {"edit", "set", "unset", "rename-section", "remove-section"}   # git 2.46+ 의 config 하위 명령
PS_NO_VALUE = {"-noprofile", "-nop", "-noninteractive", "-noni", "-nologo", "-nol", "-noexit", "-noe", "-sta", "-mta", "-login", "-l"}
PS_MAX_CANDIDATES = 8                # PowerShell 위치 인자 후보 상한. 넘으면 거부한다(닫히는 쪽 · 후보마다 남은 글을 다시 보는 시간을 막는다)
MAX_DEPTH = 16                       # 셸 낱말 · 치환을 펼치는 깊이 상한. 넘으면 거부한다(닫히는 쪽 · RecursionError · 시간 초과로 열리지 않게)
TAG_READ = {"-l", "--list", "--contains", "--no-contains", "--points-at", "--merged", "--no-merged", "-v", "--verify"}
CONTINUATION_RE = re.compile(r"[\\`]\r?\n")   # 줄 이음 꼴: bash 의 \ · PowerShell 의 ` 바로 뒤 줄바꿈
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


def _tokenize(command: str, escape: bool = True) -> tuple[list[str], list[int], list[str]]:
    """명령을 토큰으로 자른다. (토큰, 토큰마다 그것이 나온 날 토큰 번호, 날 토큰)을 돌려준다.

    날 토큰은 shlex 가 자른 그대로다(셸 낱말의 인자를 모을 때 쓴다). 구분자(&& · ; · | · 줄바꿈)는 따로 떼어 토큰으로 둔다.
    토큰 앞의 ``(`` · ``$(`` · ``@(`` · ``<(`` · ``&`` · ``{`` 와 끝의 ``)`` · ``}`` 도 떼어 따로 둔다(PowerShell ``(git push)`` ·
    ``&git push`` · ``&{ git push }`` 꼴). ``&>``(리다이렉션)의 ``&`` 는 떼지 않는다. PowerShell 의 붙여 쓴 대입 ``$x=git`` ·
    ``$x+=git`` 은 ``$x`` · ``=`` · ``git`` 으로 가르고, 형 변환 ``[void](`` 은 뗀다. 빈 인자(``''``)는 빈 토큰으로 남긴다.
    따옴표 안의 줄바꿈은 인자 글자로 남는다.

    Args:
        command: 명령 글.
        escape: 거짓이면 ``\\`` 를 이스케이프로 보지 않는다(PowerShell — 따옴표 없는 ``C:\\Git\\cmd\\git.exe``).
    """
    spaced = re.sub(r"(&&|\|\||;|\||\n)", r" \1 ", command)
    try:
        lex = shlex.shlex(spaced, posix=True)
        lex.whitespace = " \t\r"          # 줄바꿈은 공백이 아니라 구분자다(shlex.split 은 줄바꿈을 공백으로 먹는다)
        lex.whitespace_split = True
        lex.commenters = ""               # shlex.split 과 같게 # 를 주석으로 보지 않는다
        if not escape:
            lex.escape = ""
        raw = list(lex)
    except ValueError:
        raw = [t for t in re.split(r"[ \t\r]+", spaced) if t]
    out: list[str] = []
    origin: list[int] = []
    for r, t in enumerate(raw):
        start = len(out)
        if t == "":
            out.append("")
        else:
            m = PS_ASSIGN_RE.fullmatch(t)
            if m:
                out += [m.group(1), m.group(2)]
                t = m.group(3)
            c = CAST_RE.match(t)
            if c:
                t = t[c.end():]
            while t.startswith(OPENERS) and not t.startswith("&>"):
                p = next(o for o in OPENERS if t.startswith(o))
                out.append(p)
                t = t[len(p):]
            tail: list[str] = []
            while t.endswith(CLOSERS):
                tail.append(t[-1])
                t = t[:-1]
            if t:
                out.append(t)
            out.extend(reversed(tail))
        origin += [r] * (len(out) - start)
    return out, origin, raw


def _tokens(command: str, escape: bool = True) -> list[str]:
    """``_tokenize`` 의 토큰만."""
    return _tokenize(command, escape)[0]


def _exe(token: str) -> str:
    """토큰의 실행 파일 이름(소문자 · ``.exe`` 를 뗀다). ``/`` 와 ``\\`` 를 모두 경로 구분자로 본다."""
    base = re.split(r"[\\/]", token)[-1].lower()
    return base[:-4] if base.endswith(".exe") else base


def _ps_flag(a: str) -> str:
    """PowerShell 매개변수 꼴(``-x`` · ``--x`` · ``/x``)이면 ``-x`` 소문자로, 아니면 빈 문자열."""
    return "-" + a.lower().lstrip("-/") if len(a) > 1 and a[0] in "-/" else ""


def _inner_commands(shell: str, args: list[str]) -> tuple[list[str], bool]:
    """셸을 부르는 낱말의 인자 가운데 명령으로 돌 문자열들과, 후보가 너무 많아 다 보지 않았는가.

    bash · sh 는 ``-c``(``-lc`` 같은 묶음 포함 · 뒤의 ``--`` 는 뗀다) 뒤, cmd 는 ``/c`` · ``/k``(붙여 쓴 ``/cgit`` 포함) 뒤,
    Invoke-Expression · iex 는 인자 전부(앞의 ``-Command`` 는 뗀다)다. pwsh · powershell 은 ``-Command`` 와 그 약어
    (``-c`` · ``-Com`` — 고유 접두어를 받는다) 뒤를 먼저 낸다. 위치를 가리지 않고 찾는다(0.2.x 와 같다).
    위치 인자도 명령 후보다(powershell.exe 의 기본은 -Command). 첫 위치 인자 앞이 값을 받을 수 있는 매개변수
    (``-ExecutionPolicy Bypass``)면 다음 위치 인자부터의 판도 낸다. ``PS_MAX_CANDIDATES`` 를 넘으면 참을 돌려준다(거부).
    ``-Command`` · ``-File`` 뒤의 위치 인자는 위치 후보가 아니다.
    """
    if shell in ("invoke-expression", "iex"):
        return [" ".join(args[1:] if args and args[0].lower() == "-command" else args)], False
    if shell in ("pwsh", "powershell"):
        out: list[str] = []
        for j, a in enumerate(args):
            flag = _ps_flag(a)
            if flag and "-command".startswith(flag) and len(flag) >= 2:
                out.append(" ".join(args[j + 1:]))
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
        return out + [" ".join(args[j:]) for j in starts[:PS_MAX_CANDIDATES]], len(starts) > PS_MAX_CANDIDATES
    for j, a in enumerate(args):
        low = a.lower()
        if shell in ("bash", "sh") and re.fullmatch(r"-[A-Za-z]*c[A-Za-z]*", a):
            rest = args[j + 1:]
            return [" ".join(rest[1:] if rest[:1] == ["--"] else rest)], False
        if shell == "cmd" and low.startswith(("/c", "/k")):
            return [" ".join(([a[2:]] if len(a) > 2 else []) + args[j + 1:])], False
    return [], False


def _spans(text: str, quotes: bool = True, ps: bool = False) -> tuple[list[str], bool]:
    """바깥쪽 치환의 안 글과, 끝에서 따옴표 · 괄호가 맞았는가.

    치환은 ``$( … )`` · ``@( … )`` · ``<( … )`` · ``>( … )`` 와 bash 의 백틱이다. ``ps`` 가 참이면 PowerShell 로 읽는다:
    백틱은 이스케이프이고 ``\\`` 는 글자다. 거짓이면 bash 로 읽는다: ``\\`` 가 이스케이프이고 백틱은 치환이다.
    ``quotes`` 가 참이면 작은따옴표 안 · 낱말 머리 ``#`` 주석 · ``<# … #>``(PowerShell)은 펼치지 않는다. 큰따옴표 안은 펼친다.
    따옴표 · 주석 밖의 heredoc(bash · ``<<'EOF'`` 은 본문을 펼치지 않고 ``<<EOF`` 는 따옴표를 글자로 보고 펼친다)과
    here-string(PowerShell · ``@' … '@`` 은 펼치지 않고 ``@" … "@`` 은 펼친다)도 가린다. 안쪽 치환은 부른 쪽이 다시 펼친다.
    """
    out: list[str] = []
    stack: list[tuple[str, int]] = []        # ("'" · '"' · "(" 치환 · "p" 치환 안 보통 괄호 · "`", 시작 위치)
    pending: list[tuple[str, bool]] = []     # 이 줄 끝에서 읽을 heredoc(끝말, 따옴표 붙음)
    esc = "`" if ps else "\\"
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        nxt = text[i + 1] if i + 1 < n else ""
        top = stack[-1][0] if stack else ""
        if c == "\n" and pending and not top:
            i += 1
            for delim, quoted in pending:
                start, body = i, None
                while i < n:
                    j = text.find("\n", i)
                    end = n if j < 0 else j
                    if text[i:end].strip() == delim:
                        body, i = text[start:i], end
                        break
                    i = n if j < 0 else j + 1
                if not quoted:
                    out.extend(_spans(text[start:] if body is None else body, quotes=False, ps=ps)[0])
            pending = []
            continue
        if top == "'":
            if c == "'":
                stack.pop()
            i += 1
            continue
        if c == esc:
            i += 2
            continue
        if quotes and not top:
            if c == "#" and (i == 0 or text[i - 1] in " \t\r\n;"):
                j = text.find("\n", i)
                i = n if j < 0 else j
                continue
            if ps and c == "<" and nxt == "#":
                j = text.find("#>", i + 2)
                i = n if j < 0 else j + 2
                continue
            if not ps and c == "<" and nxt == "<" and text[i + 2:i + 3] != "<" and (i == 0 or text[i - 1] != "<"):
                m = HEREDOC_RE.match(text, i)
                if m:
                    pending.append((m.group(2), bool(m.group(1))))
                    i = m.end()
                    continue
            if ps and c == "@" and nxt in "'\"" and text[i + 2:i + 3] in ("\n", "\r"):
                m = HERESTRING_END[nxt].search(text, i + 2)
                if nxt == '"':
                    out.extend(_spans(text[i + 2:m.start() if m else n], quotes=False, ps=True)[0])
                i = m.end() if m else n
                continue
        if quotes and c == "'" and top != '"':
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
        elif c == "(" and top in ("(", "p"):
            stack.append(("p", i))
        elif c == ")" and top in ("(", "p"):
            kind, start = stack.pop()
            if kind == "(" and not any(k in ("(", "`") for k, _ in stack):
                out.append(text[start:i])
        elif c == "`" and not ps:             # bash 는 큰따옴표 안의 백틱도 펼친다
            if top == "`":
                _, start = stack.pop()
                if not any(k in ("(", "`") for k, _ in stack):
                    out.append(text[start:i])
            else:
                stack.append(("`", i + 1))
        i += 1
    return out, not stack


def _substitutions(command: str, shell: str = "") -> list[str]:
    """명령에서 펼칠 치환의 안 글(바깥쪽만 · 겹친 것은 한 번).

    셸이 bash 면 bash 로, ps 면 PowerShell 로, 모르면 둘 다로 읽는다(``_spans``). 끝에서 따옴표 · 괄호가 맞지 않으면
    가려 읽지 못한 글이므로 따옴표를 무시하고 한 번 더 펼친다(닫히는 쪽).
    """
    out: list[str] = []
    for ps in {"bash": (False,), "ps": (True,)}.get(shell, (False, True)):
        found, balanced = _spans(command, quotes=True, ps=ps)
        out += found
        if not balanced:
            out += _spans(command, quotes=False, ps=ps)[0]
    return list(dict.fromkeys(out))


def git_write_reason(command: str, depth: int = 0, shell: str = "", _memo: Optional[dict] = None) -> Optional[str]:
    """명령 안에 에이전트가 하지 않는 git 쓰기가 있으면 그 사유를, 없으면 None.

    줄 끝의 ``\\`` · ``` ` ``` 는 줄 이음(bash · PowerShell)일 수도, 줄 끝 글자(PowerShell 경로 끝 ``\\`` ·
    bash 치환을 닫는 ``` ` ``)일 수도 있다. 토큰만으로는 가를 수 없어 이은 판과 끊은 판을 모두 본다.
    여러 줄이면 명령 전체와 함께 줄 하나하나도 본다. 주석 속 ``'``(Let's · Don't)가 짝을 이뤄 따옴표로 읽히면
    그 사이 줄이 인자 하나로 묶이기 때문이다. 치환(``$( … )`` · ``@( … )`` · ``<( … )`` · 백틱)의 안도 명령으로 본다
    (셸이 펼치는 자리만 — ``_substitutions``). 어느 하나라도 걸리면 낸다(닫히는 쪽).
    같은 (명령 · 깊이 · 셸)은 한 번만 본다 — 판이 둘로 갈려도 깊이마다 갑절로 늘지 않게(S5 재검토).

    Args:
        command: 명령 글.
        depth: 셸 낱말 · 치환을 펼친 깊이. ``MAX_DEPTH`` 를 넘으면 펼쳐 보지 못하므로 거부 사유를 낸다.
        shell: 명령을 돌리는 셸. ``"bash"`` 면 ``\\`` 를 이스케이프로만 본다. ``"ps"``(PowerShell · cmd)나 ``""``(모름)이면
            ``\\`` 를 글자로 본 판도 본다(따옴표 없는 ``C:\\Git\\cmd\\git.exe``).
    """
    if depth > MAX_DEPTH:
        return f"명령(셸 낱말 · 치환이 {MAX_DEPTH}겹 넘게 중첩되어 펼쳐 보지 못한 것)"
    memo: dict = {} if _memo is None else _memo
    key = (command, depth, shell)
    if key in memo:
        return memo[key]
    memo[key] = None
    reason: Optional[str] = None
    variants = [command]
    if CONTINUATION_RE.search(command):      # 재귀하지 않는다 — 줄 끝 \ 가 수천 개여도 판은 둘이다
        variants = [CONTINUATION_RE.sub(" ", command), CONTINUATION_RE.sub(lambda m: m.group(0)[1:], command)]
    for v in variants:
        for part in [v, *(v.splitlines() if "\n" in v or "\r" in v else ())]:
            reason = reason or _reason_in(part, depth, shell, memo)
    for inner in ([] if reason else _substitutions(command, shell)):   # 바깥쪽 치환만 — 안쪽은 한 겹 깊이에서 다시 펼친다
        reason = reason or (git_write_reason(inner, depth + 1, shell, memo) if inner.strip() else None)
    memo[key] = reason
    return reason


def _heads(toks: list[str]) -> set[int]:
    """앞말 뒤의 명령 머리 자리(T-05). ``_scan`` 의 옛 머리 판정(구분자 · HEAD_PREFIX 바로 뒤)에 더한다.

    구분자 · ``AFTER_ANY`` 뒤에서 bash 대입(``A=B``)과 셸 낱말(``then`` · ``!``)을 건너뛴 첫 토큰이 머리다.
    그 머리가 감싸는 명령(``timeout`` · ``xargs`` · ``sudo -u x`` …)이면 옵션 꼴을 가리지 않고, 그 뒤 같은 명령 안의
    git · 셸 낱말 토큰을 모두 머리로 본다(닫히는 쪽 — ``xargs echo git push`` 는 거부된다).
    """
    out: set[int] = set()
    expect, wrap = True, False
    for i, t in enumerate(toks):
        if t in BREAKS or t in AFTER_ANY:
            expect, wrap = True, False
            continue
        if wrap:
            if _exe(t) == "git" or _exe(t) in SHELL_WORDS:
                out.add(i)
            continue
        if not expect or ASSIGN_RE.match(t) or t in KEYWORDS:
            continue
        out.add(i)
        wrap, expect = _exe(t) in WRAPPERS, False
    return out


def _reason_in(command: str, depth: int = 0, shell: str = "", memo: Optional[dict] = None) -> Optional[str]:
    """한 판(명령 전체 또는 줄 하나)에서 git 쓰기를 찾는다.

    ``\\`` 가 있고 셸이 bash 가 아니면 PowerShell 처럼 이스케이프 없이 자른 판도 본다. bash 에서 그 판을 보면
    ``"{\\"t\\":\\"git commit\\"}"`` 같은 JSON 글의 ``\\"`` 가 따옴표를 닫아 글 속 git 을 머리로 잘못 본다(S5 검토).
    """
    for escape in [True, *([False] if "\\" in command and shell != "bash" else [])]:
        reason = _scan(*_tokenize(command, escape), depth, shell, {} if memo is None else memo)
        if reason:
            return reason
    return None


def _config_writes(rest: list[str]) -> bool:
    """``git config`` 의 인자(리다이렉션 뺌)가 값 쓰기인가. 이름 하나뿐이면 읽기다(``git config user.name``).

    읽기 꼴: ``--get`` · ``--list`` 등 · 하위 명령 ``get`` · ``list`` · 이름 하나. 쓰기 꼴: 쓰기 옵션 · 쓰기 하위 명령(``edit`` ·
    ``set`` …) · 이름과 값(빈 값 ``''`` 포함 · ``--`` 뒤는 모두 이름 · 값으로 센다).
    """
    if any(r in ("--get", "--list", "-l", "--get-all", "--show-origin") for r in rest):
        return False
    if "--" in rest:
        k = rest.index("--")
        names = [r for r in rest[:k] if not r.startswith("-")] + rest[k + 1:]
    else:
        names = [r for r in rest if not r.startswith("-")]
    if names[:1] in (["get"], ["list"]):
        return False
    return len(names) != 1 or names[0] in CONFIG_WRITE_SUB or any(r in CONFIG_WRITE for r in rest)


def _scan(toks: list[str], origin: list[int], raw: list[str], depth: int, shell: str = "",
          memo: Optional[dict] = None) -> Optional[str]:
    """토큰에서 git 쓰기를 찾는다. 셸을 부르는 낱말의 인자(날 토큰)는 그 셸의 종류로 git_write_reason 에서 다시 본다."""
    heads = _heads(toks)
    i = 0
    while i < len(toks):
        t = toks[i]
        name = _exe(t)
        at_head = i == 0 or toks[i - 1] in BREAKS or toks[i - 1] in HEAD_PREFIX or i in heads
        if at_head and name in SHELL_WORDS:
            args: list[str] = []
            for a in raw[origin[i] + 1:]:
                if a in SEPARATORS:
                    break
                args.append(a)
            inners, too_many = _inner_commands(name, args)
            if too_many:
                return f"명령(PowerShell 위치 인자 후보가 {PS_MAX_CANDIDATES}개를 넘어 펼쳐 보지 못한 것)"
            for inner in inners:
                reason = git_write_reason(inner, depth + 1, SHELL_KIND[name], memo) if inner else None
                if reason:
                    return reason
        if name == "git" and at_head:
            j = i + 1
            while j < len(toks) and toks[j].startswith("-"):
                j += 2 if toks[j] in GIT_GLOBAL_OPT_WITH_ARG else 1
            if j < len(toks):
                sub = toks[j]
                rest = []
                k = j + 1
                while k < len(toks) and toks[k] not in BREAKS:
                    r = REDIRECT_RE.match(toks[k])
                    if r:                            # 리다이렉션은 인자가 아니다(git tag 2>/dev/null 은 목록 보기다)
                        k += 2 if r.end() == len(toks[k]) and not r.group(3) else 1   # «> f» 꼴이면 대상 토큰도 건너뛴다
                        continue
                    rest.append(toks[k])
                    k += 1
                first = rest[0] if rest else ""
                if sub in ("stash", "worktree") and first in ("list", "show"):
                    pass
                elif sub in GIT_WRITE:
                    return f"git {sub}"
                if sub == "tag" and rest and not (first in TAG_READ or first.startswith(("--sort=", "-n", "--format="))):
                    return "git tag(만들기 · 지우기)"
                if sub == "branch" and rest and rest[0] not in ("-a", "-r", "-v", "-vv", "--list", "-l", "--show-current", "--contains", "--merged", "--no-merged") and not rest[0].startswith("--sort"):
                    return "git branch(만들기 · 지우기 · 바꾸기)"
                if sub == "remote" and rest and rest[0] in ("add", "remove", "rm", "rename", "set-url", "prune"):
                    return f"git remote {rest[0]}"
                if sub == "config" and rest and _config_writes(rest):
                    return "git config(값 쓰기)"
        i += 1           # 하위 명령 자리도 다시 본다 — 감싸는 명령의 «sudo -u git git push» 에서 둘째 git 이 머리다
    return None


def _deny_extra(patterns: tuple[str, ...], command: str) -> Optional[str]:
    """``guard.extra_deny`` 정규식에 걸리면 그 사유. 정규식은 설정 읽기(config.load)가 이미 검사했다."""
    for pat in patterns:
        if re.search(pat, command):
            return f"설정 guard.extra_deny 에 걸렸다: {pat}"
    return None


def _config_for(ev: dict) -> tuple[Optional[str], Optional[cfgmod.Config], str]:
    """사건의 저장소 설정을 읽는다.

    Returns:
        (저장소 루트, 설정, 오류 요약). 설정 파일이 없으면 ``(None, None, "")`` 이다.
        파일이 있는데 읽지 못하면 ``(루트, None, 오류 요약)`` 이다. ConfigError 가 아닌 예외도 같다.
    """
    start = ev.get("cwd") or os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd()
    root = cfgmod.find_root(start)
    if root is None:
        return None, None, ""
    try:
        return root, cfgmod.load(root), ""
    except cfgmod.ConfigError as e:
        return root, None, str(e).splitlines()[0][:300]
    except Exception as e:  # noqa: BLE001 — 설정 읽기의 예상 밖 예외에도 가드는 기본 규칙으로 돈다(fail-closed). 사유는 문구로 남긴다
        return root, None, f"{type(e).__name__}: {e}".splitlines()[0][:300]


def pre_bash() -> int:
    ev = _read_event()
    root, cfg, err = _config_for(ev)
    if root is None:
        return 0
    cmd = ((ev.get("tool_input") or {}).get("command") or "")
    # 설정을 못 읽었으면 기본 규칙으로 돈다(git_write 기본값 · extra_deny 없음). 가드만 fail-closed 다
    git_on = cfg.guard_git if cfg is not None else cfgmod.GUARD_GIT_DEFAULT
    extra = cfg.guard_extra_deny if cfg is not None else ()
    shell = {"Bash": "bash", "PowerShell": "ps"}.get(str(ev.get("tool_name") or ""), "")   # 모르면 두 셸을 다 본다
    reason = (git_write_reason(cmd, shell=shell) if git_on else None) or _deny_extra(extra, cmd)
    if reason:
        rule = (".claude/rules/cld-git.md" if os.path.isfile(os.path.join(root, ".claude", "rules", "cld-git.md"))
                else "closed-loop-dev git 가드 · 설정 guard.git_write")
        text = (f"closed-loop-dev 가드: 에이전트는 {reason} 을 실행하지 않는다({rule}). "
                "읽기 전용 git(status · diff · log · show · blame)은 된다. 커밋 · 푸시 · 태그는 명령 초안만 사용자에게 준다.")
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
    if cfg is None:
        _emit({"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": (
            f"[closed-loop-dev] 설정 오류: {err}\n  하네스 명령은 멈춘다. git 가드는 기본 규칙(guard.git_write=true · extra_deny 없음)으로 돈다. "
            ".cld/config.toml 을 고친다.")}})
        return 0
    if not cfg.hook_session_start:
        return 0
    try:                    # 장부 줄은 따로 읽는다 — 장부 · git 오류가 셋의 상태 문맥까지 지우지 않게
        repo: Optional[str] = statusmod.collect_repo(cfg)
    except Exception as e:  # noqa: BLE001 — 훅은 세션을 막지 않는다. 사유는 그 줄에 남긴다
        repo = f"⚠ 검증 장부 줄을 읽지 못했다: {type(e).__name__}: {e}"
    try:                    # 장부 줄은 짧은 꼴의 맨 끝 줄이다(render_all) — 따로 붙여 자를 때도 남긴다(T-29)
        text = statusmod.render_all(cfg, statusmod.collect_all(cfg), short=True)
    except Exception as e:  # noqa: BLE001 — 훅은 세션을 막지 않는다. 사유는 문맥으로 남긴다
        text = f"[closed-loop-dev] 상태를 읽지 못했다: {type(e).__name__}: {e}"
    ledger_line = f"\n  {repo}" if repo else ""
    tail = ("\n  폐루프: 마스터 세션(일정 · 프롬프트 · 결정) → 디벨롭 세션(프롬프트로 연다 · 한 Phase) → 독립 검증 세션(필요할 때만 · 출하 직전 필수)"
            " → 마스터 세션. 분석 세션(마스터가 열 때만 · 질문 하나)은 확인하지 않은 사실을 재서 리포트로 마스터 세션에 돌려준다."
            " 프롬프트(cld-head) 없이 연 세션은 마스터 세션이다(스킬 cld-master). 규칙: .claude/rules/cld-*.md")
    if len(text) + len(ledger_line) + len(tail) > CONTEXT_MAX:
        cut = "\n  … 잘렸다 — 전체는 `python .cld/harness/cld.py status`"
        if len(ledger_line) > CONTEXT_MAX // 4:          # 장부 줄이 상한을 다 먹지 않게(실제 줄은 백여 자)
            ledger_line = ledger_line[:CONTEXT_MAX // 4 - 1] + "…"
        text = text[:max(0, CONTEXT_MAX - len(tail) - len(cut) - len(ledger_line))].rstrip() + cut
    _emit({"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": text + ledger_line + tail}})
    return 0


def _changed(cfg: cfgmod.Config) -> Optional[list[str]]:
    try:
        r = subprocess.run(["git", "-C", cfg.root, "-c", "core.quotepath=false", "status", "--porcelain", "-z", "--untracked-files=all"],
                           capture_output=True, text=True, encoding="utf-8", timeout=20)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if r.returncode != 0:
        return None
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
        out.append(t[3:])
        if "R" in t[:2] or "C" in t[:2]:
            i += 1
    return out


def stop() -> int:
    ev = _read_event()
    if ev.get("stop_hook_active"):
        return 0
    _root, cfg, _err = _config_for(ev)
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
            try:
                with open(mark, "w", encoding="utf-8") as f:
                    f.write("1")
            except OSError:
                pass
    return 0


def _handover_touched(cfg: cfgmod.Config, handover: str, changed: list[str], code: list[str]) -> bool:
    """인수인계가 고쳐졌는가.

    저장소 안이면 git status 의 바뀐 파일(``changed`` — 저장소 루트 기준 · ``/``)에 있는가로 본다.
    저장소 밖이면 git 이 보지 못하므로 mtime 이 바뀐 코드 파일(``code``) 가운데 가장 이른 mtime 보다 뒤인가로 본다.
    코드 파일의 mtime 을 하나도 못 읽으면(모두 지워졌다) 고치지 않은 것으로 본다(알림은 막지 않는다).
    """
    abs_ho = cfg.path(handover)
    try:
        rel = os.path.relpath(abs_ho, cfg.root).replace("\\", "/")
    except ValueError:            # Windows 에서 드라이브가 다르다
        rel = ".."
    if rel != ".." and not rel.startswith("../"):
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


def _once_marker(ev: dict) -> Optional[str]:
    """세션당 한 번 알림 표식 파일 경로(세션 id 가 없으면 None — 그때는 매번 알린다)."""
    sid = re.sub(r"[^0-9A-Za-z_-]", "", str(ev.get("session_id") or ""))[:80]
    if not sid:
        return None
    return os.path.join(tempfile.gettempdir(), f"cld_stop_reminded_{sid}")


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
