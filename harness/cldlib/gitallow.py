# -*- coding: utf-8 -*-
"""git 가드가 막은 명령 가운데 설정이 연 커밋 · 푸시만 가려낸다(``[guard] allow_commit`` · ``push_branches`` · 0.6.0).

가드(``hooks.git_write_reason``)의 판정은 그대로 둔다. 사유가 나왔고 두 키 가운데 하나가 켜졌을 때만 ``refuse`` 가 명령 전체를
처음부터 다시 읽는다. 읽는 법은 가드와 반대다. 가드는 쓰기처럼 보이면 막고, 여기서는 **아는 꼴만 통과시킨다**(닫힌 목록):

- 글: 글자 낱말과 따옴표만. 변수 · 치환 · 묶음 · heredoc · 파일로 보내는 리다이렉션이 하나라도 있으면 거부한다.
- 이음: ``&&`` · ``||`` · ``;`` · ``|`` · 줄바꿈. 같은 줄에 올 수 있는 것은 맨 앞의 ``cd``, 가드가 막지 않는 ``git`` · ``gh``,
  셸의 상태를 바꾸지 않는 보기 명령(``COMPANIONS``)뿐이다.
- 커밋: 새 커밋 만들기만(``COMMIT_FLAGS``). 푸시: 원격 이름과 브랜치를 명령에 적은 꼴만(``PUSH_FLAGS``).
- 자리: 설정 루트와 같은 작업 폴더. 세션을 연 폴더도 그 작업 폴더여야 한다. 커밋은 설정에 문서 자리로 적힌 다른 저장소도 된다(사용자 결정 2026-12-19).

판정에 필요한 저장소 상태(최상위 폴더 · 원격 이름 · 브랜치 · 푸시 설정)는 git 으로 읽기만 한다. 읽지 못하면 거부한다.
이 판정도 실수 방지 장치다. 사용자가 커밋을 요청했는지는 알 수 없다.
"""
from __future__ import annotations

import fnmatch
import os
import re
import time
from dataclasses import dataclass
from typing import Callable, NoReturn, Optional

from . import tree
from .config import Config

PROTECTED = ("main", "master")        # push_branches 에 맞아도 막는다. 원격의 기본 브랜치도 더한다(_Repo.targets)
GIT_SECONDS = 5.0                      # git 읽기를 모두 합친 상한(초). 훅 시간(10초)을 넘기면 Claude Code 가 명령을 그냥 돌린다
# 셸의 상태(폴더 · 환경 · 별칭)를 바꾸지 않고 출력만 하는 명령. 같은 줄에 함께 올 수 있다
COMPANIONS = {"bash": {"echo", "ls", "pwd", "cat", "head", "tail", "grep", "wc", "true"},
              "ps": {"echo", "ls", "dir", "pwd", "cat", "gc", "select", "write-output", "write-host", "get-content", "get-childitem",
                     "get-location", "select-object", "select-string", "out-null", "out-string"}}
CD = {"bash": {"cd"}, "ps": {"cd", "set-location"}}
# 이 변수가 있으면 git 이 명령에 적힌 폴더가 아닌 저장소 · 색인 · 설정을 쓴다
GIT_ENV = ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY", "GIT_NAMESPACE",
           "GIT_CONFIG_PARAMETERS", "GIT_CONFIG_COUNT")
REDIRECT = {"bash": re.compile(r"(?:[12]?>&[12]|[12&]?>{1,2}[ \t]*/dev/null)(?=[\s;&|]|$)"),
            "ps": re.compile(r"(?:[2*]>&1|[12*]?>{1,2}[ \t]*\$null)(?=[\s;&|]|$)", re.I)}
PS_CURLY = "‘’‚‛“”„"                   # PowerShell 은 굽은 따옴표도 따옴표로 읽는다
COMMIT_FLAGS = {"all": "a", "quiet": "q", "verbose": "v", "signoff": "s", "only": "o", "include": "i"}     # 긴 이름 → 짧은 이름
PUSH_FLAGS = {"-u", "--set-upstream", "-q", "--quiet", "-v", "--verbose", "--progress", "--no-progress", "--porcelain",
              "-n", "--dry-run", "--no-follow-tags", "--no-recurse-submodules"}
