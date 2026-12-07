# -*- coding: utf-8 -*-
"""Claude Code 훅 진입점 — stdin 으로 사건 JSON 을 받고 stdout 으로 JSON 을 낸다.

    session-start : 설정이 있으면 활성 문서 셋마다 폐루프 상태를 추가 문맥으로 넣는다(``CONTEXT_MAX`` 자 안쪽).
                    설정을 못 읽으면 그 오류를 넣는다.
    pre-bash      : Bash · PowerShell 도구에서 에이전트의 git 쓰기(commit · push · tag 만들기 · reset …)를 거부한다
                    (설정 guard.git_write). 설정이 깨졌으면 기본 규칙(git_write=true · extra_deny 없음)으로 돈다.
    stop          : 코드가 바뀌었는데 활성 셋의 인수인계가 하나도 안 바뀌었으면 사용자에게 알린다(막지 않는다).
                    저장소 안 인수인계는 git status 로, 저장소 밖 인수인계는 mtime 으로 본다
                    (바뀐 코드 파일 가운데 가장 이른 mtime 보다 뒤면 고쳤다).

🔴 git 가드는 실수 방지 가드레일이지 보안 경계가 아니다. 명령 문자열을 토큰으로 볼 뿐이다.
``bash -c`` · ``pwsh -Command`` · ``cmd /c`` · ``Invoke-Expression`` 의 인자는 명령으로 다시 보지만,
``python -c …`` · 스크립트 파일로 부르면 지나간다. 규칙(.claude/rules/cld-git.md)이 우선이다.
설정 파일이 없는 저장소에서는 세 훅 모두 아무것도 하지 않는다(exit 0 · 출력 없음).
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
OPENERS = ("$(", "(", "{")           # 토큰 앞에 붙으면 떼어 구분자로 본다($( 를 ( 보다 먼저 본다)
CLOSERS = (")", "}")                 # 토큰 끝에 붙으면 떼어 구분자로 본다
BREAKS = SEPARATORS | set(OPENERS) | set(CLOSERS)
HEAD_PREFIX = ("sudo", "env", "command", "exec", "time")
SHELL_WORDS = {"bash", "sh", "pwsh", "powershell", "cmd", "invoke-expression", "iex"}   # 인자를 명령으로 다시 본다
TAG_READ = {"-l", "--list", "--contains", "--no-contains", "--points-at", "--merged", "--no-merged", "-v", "--verify"}
CONTINUATION_RE = re.compile(r"[\\`]\r?\n")   # 줄 이음 꼴: bash 의 \ · PowerShell 의 ` 바로 뒤 줄바꿈
CONTEXT_MAX = 4000                            # 세션 시작 문맥 상한(자). Claude Code 의 additionalContext 상한은 10,000자다


def _read_event() -> dict:
    try:
        raw = sys.stdin.read()
        return json.loads(raw) if raw.strip() else {}
    except (json.JSONDecodeError, OSError):
        return {}


def _emit(obj: dict) -> None:
    sys.stdout.write(json.dumps(obj, ensure_ascii=False))
    sys.stdout.flush()


def _tokens(command: str) -> list[str]:
    """명령을 토큰으로 자른다.

    구분자(&& · ; · | · 줄바꿈)는 따로 떼어 토큰으로 둔다. 토큰 앞의 ``(`` · ``$(`` · ``{`` 와
    끝의 ``)`` · ``}`` 도 떼어 따로 둔다(PowerShell ``(git push)`` · ``& { git push }`` 꼴).
    따옴표 안의 줄바꿈은 인자 글자로 남는다.
    """
    spaced = re.sub(r"(&&|\|\||;|\||\n)", r" \1 ", command)
    try:
        lex = shlex.shlex(spaced, posix=True)
        lex.whitespace = " \t\r"          # 줄바꿈은 공백이 아니라 구분자다(shlex.split 은 줄바꿈을 공백으로 먹는다)
        lex.whitespace_split = True
        lex.commenters = ""               # shlex.split 과 같게 # 를 주석으로 보지 않는다
        raw = list(lex)
    except ValueError:
        raw = [t for t in re.split(r"[ \t\r]+", spaced) if t]
    out: list[str] = []
    for t in raw:
        while t.startswith(OPENERS):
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
    return out


def _exe(token: str) -> str:
    """토큰의 실행 파일 이름(소문자 · ``.exe`` 를 뗀다). ``/`` 와 ``\\`` 를 모두 경로 구분자로 본다."""
    base = re.split(r"[\\/]", token)[-1].lower()
    return base[:-4] if base.endswith(".exe") else base


def _inner_command(shell: str, args: list[str]) -> str:
    """셸을 부르는 낱말의 인자 가운데 명령으로 돌 문자열. 없으면 빈 문자열.

    bash · sh 는 ``-c``(``-lc`` 같은 묶음 포함) 뒤, pwsh · powershell 은 ``-c`` · ``-Command`` 뒤,
    cmd 는 ``/c`` · ``/k`` 뒤, Invoke-Expression · iex 는 인자 전부(앞의 ``-Command`` 는 뗀다)다.
    """
    if shell in ("invoke-expression", "iex"):
        return " ".join(args[1:] if args and args[0].lower() == "-command" else args)
    for j, a in enumerate(args):
        low = a.lower()
        if ((shell in ("bash", "sh") and re.fullmatch(r"-[A-Za-z]*c[A-Za-z]*", a))
                or (shell in ("pwsh", "powershell") and low in ("-c", "-command"))
                or (shell == "cmd" and low in ("/c", "/k"))):
            return " ".join(args[j + 1:])
    return ""


def git_write_reason(command: str) -> Optional[str]:
    """명령 안에 에이전트가 하지 않는 git 쓰기가 있으면 그 사유를, 없으면 None.

    줄 끝의 ``\\`` · ``` ` ``` 는 줄 이음(bash · PowerShell)일 수도, 줄 끝 글자(PowerShell 경로 끝 ``\\`` ·
    bash 치환을 닫는 ``` ` ``)일 수도 있다. 토큰만으로는 가를 수 없어 이은 판과 끊은 판을 모두 본다.
    여러 줄이면 명령 전체와 함께 줄 하나하나도 본다. 주석 속 ``'``(Let's · Don't)가 짝을 이뤄 따옴표로 읽히면
    그 사이 줄이 인자 하나로 묶이기 때문이다. 어느 하나라도 걸리면 낸다(닫히는 쪽).
    """
    variants = [command]
    if CONTINUATION_RE.search(command):      # 재귀하지 않는다 — 줄 끝 \ 가 수천 개여도 판은 둘이다
        variants = [CONTINUATION_RE.sub(" ", command), CONTINUATION_RE.sub(lambda m: m.group(0)[1:], command)]
    for v in variants:
        for part in [v, *(v.splitlines() if "\n" in v or "\r" in v else ())]:
            reason = _reason_in(part)
            if reason:
                return reason
    return None


def _reason_in(command: str) -> Optional[str]:
    """한 판(명령 전체 또는 줄 하나)의 토큰에서 git 쓰기를 찾는다. 셸을 부르는 낱말의 인자는 git_write_reason 으로 다시 본다."""
    toks = _tokens(command)
    i = 0
    while i < len(toks):
        t = toks[i]
        name = _exe(t)
        at_head = i == 0 or toks[i - 1] in BREAKS or toks[i - 1] in HEAD_PREFIX
        if at_head and name in SHELL_WORDS:
            args: list[str] = []
            k = i + 1
            while k < len(toks) and toks[k] not in BREAKS:
                args.append(toks[k])
                k += 1
            inner = _inner_command(name, args)
            reason = git_write_reason(inner) if inner else None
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
                if sub == "config" and rest and not any(r in ("--get", "--list", "-l", "--get-all", "--show-origin") for r in rest):
                    return "git config(값 쓰기)"
            i = j
        i += 1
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
    reason = (git_write_reason(cmd) if git_on else None) or _deny_extra(extra, cmd)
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
    try:
        text = statusmod.render_all(cfg, statusmod.collect_all(cfg), short=True, repo=repo)
    except Exception as e:  # noqa: BLE001 — 훅은 세션을 막지 않는다. 사유는 문맥으로 남긴다
        text = f"[closed-loop-dev] 상태를 읽지 못했다: {type(e).__name__}: {e}"
    tail = ("\n  폐루프: 마스터 세션(일정 · 프롬프트 · 결정) → 디벨롭 세션(프롬프트로 연다 · 한 Phase) → 독립 검증 세션(필요할 때만 · 출하 직전 필수)"
            " → 마스터 세션. 프롬프트(cld-head) 없이 연 세션은 마스터 세션이다(스킬 cld-master). 규칙: .claude/rules/cld-*.md")
    if len(text) + len(tail) > CONTEXT_MAX:
        cut = "\n  … 잘렸다 — 전체는 `python .cld/harness/cld.py status`"
        text = text[:CONTEXT_MAX - len(tail) - len(cut)].rstrip() + cut
    _emit({"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": text + tail}})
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


def main(which: str) -> int:
    return {"pre-bash": pre_bash, "session-start": session_start, "stop": stop}[which]()
