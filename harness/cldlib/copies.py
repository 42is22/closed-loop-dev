# -*- coding: utf-8 -*-
"""복사본(스킬 · 에이전트 · 규칙 · 훅 설정 · 하네스 사본)의 대조와 갱신 — ``doctor`` · ``init --upgrade-copies`` · 복사 설치가 쓴다.

원본은 도구(플러그인 · 클론)의 ``skills/`` · ``agents/`` · ``rules/`` · ``hooks/hooks.json`` 이다. 대상 저장소의
``.cld/harness`` 사본으로 돌면 원본이 없다(``has_sources`` 가 거짓 · ``upgrade`` 는 SourceError).
대조는 줄 끝(CRLF · LF)을 무시한다. 바꾸는 파일은 ``<파일>.cldbak`` 으로 백업한다(다른 내용의 백업이 이미 있으면 ``.cldbak.2`` …).
규칙은 손으로 고친 흔적이 흔하므로 ``force_rules`` 일 때만 바꾼다.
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
# 옛 판이 깐 matcher. 이 값이면 hooks.json 의 matcher 로 고친다(사용자가 바꾼 matcher 는 그대로 둔다)
OLD_MATCHERS = {"PreToolUse": ("Bash",), "SessionStart": ("startup|resume|clear|compact",)}
# 훅 matcher 에 있어야 하는 낱말(doctor 가 본다)
NEEDED_MATCHERS = {"PreToolUse": "PowerShell", "SessionStart": "fork"}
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
    with open(tmp, "wb") as f:
        f.write(data)
    os.replace(tmp, dst)
    return f" · 백업 {os.path.basename(bak)}" if bak else ""


def check_settings(root: str) -> None:
    """``.claude/settings.json`` 을 읽어 본다(쓰지 않는다). 못 읽으면 SourceError — 사본 · 하네스를 바꾸기 전에 멈추려고 부른다."""
    merge_hooks(os.path.join(root, ".claude", "settings.json"), True, add_missing=False)


def upgrade(cfg: Config, force_rules: bool = False, dry: bool = False) -> list[tuple[str, str]]:
    """스킬 · 에이전트 복사본 가운데 원본과 다른 것만 바꾸고(``.cldbak``), 훅 matcher 를 고친다. 규칙은 ``force_rules`` 일 때만.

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
    cld 훅 명령이 옛 맨 꼴(``OLD_PROJECT_CMD``)이면 matcher 와 상관없이 중괄호 꼴로 고친다(남의 훅 명령은 그대로).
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
    added = updated = split = rewritten = 0
    for event, entries in plugin.items():
        cur = hooks.get(event)
        mine = [e for e in cur if isinstance(e, dict) and _is_cld(e)] if isinstance(cur, list) else []
        if mine:
            for e in mine:                  # 옛 맨 꼴 명령 — PowerShell 훅 셸에서 경로가 비어 훅이 조용히 실패한다
                inner = e.get("hooks")
                for h in inner if isinstance(inner, list) else []:
                    c = h.get("command") if isinstance(h, dict) else None
                    if isinstance(c, str) and OLD_PROJECT_CMD in c:
                        h["command"] = c.replace(OLD_PROJECT_CMD, PROJECT_CMD)
                        rewritten += 1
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
    if (added or updated or rewritten) and not dry:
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
        ([f"옛 맨 꼴 명령 {rewritten}개를 중괄호 꼴로 고침(PowerShell 훅 셸)"] if rewritten else [])
    return " · ".join(done) if done else "훅 이미 있음(그대로)"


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


def _matcher_covers(matcher: object, word: str) -> bool:
    """matcher 가 ``word`` 에 맞는가. 없음 · 빈 값 · ``*`` 는 모두에 맞는다. ``a|b`` 낱말 목록은 정확히 맞춘다.

    그 밖의 꼴은 Claude Code 처럼 정규식 부분 일치(search)로 본다.
    """
    m = "" if matcher is None else str(matcher)
    if m in ("", "*"):
        return True
    if re.fullmatch(r"[\w|]+", m):
        return word in m.split("|")
    try:
        return re.search(m, word) is not None
    except re.error:
        return False


def hook_state(target: str) -> tuple[bool, str]:
    """(괜찮은가, 자세히) — 프로젝트 settings.json 의 cld 훅 matcher 가 PowerShell · fork 에 맞는가 · 플러그인이 켜졌나."""
    path = os.path.join(target, ".claude", "settings.json")
    try:
        hooks = _load_settings(path).get("hooks", {})
    except SourceError as e:
        return False, str(e)
    if not isinstance(hooks, dict):
        return False, "settings.json 의 hooks 가 객체가 아니다"
    found = {ev: [e for e in v if isinstance(e, dict) and _is_cld(e)] for ev, v in hooks.items() if isinstance(v, list)}
    found = {ev: v for ev, v in found.items() if v}
    if not found:
        on, where = _plugin_setting(target)
        if on:
            return True, f"플러그인 훅 사용(.claude/settings.json 에 cld 훅 없음 · 켬: {where})"
        if on is False:
            return False, f"플러그인이 꺼져 있다({where}) — 훅 · git 가드가 돌지 않는다"
        return False, "cld 훅이 없다 — 플러그인이 아니면 scripts/install.py 를 다시 돈다"
    problems: list[str] = []
    bad = sorted({ev for ev, es in found.items() for e in es if not isinstance(e.get("hooks"), list)})
    if bad:                                  # Claude Code 가 훅으로 쓰지 못하는 꼴 — matcher 가 맞아도 ✓ 가 아니다
        problems.append(f"{' · '.join(bad)} cld 묶음의 hooks 가 목록이 아니다")
    hand = bool(bad)
    for ev, word in NEEDED_MATCHERS.items():
        ms = [e.get("matcher") for e in found.get(ev, [])]
        if not ms:
            problems.append(f"{ev} cld 훅 없음")
        elif not any(_matcher_covers(m, word) for m in ms):
            problems.append(f"{ev} matcher({' · '.join(str(m) for m in ms)})에 {word} 가 없다")
            hand = hand or any(m not in OLD_MATCHERS.get(ev, ()) for m in ms)
    if "Stop" not in found:
        problems.append("Stop cld 훅 없음")
    if problems:
        fix = ("--upgrade-copies 가 고치지 않는 꼴(사용자가 바꾼 matcher · 깨진 hooks)이다 — settings.json 을 손으로 고친다" if hand
               else "`cld.py init --target <저장소> --upgrade-copies`")
        return False, " · ".join(problems) + f" — {fix}"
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
