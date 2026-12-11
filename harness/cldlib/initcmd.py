# -*- coding: utf-8 -*-
"""대상 저장소에 폐루프 틀을 깐다 — 문서 셋 · tasks · 규칙 · 설정 · 하네스 사본.

«도입(adopt)» 은 이미 계획 · 세션 프롬프트 · 인수인계 문서가 있는 저장소에 붙는다. 문서 틀을 만들지 않고,
설정이 기존 문서를 가리키게 한다(병렬 문서를 만들지 않는다). 인수인계에 삽입 표식이 없으면 알린다.

있는 파일은 덮지 않는다(``--force`` 일 때만). 무엇을 만들고 무엇을 건너뛰었는지 표로 알린다.
하네스는 대상 저장소 ``.cld/harness/`` 에 사본으로 둔다 — 스킬 · 게이트가 플러그인 설치 여부와 무관하게 같은 경로를 부른다.
"""
from __future__ import annotations

import datetime as _dt
import os
import re
import shutil
from dataclasses import dataclass
from typing import Optional

from . import __version__, config

def plain_path(path: str) -> str:
    """Windows 의 ``\\\\?\\`` · ``\\\\?\\UNC\\`` 접두(대소문자 무시)를 뗀 경로.

    cld.py 는 긴 경로에서 이 접두로 import 한다(T-19 사실 10). 경로 비교(사본으로 제 사본 갱신 막기) · 표시는 접두 없는
    경로로 한다 — 한쪽에만 접두가 있으면 같은 폴더를 다르게 본다(S10 반증).
    """
    if path[:8].upper() == "\\\\?\\UNC\\":
        return "\\\\" + path[8:]
    return path[4:] if path.startswith("\\\\?\\") else path


TOOL_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(plain_path(os.path.abspath(__file__)))))


@dataclass(frozen=True)
class Planned:
    src: str          # 틀 경로(도구 저장소 기준) 또는 "<harness>"
    dst: str          # 대상 저장소 기준
    render: bool      # 자리표시를 채우는가


RULES = ("process", "git", "verification", "writing")


@dataclass(frozen=True)
class Adopt:
    """기존 문서에 붙인다(저장소 루트 기준 경로)."""

    master_plan: str
    session_prompts: str
    handover: str
    tasks_dir: str = "tasks"
    changelog: str = "CHANGELOG.md"
    state_column: str = "상태"


def slugify(name: str) -> str:
    s = re.sub(r"[^0-9A-Za-z]+", "_", name).strip("_").lower()
    return s or "project"


def plan(name: str, slug: str, date8: str, docs_dir: str, writing_rule: bool, adopt: Optional[Adopt] = None,
         rules: Optional[list[str]] = None) -> tuple[list[Planned], dict]:
    if adopt is not None:
        # 경로는 TOML 기본 문자열에 들어간다 — Windows 의 \ 는 이스케이프로 읽혀 설정이 깨지므로 / 로 적는다(Windows 도 / 를 받는다)
        names = {"MASTER_PLAN": adopt.master_plan.replace("\\", "/"), "SESSION_PROMPTS": adopt.session_prompts.replace("\\", "/"),
                 "HANDOVER": adopt.handover.replace("\\", "/"), "TASKS_DIR": adopt.tasks_dir.replace("\\", "/"),
                 "CHANGELOG": adopt.changelog.replace("\\", "/"), "PLAN_STATE_COLUMN": adopt.state_column}
    else:
        names = {
        "MASTER_PLAN": f"{docs_dir}/PLN-{slug}_master_plan-{date8}.md",
        "SESSION_PROMPTS": f"{docs_dir}/GDE-{slug}_phase_session_prompts-{date8}.md",
        "HANDOVER": f"{docs_dir}/GDE-{slug}_phase_handover-{date8}.md",
        "TASKS_DIR": "tasks",
        "CHANGELOG": "CHANGELOG.md",
        "PLAN_STATE_COLUMN": "상태",
    }
    selected = list(rules) if rules else ["process", "git", "verification"] + (["writing"] if writing_rule else [])
    bad = [r for r in selected if r not in RULES]
    if bad:
        raise ValueError(f"모르는 규칙: {bad} — 고를 수 있는 것: {', '.join(RULES)}")
    docs = [] if adopt is not None else [
        Planned("templates/master-plan.md", names["MASTER_PLAN"], True),
        Planned("templates/session-prompts.md", names["SESSION_PROMPTS"], True),
        Planned("templates/handover.md", names["HANDOVER"], True),
        Planned("templates/tasks-README.md", "tasks/README.md", True),
        Planned("templates/task-TEMPLATE.md", "tasks/TEMPLATE.md", True),
        Planned("templates/changelog.md", "CHANGELOG.md", True),
    ]
    items = docs + [Planned("templates/config.toml", ".cld/config.toml", True)]
    items += [Planned(f"rules/cld-{r}.md", f".claude/rules/cld-{r}.md", True) for r in RULES if r in selected]
    items.append(Planned("<harness>", ".cld/harness", False))
    return items, names


def _render(text: str, values: dict) -> str:
    def rep(m: re.Match) -> str:
        k = m.group(1)
        return values[k] if k in values else m.group(0)
    return re.sub(r"\{\{([A-Z0-9_]+)\}\}", rep, text)


