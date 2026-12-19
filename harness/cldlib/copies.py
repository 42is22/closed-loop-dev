# -*- coding: utf-8 -*-
"""복사본(스킬 · 에이전트 · 규칙 · Cursor 변환 · 훅 설정 · 하네스 사본)의 대조와 갱신 — ``doctor`` · ``init --upgrade-copies`` · 복사 설치가 쓴다.

원본은 도구(플러그인 · 클론)의 ``skills/`` · ``agents/`` · ``rules/`` · ``hooks/hooks.json`` 이다. 대상 저장소의
``.cld/harness`` 사본으로 돌면 원본이 없다(``has_sources`` 가 거짓 · ``upgrade`` 는 SourceError).
대조는 줄 끝(CRLF · LF)을 무시한다. 바꾸는 파일은 ``<파일>.cldbak`` 으로 백업한다(다른 내용의 백업이 이미 있으면 ``.cldbak.2`` …).
규칙은 손으로 고친 흔적이 흔하므로 ``force_rules`` 일 때만 바꾼다. Cursor 변환(``.cursor/rules/cld-*.mdc`` · ``install.py --cursor``)도
같은 규율이다 — 스킬 ``.mdc`` 는 사본처럼, 규칙 ``.mdc`` 는 ``force_rules`` 일 때만(T-10 ②).
Codex 안내 파일(``.agents/skills/cld-*`` · ``AGENTS.md`` 의 표식 사이 · ``install.py --codex``)도 사본처럼 다룬다(A-01).
"""
from __future__ import annotations

import json
import os
import re
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from . import initcmd
from .config import Config

TOOL_ROOT = initcmd.TOOL_ROOT
HOOK_MARK = "harness/cld.py"      # json.dumps 가 따옴표를 이스케이프하므로 따옴표 없는 조각으로 찾는다
PLUGIN_CMD = "\"${CLAUDE_PLUGIN_ROOT}/harness/cld.py\""
PROJECT_CMD = "\"${CLAUDE_PROJECT_DIR}/.cld/harness/cld.py\""
# 0.1.0 ~ 0.2.2 복사 설치가 쓴 맨 꼴. Git Bash 가 없는 Windows 에서 Claude Code 는 훅을 PowerShell 로 돌린다.
# PowerShell 은 맨 $CLAUDE_PROJECT_DIR 을 정의되지 않은 변수($null)로 읽어 훅이 조용히 실패한다(가드가 열린다 · V2 🔴).
# 중괄호 꼴은 Claude Code 가 PowerShell 에서 ${env:…} 로 바꿔 준다. cld 훅 명령이 이 꼴이면 merge_hooks 가 고쳐 쓴다
OLD_PROJECT_CMD = "\"$CLAUDE_PROJECT_DIR/.cld/harness/cld.py\""
# 옛 판이 깐 matcher. 이 값이면 hooks.json 의 matcher 로 고친다(사용자가 바꾼 matcher 는 그대로 둔다).
# "Bash|PowerShell" 은 0.2.1 ~ 0.4.0 의 matcher 다(T-47 이 worktree 도구를 더했다)
OLD_MATCHERS = {"PreToolUse": ("Bash", "Bash|PowerShell"), "SessionStart": ("startup|resume|clear|compact",)}
# 훅 matcher 에 있어야 하는 낱말(doctor 가 본다). hooks.json 의 matcher 낱말 모두다(S10 — Bash · startup 이 빠져 있었다)
NEEDED_MATCHERS = {"PreToolUse": ("Bash", "PowerShell", "EnterWorktree", "Agent"),
                   "SessionStart": ("startup", "resume", "clear", "compact", "fork")}
# Claude Code 는 matcher 정규식을 JavaScript RegExp 로 본다. Python re 에만 있는 구문이면 맞는다고 단정하지 않는다(S10):
# 인라인 플래그 · (?P · (?# · (?> 같은 (? 꼴 · \A \Z \z \N \U \a · 소유 수량자(*+ ++ ?+ }+) · {,n} · [] [^](JS 는 빈 클래스 ·
# 아무 글자, Python 은 ] 를 글자로 본다) · 역참조 \1 ~ \9(JS 는 참여하지 않은 묶음을 빈 일치로 본다) · BMP 밖 글자(JS 는 유니코드
# 모드가 아니면 서로게이트 둘로 가른다 · S10 셋째 반증). 수량자가 붙은 전후방 탐색은 _quantified_lookaround 가 본다
PY_ONLY_REGEX_RE = re.compile(r"\(\?(?![:=!]|<[=!]|<[A-Za-z_])|\\[AZzNUa1-9]|[*+?}]\+|\{,|\[\^?\]|[^\x00-\uffff]")
# settings.json 을 손으로 고치라는 안내(--upgrade-copies 가 고치지 않는 꼴)
HAND_FIX = ("«손으로» 표시는 settings.json 을 손으로 고친다(--upgrade-copies 가 고치지 않는 꼴: 사용자가 바꾼 matcher · 깨진 hooks · "
            "목록이 아닌 사건 값 · hooks.json 에 없는 사건)")