BRANCH_RE = re.compile(r"(?!.*(?:\.\.|@\{|//|\.lock$))[^\s\x00-\x1f\x7f~^:?*\[\\/.-][^\s\x00-\x1f\x7f~^:?*\[\\]*")
MESSAGE_HINT = "커밋 메시지는 Write 도구로 파일에 쓰고 `git commit -F <파일>` 로 준다"
SEPARATE_HINT = "커밋 · 푸시는 다른 일과 나눠 부른다"


class _Refused(Exception):
    """허용하지 않는 까닭(사용자에게 보일 글)."""


@dataclass(frozen=True)
class _Word:
    text: str
    quoted: bool      # 따옴표가 든 낱말인가
    glob: bool        # 따옴표 밖에 * ? [ 가 있는가(셸이 파일 이름으로 펼친다)


@dataclass(frozen=True)
class _Simple:
    """단순 명령 하나. ``sep`` 은 앞 명령과 이은 기호다(맨 앞이면 빈 문자열 · 줄바꿈은 ``;``)."""

    sep: str
    words: tuple[_Word, ...]
    source: str


def _no(why: str) -> NoReturn:
    raise _Refused(why)


def refuse(command: str, shell: str, cwd: Optional[str], cfg: Config, judge: Callable[[str], Optional[str]],
           session: Optional[str] = None) -> Optional[str]:
    """설정이 연 커밋 · 푸시만 든 명령이면 None, 아니면 거부하는 까닭.

    Args:
        command: 명령 글(가드가 이미 사유를 낸 것).
        shell: ``"bash"`` · ``"ps"`` · ``""``(모름 — 두 셸로 읽어 같을 때만 통과시킨다).
        cwd: 명령이 도는 폴더. 모르면 거부한다.
        cfg: 저장소 설정.
        judge: 명령 조각 하나의 가드 판정(사유 또는 None). 커밋 · 푸시가 아닌 조각은 이 판정이 None 이어야 한다.
        session: 세션을 연 폴더. 없으면 보지 않는다.
    """
    try:
        if not cwd:
            _no("명령이 도는 폴더를 모른다")
        held = [k for k in GIT_ENV if k in os.environ]
        if held:
            _no(f"환경 변수 {' · '.join(held)} 가 있어 git 이 어느 저장소를 쓰는지 명령만으로 모른다")
        kinds = (shell,) if shell in CD else ("bash", "ps")
        reads = [_split(command, k) for k in kinds]
        if any([s.words for s in r] != [s.words for s in reads[0]] for r in reads[1:]):
            _no("셸에 따라 다르게 읽히는 명령이다")
        repo = _Repo(cfg, time.monotonic() + GIT_SECONDS)
        if session and repo.top(session) != repo.top(cfg.root):      # .cld 가 없는 안쪽 워크트리는 윗 폴더의 설정을 찾는다
            _no(f"세션을 연 폴더({session})가 설정이 있는 작업 폴더({cfg.root})의 것이 아니다 — 워크트리면 `cld.py worktree setup` 을 먼저 돈다")
        for kind, cmds in zip(kinds, reads):
            _check(cmds, kind, cwd, repo, judge)
    except _Refused as e:
        return str(e)
    except tree.TreeError as e:
        return f"저장소 상태를 읽지 못했다({e})"
    return None


# ---------------------------------------------------------------- 셸 글 읽기

