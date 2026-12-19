# -*- coding: utf-8 -*-
"""딸린 워크트리에 주 작업 폴더의 cld 설정(``.cld`` · ``.claude``)을 깐다(0.6.0).

``.cld/`` · ``.claude/`` 를 추적하지 않는 저장소에서는 새 워크트리에 하네스 · 규칙 · 스킬 · 훅이 없다. 그 폴더에서 연 세션은
가드도 폐루프도 없이 돈다. 이 명령이 주 작업 폴더의 것을 베낀다. 주 작업 폴더의 하네스로 부른다(새 워크트리에는 아직 없다).

옮기는 것은 ``FILES`` · ``FOLDERS`` 뿐이다. 개인 설정(``settings.local.json``) · 백업(``.cldbak`` · ``.bak``) · 캐시 · 게이트 증거는 두고 온다.
git 이 추적하는 파일은 옮기지 않는다(체크아웃이 그 브랜치의 판을 준다). 이미 있는 파일은 덮지 않는다. 링크는 따라가지 않고 알린다.
중간에 멈춰도 가드가 열리지 않게 옮기는 순서를 둔다(``LAST``). 하네스의 ``cld.py`` 가 없으면 훅은 명령을 막고, 설정 없이 ``cld.py`` 만 있으면 지나 보낸다.
"""
from __future__ import annotations

import fnmatch
import os
import re
import shutil
import stat
from dataclasses import dataclass
from typing import Optional

from . import config as cfgmod
from . import copies, tree

FILES = (".cld/config.toml", ".claude/settings.json")
FOLDERS = (".cld/harness", ".claude/skills", ".claude/agents", ".claude/rules", ".claude/commands", ".claude/hooks")
LAST = (".cld/config.toml", ".cld/harness/cld.py", ".claude/settings.json")      # 맨 뒤에 이 순서로 옮긴다
SKIP = ("__pycache__", "*.pyc", "*.cldbak*", "*.cldtmp", "*.bak", "*.bak-*", "*.bak.*")
LOCAL = ".claude/settings.local.json"


@dataclass(frozen=True)
class Setup:
    """깔기 결과. 경로는 설정 루트 기준이다."""

    source: str                      # 주 작업 폴더의 설정 루트
    target: str                      # 워크트리의 설정 루트
    copied: tuple[str, ...]
    kept: tuple[str, ...]            # 이미 있어 두었다
    tracked: int                     # git 이 추적해 옮기지 않은 파일 수
    absent: tuple[str, ...]          # 그 가운데 워크트리의 가지에 없는 것(가지를 딴 뒤에 들어온 파일)
    unguarded: str                   # 깐 뒤에도 세션이 가드 없이 도는 까닭(없으면 빈 문자열)
    links: tuple[str, ...]           # 링크라 옮기지 않은 것
    notes: tuple[str, ...]           # 사용자가 볼 것


def _is_link(path: str) -> bool:
    """심볼릭 링크나 Windows 정션인가(``os.path.islink`` 는 정션을 모른다)."""
    st = os.lstat(path)
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0))


def _walk(root: str, rel: str, links: list[str]) -> list[str]:
    """``rel`` 아래의 옮길 파일(``SKIP`` 을 뺀다). 링크는 ``links`` 에 모은다."""
    path = os.path.join(root, rel)
    if not os.path.lexists(path):
        return []
    if _is_link(path):
        links.append(rel)
        return []
    if not os.path.isdir(path):
        return [rel]
    return [f for name in sorted(os.listdir(path)) if not any(fnmatch.fnmatchcase(name.lower(), p) for p in SKIP)
            for f in _walk(root, f"{rel}/{name}", links)]