# hooks.json 의 사건(merge_hooks 가 도는 사건). hook_state 는 원본 없이도 돌므로 상수로 둔다(시험이 hooks.json 과 대 본다)
PLUGIN_EVENTS = ("SessionStart", "PreToolUse", "Stop", "PreCompact")
# Claude Code 가 매처 낱말에 적용하는 도구의 옛 이름(옛 이름 → 지금 이름). 매처 «Task» 는 Agent 도구에 맞는다
MATCHER_ALIASES = {"Task": "Agent"}
# PreToolUse 명령 꼬리(T-18). Windows PowerShell 5.1 의 -Command 는 python 의 exit 2(사본 없음 · 막힘)를 1(막지 않음)로 바꿔
# 가드를 연다. 꼬리가 exit 코드를 그대로 전한다. Git Bash 에서는 변수가 비어 «exit» 가 직전 상태(2)를 낸다
GUARD_TAIL = "; exit $LASTEXITCODE"
PRE_BASH_END = "hook pre-bash"
CURSOR_DIR = ".cursor/rules"       # install.py --cursor 가 까는 자리(T-10 ②)
CODEX_DIR = ".agents/skills"       # install.py --codex 가 까는 자리(A-01)
AGENTS_MD = "AGENTS.md"
AGENTS_BEGIN, AGENTS_END = "<!-- cld:agents-begin", "<!-- cld:agents-end -->"      # 이 사이만 도구가 고친다
AGENTS_HINT = ("도구는 온전한 표식 한 쌍 사이만 고친다. 손으로 쓴 «cld 스킬» 절은 앞뒤를 <!-- cld:agents-begin --> 와 "
               "<!-- cld:agents-end --> 로 감싸고 다시 돈다(사이의 글은 틀로 바뀐다)")
HAND_SECTION_RE = re.compile(r"^#+ cld 스킬", re.M)
STUB_KEYS = ("name", "description", "disable-model-invocation")      # 안내 파일이 원본 머리에서 옮기는 줄
VERSION_RE = re.compile(r"^__version__\s*=\s*[\"']([^\"']+)[\"']", re.M)


class SourceError(RuntimeError):
    """원본(skills · agents · rules · hooks)이 없다 — 대상 저장소의 하네스 사본으로 돌았다."""


@dataclass(frozen=True)
class CopyDiff:
    """복사본 한 파일의 대조 결과. ``state`` 는 같음 · 다름 · 없음, ``line_delta`` 는 (사본 줄 수 - 원본 줄 수)."""

    rel: str
    state: str
    line_delta: int = 0


def has_sources() -> bool:
    """도구 원본이 있는가(도구의 harness/cld.py 로 돌았는가)."""
    return all(os.path.isdir(os.path.join(TOOL_ROOT, d)) for d in ("skills", "agents", "rules")) and \
        os.path.isfile(os.path.join(TOOL_ROOT, "hooks", "hooks.json"))


def _need_sources() -> None:
    if not has_sources():
        raise SourceError(f"원본(skills · agents · rules · hooks)이 없다: {TOOL_ROOT} — 대상 저장소의 하네스 사본이 아니라 "
                          "도구(플러그인 · 클론)의 harness/cld.py 로 돈다")


def _lf(data: bytes) -> bytes:
    return data.replace(b"\r\n", b"\n")


def _diff(dst: str, want: bytes, rel: str) -> CopyDiff:
    if not os.path.isfile(dst):
        return CopyDiff(rel, "없음")
    have = _lf(Path(dst).read_bytes())
    want = _lf(want)
    if have == want:
        return CopyDiff(rel, "같음")
    return CopyDiff(rel, "다름", have.count(b"\n") - want.count(b"\n"))


def copy_sources() -> list[tuple[str, str]]:
    """(원본 절대 경로, 대상 저장소 기준 경로) — 스킬 폴더의 모든 파일과 에이전트 파일."""
    _need_sources()
    out: list[tuple[str, str]] = []
    sk = os.path.join(TOOL_ROOT, "skills")
    for d in sorted(os.listdir(sk)):
        for base, _dirs, files in os.walk(os.path.join(sk, d)):
            for f in sorted(files):
                src = os.path.join(base, f)
                out.append((src, "/".join([".claude", "skills", d, os.path.relpath(src, os.path.join(sk, d)).replace("\\", "/")])))
    ag = os.path.join(TOOL_ROOT, "agents")
    for f in sorted(os.listdir(ag)):
        if f.endswith(".md"):
            out.append((os.path.join(ag, f), f".claude/agents/{f}"))
    return out


def rule_values(cfg: Config) -> dict:
    """규칙 렌더에 쓰는 자리표시 값(설정에서 · init 과 같은 이름)."""
    return {"PROJECT": cfg.project, "TASKS_DIR": cfg.tasks_dir, "CHANGELOG": cfg.changelog, "MASTER_PLAN": cfg.master_plan,
            "SESSION_PROMPTS": cfg.session_prompts, "HANDOVER": cfg.handover, "PLAN_STATE_COLUMN": cfg.plan_state_column}


def rule_sources(cfg: Config) -> list[tuple[bytes, str]]:
    """(지금 설정으로 렌더한 원본, 대상 저장소 기준 경로) — 대상에 깔린 규칙만(고른 규칙만 깔리므로)."""
    _need_sources()
    out: list[tuple[bytes, str]] = []
    for f in sorted(os.listdir(os.path.join(TOOL_ROOT, "rules"))):
        rel = f".claude/rules/{f}"
        if f.startswith("cld-") and f.endswith(".md") and os.path.isfile(os.path.join(cfg.root, rel)):
            text = Path(os.path.join(TOOL_ROOT, "rules", f)).read_text(encoding="utf-8")
            out.append((initcmd._render(text, rule_values(cfg)).encode("utf-8"), rel))
    return out