def _copy_harness(dst_dir: str) -> None:
    src = os.path.join(TOOL_ROOT, "harness")
    os.makedirs(os.path.join(dst_dir, "cldlib"), exist_ok=True)
    shutil.copy2(os.path.join(src, "cld.py"), os.path.join(dst_dir, "cld.py"))
    for f in sorted(os.listdir(os.path.join(src, "cldlib"))):
        if f.endswith(".py"):
            shutil.copy2(os.path.join(src, "cldlib", f), os.path.join(dst_dir, "cldlib", f))
    with open(os.path.join(dst_dir, "README.txt"), "w", encoding="utf-8", newline="\n") as fh:
        fh.write("closed-loop-dev 하네스 사본 — `cld.py init --upgrade-harness` 가 갱신한다. 손으로 고치지 않는다.\n")


def check_config(target: str) -> None:
    """판 올리기 전에 이 판으로 대상의 설정을 읽어 본다(T-40). 못 읽으면 ConfigError.

    설정은 훅처럼 대상에서 위로 찾는다(``config.find_root``). 대상과 그 위 어디에도 없으면 볼 것이 없다.
    새 판이 더 엄하게 읽는 설정(0.3.1 의 목록 · 수 · 틀린 정규식 ``expect``)을 그대로 두고 올리면 가드가 기본 규칙으로 돌아
    ``guard.extra_deny`` 가 꺼진다. 세션 시작 훅의 알림(0.4.1 부터 사용자 화면에도)은 올린 뒤에야 온다. 그래서 갱신하지 않는다(사용자 결정 2026-12-09 ·
    ``--upgrade-copies`` 와 같다).
    ``config.load`` 가 ConfigError 로 감싸지 않는 두 꼴(큰 정수의 ValueError · 깊은 중첩의 RecursionError)도 못 읽은 것이다.
    """
    if config.find_root(target) is None:
        return
    try:
        config.load(target)
    except (config.ConfigError, ValueError, RecursionError) as e:
        raise config.ConfigError(f"이 판({__version__})이 설정을 읽지 못해 갱신하지 않았다(사본 그대로) — 이 판의 하네스는 이 설정에서 "
                                 f"가드를 기본 규칙(guard.extra_deny 없음)으로 돌린다. 설정을 고친 뒤 다시 돈다"
                                 f"(확인: 이 판 `cld.py --root <저장소> status`): {e}") from None


def run(target: str, name: str, slug: str = "", date: str = "", docs_dir: str = "docs", force: bool = False,
        dry_run: bool = False, writing_rule: bool = True, upgrade_harness: bool = False, adopt: Optional[Adopt] = None,
        rules: Optional[list[str]] = None) -> list[tuple[str, str]]:
    """틀을 깐다. 돌려주는 값은 (대상 경로, 결과) 목록. ``upgrade_harness`` 면 먼저 ``check_config`` 를 돈다."""
    target = os.path.abspath(target)
    if not os.path.isdir(target):
        raise FileNotFoundError(f"대상 폴더가 없다: {target}")
    if upgrade_harness:
        check_config(target)
    if adopt is not None:
        missing = [p for p in (adopt.master_plan, adopt.session_prompts, adopt.handover) if not os.path.isfile(os.path.join(target, p))]
        if missing:
            raise FileNotFoundError(f"도입할 문서가 없다(저장소 루트 기준): {missing}")
    d = _dt.date.fromisoformat(date) if date else _dt.date.today()
    slug = slug or slugify(name)
    items, names = plan(name, slug, d.strftime("%Y%m%d"), docs_dir.strip("/\\") or "docs", writing_rule, adopt, rules)
    values = {"PROJECT": name, "SLUG": slug, "DATE": d.isoformat(), "DATE8": d.strftime("%Y%m%d"), **names}
    out: list[tuple[str, str]] = []
    for it in items:
        dst = os.path.join(target, it.dst)
        if it.src == "<harness>":
            exists = os.path.isdir(dst)
            if exists and not (force or upgrade_harness):
                out.append((it.dst, "건너뜀(있다 — --upgrade-harness 로 갱신)"))
                continue
            if not dry_run:
                _copy_harness(dst)
            out.append((it.dst, "갱신" if exists else "만듦"))
            continue
        if upgrade_harness:
            continue
        existed = os.path.exists(dst)
        if existed and not force:
            out.append((it.dst, "건너뜀(있다)"))
            continue
        with open(os.path.join(TOOL_ROOT, it.src), encoding="utf-8") as fh:
            text = fh.read()
        if it.render:
            text = _render(text, values)
        if not dry_run:
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            with open(dst, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(text)
        out.append((it.dst, "덮어씀" if existed else "만듦"))
    if adopt is not None and not upgrade_harness:
        from .handover import MARKER
        with open(os.path.join(target, adopt.handover), encoding="utf-8") as fh:
            if MARKER not in fh.read():
                out.append((adopt.handover, f"⚠ 표식 없음 — «쓰는 법» 절 뒤, 맨 위 항목 앞에 {MARKER} 한 줄을 넣는다"))
    return out