def setup(target: str, source: Optional[str] = None, dry: bool = False) -> Setup:
    """``target`` 이 든 딸린 워크트리에 주 작업 폴더의 cld 설정을 깐다.

    Args:
        target: 워크트리 안 아무 폴더.
        source: 주 작업 폴더의 설정 루트. 없으면 주 작업 폴더의 최상위다(설정을 하위 폴더에 둔 저장소만 준다).
        dry: 쓰지 않고 무엇을 할지만 낸다.

    Raises:
        TreeError: git 저장소가 아니거나, 딸린 워크트리가 아니거나, ``source`` 가 그 저장소의 주 작업 폴더에 있지 않다.
        ConfigError: 주 작업 폴더에 읽을 수 있는 설정이 없다.
    """
    at = tree.place(target)
    if at is None:
        raise tree.TreeError(f"git 저장소가 아니다: {os.path.abspath(target)}")
    if at.main is None:
        raise tree.TreeError(f"딸린 워크트리가 아니라 주 작업 폴더다: {os.path.abspath(target)} — 깔 워크트리를 --target 으로 준다")
    top = _top(target)
    src = os.path.abspath(source or at.main)
    if not os.path.isfile(os.path.join(src, cfgmod.CONFIG_REL)):
        raise cfgmod.ConfigError(f"주 작업 폴더에 {cfgmod.CONFIG_REL} 이 없다: {src} — 설정을 하위 폴더에 두었으면 --from 으로 그 폴더를 준다. "
                                 "bare 저장소에 워크트리만 둔 배치는 지원하지 않는다(그 워크트리에 scripts/install.py 로 깐다)")
    cfg = cfgmod.load(src)
    home = tree.place(src)
    if home is None or home.main is not None or not tree.same_repo(src, target):
        raise tree.TreeError(f"--from 은 이 워크트리와 같은 저장소의 주 작업 폴더여야 한다: {src}")
    dst = os.path.normpath(os.path.join(top, os.path.relpath(os.path.realpath(src), os.path.realpath(_top(src)))))
    links: list[str] = []
    found = [f for p in (*FOLDERS, *FILES) for f in _walk(src, p, links)]
    found.sort(key=lambda f: LAST.index(f) + 1 if f in LAST else 0)
    tracked = set(tree._paths(tree._git(src, "ls-files", "-z", "--", ".cld", ".claude")))
    todo = [f for f in found if f not in tracked]
    kept = tuple(f for f in todo if os.path.lexists(os.path.join(dst, f)))
    through = tuple(f for f in todo if f not in kept and _under_link(dst, f))       # 워크트리 쪽 폴더가 링크면 밖에 쓰게 된다
    links += [f"{f}(워크트리의 윗 폴더가 링크)" for f in through]
    copied = tuple(f for f in todo if f not in kept and f not in through)
    absent = tuple(f for f in found if f in tracked and not os.path.lexists(os.path.join(dst, f)))
    for f in () if dry else copied:
        out = os.path.join(dst, f)
        tmp = out + ".cldtmp"                # 쓰다 끊긴 파일이 «이미 있다» 로 남지 않게
        try:
            os.makedirs(os.path.dirname(out), exist_ok=True)
            shutil.copy2(os.path.join(src, f), tmp)
            os.replace(tmp, out)
        except OSError as e:
            if os.path.exists(tmp):
                os.chmod(tmp, stat.S_IREAD | stat.S_IWRITE)      # 원본이 읽기 전용이면 사본도 그렇다
                os.remove(tmp)
            raise tree.TreeError(f"{f} 을 옮기지 못해 멈췄다({e}) — 덜 깔렸다. 원인을 고치고 다시 부른다(옮긴 파일은 건너뛴다)") from None
    notes = []
    try:                                   # 워크트리에 놓인 설정을 본다(있던 것 · git 이 추적하는 것은 주 작업 폴더와 다를 수 있다)
        cfg = cfgmod.load(dst) if os.path.isfile(os.path.join(dst, cfgmod.CONFIG_REL)) else cfg
    except cfgmod.ConfigError as e:
        notes.append(f"⚠ 워크트리의 설정을 읽지 못했다: {e}")
    inside = [g.name for g in cfg.gates if any(_mentions(v, src) for v in (*g.cmd, g.cwd, *(e for _k, e in g.env)))]
    if inside:
        notes.append(f"⚠ 게이트 {' · '.join(inside)} 에 주 작업 폴더의 절대 경로가 있다 — 그대로 돌면 워크트리가 아니라 주 작업 폴더를 시험한다. "
                     "워크트리 설정에서 설정 루트 기준 경로로 고친다")
    if os.path.isfile(os.path.join(src, LOCAL)) and not os.path.lexists(os.path.join(dst, LOCAL)):
        notes.append(f"{LOCAL} 은 개인 설정이라 옮기지 않았다 — 필요하면 직접 베낀다")
    docs = [cfg.tasks_dir, cfg.changelog, cfg.ledger, *(p for d in cfg.active_sets() for p in (d.master_plan, d.session_prompts, d.handover, d.decisions))]
    gone = [p for p in dict.fromkeys(filter(None, docs)) if os.path.exists(os.path.join(src, p)) and not os.path.exists(os.path.normpath(os.path.join(dst, p)))]
    if gone:
        notes.append(f"⚠ 설정의 문서 자리가 워크트리에 없다: {' · '.join(gone)} — 추적하지 않는 문서이거나 저장소 밖을 가리키는 상대 경로다. "
                     "워크트리 설정에 절대 경로를 적는다")
    return Setup(src, dst, copied, kept, len(found) - len(todo), absent, "" if dry else _unguarded(src, dst), tuple(links), tuple(notes))