def frontmatter(text: str) -> tuple[dict, str]:
    """SKILL.md · 규칙 파일의 머리(간단한 key: value 만)와 본문."""
    if not text.startswith("---\n"):
        return {}, text
    end = text.find("\n---\n", 4)
    if end < 0:
        return {}, text
    meta: dict = {}
    for line in text[4:end].splitlines():
        if ":" in line and not line.startswith(" "):
            k, v = line.split(":", 1)
            meta[k.strip()] = v.strip().strip('"')
    return meta, text[end + 5:]


def cursor_sources(values: dict, rules: list[str]) -> list[tuple[bytes, str, bool]]:
    """(Cursor .mdc 글, 대상 저장소 기준 경로, 규칙인가) — 고른 규칙은 항상 적용, 스킬은 설명으로 요청 시.

    ``install.py --cursor`` 와 ``doctor`` · ``--upgrade-copies`` 가 같이 쓴다(변환 한 곳).
    """
    _need_sources()
    items: list[tuple[str, str, str, bool]] = []
    for f in sorted(os.listdir(os.path.join(TOOL_ROOT, "rules"))):
        if f.endswith(".md") and f[len("cld-"):-3] in rules:
            meta, body = frontmatter(Path(os.path.join(TOOL_ROOT, "rules", f)).read_text(encoding="utf-8"))
            items.append((f[:-3], meta.get("description", f"closed-loop-dev 규칙 — {f[:-3]}"), initcmd._render(body, values), True))
    for d in sorted(os.listdir(os.path.join(TOOL_ROOT, "skills"))):
        p = os.path.join(TOOL_ROOT, "skills", d, "SKILL.md")
        if os.path.isfile(p):
            meta, body = frontmatter(Path(p).read_text(encoding="utf-8"))
            items.append((d, meta.get("description", d), body, False))
    return [(f"---\ndescription: {json.dumps(desc, ensure_ascii=False)}\nglobs:\nalwaysApply: {'true' if always else 'false'}\n---\n\n"
             f"{body.lstrip()}".encode("utf-8"), f"{CURSOR_DIR}/{name}.mdc", always) for name, desc, body, always in items]


def _cursor_installed(cfg: Config) -> list[tuple[bytes, str, bool]]:
    """깔린 Cursor 변환의 원본 — 규칙은 .mdc 가 깔린 것만, 스킬은 모두. cld .mdc 가 하나도 없으면(Cursor 변환 안 함) 빈 목록."""
    rules = [r for r in initcmd.RULES if os.path.isfile(os.path.join(cfg.root, CURSOR_DIR, f"cld-{r}.mdc"))]
    srcs = cursor_sources(rule_values(cfg), rules)
    return srcs if any(os.path.isfile(os.path.join(cfg.root, rel)) for _w, rel, _r in srcs) else []


def compare_cursor(cfg: Config) -> list[CopyDiff]:
    """깔린 Cursor .mdc 를 지금 원본 · 설정 값으로 변환한 것과 대 본다."""
    return [_diff(os.path.join(cfg.root, rel), want, rel) for want, rel, _r in _cursor_installed(cfg)]


def codex_sources() -> list[tuple[bytes, str]]:
    """(안내 파일 글, 대상 저장소 기준 경로) — 스킬마다 하나. 절차는 적지 않고 ``.claude/skills`` 의 본문을 가리킨다(A-01)."""
    _need_sources()
    out: list[tuple[bytes, str]] = []
    for d in sorted(os.listdir(os.path.join(TOOL_ROOT, "skills"))):
        p = os.path.join(TOOL_ROOT, "skills", d, "SKILL.md")
        if not os.path.isfile(p):
            continue
        text = Path(p).read_text(encoding="utf-8")
        head = "\n".join(line for line in text[4:text.index("\n---\n", 4)].splitlines() if line.split(":", 1)[0] in STUB_KEYS)
        out.append((f"---\n{head}\n---\n\n# {d} — 원본 안내\n\n"
                    f"이 스킬의 본문은 [`.claude/skills/{d}/SKILL.md`](../../../.claude/skills/{d}/SKILL.md) 하나다. "
                    "이 파일에는 절차를 적지 않는다.\n\n"
                    "1. 원본을 처음부터 끝까지 읽고 그대로 따른다.\n"
                    f"2. 원본이 가리키는 딸린 파일은 원본 폴더 `.claude/skills/{d}/` 에서 찾는다.\n"
                    "3. Claude Code 가 아닌 도구에서 달라지는 점은 `AGENTS.md` 의 «cld 스킬» 절을 따른다.\n".encode("utf-8"),
                    f"{CODEX_DIR}/{d}/SKILL.md"))
    return out