def _split(command: str, kind: str) -> list[_Simple]:
    """명령 글을 단순 명령 목록으로 자른다. 아는 꼴이 아니면 ``_Refused``."""
    out: list[_Simple] = []
    words: list[_Word] = []
    sep, start, i, n = "", 0, 0, len(command)
    if kind == "bash" and "\r" in command:                # Git Bash 는 CR 을 지우고 읽어 따옴표 짝이 달라진다
        _no("줄바꿈 글자 CR 이 든 명령은 읽지 않는다")

    def flush(nxt: str, end: int) -> None:
        nonlocal sep, words, start
        if not words:
            _no(f"빈 명령이 있다(`{nxt}` 앞)")
        out.append(_Simple(sep, tuple(words), command[start:end]))
        sep, words, start = nxt, [], end + len(nxt)

    while i < n:
        c = command[i]
        step = 2 if kind == "ps" and command.startswith("\r\n", i) else 1
        if c in " \t":
            i += 1
        elif c == "\n" or step == 2:
            if words:
                flush(";", i)
            i += step
        elif kind == "bash" and command.startswith("\\\n", i):
            i += 2
        elif c == "#":                                    # 낱말 머리의 # 는 줄 끝까지 주석이다
            end = command.find("\n", i)
            end = n if end < 0 else end
            if "\r" in command[i:end].removesuffix("\r"):  # PowerShell 은 홀 CR 에서도 주석을 끝낸다
                _no("주석 안에 줄바꿈 글자(CR)가 있다")
            i = end
        elif REDIRECT[kind].match(command, i):
            i = REDIRECT[kind].match(command, i).end()
        elif command.startswith(("&&", "||"), i) or c in ";|":
            op = command[i:i + 2] if command.startswith(("&&", "||"), i) else c
            flush(op, i)
            i += len(op)
        else:
            if not words:
                start = i
            word, i = _word(command, i, kind)
            words.append(word)
    if words:
        out.append(_Simple(sep, tuple(words), command[start:]))
    elif sep in ("&&", "||", "|"):
        _no(f"`{sep}` 뒤가 비었다")
    return out


def _word(s: str, i: int, kind: str) -> tuple[_Word, int]:
    """``s[i]`` 에서 시작하는 낱말 하나와 그 끝 자리."""
    ps = kind == "ps"
    buf: list[str] = []
    quoted = glob = False
    first = i
    while i < len(s):
        c = s[i]
        if c in " \t\n;|" or (c == "&" and s.startswith("&&", i)) or (ps and s.startswith("\r\n", i)):
            break
        if c in "'\"":
            if ps and (i > first and s[first] == "-" and s[first:first + 2] != "--"):
                _no("PowerShell 에서 짧은 옵션에 따옴표 값을 붙였다 — 띄어 쓴다")
            opened = i
            text, i = _quoted(s, i, ps)
            buf.append(text)
            quoted = True
            if ps and opened == first and i < len(s) and s[i] not in " \t\r\n;|&":
                _no("PowerShell 은 닫는 따옴표 뒤에 붙은 글을 다른 인자로 읽는다")
            continue
        if c in "$`(){}<>&\\" and not (ps and c == "\\"):
            _no(f"`{c}` 가 든 명령은 읽지 않는다(변수 · 치환 · 묶음 · heredoc · 리다이렉션 · 배경 실행) — {MESSAGE_HINT}. {SEPARATE_HINT}")
        if i == first and (c in "~=" or (ps and c == "@")):
            _no(f"`{c}` 로 시작하는 낱말은 셸이 바꿀 수 있다 — "
                + ("전체 경로를 글자로 적는다" if c == "~" else f"따옴표로 감싼다. {MESSAGE_HINT}. {SEPARATE_HINT}"))
        if (ps and c == ",") or (ord(c) < 128 and not c.isprintable()) or (ord(c) >= 128 and not c.isalnum() and c != "·"):
            _no(f"따옴표 밖에 쓸 수 없는 글자가 있다({c!r}) — 값을 따옴표로 감싼다")
        glob = glob or c in "*?["
        buf.append(c)
        i += 1
    text = "".join(buf)
    if not text or (ps and (text == "--%" or text.endswith("\\"))):
        _no(f"빈 인자나 PowerShell 이 다르게 넘기는 인자가 있다(`{text}`)")
    if ps and s[first] not in "'\"" and (text[0] == "]" or (text[0] == "-" and text[:2] != "--" and "." in text)):
        _no(f"PowerShell 이 둘로 쪼개는 인자다(`{text}`) — 옵션과 값을 띄어 쓴다")
    return _Word(text, quoted, glob), i


