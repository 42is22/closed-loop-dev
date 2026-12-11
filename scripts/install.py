# -*- coding: utf-8 -*-
"""복사 설치 — 플러그인을 쓰지 않는(또는 못 쓰는) 저장소에 closed-loop-dev 를 깐다.

플러그인과 같은 것을 저장소 안에 둔다:
    skills/*           → <대상>/.claude/skills/<이름>/
    agents/*.md        → <대상>/.claude/agents/
    hooks/hooks.json   → <대상>/.claude/settings.json 의 hooks 에 합친다(있는 설정은 보존 · 옛 판 matcher · 옛 꼴 명령은 고침 · 백업 .cldbak)
    harness/           → <대상>/.cld/harness/ (다시 돌리면 사본이 없거나 판이 이 도구보다 낮을 때만 깐다 · 그때 이 판이 설정을
                         못 읽으면 아무것도 바꾸지 않고 exit 2)
    + cld.py init      → 문서 셋 · tasks · 규칙 · 설정(있는 파일은 건너뜀 · 설정이 이미 있으면 이 단계를 통째로 건너뜀)
    --cursor           → <대상>/.cursor/rules/cld-*.mdc (규칙은 항상 적용 · 스킬은 요청 시)
있는 스킬 · 에이전트 사본은 덮지 않는다. 원본과 다른 사본은 수만 알리고, 갱신은 `cld.py init --upgrade-copies` 가 한다.

사용:
    python scripts/install.py --target <저장소> --name "<프로젝트>" [--slug x] [--cursor] [--no-hooks] [--dry-run] [--force]
기존 문서가 있는 저장소(도입):
    python scripts/install.py --target <저장소> --name "<프로젝트>" --adopt --master-plan <경로> --session-prompts <경로> \
        --handover <경로> [--tasks-dir tasks] [--changelog CHANGELOG.md] [--plan-state-column 상태] [--rules process,verification]
표준 라이브러리만 쓴다(Python 3.11+).
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import sys

TOOL_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(TOOL_ROOT, "harness"))

from cldlib import __version__, config, copies, initcmd  # noqa: E402
from cldlib.copies import merge_hooks  # noqa: E402,F401 — 훅 합치기는 하네스(init --upgrade-copies)와 함께 쓴다


def _frontmatter(text: str) -> tuple[dict, str]:
    """SKILL.md · 에이전트 파일의 머리(간단한 key: value 만)와 본문."""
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


def _copy_tree(src: str, dst: str, force: bool, dry: bool, out: list) -> None:
    for base, _dirs, files in os.walk(src):
        for f in files:
            s = os.path.join(base, f)
            rel = os.path.relpath(s, src)
            d = os.path.join(dst, rel)
            if os.path.exists(d) and not force:
                out.append((os.path.relpath(d), "건너뜀(있다)"))
                continue
            if not dry:
                os.makedirs(os.path.dirname(d), exist_ok=True)
                shutil.copy2(s, d)
            out.append((os.path.relpath(d), "만듦"))


def harness_to_lay(target: str) -> bool:
    """재실행이 하네스 사본을 깔거나 올리는가 — 사본이 없거나, 판이 이 도구보다 낮다(``upgrade_harness_if_older`` 와 같은 비교)."""
    have = copies.harness_version(os.path.join(target, ".cld", "harness"))
    k_have, k_tool = copies.version_key(have), copies.version_key(__version__)
    return not os.path.isdir(os.path.join(target, ".cld", "harness")) or (k_have is not None and k_tool is not None and k_have < k_tool)


def upgrade_harness_if_older(target: str, out: list, dry: bool) -> None:
    """하네스 사본 판이 이 도구보다 낮으면 올린다(T-07). 같거나 높거나 판을 못 읽으면 그대로 두고 알린다.

    ``out`` 의 ``.cld/harness`` 줄(init 이 «건너뜀» 으로 적은 것)을 결과로 바꾼다.
    """
    have = copies.harness_version(os.path.join(target, ".cld", "harness"))
    k_have, k_tool = copies.version_key(have), copies.version_key(__version__)
    idx = next((i for i, (d, _w) in enumerate(out) if d == ".cld/harness"), None)
    if idx is None or not out[idx][1].startswith("건너뜀"):
        return                                    # 새로 깔았다
    if k_have is not None and k_tool is not None and k_have < k_tool:
        if not dry:
            initcmd._copy_harness(os.path.join(target, ".cld", "harness"))
        out[idx] = (".cld/harness", f"갱신({have} → {__version__})")
    elif have == __version__:
        out[idx] = (".cld/harness", f"건너뜀(같은 판 {have})")
    elif k_have is not None and k_tool is not None:
        out[idx] = (".cld/harness", f"⚠ 건너뜀(사본 {have} 이 도구 {__version__} 보다 새것 — 낮추지 않는다. 새 판의 install.py 를 쓴다)")
    else:
        out[idx] = (".cld/harness", f"⚠ 건너뜀(사본 판을 가리지 못했다: {have or '판 없음'} · 도구 {__version__} — "
                                    "이 도구로 맞추려면 `cld.py init --target <저장소> --upgrade-harness`)")


def cursor_rules(target: str, values: dict, force: bool, dry: bool, out: list, rules: list[str]) -> None:
    """규칙 · 스킬을 Cursor .mdc 로 옮긴다(규칙은 항상 적용, 스킬은 설명으로 요청 시)."""
    dst_dir = os.path.join(target, ".cursor", "rules")
    items: list[tuple[str, str, str, bool]] = []
    for f in sorted(os.listdir(os.path.join(TOOL_ROOT, "rules"))):
        if f.endswith(".md") and f[len("cld-"):-3] in rules:
            meta, body = _frontmatter(Path(os.path.join(TOOL_ROOT, "rules", f)).read_text(encoding="utf-8"))
            items.append((f[:-3], meta.get("description", f"closed-loop-dev 규칙 — {f[:-3]}"), initcmd._render(body, values), True))
    for d in sorted(os.listdir(os.path.join(TOOL_ROOT, "skills"))):
        p = os.path.join(TOOL_ROOT, "skills", d, "SKILL.md")
        if os.path.isfile(p):
            meta, body = _frontmatter(Path(p).read_text(encoding="utf-8"))
            items.append((d, meta.get("description", d), body, False))
    for name, desc, body, always in items:
        dst = os.path.join(dst_dir, f"{name}.mdc")
        if os.path.exists(dst) and not force:
            out.append((os.path.relpath(dst, target), "건너뜀(있다)"))
            continue
        text = f"---\ndescription: {json.dumps(desc, ensure_ascii=False)}\nglobs:\nalwaysApply: {'true' if always else 'false'}\n---\n\n{body.lstrip()}"
        if not dry:
            os.makedirs(dst_dir, exist_ok=True)
            with open(dst, "w", encoding="utf-8", newline="\n") as f:
                f.write(text)
        out.append((os.path.relpath(dst, target), "만듦"))


def main(argv: list[str]) -> int:
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    p = argparse.ArgumentParser(description="closed-loop-dev 복사 설치")
    p.add_argument("--target", required=True)
    p.add_argument("--name", default="")
    p.add_argument("--slug", default="")
    p.add_argument("--date", default="")
    p.add_argument("--cursor", action="store_true", help=".cursor/rules/*.mdc 도 만든다")
    p.add_argument("--no-hooks", action="store_true", help=".claude/settings.json 에 훅을 넣지 않는다")
    p.add_argument("--no-writing-rule", action="store_true")
    p.add_argument("--force", action="store_true", help="있는 파일도 덮는다")
    p.add_argument("--adopt", action="store_true", help="기존 문서에 붙는다(문서 틀을 만들지 않는다)")
    p.add_argument("--master-plan", default="")
    p.add_argument("--session-prompts", default="")
    p.add_argument("--handover", default="")
    p.add_argument("--tasks-dir", default="tasks")
    p.add_argument("--changelog", default="CHANGELOG.md")
    p.add_argument("--plan-state-column", default="상태")
    p.add_argument("--rules", default="", help="깔 규칙(쉼표): process,git,verification,writing — 기본 전부")
    p.add_argument("--dry-run", action="store_true")
    a = p.parse_args(argv)
    target = os.path.abspath(a.target)
    if not os.path.isdir(target):
        print(f"대상 폴더가 없다: {target}", file=sys.stderr)
        return 2
    name = a.name or os.path.basename(target)
    adopt = None
    if a.adopt:
        if not (a.master_plan and a.session_prompts and a.handover):
            print("--adopt 는 --master-plan · --session-prompts · --handover 가 필요하다(저장소 루트 기준 경로)", file=sys.stderr)
            return 2
        adopt = initcmd.Adopt(a.master_plan, a.session_prompts, a.handover, a.tasks_dir, a.changelog, a.plan_state_column)
    rules = [r.strip() for r in a.rules.split(",") if r.strip()] if a.rules else None
    cwd = os.getcwd()
    os.chdir(target)
    out: list[tuple[str, str]] = []
    try:
        rerun = os.path.isfile(os.path.join(target, ".cld", "config.toml")) and not a.force
        if rerun and harness_to_lay(target):
            initcmd.check_config(target)      # 하네스를 올리기 전에 — 이 판이 설정을 못 읽으면 아무 사본도 바꾸지 않는다(T-40)
        for d in sorted(os.listdir(os.path.join(TOOL_ROOT, "skills"))):
            _copy_tree(os.path.join(TOOL_ROOT, "skills", d), os.path.join(target, ".claude", "skills", d), a.force, a.dry_run, out)
        _copy_tree(os.path.join(TOOL_ROOT, "agents"), os.path.join(target, ".claude", "agents"), a.force, a.dry_run, out)
        stale = sum(d.state == "다름" for d in copies.compare_copies(target))     # 덮지 않은 사본 가운데 원본과 다른 것
        if stale and not a.force:
            out.append((".claude/skills · .claude/agents", f"⚠ 원본과 다른 사본 {stale}개 — `cld.py init --target <저장소> --upgrade-copies`"))
        if rerun:
            # 이미 깐 저장소다 — 다시 돌리는 것은 판 올리기다. 문서 틀 · tasks · 규칙 · 설정을 다시 깔지 않는다
            # (도입 저장소에 병렬 문서와 고르지 않은 규칙이 생기지 않게. 날짜가 바뀌면 문서 이름도 바뀐다)
            res = [("docs · tasks · .claude/rules · .cld/config.toml", "건너뜀(설정이 있다 — 다시 돌리면 판만 올린다)")]
            if os.path.isdir(os.path.join(target, ".cld", "harness")):
                res.append((".cld/harness", "건너뜀(있다)"))
            else:
                res += initcmd.run(target, name, upgrade_harness=True, dry_run=a.dry_run)
        else:
            res = initcmd.run(target, name, a.slug, a.date, "docs", a.force, a.dry_run, not a.no_writing_rule, False, adopt, rules)
        upgrade_harness_if_older(target, res, a.dry_run)
        out += res
        if not a.no_hooks:
            out.append((".claude/settings.json", merge_hooks(os.path.join(target, ".claude", "settings.json"), a.dry_run)))
        if a.cursor:
            import datetime as _dt
            dd = _dt.date.fromisoformat(a.date) if a.date else _dt.date.today()
            _items, names = initcmd.plan(name, a.slug or initcmd.slugify(name), dd.strftime("%Y%m%d"), "docs",
                                         not a.no_writing_rule, adopt, rules)
            values = {"PROJECT": name, "DATE": dd.isoformat(), **names}
            chosen = [p.src[len("rules/cld-"):-3] for p in _items if p.src.startswith("rules/")]
            if rerun:       # 다시 돌릴 때는 처음 고른 규칙(깔린 .claude/rules)과 지금 설정 값을 쓴다 — 고르지 않은 규칙을 더 깔지 않는다
                cfg = config.load(target)
                values = {**copies.rule_values(cfg), "DATE": dd.isoformat()}
                chosen = [r for r in initcmd.RULES if os.path.isfile(os.path.join(target, ".claude", "rules", f"cld-{r}.md"))]
            cursor_rules(target, values, a.force, a.dry_run, out, chosen)
    except (copies.SourceError, config.ConfigError) as e:
        print(f"오류: {e}", file=sys.stderr)
        return 2
    finally:
        os.chdir(cwd)
    for dst, what in out:
        print(f"  {what:<28} {dst}")
    print("(dry-run — 아무것도 쓰지 않았다)" if a.dry_run else
          "다음: .cld/config.toml 의 [[gates]] 를 채우고 `python .cld/harness/cld.py status`. 스킬은 새 세션에서 /cld-plan 등으로 부른다.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