def agents_md(root: str) -> tuple[CopyDiff, Optional[bytes]]:
    """``AGENTS.md`` 의 cld 절을 틀(``templates/AGENTS-cld.md``)과 대 본다. 표식 밖의 글은 건드리지 않는다.

    Returns:
        (대조 결과, 고친 파일 전체). 고칠 것이 없거나 도구가 고치면 안 되는 꼴이면 둘째 값은 None 이다.
        상태는 같음 · 다름 · 없음(파일이나 절이 없다)과 손으로 봐야 하는 셋(표식 없음 · 표식 깨짐 · 읽지 못함)이다.
    """
    _need_sources()
    block = Path(os.path.join(TOOL_ROOT, "templates", "AGENTS-cld.md")).read_text(encoding="utf-8").strip()
    path = os.path.join(root, AGENTS_MD)
    if not os.path.isfile(path):
        return CopyDiff(AGENTS_MD, "없음"), f"{block}\n".encode("utf-8")
    raw = Path(path).read_bytes()
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return CopyDiff(AGENTS_MD, "읽지 못함"), None
    nl = "\r\n" if b"\r\n" in raw else "\n"
    begin, end = text.find(AGENTS_BEGIN), text.find(AGENTS_END)
    if begin < 0 and end < 0:
        if HAND_SECTION_RE.search(text):        # 손으로 쓴 절이 이미 있다 — 절을 둘로 만들지 않는다
            return CopyDiff(AGENTS_MD, "표식 없음"), None
        gap = "" if not text else nl if text.endswith("\n") else nl * 2
        return CopyDiff(AGENTS_MD, "없음"), (text + gap + block.replace("\n", nl) + nl).encode("utf-8")
    if not 0 <= begin < end or text.count(AGENTS_BEGIN) != 1 or text.count(AGENTS_END) != 1:
        return CopyDiff(AGENTS_MD, "표식 깨짐"), None
    end += len(AGENTS_END)
    have = text[begin:end].replace("\r\n", "\n")
    if have == block:
        return CopyDiff(AGENTS_MD, "같음"), None
    return (CopyDiff(AGENTS_MD, "다름", have.count("\n") - block.count("\n")),
            (text[:begin] + block.replace("\n", nl) + text[end:]).encode("utf-8"))


def write_agents_md(root: str, data: bytes, dry: bool) -> str:
    """``AGENTS.md`` 를 쓴다. 다른 파일을 가리키는 링크(예: CLAUDE.md)면 링크를 끊지 않고 그 파일을 고친다."""
    return _replace(os.path.realpath(os.path.join(root, AGENTS_MD)), data, dry)


def _codex_installed(root: str) -> list[tuple[bytes, str]]:
    """깔린 Codex 안내 파일의 원본(스킬 모두). 안내 파일도 AGENTS.md 의 표식도 없으면(깔지 않음) 빈 목록."""
    srcs = codex_sources()
    md = os.path.join(root, AGENTS_MD)
    marked = os.path.isfile(md) and AGENTS_BEGIN.encode("utf-8") in Path(md).read_bytes()
    return srcs if marked or any(os.path.isfile(os.path.join(root, rel)) for _w, rel in srcs) else []


def compare_codex(root: str) -> list[CopyDiff]:
    """깔린 Codex 안내 파일과 AGENTS.md 의 cld 절을 원본과 대 본다. 가리키는 본문이 없으면 그것도 싣는다."""
    srcs = _codex_installed(root)
    if not srcs:
        return []
    out = [_diff(os.path.join(root, rel), want, rel) for want, rel in srcs] + [agents_md(root)[0]]
    if all(d.state == "없음" for d in compare_copies(root)):
        out.append(CopyDiff(".claude/skills/cld-* (안내 파일이 가리키는 본문 — scripts/install.py 로 깐다)", "없음"))
    return out


def compare_copies(target: str) -> list[CopyDiff]:
    """스킬 · 에이전트 복사본을 원본과 대 본다."""
    return [_diff(os.path.join(target, rel), Path(src).read_bytes(), rel) for src, rel in copy_sources()]


def compare_rules(cfg: Config) -> list[CopyDiff]:
    """깔린 규칙을 지금 설정 값으로 렌더한 원본과 대 본다."""
    return [_diff(os.path.join(cfg.root, rel), want, rel) for want, rel in rule_sources(cfg)]


def backup(path: str) -> Optional[str]:
    """``path`` 를 ``<path>.cldbak`` 으로 백업한다. 그 자리에 다른 내용의 백업이 있으면 ``.cldbak.2`` · ``.3`` … 을 쓴다.

    앞선 갱신의 백업(합치지 않은 손 수정일 수 있다)을 덮지 않기 위해서다. 같은 내용의 백업이 이미 있으면 새로 쓰지 않는다.
    Returns:
        쓴(또는 이미 있던) 백업 경로. ``path`` 가 없으면 None.
    """
    if not os.path.exists(path):
        return None
    data = Path(path).read_bytes()
    n = 1
    while True:
        bak = path + (".cldbak" if n == 1 else f".cldbak.{n}")
        if not os.path.exists(bak):
            shutil.copy2(path, bak)
            return bak
        if Path(bak).read_bytes() == data:
            return bak
        n += 1


def _replace(dst: str, data: bytes, dry: bool) -> str:
    """``dst`` 를 ``data`` 로 바꾼다. 결과 칸에 적을 백업 이름(없으면 빈 문자열 · dry-run 이면 «백업 예정»)."""
    if dry:
        return " · 백업 예정" if os.path.exists(dst) else ""
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    bak = backup(dst)
    tmp = dst + ".cldtmp"
    try:
        with open(tmp, "wb") as f:
            f.write(data)
        os.replace(tmp, dst)
    except OSError:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise
    return f" · 백업 {os.path.basename(bak)}" if bak else ""


def check_settings(root: str) -> None:
    """``.claude/settings.json`` 을 읽어 본다(쓰지 않는다). 못 읽으면 SourceError — 사본 · 하네스를 바꾸기 전에 멈추려고 부른다."""
    merge_hooks(os.path.join(root, ".claude", "settings.json"), True, add_missing=False)