def _quoted(s: str, i: int, ps: bool) -> tuple[str, int]:
    """``s[i]`` 의 따옴표가 감싼 글과 닫는 따옴표 다음 자리."""
    q = s[i]
    buf: list[str] = []
    i += 1
    while i < len(s):
        c = s[i]
        if c == q:
            if ps and s.startswith(q, i + 1):
                _no("PowerShell 의 겹친 따옴표는 읽지 않는다 — " + MESSAGE_HINT)
            return "".join(buf), i + 1
        if ps and (c in PS_CURLY or c == '"'):           # 작은따옴표 안의 " 는 5.1 이 네이티브 인자를 깨뜨린다
            _no(f"PowerShell 따옴표 안에 다른 따옴표({c})가 있다 — " + MESSAGE_HINT)
        if q == '"' and c in "$`":
            _no(f"큰따옴표 안의 `{c}` 는 셸이 펼친다 — {MESSAGE_HINT}. {SEPARATE_HINT}")
        if q == '"' and c == "\\" and not ps and s[i + 1:i + 2] in ('"', "\\", "$", "`", "\n"):
            if s[i + 1] == "\n":
                _no("따옴표 안의 줄 이음은 읽지 않는다 — " + MESSAGE_HINT)
            i += 1
            c = s[i]
        buf.append(c)
        i += 1
    _no("닫지 않은 따옴표가 있다")


# ---------------------------------------------------------------- 명령 판정

def _check(cmds: list[_Simple], kind: str, cwd: str, repo: "_Repo", judge: Callable[[str], Optional[str]]) -> None:
    """단순 명령 하나하나를 본다. 허용하지 않는 것이 있으면 ``_Refused``."""
    at = cwd
    moving = True                     # 아직 맨 앞의 cd 자리인가
    for k, cmd in enumerate(cmds):
        head = cmd.words[0].text.lower()
        head = head[:-4] if head.endswith(".exe") else head
        if cmd.words[0].quoted or cmd.words[0].glob:
            _no("명령 이름에 따옴표나 펼침 글자가 있다")
        if (cmd.words[0].text if kind == "bash" else head) in CD[kind]:      # bash 는 내장 명령의 대소문자를 가린다(CD 는 실패한다)
            nxt = cmds[k + 1].sep if k + 1 < len(cmds) else ";"
            if not moving or cmd.sep in ("|", "||") or nxt not in ("&&", ";"):
                _no(f"`{cmd.words[0].text}` 는 명령 맨 앞에서만 쓰고 && 나 ; 로 잇는다 — 다른 자리면 `git -C <폴더>` 를 쓴다")
            at = _cd(cmd.words, at, kind)
            continue
        moving = False
        if head == "git" and _git(cmd.words, at, kind, repo):
            continue
        reason = judge(cmd.source)
        if reason and head in ("git", "gh"):
            _no(f"{reason} 은 설정으로도 열지 않는다")
        if reason or head not in COMPANIONS[kind] | {"git", "gh"}:
            _no(f"같은 줄에 `{cmd.words[0].text}` 가 있다 — {SEPARATE_HINT}"
                f"(함께 쓸 수 있는 것: 맨 앞의 cd · git add · 읽기 git · gh · echo 류)")


def _cd(words: tuple[_Word, ...], at: str, kind: str) -> str:
    args = words[1:]
    if kind == "ps" and len(args) == 2 and args[0].text.lower() in ("-path", "-literalpath"):
        args = args[1:]
    if len(args) != 1 or args[0].text.startswith("-") or any(c in args[0].text for c in "*?[]"):
        _no("cd 의 폴더는 글자 경로 하나로 적는다")
    if "CDPATH" in os.environ and not re.match(r"[./\\]|[A-Za-z]:", args[0].text):
        _no("환경 변수 CDPATH 가 있어 cd 가 어디로 가는지 모른다 — 전체 경로를 적는다")
    path = os.path.normpath(_join(at, args[0], kind))
    if not os.path.isdir(path):                           # cd 가 실패하면 뒤 명령이 앞 폴더에서 돈다
        _no(f"cd 할 폴더가 없다: {path}")
    return path