def _under_link(root: str, rel: str) -> bool:
    """``root`` 아래 ``rel`` 의 윗 폴더 가운데 링크가 있나."""
    parts = rel.split("/")[:-1]
    ups = (os.path.join(root, *parts[:i]) for i in range(1, len(parts) + 1))
    return any(os.path.lexists(u) and _is_link(u) for u in ups)


def _mentions(value: str, root: str) -> bool:
    """``value`` 에 폴더 ``root`` 나 그 아래의 절대 경로가 들었나."""
    flat, want = (re.sub(r"[\\/]+", "/", v).lower().rstrip("/") for v in (value, root))
    return want + "/" in flat or flat.endswith(want)


def _unguarded(src: str, dst: str) -> str:
    """워크트리에서 연 세션이 가드 없이 도는 까닭. 주 작업 폴더도 같은 상태면 이 명령의 탓이 아니므로 빈 문자열이다."""
    gone = [p for p in LAST[:2] if not os.path.isfile(os.path.join(dst, p)) and os.path.isfile(os.path.join(src, p))]
    if gone:
        return f"{' · '.join(gone)} 이 없다"
    return "" if _has_guard(dst) or not _has_guard(src) else "훅: .claude/settings.json 에 PreToolUse cld 훅이 없다"


def _has_guard(root: str) -> bool:
    """가드 훅이 걸려 있나(settings.json 의 PreToolUse cld 훅 · 켜진 플러그인). 다른 훅과 matcher 의 문제는 ``doctor`` 가 본다."""
    try:
        hooks = copies._load_settings(os.path.join(root, *FILES[1].split("/"))).get("hooks")
    except copies.SourceError:             # 읽지 못하는 설정 파일은 Claude Code 도 쓰지 않는다
        return False
    groups = hooks.get("PreToolUse") if isinstance(hooks, dict) else None
    own = isinstance(groups, list) and any(isinstance(e, dict) and copies._is_cld(e) for e in groups)
    return own or copies._plugin_setting(root)[0] is True


def _top(path: str) -> str:
    return tree._git(path, "rev-parse", "--show-toplevel", timeout=60).decode("utf-8", "surrogateescape").rstrip("\n")


def render(s: Setup, dry: bool) -> str:
    """사용자에게 보일 글."""
    out = [f"[closed-loop-dev] worktree setup{'(dry-run)' if dry else ''} — {s.source} → {s.target}"]
    if s.absent:
        more = f" 외 {len(s.absent) - 3}개" if len(s.absent) > 3 else ""
        out.append(f"⚠ git 이 추적하는 cld 파일 {s.tracked}개 가운데 {len(s.absent)}개가 이 워크트리의 가지에 없다({' · '.join(s.absent[:3])}{more}) — "
                   "가지를 딴 뒤에 들어온 파일이다. 이 세션에 필요하면 그 파일이 든 가지를 먼저 합친다")
    if s.copied or s.kept or not s.tracked:
        out.append(f"{'옮길 것' if dry else '옮겼다'} {len(s.copied)} · 이미 있어 둔 것 {len(s.kept)} · git 이 추적해 뺀 것 {s.tracked}")
    elif not s.absent:
        out.append(f"할 일이 없다: cld 파일 {s.tracked}개를 git 이 추적한다 — 체크아웃이 이미 깔았다")
    if s.unguarded:
        out.append(f"⚠ 이 워크트리에서 연 세션은 가드가 돌지 않는다 — {s.unguarded}")
    if s.links:
        out.append(f"⚠ 링크라 옮기지 않았다: {' · '.join(s.links)}")
    return "\n".join(out + list(s.notes))