def upgrade(cfg: Config, force_rules: bool = False, dry: bool = False) -> list[tuple[str, str]]:
    """스킬 · 에이전트 복사본 · Cursor 스킬 ``.mdc`` · Codex 안내 파일 가운데 원본과 다른 것만 바꾸고(``.cldbak``), 훅 matcher 를 고친다.
    규칙과 Cursor 규칙 ``.mdc`` 는 ``force_rules`` 일 때만 바꾼다.

    복사본이 하나도 없으면(플러그인 설치) 스킬 · 에이전트를 새로 깔지 않는다. 훅은 설정에 cld 훅이 있을 때만 다룬다.

    Returns:
        (대상 저장소 기준 경로, 결과) 목록. 같은 파일은 싣지 않는다.
    """
    _need_sources()
    settings = os.path.join(cfg.root, ".claude", "settings.json")
    check_settings(cfg.root)                             # 설정을 못 읽으면 사본을 바꾸기 전에 멈춘다(쓰지 않는다)
    out: list[tuple[str, str]] = []
    pairs = copy_sources()
    diffs = [_diff(os.path.join(cfg.root, rel), Path(src).read_bytes(), rel) for src, rel in pairs]
    if all(d.state == "없음" for d in diffs):
        out.append((".claude/skills · .claude/agents", "건너뜀(복사본 없음 — 플러그인 설치면 정상)"))
    else:
        for (src, rel), d in zip(pairs, diffs):
            if d.state == "같음":
                continue
            bak = _replace(os.path.join(cfg.root, rel), Path(src).read_bytes(), dry)
            out.append((rel, "만듦" if d.state == "없음" else f"바꿈(줄 {d.line_delta:+d}{bak})"))
    for want, rel in rule_sources(cfg):
        d = _diff(os.path.join(cfg.root, rel), want, rel)
        if d.state != "다름":
            continue
        if force_rules:
            bak = _replace(os.path.join(cfg.root, rel), want, dry)
            out.append((rel, f"바꿈(줄 {d.line_delta:+d}{bak})"))
        else:
            out.append((rel, f"다름(줄 {d.line_delta:+d}) — 그대로 둠. 손으로 합치거나 --force-rules"))
    codex = _codex_installed(cfg.root)
    # Cursor 변환(T-10 ②) — 스킬은 사본처럼, 규칙은 --force-rules 때만. Codex 안내 파일(A-01)은 사본처럼
    for want, rel, is_rule in _cursor_installed(cfg) + [(w, r, False) for w, r in codex]:
        d = _diff(os.path.join(cfg.root, rel), want, rel)
        if d.state == "같음":
            continue
        if is_rule and not force_rules:
            out.append((rel, f"다름(줄 {d.line_delta:+d}) — 그대로 둠. 손으로 합치거나 --force-rules"))
            continue
        bak = _replace(os.path.join(cfg.root, rel), want, dry)
        out.append((rel, "만듦" if d.state == "없음" else f"바꿈(줄 {d.line_delta:+d}{bak})"))
    if codex:
        d, new = agents_md(cfg.root)
        if new is not None:
            bak = write_agents_md(cfg.root, new, dry)
            out.append((AGENTS_MD, f"cld 절을 더함{bak}" if d.state == "없음" else f"cld 절을 바꿈(줄 {d.line_delta:+d}{bak})"))
        elif d.state != "같음":
            out.append((AGENTS_MD, f"{d.state} — 그대로 둠. {AGENTS_HINT}"))
    out.append((".claude/settings.json", merge_hooks(settings, dry, add_missing=False)))
    return out


def _load_settings(path: str) -> dict:
    if not os.path.exists(path):
        return {}
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as e:
        raise SourceError(f"settings.json 을 읽지 못했다(고치지 않았다): path={path} error={e}") from None
    if not isinstance(data, dict):
        raise SourceError(f"settings.json 이 객체가 아니다(고치지 않았다): path={path}")
    return data


def _is_cld(obj: object) -> bool:
    return HOOK_MARK in json.dumps(obj, ensure_ascii=False)