def _join(at: str, word: _Word, kind: str) -> str:
    """명령에 적힌 폴더를 ``at`` 기준 경로로. Git Bash 의 ``/c/…`` 는 드라이브 경로로 읽는다."""
    p = word.text
    if word.glob:
        _no(f"폴더 경로에 펼침 글자가 있다: {p}")
    if os.name == "nt":
        drive = re.fullmatch(r"/([A-Za-z])(/.*)?", p) if kind == "bash" else None
        if drive:
            p = f"{drive.group(1)}:{drive.group(2) or '/'}"
        if p[0] in "/\\" or ":" in p[2:] or re.match(r".:(?![\\/])", p):
            _no(f"어느 폴더인지 가리지 못하는 경로다: {p} — 드라이브부터 적은 전체 경로를 쓴다")
    return os.path.join(at, p)


def _git(words: tuple[_Word, ...], at: str, kind: str, repo: "_Repo") -> bool:
    """git 명령 하나가 설정이 연 커밋 · 푸시면 참. 커밋 · 푸시인데 열지 않은 꼴이면 ``_Refused``, 다른 하위 명령이면 거짓."""
    i = 1
    odd = ""
    while i < len(words) and words[i].text.startswith("-"):
        t = words[i].text
        if t == "-C" and i + 1 < len(words):
            at = _join(at, words[i + 1], kind)
            i += 2
        else:
            odd = odd or ("" if t in ("--no-pager", "-P") else t)
            i += 2 if t == "-c" else 1
    sub = words[i].text if i < len(words) else ""
    if odd and sub in ("commit", "push"):                 # -c 는 훅 경로 · 사용자만 쓰는 값(cld.push)을 바꾼다
        _no(f"git 앞 옵션 `{odd}` 은 커밋 · 푸시에 쓸 수 없다(-C · --no-pager 만 된다)")
    args = words[i + 1:]
    if sub in ("commit", "push") and any(w.glob for w in args):
        _no(f"git {sub} 인자에 펼침 글자(* ? [)가 있다 — 따옴표로 감싸거나 이름을 적는다")
    if sub == "commit":
        if not repo.cfg.guard_allow_commit:
            _no("이 저장소는 에이전트의 커밋을 열지 않았다([guard] allow_commit)")
        _commit([w.text for w in args])
        repo.place(at, docs=True)
    elif sub == "push":
        if not repo.cfg.guard_push_branches:
            _no("이 저장소는 에이전트의 푸시를 열지 않았다([guard] push_branches)")
        specs = _push([w.text for w in args])
        repo.place(at, docs=False)
        repo.targets(at, *specs)
    else:
        return False
    return True


def _commit(args: list[str]) -> None:
    """``git commit`` 의 인자. 새 커밋을 만드는 꼴만 통과시킨다. 메시지가 없으면 편집기가 떠서 멈추므로 거부한다."""
    shorts = "".join(COMMIT_FLAGS.values())
    message = False
    i = 0
    while i < len(args):
        a = args[i]
        i += 1
        if a == "--":
            break
        if not a.startswith("-"):
            continue                                      # 경로
        name, eq, value = a[2:].partition("=") if a.startswith("--") else ("", "", "")
        if name in ("amend", "no-verify") or re.fullmatch(rf"-[{shorts}]*n.*", a):
            _no("앞 커밋을 고치는 --amend 와 커밋 훅을 건너뛰는 --no-verify(-n)는 쓰지 않는다 — 새 커밋을 만든다")
        if name in ("message", "file"):
            message = True
            i += not eq
        elif name in COMMIT_FLAGS and not eq:
            continue
        elif m := re.fullmatch(rf"-[{shorts}]*(?:([mF])(.*))?", a, re.S):
            if m.group(1):
                message = True
                i += not m.group(2)
        else:
            _no(f"git commit 옵션 `{a}` 은 허용 목록에 없다(-m · -F · -a · -s · -q · -v · -o · -i)")
    if not message:
        _no("커밋 메시지가 명령에 없다 — " + MESSAGE_HINT)