def merge_hooks(settings_path: str, dry: bool, add_missing: bool = True) -> str:
    """플러그인 hooks.json 을 프로젝트 settings.json 에 합친다.

    이미 cld 훅이 있으면 옛 판 matcher 만 고치고 항목은 늘리지 않는다. 그 matcher 묶음에 남의 훅이 함께 있으면
    cld 훅만 떼어 새 matcher 의 새 묶음으로 옮긴다(남의 훅의 matcher 는 그대로 · T-01).
    ``add_missing`` 이 거짓이면 cld 훅이 아예 없는 설정(플러그인 설치)에는 아무것도 더하지 않는다.
    한 사건이라도 cld 훅이 있으면 복사 설치로 보고, 빠진 사건의 훅은 더한다.
    cld 훅 명령이 옛 꼴(맨 꼴 경로 ``OLD_PROJECT_CMD`` · 꼬리 없는 PreToolUse — ``_old_command``)이면 matcher 와 상관없이
    지금 꼴로 고친다(남의 훅 명령은 그대로).
    """
    _need_sources()
    with open(os.path.join(TOOL_ROOT, "hooks", "hooks.json"), encoding="utf-8") as f:
        plugin = json.load(f)["hooks"]
    settings = _load_settings(settings_path)
    hooks = settings.get("hooks", {})
    if not isinstance(hooks, dict):
        raise SourceError(f"settings.json 의 hooks 가 객체가 아니다(고치지 않았다): path={settings_path}")
    copy_install = any(_is_cld(e) for v in hooks.values() if isinstance(v, list) for e in v)
    if not add_missing and not copy_install:
        return "건너뜀(cld 훅 없음 — 플러그인 설치면 정상)"
    added = updated = split = rewritten = tailed = 0
    for event, entries in plugin.items():
        cur = hooks.get(event)
        mine = [e for e in cur if isinstance(e, dict) and _is_cld(e)] if isinstance(cur, list) else []
        if mine:
            for e in mine:                  # 옛 명령 꼴 — PowerShell 훅 셸에서 훅이 조용히 실패하거나 가드가 열린다
                inner = e.get("hooks")
                for h in inner if isinstance(inner, list) else []:
                    c = h.get("command") if isinstance(h, dict) else None
                    if isinstance(c, str) and _is_cld(h) and _old_command(c):
                        rewritten += int(OLD_PROJECT_CMD in c)
                        tailed += int(c.rstrip().endswith(PRE_BASH_END))
                        h["command"] = _new_command(c)
            new = entries[0].get("matcher")
            for e in mine:
                if new is None or e.get("matcher") not in OLD_MATCHERS.get(event, ()) or e.get("matcher") == new:
                    continue
                inner = e.get("hooks", [])
                if not isinstance(inner, list):     # 손으로 깨뜨린 꼴 — 고치지 않고 둔다(doctor 훅 행이 알린다)
                    continue
                cld = [h for h in inner if _is_cld(h)]
                other = [h for h in inner if not _is_cld(h)]
                if other:       # 남의 훅과 한 묶음이다 — cld 훅만 떼어 새 묶음으로(남의 훅 matcher 는 그대로)
                    e["hooks"] = other
                    moved = {k: v for k, v in e.items() if k != "hooks"}
                    moved.update({"matcher": new, "hooks": cld})
                    cur.insert(cur.index(e) + 1, moved)
                    split += 1
                else:
                    e["matcher"] = new
                updated += 1
            continue
        if cur is not None and not isinstance(cur, list):
            raise SourceError(f"settings.json 의 hooks.{event} 가 목록이 아니다(고치지 않았다): path={settings_path}")
        cur = hooks.setdefault(event, [])
        for e in entries:
            cur.append(json.loads(json.dumps(e).replace(json.dumps(PLUGIN_CMD)[1:-1], json.dumps(PROJECT_CMD)[1:-1])))
            added += 1
    if (added or updated or rewritten or tailed) and not dry:
        settings["hooks"] = hooks
        os.makedirs(os.path.dirname(settings_path), exist_ok=True)
        backup(settings_path)
        tmp = settings_path + ".cldtmp"
        with open(tmp, "w", encoding="utf-8", newline="\n") as f:
            json.dump(settings, f, ensure_ascii=False, indent=2)
            f.write("\n")
        os.replace(tmp, settings_path)
    done = ([f"훅 {added}개 더함"] if added else []) + ([f"matcher {updated}개 갱신"] if updated else []) + \
        ([f"남의 훅과 한 묶음이던 cld 훅 {split}개를 새 묶음으로 뗌"] if split else []) + \
        ([f"옛 맨 꼴 명령 {rewritten}개를 중괄호 꼴로 고침(PowerShell 훅 셸)"] if rewritten else []) + \
        ([f"PreToolUse 명령 {tailed}개에 꼬리({GUARD_TAIL.strip('; ')})를 붙임(PowerShell 훅 셸 · 사본 없음에 가드가 열리지 않게)"]
         if tailed else [])
    return " · ".join(done) if done else "훅 이미 있음(그대로)"


def _old_command(command: str) -> str:
    """cld 훅 명령이 옛 꼴이면 그 사유, 아니면 빈 문자열. 옛 꼴은 맨 꼴 경로(``OLD_PROJECT_CMD`` — PowerShell 에서 경로가 빈다)와
    꼬리 없는 PreToolUse 명령(T-18 — PowerShell 에서 사본이 없으면 가드가 열린다)이다."""
    if OLD_PROJECT_CMD in command:
        return "맨 꼴 경로($CLAUDE_PROJECT_DIR)"
    if command.rstrip().endswith(PRE_BASH_END):
        return f"꼬리({GUARD_TAIL.strip('; ')}) 없음"      # hook_state 가 사건 이름(PreToolUse)을 앞에 붙인다
    return ""


def _new_command(command: str) -> str:
    """옛 꼴 cld 훅 명령을 지금 꼴로 고친다(맨 꼴 경로를 중괄호 꼴로 · 꼬리 없는 PreToolUse 명령에 ``GUARD_TAIL``)."""
    c = command.replace(OLD_PROJECT_CMD, PROJECT_CMD)
    return c.rstrip() + GUARD_TAIL if c.rstrip().endswith(PRE_BASH_END) else c


def _plugin_setting(target: str) -> tuple[Optional[bool], str]:
    """(closed-loop-dev 플러그인이 켜졌나, 어느 설정에서) — local > project > user 순으로 처음 적힌 값이 이긴다. 없으면 (None, "")."""
    paths = [os.path.join(target, ".claude", "settings.local.json"), os.path.join(target, ".claude", "settings.json"),
             os.path.join(os.path.expanduser("~"), ".claude", "settings.json")]
    for p in paths:
        try:
            plugins = _load_settings(p).get("enabledPlugins", {})
        except SourceError:
            continue
        if isinstance(plugins, dict):
            hits = [v for k, v in plugins.items() if k.startswith("closed-loop-dev@")]
            if hits:
                return bool(hits[0]), p
    return None, ""


def _named_groups(pattern: str) -> str:
    """JavaScript 이름 붙은 묶음 ``(?<이름>`` 을 Python 꼴 ``(?P<이름>`` 으로 바꾼다.

    이스케이프(``\\(``)와 문자 클래스(``[…]``) 안은 묶음이 아니므로 그대로 둔다. 클래스는 ``PY_ONLY_REGEX_RE`` 가 ``[]`` · ``[^]`` 를
    먼저 거르므로 첫 ``]`` 가 닫는다(S10 재검토 — 클래스 안 ``(?<x`` 를 바꿔 doctor 가 거짓 ✓ 를 냈다).
    """
    out: list[str] = []
    i, n, cls = 0, len(pattern), False
    while i < n:
        c = pattern[i]
        if c == "\\":
            out.append(pattern[i:i + 2])
            i += 2
            continue
        if cls:
            cls = c != "]"
        elif c == "[":
            cls = True
        elif pattern.startswith("(?<", i) and re.match(r"[A-Za-z_]", pattern[i + 3:i + 4]):
            out.append("(?P<")
            i += 3
            continue
        out.append(c)
        i += 1
    return "".join(out)


def _quantified_lookaround(pattern: str) -> bool:
    """수량자가 붙은 전후방 탐색(``(?<=a)*`` · ``(?!x)?``)이 있는가.

    JavaScript 는 뒤 탐색에 붙은 수량자를 구문 오류로 본다(Claude Code 는 그 matcher 를 맞지 않는 것으로 본다). Python 은 받는다.
    앞 탐색은 두 쪽이 다 받지만 뜻이 같다고 단정하지 않는다(닫히는 쪽 · S10 셋째 반증). 이스케이프와 문자 클래스 안은 묶음이 아니다.
    """
    stack: list[bool] = []                   # 열린 괄호마다 전후방 탐색인가
    i, n, cls = 0, len(pattern), False
    while i < n:
        c = pattern[i]
        if c == "\\":
            i += 2
            continue
        if cls:
            cls = c != "]"
        elif c == "[":
            cls = True
        elif c == "(":
            stack.append(pattern.startswith(("(?=", "(?!", "(?<=", "(?<!"), i))
        elif c == ")" and stack and stack.pop() and pattern[i + 1:i + 2] in ("*", "+", "?", "{"):
            return True
        i += 1
    return False


def _matcher_covers(matcher: object, word: str) -> bool:
    """matcher 가 ``word`` 에 맞는가. 없음 · 빈 값 · ``*`` 는 모두에 맞는다.

    Claude Code(2.1.233)처럼 본다. 영숫자 · ``_`` · ``|`` · ``,`` · 공백 · ``-`` 만이면 ``|`` · ``,`` 로 나눠 앞뒤 공백을 떼고
    정확히 맞춘다. 그 밖의 꼴은 정규식 부분 일치(search)다. 둘 다 도구의 옛 이름(``MATCHER_ALIASES`` — ``Task`` 는 ``Agent``)도
    맞춘다(T-47). Claude Code 는 JavaScript RegExp 로 본다. Python re 와 뜻이 갈리는 구문 가운데 알려진 것(``PY_ONLY_REGEX_RE``)이면
    거짓이다(닫히는 쪽 · doctor 가 손으로 고치라고 알린다). 알려지지 않은 차이까지 JavaScript 와 같다고 보장하지는 않는다.
    JavaScript 의 이름 붙은 묶음 ``(?<이름>`` 은 Python 꼴 ``(?P<이름>`` 으로 바꿔 본다(문자 클래스 안 · ``\\(`` 뒤는 그대로).
    문자열이 아닌 matcher(목록 등)는 Claude Code 가 설정 오류로 그 파일을 버리므로 거짓이다. 없음(None)은 키가 없는 것이다 —
    값이 null 로 적힌 꼴은 ``hook_state`` 가 깨진 hooks 로 따로 거른다. Python 이 읽지 못하는 정규식(``re.error`` · 수 범위를 넘은
    반복 · 깊은 괄호)도 거짓이다(doctor 가 표를 끝까지 낸다 · S10 셋째 반증).
    """
    if matcher is None:
        return True
    if not isinstance(matcher, str):
        return False
    m = matcher
    if m in ("", "*"):
        return True
    names = {word} | {old for old, new in MATCHER_ALIASES.items() if new == word}
    if re.fullmatch(r"[A-Za-z0-9_|, -]+", m):
        return bool(names & {w.strip() for w in re.split(r"[|,]", m)})
    if PY_ONLY_REGEX_RE.search(m) or _quantified_lookaround(m):
        return False
    m = _named_groups(m)
    try:
        return any(re.search(m, n) is not None for n in names)
    except (re.error, OverflowError, RecursionError, ValueError):
        return False