def _push(args: list[str]) -> tuple[str, list[tuple[str, str]], set[str]]:
    """``git push`` 의 인자를 (원격 이름, [(보낼 것, 원격 브랜치)], 옵션)으로. 원격 브랜치가 비면 이름 하나짜리 꼴이다."""
    flags = {a for a in args if a.startswith("-")}
    bad = sorted(flags - PUSH_FLAGS)
    if bad:
        _no(f"git push 옵션 {' '.join(bad)} 은 쓸 수 없다(강제 푸시 · 원격 브랜치 삭제 · 태그 · 전부 보내기 · 훅 건너뛰기는 늘 막는다)")
    pos = [a for a in args if not a.startswith("-")]
    if len(pos) < 2:
        _no("어느 브랜치로 가는지 명령에 없다 — `git push -u <원격> <브랜치>` 꼴로 원격과 브랜치를 적는다")
    specs: list[tuple[str, str]] = []
    for spec in pos[1:]:
        src, colon, dst = spec.partition(":")
        if spec.startswith("+") or not src or (colon and not dst):
            _no(f"`{spec}` 은 강제 푸시나 원격 브랜치 삭제다")
        if not colon and src in ("HEAD", "@", "tag"):
            _no(f"`{spec}` 만으로는 어느 브랜치인지 가리지 못한다 — 브랜치 이름을 적거나 `HEAD:refs/heads/<브랜치>` 로 적는다")
        specs.append((src, dst))
    return pos[0], specs, flags


# ---------------------------------------------------------------- 저장소 상태

class _Repo:
    """명령이 닿는 저장소를 git 으로 읽어 본다(읽기만 · 합쳐 ``GIT_SECONDS`` 안)."""

    def __init__(self, cfg: Config, until: float) -> None:
        self.cfg = cfg
        self.until = until

    def _git(self, at: str, *args: str) -> str:
        left = self.until - time.monotonic()
        if left <= 0:
            _no(f"git 읽기가 {GIT_SECONDS:.0f}초를 넘어 다 보지 못했다 — 다시 부른다")
        return tree._git(at, *args, timeout=left).decode("utf-8", "surrogateescape")

    def top(self, at: str) -> str:
        """``at`` 이 든 작업 폴더의 최상위(실경로)."""
        return os.path.normcase(os.path.realpath(self._git(at, "rev-parse", "--show-toplevel").rstrip("\n")))

    def _common(self, at: str) -> str:
        """``at`` 이 든 저장소의 git 공통 폴더(실경로 · 워크트리끼리 같다)."""
        return os.path.normcase(os.path.realpath(os.path.join(at, self._git(at, "rev-parse", "--git-common-dir").rstrip("\n"))))

    def _doc_dirs(self) -> list[str]:
        """설정에 적힌 문서 자리마다 있는 폴더(없으면 있는 윗 폴더)."""
        cfg = self.cfg
        paths = [cfg.tasks_dir, cfg.changelog, cfg.ledger]
        for ds in cfg.docsets:
            paths += [ds.master_plan, ds.session_prompts, ds.handover, ds.decisions]
        out: dict[str, None] = {}
        for p in filter(None, paths):
            d = cfg.path(p)
            while not os.path.isdir(d) and os.path.dirname(d) != d:
                d = os.path.dirname(d)
            out[d] = None
        return list(out)

    def place(self, at: str, docs: bool) -> None:
        """명령이 겨눈 작업 폴더가 설정 루트의 것인지 본다. ``docs`` 면 문서 자리가 든 다른 저장소도 된다(같은 저장소의 다른 워크트리는 아니다)."""
        here = self.top(at)
        if here == self.top(self.cfg.root):
            return
        for d in self._doc_dirs():
            try:
                found = here == self.top(d) and self._common(d) != self._common(self.cfg.root)
            except tree.TreeError:                        # 문서 폴더가 git 저장소 밖이다 — 예외가 되지 않는다
                continue
            if found and docs:
                return
            if found:
                _no(f"문서 저장소({here})의 푸시는 열지 않는다")
        _no(f"다른 폴더({here})를 겨눴다 — 설정이 있는 폴더는 {self.cfg.root} 다" + (". 문서 자리가 든 저장소도 아니다" if docs else ""))

    def targets(self, at: str, remote: str, specs: list[tuple[str, str]], flags: set[str]) -> None:
        """푸시가 닿는 원격 브랜치가 모두 허용된 것인지 본다."""
        if remote not in self._git(at, "remote").splitlines():
            _no(f"`{remote}` 은 이 저장소의 원격 이름이 아니다(주소 · 경로로는 푸시하지 않는다)")
        # 이름 하나짜리 꼴의 도착지와 함께 나가는 것(태그 · 하위 모듈)은 설정이 바꾼다. 같은 키는 나중 값이 이긴다
        conf: dict[str, str] = {}
        for item in self._git(at, "config", "--null", "--list").split("\0"):
            key, has, value = item.partition("\n")
            conf[key] = value.lower() if has else "true"  # 값 없는 키(followTags 만 적은 꼴)는 참이다
        off = ("false", "no", "off", "0", "")
        if conf.get("push.followtags", "") not in off and "--no-follow-tags" not in flags:
            _no("설정 push.followTags 가 태그를 함께 보낸다 — `--no-follow-tags` 를 붙인다")
        if (any(conf.get(k, "") not in (*off, "check") for k in ("push.recursesubmodules", "submodule.recurse"))
                and "--no-recurse-submodules" not in flags):
            _no("설정이 하위 모듈도 함께 푸시한다 — `--no-recurse-submodules` 를 붙인다")
        mapped = conf.get("push.default") in ("upstream", "tracking") or f"remote.{remote}.push" in conf
        # 원격의 기본 브랜치는 refs/remotes/<원격>/HEAD 를 받아 둔 클론만 안다
        prefix = f"refs/remotes/{remote}/"
        heads = self._git(at, "for-each-ref", "--format=%(symref)", prefix + "HEAD").splitlines()
        guarded = {*PROTECTED, *(h[len(prefix):].lower() for h in heads if h.startswith(prefix))}
        for src, dst in specs:
            name = src.removeprefix("refs/heads/")
            full = f"refs/heads/{name}"
            if src not in ("HEAD", "@"):
                rows = self._git(at, "for-each-ref", "--format=%(refname) %(symref)", full, f"refs/tags/{src}").splitlines()
                refs = {name: sym for name, _, sym in (r.partition(" ") for r in rows)}
                if full not in refs:
                    _no(f"`{src}` 은 이 저장소의 브랜치가 아니다")
                if f"refs/tags/{src}" in refs:
                    _no(f"`{src}` 과 이름이 같은 태그가 있다 — `{full}:{full}` 로 적는다")
                if refs[full] and not dst:                # 이름 하나짜리 푸시는 심볼릭 ref 를 풀어 가리킨 브랜치로 간다
                    _no(f"`{src}` 은 {refs[full]} 을 가리키는 심볼릭 ref 다 — `{src}:refs/heads/<브랜치>` 로 도착지를 적는다")
            if not dst and mapped:
                _no(f"설정(push.default · remote.{remote}.push)이 도착지를 바꾼다 — `{src}:refs/heads/<브랜치>` 로 도착지를 적는다")
            name = dst.removeprefix("refs/heads/") if dst else name
            # git 은 heads/main 을 refs/heads/main 으로 푼다 — 보호한 이름을 비켜 가지 못하게 막는다
            if name.startswith(("refs/", "heads/", "tags/", "remotes/")) or not BRANCH_RE.fullmatch(name):
                _no(f"`{dst or src}` 은 브랜치 이름이 아니다(`refs/heads/<브랜치>` 로 적는다)")
            if name.lower() in guarded:
                _no(f"{name} 푸시는 사용자가 한다")
            if not any(fnmatch.fnmatchcase(name, p) for p in self.cfg.guard_push_branches):
                _no(f"{name} 은 푸시를 연 브랜치가 아니다(push_branches = {list(self.cfg.guard_push_branches)})")
            if dst and not dst.startswith("refs/heads/"):      # 원격에 refs/<이름> 이 있으면 git 은 브랜치가 아닌 그 ref 를 바꾼다
                _no(f"도착지 `{dst}` 은 브랜치가 아닌 ref 로 갈 수 있다 — `{src}:refs/heads/{dst}` 로 적는다")