def hook_state(target: str) -> tuple[bool, str]:
    """(괜찮은가, 자세히) — 프로젝트 settings.json 의 cld 훅 matcher 가 ``NEEDED_MATCHERS`` 낱말에 맞는가 · cld 훅 명령이 옛 꼴이
    아닌가(T-33) · 플러그인이 켜졌나."""
    path = os.path.join(target, ".claude", "settings.json")
    try:
        hooks = _load_settings(path).get("hooks", {})
    except SourceError as e:
        return False, str(e)
    if not isinstance(hooks, dict):
        return False, "settings.json 의 hooks 가 객체가 아니다"
    # Claude Code 는 스키마에 어긋난 설정 파일을 통째로 버린다(cld 훅 전부가 꺼진다). 갱신은 이 꼴을 고치지 않는다 — 사건 값이
    # 목록이 아니면 merge_hooks 가 SourceError 로 멈추고, 객체가 아닌 항목 · null matcher 는 건드리지 않는다(S10 셋째 반증)
    notlist = sorted(ev for ev, v in hooks.items() if not isinstance(v, list))
    broken = sorted({ev for ev, v in hooks.items() if isinstance(v, list) for e in v
                     if not isinstance(e, dict) or ("matcher" in e and not isinstance(e["matcher"], str))
                     or (isinstance(e.get("hooks"), list) and not all(isinstance(h, dict) for h in e["hooks"]))})
    schema = ([f"{' · '.join(notlist)} 의 값이 목록이 아니다"] if notlist else []) + \
        ([f"깨진 hooks({' · '.join(broken)} — 객체가 아닌 항목 · 문자열이 아닌 matcher)"] if broken else [])
    found = {ev: [e for e in v if isinstance(e, dict) and _is_cld(e)] for ev, v in hooks.items() if isinstance(v, list)}
    found = {ev: v for ev, v in found.items() if v}
    if not found and schema:                 # 플러그인 설치인지 모른다 — 깨진 꼴만 알린다
        return False, " · ".join(p + "(손으로)" for p in schema) + " — " + HAND_FIX
    if not found:
        on, where = _plugin_setting(target)
        if on:
            return True, f"플러그인 훅 사용(.claude/settings.json 에 cld 훅 없음 · 켬: {where})"
        if on is False:
            return False, f"플러그인이 꺼져 있다({where}) — 훅 · git 가드가 돌지 않는다"
        return False, "cld 훅이 없다 — 플러그인이 아니면 scripts/install.py 를 다시 돈다"
    problems: list[tuple[str, bool]] = [(p, True) for p in schema]   # (문제, 손으로 고치나) — 문제마다 가른다(S10 재검토)
    bad = sorted({ev for ev, es in found.items() for e in es if not isinstance(e.get("hooks"), list)})
    if bad:                                  # Claude Code 가 훅으로 쓰지 못하는 꼴 — matcher 가 맞아도 ✓ 가 아니다
        problems.append((f"{' · '.join(bad)} cld 묶음의 hooks 가 목록이 아니다", True))
    for ev, words in NEEDED_MATCHERS.items():
        ms = [e.get("matcher") for e in found.get(ev, [])]
        if not ms:
            if ev not in notlist:            # 목록이 아닌 값 안의 훅은 «목록이 아니다» 가 이미 알린다
                problems.append((f"{ev} cld 훅 없음", False))
            continue
        missing = [w for w in words if not any(_matcher_covers(m, w) for m in ms)]
        if missing:
            more = f"({' · '.join(missing[1:])} 도)" if missing[1:] else ""
            # merge_hooks 는 옛 판 matcher(목록인 hooks)만 새 matcher 로 바꾼다. 그런 묶음이 없으면 손으로 고친다
            fixable = any(e.get("matcher") in OLD_MATCHERS.get(ev, ()) and isinstance(e.get("hooks"), list) for e in found[ev])
            problems.append((f"{ev} matcher({' · '.join(str(m) for m in ms)})에 {missing[0]} 가 없다{more}", not fixable))
    olds = sorted({(ev, why) for ev, es in found.items() for e in es if isinstance(e.get("hooks"), list)
                   for h in e["hooks"] if isinstance(h, dict) and _is_cld(h) and isinstance(h.get("command"), str)
                   for why in [_old_command(h["command"])] if why})
    for hand_old in (False, True):           # merge_hooks 는 hooks.json 의 사건(PLUGIN_EVENTS)만 돈다
        part = [f"{ev} {why}" for ev, why in olds if (ev not in PLUGIN_EVENTS) == hand_old]
        if part:
            problems.append(("옛 꼴 명령(" + " · ".join(part) + ")", hand_old))
    if "Stop" not in found and "Stop" not in notlist:
        problems.append(("Stop cld 훅 없음", False))
    if any(ev in PLUGIN_EVENTS for ev in notlist):   # 갱신이 SourceError 로 멈춰 아무것도 고치지 못한다 — 모두 손으로
        problems = [(p, True) for p, _ in problems]
    if problems:
        fix = (["`cld.py init --target <저장소> --upgrade-copies`"] if any(not h for _, h in problems) else []) + \
            ([HAND_FIX] if any(h for _, h in problems) else [])
        return False, " · ".join(p + ("(손으로)" if h else "") for p, h in problems) + " — " + " · ".join(fix)
    return True, " · ".join(f"{ev} {found[ev][0].get('matcher', '(모두)')}" for ev in sorted(found))


def harness_version(harness_dir: str) -> Optional[str]:
    """하네스 폴더(``.cld/harness`` 등)의 ``cldlib/__init__.py`` 에 적힌 판. 없으면 None."""
    try:
        m = VERSION_RE.search(Path(harness_dir, "cldlib", "__init__.py").read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError):
        return None
    return m.group(1) if m else None


def version_key(v: Optional[str]) -> Optional[tuple[int, ...]]:
    """``x.y.z`` 를 비교용 튜플로. 꼴이 다르면 None."""
    if not v or not re.fullmatch(r"\d+(\.\d+)*", v):
        return None
    return tuple(int(x) for x in v.split("."))
