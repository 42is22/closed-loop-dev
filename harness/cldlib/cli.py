# -*- coding: utf-8 -*-
"""하네스 명령줄 — 하위 명령을 모듈에 넘긴다. 종료 코드: 0 통과 · 1 검사 실패 · 2 사용법 · 설정 오류."""
from __future__ import annotations

import argparse
import datetime as _dt
import os
from pathlib import Path
import re
import sys
import tempfile
from typing import Optional

from . import __version__, checks, copies, doctor, evidence, ledger
from . import config as cfgmod
from . import gates as gatesmod
from . import githook
from . import handover as homod
from . import hooks as hookmod
from . import initcmd, mdtext, mergecheck, patch, prompt, status, tree, verify
from . import worktree as wtmod


def _utf8_stdout() -> None:
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")   # Windows cp949 콘솔에서 한글 출력이 죽지 않게
        except (AttributeError, ValueError):
            pass


def _read(path: str) -> str:
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except UnicodeDecodeError as e:
        raise ValueError(f"문서가 UTF-8 이 아니다: path={path} error={e}") from None


def _write_keep_eol(path: str, text_lf: str, original_raw: bytes) -> None:
    crlf = original_raw.count(b"\n") > 0 and original_raw.count(b"\r\n") == original_raw.count(b"\n")
    data = (text_lf.replace("\n", "\r\n") if crlf else text_lf).encode("utf-8")
    tmp = path + ".cldtmp"
    with open(tmp, "wb") as f:
        f.write(data)
    os.replace(tmp, path)


def _load(root: str) -> cfgmod.Config:
    """설정을 읽고, 읽지 않은 키(T-13)를 stderr 에 ℹ 로 알린다(표준 출력은 명령의 결과라 건드리지 않는다)."""
    cfg = cfgmod.load(root)
    for n in cfg.notes:
        print(f"ℹ {n}", file=sys.stderr)
    return cfg


def _refuse_downgrade(target: str) -> bool:
    """대상의 하네스 사본이 이 도구보다 새 판이면 알리고 참(갱신하지 않는다 — 낡은 도구로 내리지 않는다)."""
    have = copies.harness_version(os.path.join(os.path.abspath(target), ".cld", "harness"))
    k_have, k_run = copies.version_key(have), copies.version_key(__version__)
    if k_have is not None and k_run is not None and k_have > k_run:
        print(f"대상의 하네스 사본({have})이 이 도구({__version__})보다 새것이다 — 낮추지 않는다. 새 판의 cld.py 로 돈다",
              file=sys.stderr)
        return True
    return False


def cmd_init(a) -> int:
    if (a.upgrade_copies or a.upgrade_harness) and _refuse_downgrade(a.target):
        return 2
    here = os.path.normcase(os.path.abspath(os.path.join(initcmd.TOOL_ROOT, "harness")))
    if a.upgrade_harness and here == os.path.normcase(os.path.abspath(os.path.join(initcmd.plain_path(a.target), ".cld", "harness"))):
        print("대상의 하네스 사본(.cld/harness/cld.py)으로 그 사본을 갱신할 수 없다 — 새 판 도구(플러그인 · 클론)의 harness/cld.py 로 돈다",
              file=sys.stderr)
        return 2
    if a.upgrade_copies:
        if a.adopt:
            print("--upgrade-copies 는 --adopt 와 함께 쓰지 않는다(이미 깐 저장소의 사본만 갱신한다)", file=sys.stderr)
            return 2
        if not copies.has_sources():      # 대상 사본으로 돌면 원본이 없다 — 하네스를 제 위에 베끼기 전에 멈춘다
            raise copies.SourceError(f"원본(skills · agents · rules · hooks)이 없다: {copies.TOOL_ROOT} — 도구(플러그인 · 클론)의 "
                                     "harness/cld.py 로 돈다")
        cfg = _load(a.target)             # 규칙을 지금 설정 값으로 렌더한다 — 설정이 없으면 먼저 init
        if os.path.normcase(cfg.root) != os.path.normcase(os.path.abspath(a.target)):   # 위 폴더의 설정을 잡지 않는다
            print(f"대상({os.path.abspath(a.target)})에 .cld/config.toml 이 없다(찾은 설정은 {cfg.root}) — 먼저 init", file=sys.stderr)
            return 2
        copies.check_settings(cfg.root)  # settings.json 을 못 읽으면 하네스 · 사본을 바꾸기 전에 멈춘다
        res = []
        if a.upgrade_harness:
            res += initcmd.run(a.target, cfg.project, upgrade_harness=True, dry_run=a.dry_run)
        res += copies.upgrade(cfg, a.force_rules, a.dry_run)
        for dst, what in res:
            print(f"  {what:<32} {dst}")
        print("(dry-run — 아무것도 쓰지 않았다)" if a.dry_run else
              "사본을 갱신했다. 바꾼 파일의 옛 판은 위 «백업» 이름의 파일이다. 확인은 `doctor`.")
        return 0
    if a.force_rules:
        print("--force-rules 는 --upgrade-copies 와 함께 쓴다", file=sys.stderr)
        return 2
    adopt = None
    if a.adopt:
        if not (a.master_plan and a.session_prompts and a.handover):
            print("--adopt 는 --master-plan · --session-prompts · --handover 가 필요하다(저장소 루트 기준 경로)", file=sys.stderr)
            return 2
        adopt = initcmd.Adopt(a.master_plan, a.session_prompts, a.handover, a.tasks_dir, a.changelog, a.plan_state_column)
    rules = [r.strip() for r in a.rules.split(",") if r.strip()] if a.rules else None
    res = initcmd.run(a.target, a.name or os.path.basename(os.path.abspath(a.target)), a.slug, a.date, a.docs_dir,
                      a.force, a.dry_run, not a.no_writing_rule, a.upgrade_harness, adopt, rules)
    for dst, what in res:
        print(f"  {what:<32} {dst}")
    if a.dry_run:
        print("(dry-run — 아무것도 쓰지 않았다)")
    elif a.upgrade_harness:
        print("하네스 사본을 갱신했다(.cld/harness). 문서 · 설정 · 규칙은 건드리지 않았다.")
    elif a.adopt:
        print("다음: 인수인계 표식(⚠ 줄)을 넣고 .cld/config.toml 의 [[gates]] · [hooks].code_paths 를 채운다. 확인은 `cld.py status`.")
    else:
        print("다음: 마스터 플랜의 목표 · 완료 기준 · Phase 표를 채운다(스킬 cld-plan). 게이트는 .cld/config.toml [[gates]].")
    return 0


def cmd_status(a) -> int:
    cfg = _load(a.root)
    print(status.render_all(cfg, status.collect_all(cfg, a.docset), short=a.short, repo=status.collect_repo(cfg),
                            place=status.collect_place(cfg)))
    return 0


def _view(a) -> tuple[cfgmod.Config, cfgmod.DocSet]:
    """``--set`` 이 고른 셋(없으면 기본 셋)을 가리키는 설정과 그 셋."""
    cfg = _load(a.root)
    ds = cfg.docset(a.docset)
    if not a.docset and not ds.active:     # 끝난 기본 셋에 모르고 쓰지 않게 한다(고른 것은 막지 않는다)
        others = ", ".join(d.name for d in cfg.active_sets()) or "없음"
        print(f"⚠ 기본 문서 셋 «{ds.name}» 은 비활성이다(active = false). 다른 셋이면 `--set <이름>` — 활성 셋: {others}",
              file=sys.stderr)
    return cfg.using(ds), ds


def cmd_prompt(a) -> int:
    cfg, ds = _view(a)
    doc = _read(cfg.path(cfg.session_prompts))
    b = prompt.build(doc, a.phase, cfg.project, a.mode, cfg.header_max_lines, cfg.ultracode_keyword,
                     None if ds.default else ds.name)
    for n in b.notes:
        print(f"⚠ {n}", file=sys.stderr)          # 표준 출력은 프롬프트 본문이라 알림은 stderr 로 낸다
    if b.total_lines > cfg.prompt_total_warn_lines:
        print(f"⚠ 조립본이 {b.total_lines}줄이다(권고 {cfg.prompt_total_warn_lines} — 설정 prompt.total_warn_lines). "
              "끝난 단계 · 이력 · 일화 · 중복을 뺀다", file=sys.stderr)
    dirty = [rel for rel in dict.fromkeys((cfg.master_plan, cfg.session_prompts, cfg.handover, cfg.decisions))   # 결정 기록 문서도(0.3.0)
             if rel and tree.doc_dirty(cfg.path(rel))]
    if dirty:
        print(f"⚠ 문서 셋 문서에 커밋 안 된 변경이 있다: {' · '.join(dirty)} — 새 세션을 열기 전에 문서 변경을 커밋한다",
              file=sys.stderr)
    if a.out:
        with open(a.out, "w", encoding="utf-8", newline="\n") as f:
            f.write(b.text)
        print(f"ok {a.out} · 모드 {b.mode} · {b.total_lines}줄 · 머리 {b.head_lines}줄 · 조각 {' + '.join(b.parts)}")
    else:
        sys.stdout.write(b.text)
    return 0


def cmd_handover(a) -> int:
    cfg, _ds = _view(a)
    path = cfg.path(cfg.handover)
    raw = Path(path).read_bytes()
    try:
        text = raw.decode("utf-8").replace("\r\n", "\n")
    except UnicodeDecodeError as e:
        raise ValueError(f"인수인계가 UTF-8 이 아니다: path={path} error={e}") from None
    if a.action == "new":
        if not a.phase or not a.title:
            print("handover new 는 --phase 와 --title 이 필요하다", file=sys.stderr)
            return 2
        new = homod.new_entry(text, a.phase, a.title, a.date or _dt.date.today().isoformat(),
                              verdict_slot=cfg.handover_require_verdict)
        _write_keep_eol(path, new, raw)
        print(f"ok 항목 `## {mdtext.norm_id(a.phase)}. {a.title}` 을 맨 위에 넣었다({path}) — 자리표시({{{{…}}}})를 채운 뒤 `handover check`")
        return 0
    r = homod.check(text, a.phase, cfg.handover_max_lines, max_chars=cfg.handover_max_chars, max_head=cfg.handover_max_head,
                    require_verdict=cfg.handover_require_verdict, required_lines=cfg.handover_required_lines)
    print(f"인수인계 항목 {r.section} · {r.lines}줄 · {'OK' if r.ok else 'FAIL'}")
    for p in r.problems:
        print(f"  ✗ {p}")
    for w in r.warnings:
        print(f"  ⚠ {w}")
    return 0 if r.ok else 1


def cmd_patch(a) -> int:
    root = a.root_dir or (cfgmod.find_root(".") or os.getcwd())
    edits = patch.load_spec(a.spec)
    for line in patch.apply(edits, root, check_only=a.check):
        print(f"  {line}")
    print("(check — 쓰지 않았다)" if a.check else "ok 모두 썼다")
    return 0


def _cell(v: str) -> str:
    """표 칸 글 — ``|`` 는 이스케이프하고 줄바꿈은 빈칸으로."""
    return v.replace("|", "\\|").replace("\r", " ").replace("\n", " ")


def _gates_plan(cfg: cfgmod.Config, sel: gatesmod.Selection, changed: list[str] | None) -> None:
    """``gates plan`` 의 표 — 고른 것 · 뺀 것 · 이유(설정 순서). 게이트를 돌지 않고 ``summary.json`` 도 쓰지 않는다."""
    why = {id(g): ("돈다", r) for g, r in sel.run}
    why.update({id(g): ("뺀다", r) for g, r in sel.skipped})
    where = f" · 바뀐 파일 {len(changed)}" if changed is not None else ""
    print(f"gates plan — 고른 방법 {sel.by}{where}")
    print("| 게이트 | group | 고름 | 이유 |")
    print("|---|---|---|---|")
    for g in cfg.gates:
        mark, r = why[id(g)]
        print(f"| {_cell(g.name)} | {g.group} | {mark} | {_cell(r)} |")
    print(f"결과: 돈다 {len(sel.run)} · 뺀다 {len(sel.skipped)} — 돌지 않았다(같은 인자로 `gates run` 이 이대로 고른다)")


def cmd_gates(a) -> int:
    cfg = _load(a.root)
    if a.action == "list":
        for g in cfg.gates:
            print(f"  group={g.group} {g.name}: {' '.join(g.cmd)}" + (f"  expect={g.expect!r}" if g.expect else ""))
        return 0
    if a.action == "plan" and (a.tree or a.eol or a.overlay or a.out):
        print("gates plan 은 --changed · --only 만 받는다(--tree · --eol · --overlay · --out 은 gates run 몫이다). "
              "--tree 실행의 선택은 그 실행의 summary.json skipped[] 와 [SKIP] 줄로 본다", file=sys.stderr)
        return 2
    if (a.eol or a.overlay) and not a.tree:
        print("--eol · --overlay 는 --tree <rev> 와 함께 쓴다", file=sys.stderr)
        return 2
    if a.only and a.changed:
        print("--only 와 --changed 는 함께 쓰지 않는다(게이트를 고르는 방법은 하나)", file=sys.stderr)
        return 2
    if a.action == "plan":                       # 돌지 않는다 — 앞 실행의 summary.json 을 지우는 자리보다 먼저 끝낸다
        changed = tree.changed_paths(cfg.root, a.changed) if a.changed else None
        sel = gatesmod.select(cfg, a.only.split(",") if a.only else None, changed, a.changed)
        gatesmod.require_gates(cfg, sel)
        for w in sel.warnings:
            print(f"⚠ {w}")
        _gates_plan(cfg, sel, changed)
        if a.changed and not sel.run:
            print(f"⚠ 고른 게이트 0 — 바뀐 파일이 어느 watches 에도 맞지 않는다(--changed {a.changed}). 전부 돌리려면 --changed 를 뺀다")
        return 0
    out = a.out or tempfile.mkdtemp(prefix="cld_gates_")
    stale = os.path.join(out, "summary.json")
    if os.path.exists(stale):                    # 시작 전에 실패해도 앞 실행의 증거가 이번 것처럼 남지 않게 한다
        try:
            os.remove(stale)
        except OSError as e:
            raise RuntimeError(f"앞 실행의 summary.json 을 지우지 못했다: path={stale} error={e}") from None
    state = tree.repo_state(cfg.root)            # 게이트를 돌기 전의 저장소 상태 — 증거(summary.json)
    if state.error:
        print(f"⚠ 작업 트리 지문을 읽지 못했다 — summary.json 의 dirty · dirty_digest 는 null 이다: {state.error}", file=sys.stderr)
    if a.overlay and tree.resolve(cfg.root, a.tree) != state.head:   # 바뀐 파일은 HEAD 대비다 — 다른 커밋에 얹으면 섞인 트리가 된다
        print(f"--overlay 는 --tree HEAD 와 함께 쓴다(작업 트리의 변경은 HEAD 대비다): rev={a.tree}", file=sys.stderr)
        return 2
    run_cfg, git_env, full = cfg, (), None
    if a.tree:                                   # 깨끗한 트리를 풀고 그 트리의 (커밋된) 설정으로 돈다
        tdir = os.path.join(out, "tree")
        full = tree.extract(cfg.root, a.tree, tdir, eol=a.eol or "repo", overlay=a.overlay)
        if not os.path.isfile(os.path.join(tdir, cfgmod.CONFIG_REL)):   # 위 폴더로 찾아 올라가 남의 설정을 잡지 않는다
            raise cfgmod.ConfigError(f"풀린 트리에 {cfgmod.CONFIG_REL} 이 없다(rev={a.tree} = {full[:12]}) — --tree 는 커밋된 설정으로 돈다. "
                                     f"설정을 추적하지 않는 저장소면 --tree 없이 돈다: tree={tdir}")
        run_cfg = _load(tdir)
        git_env = (("GIT_DIR", tree.git_dir(cfg.root)), ("GIT_WORK_TREE", run_cfg.root), ("CLD_TREE_REV", full))
    changed = tree.changed_paths(cfg.root, a.changed, full, a.overlay) if a.changed else None
    base_commit = None
    if a.changed:                                # 기점을 커밋 해시로 남긴다 — ship check 5 짝이 장부 head 와 대 본다(S8)
        try:
            base_commit = tree.resolve(cfg.root, a.changed)
        except tree.TreeError as e:              # 커밋이 아닌 트리 객체 등 — 선택은 그대로 하고 증거에 기점이 없다고 알린다
            print(f"⚠ --changed 기점을 커밋으로 풀지 못했다 — summary.json changed_base 는 null 이다"
                  f"(ship check 5 의 짝 증거가 되지 못한다): {e}", file=sys.stderr)
    sel = gatesmod.select(run_cfg, a.only.split(",") if a.only else None, changed, a.changed)
    for w in sel.warnings:                       # 돌기 전에 — 긴 게이트를 다 돈 뒤에 알면 늦다
        print(f"⚠ {w}")
    ng = [g.name for g, _ in sel.run if g.needs_git]
    if full and ng and a.overlay:                # 덧씌운 트리는 커밋이 아니다 — git 이 읽는 내용에는 작업 트리 변경이 없다(S12 검토)
        print(f"⚠ --overlay 의 CLD_TREE_REV({full[:12]})는 덧씌우기 전 HEAD 커밋이다 — needs_git 게이트 {', '.join(ng)} 가 git 으로 "
              f"읽는 내용(HEAD · CLD_TREE_REV)에는 작업 트리 변경이 없다. 작업 트리 변경은 풀린 트리의 파일로 읽는다")
    elif full and ng and full != state.head:     # 게이트 안의 HEAD · 인덱스 · ref 는 저장소의 것이다(T-27)
        print(f"⚠ --tree {a.tree}({full[:12]})는 저장소 HEAD({str(state.head)[:12]})가 아니다 — needs_git 게이트 {', '.join(ng)} 가 "
              f"읽는 HEAD 는 저장소 HEAD 다. 시험 rev 는 환경 변수 CLD_TREE_REV 로 읽는다")
    res = gatesmod.run(run_cfg, out, sel=sel, git_env=git_env, tree_rev=full, eol=a.eol, overlay=a.overlay, state=state,
                       source_root=cfg.root, changed_base=base_commit, changed_files=changed)
    for r in res:
        print(f"  [{'PASS' if r.ok else 'FAIL'}] {r.name} exit={r.exit} {r.seconds:.0f}s :: {r.note}")
    for g, why in sel.skipped:
        print(f"  [SKIP] {g.name} :: {why}")
    if full:
        print(f"트리: {full[:12]} → {run_cfg.root} (eol={a.eol or 'repo'}{' · overlay' if a.overlay else ''})")
    if not res:
        print(f"⚠ 고른 게이트 0 — 바뀐 파일이 어느 watches 에도 맞지 않는다(--changed {a.changed}). 전부 돌리려면 --changed 를 뺀다")
    print(f"결과: {sum(r.ok for r in res)}/{len(res)} PASS · 로그 {out}")
    return 0 if all(r.ok for r in res) else 1


def cmd_tree(a) -> int:
    repo = a.repo or cfgmod.find_root(a.root) or os.path.abspath(a.root)   # --repo · 전역 --root(기본 «.») 순서(T-34)
    full = tree.extract(repo, a.rev, a.out)
    print(f"ok {a.rev} = {full[:12]} → {a.out}")
    if a.subst:
        tree.subst(a.subst, a.out)
        print(f"ok subst {a.subst.rstrip(':')}: → {a.out} (끝나면 `subst {a.subst.rstrip(':')}: /d`)")
    return 0


def _ledger_rows(cfg: cfgmod.Config) -> list[ledger.Row]:
    """장부의 줄. 장부 파일이 없거나 비었으면 빈 목록."""
    raw, text = ledger.read(cfg)
    return ledger.rows(text) if raw is not None and text.strip() else []


def cmd_verify(a) -> int:
    cfg = _load(a.root)
    if a.action == "record":
        return _verify_record(a, cfg)
    base = a.base
    if base is None:                              # 장부 마지막 검증의 head 부터(장부가 없거나 비었으면 ValueError → exit 2)
        base, vid = verify.default_base(cfg)
        print(f"ℹ base = 장부 {vid} 의 head {base}", file=sys.stderr)
    sc = verify.scope(cfg, base, a.head)
    scratch = a.scratch or os.path.join(tempfile.gettempdir(), f"cld_verify_{a.head[:12]}")
    text = verify.render(sc, verify.agent_rules(cfg, scratch))
    out = a.out
    if not out and cfg.evidence_dir:              # 증거 폴더를 두면 범위 문서가 V-NN_<head> 폴더로 간다
        head7 = tree.resolve(cfg.root, a.head)[:7]
        out = os.path.join(cfg.path(cfg.evidence_dir), f"{ledger.next_id(_ledger_rows(cfg))}_{head7}", "scope.md")
    if out:
        try:
            os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
            with open(out, "w", encoding="utf-8", newline="\n") as f:
                f.write(text)
        except OSError as e:
            where = "--out" if a.out else "설정 verify.evidence_dir"
            raise ValueError(f"범위 문서를 쓰지 못했다({where}): path={out} error={e}") from None
        print(f"ok {out} · 커밋 {len(sc.commits)} · 파일 {len(sc.files)} · 관점 {len(sc.lenses)}")
    else:
        sys.stdout.write(text)
    return 0


def _committed_digest(cfg: cfgmod.Config, rev: str) -> Optional[str]:
    """``rev`` 에 커밋된 설정의 게이트 정의 지문. ``verify record`` 힌트의 전제다 — HEAD 판이 지금 지문과 같고 ``--head`` 판이
    다를 때만 범위를 HEAD 까지 넓혀 돈 증거(``--tree HEAD`` 는 HEAD 의 설정으로 돈다)가 지문 검사를 지나고, 넓혀야만 지난다.
    바이트가 아니라 정의를 대 보므로 주석만 다른 미커밋 설정에서도 힌트를 내고(S12 반증 cli-A2), 주석만 커밋하고 정의는 작업
    트리에서 고친 설정에서는 내지 않는다(cli2-1b). 대소문자만 다른 추적 철자는 ``tree.file_at_head`` 가 찾는다(cli2-2b).
    설정은 ``config.parse``(``load`` 와 같은 규칙)로 읽는다 — 그 판으로 ``gates run --tree`` 를 돌 수 없는 설정(BOM · 다른 키의
    꼴 오류 · 원소가 표가 아닌 gates · 깊은 중첩)은 None 이다(S12 셋째 반증 A-1 · B-1 · B-2). 없거나 읽지 못해도 None 이다."""
    path = os.path.join(cfg.root, cfgmod.CONFIG_REL)
    try:
        raw = tree.file_at_head(path, rev)
        if raw is None:
            return None
        return gatesmod.definition_digest(cfgmod.parse(raw, cfg.root, path).gates)
    except (tree.TreeError, cfgmod.ConfigError, RecursionError, ValueError):   # RecursionError: tomllib 의 깊은 중첩 배열 ·
        return None                                                            # ValueError: 4300 자리 넘는 정수(넷째 반증 A-edge2)


def _verify_record(a, cfg: cfgmod.Config) -> int:
    """검증 장부에 한 줄을 붙인다. 증거는 ``head`` 커밋의 것이어야 한다(evidence.commit_problem)."""
    counts = {"--red": a.red, "--yellow": a.yellow, "--white": a.white, "--lenses": a.lenses}
    bad = [f"{k}={v}" for k, v in counts.items() if v < 0]
    if bad:
        print(f"수는 0 이상이어야 한다: {' '.join(bad)}", file=sys.stderr)
        return 2
    if a.date and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", a.date):
        print(f"--date 는 YYYY-MM-DD 다: {a.date!r}", file=sys.stderr)
        return 2
    base, head = tree.resolve(cfg.root, a.base), tree.resolve(cfg.root, a.head)
    if base != head and tree.is_ancestor(cfg.root, head, base):   # 거꾸로 된 범위 — 다음 검증의 기점(장부 head)이 뒤로 간다
        print(f"범위가 거꾸로다: --head({a.head} = {head[:12]})가 --base({a.base} = {base[:12]})의 조상이다 — 범위는 <base>..<head> 다",
              file=sys.stderr)
        return 2
    path = cfg.path(cfg.ledger)
    raw0, text = ledger.read(cfg)
    rows = ledger.rows(text) if text.strip() else []
    if rows:                                                   # 장부에 빈 구간을 만들지 않는다 — base 는 마지막 head 이거나 그 앞
        last = tree.fixed_commit(cfg.root, rows[-1].head)
        if not (tree.is_ancestor(cfg.root, base, last) or tree.same_content(cfg.root, base, last, ledger.code_pathspec(cfg))):
            print(f"--base({base[:12]})가 장부 마지막 {rows[-1].id} 의 head({last[:12]}) 뒤다 — 그 사이 커밋이 검증 없이 빠진다. "
                  f"--base 는 {last[:12]}(또는 그 앞)로 준다(`verify scope` 의 기본 base)", file=sys.stderr)
            return 2
    s = evidence.load(a.gates)
    dg = gatesmod.definition_digest(cfg.gates)
    why = evidence.commit_problem(s, head, root=cfg.root, digest=dg)
    if why:
        hint = ""
        if (s.gates_digest not in (None, dg) and head != tree.resolve(cfg.root, "HEAD")   # --tree <head> 는 그 커밋의 설정으로 돈다(S12 검토)
                and _committed_digest(cfg, "HEAD") == dg      # HEAD 의 정의가 지금 정의와 다르면 넓혀도 풀리지 않는다(S12 반증)
                and _committed_digest(cfg, head) != dg):      # --head 의 정의가 지금 정의와 같으면 그 커밋을 다시 돌면 된다(셋째 반증 A-2)
            hint = (f" · --head({head[:12]})가 HEAD 가 아니다. 그 뒤 커밋이 게이트 정의를 바꿨으면 그 커밋의 증거는 지금 정의로 "
                    f"만들 수 없다 — 범위를 HEAD 까지 넓혀 검증한다")
        print(f"기록하지 않았다 — {s.path}: {why}{hint}", file=sys.stderr)
        return 1
    raw = raw0 or b""
    rid = ledger.next_id(rows)
    carry = " · ".join(c.strip() for c in a.carry.split(",") if c.strip())
    cells = (rid, a.date or _dt.date.today().isoformat(), f"{base[:7]}..{head[:7]}", s.tally,
             str(a.red), str(a.yellow), str(a.white), str(a.lenses), carry, a.evidence or os.path.abspath(a.gates))
    new = ledger.append(text, cells)
    try:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        _write_keep_eol(path, new, raw)
    except OSError as e:
        raise ValueError(f"검증 장부를 쓰지 못했다: path={path} error={e}") from None
    print(f"ok {rid} {base[:7]}..{head[:7]} · 게이트 {s.tally}{evidence.where(s, cfg.root)} · 🔴 {a.red} · 🟡 {a.yellow} · ⚪ {a.white} → {path}")
    return 0


def cmd_check(a) -> int:
    cfg, ds = _view(a)
    base = None if a.base is None else checks.find_base(cfg, a.base)      # 빈 글도 rev 로 본다(틀린 값이 «없음» 이 되지 않게)
    sid, items = checks.check(cfg, a.phase, a.gates, base)
    head = [f"check — 문서 셋 {ds.name} · 항목 {sid}"] + ([] if base is None else checks.base_lines(cfg, base))
    print(checks.render("\n".join(head), items))
    return checks.exit_code(items)


def cmd_merge(a) -> int:
    cfg = _load(a.root)
    sides = mergecheck.find(cfg.root, a.rev)
    items = mergecheck.check(cfg, sides)
    print(checks.render(mergecheck.render_head(sides), items))
    return checks.exit_code(items)


def cmd_ship(a) -> int:
    cfg = _load(a.root)
    items = checks.ship_check(cfg, a.version, a.gates, a.base_gates)
    print(checks.render(f"ship check {a.version} — {cfg.project}", items))
    return checks.exit_code(items)


def cmd_doctor(a) -> int:
    cfg = _load(a.root)
    print(doctor.render(cfg, doctor.run(cfg)))
    return 0


def cmd_githook(a) -> int:
    cfg = _load(a.root)
    if a.action == "status":
        st = githook.state(cfg.root)
        print(f"pre-push 훅: {st.state} — {st.path}")
        return 0 if st.state == "깔림" else 1
    try:
        ok, text = (githook.install if a.action == "install" else githook.remove)(cfg.root)
    except OSError as e:
        raise tree.TreeError(f"pre-push 훅 파일을 고치지 못했다: {e}") from None
    print(text, file=sys.stdout if ok else sys.stderr)
    return 0 if ok else 1


def cmd_worktree(a) -> int:
    try:
        s = wtmod.setup(a.target or a.root, a.source or None, a.dry_run)
    except OSError as e:
        raise tree.TreeError(f"워크트리에 깔지 못했다: {e}") from None
    print(wtmod.render(s, a.dry_run))
    return 1 if s.unguarded else 0


def cmd_hook(a) -> int:
    return hookmod.main(a.which)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="cld.py", description=f"closed-loop-dev 하네스 {__version__}")
    p.add_argument("--root", default=".", help="저장소 안 아무 폴더(설정을 위로 찾는다)")
    p.add_argument("--set", dest="docset", default=None,
                   help="문서 셋 이름([docsets.<이름>] · 기본 셋은 [docs] name). status · prompt · handover · check 가 쓴다")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("init", help="대상 저장소에 틀을 깐다")
    s.add_argument("--target", default=".")
    s.add_argument("--name", default="")
    s.add_argument("--slug", default="", help="문서 파일 이름에 쓸 ASCII 이름(기본: 이름에서)")
    s.add_argument("--date", default="", help="YYYY-MM-DD(기본 오늘)")
    s.add_argument("--docs-dir", default="docs")
    s.add_argument("--force", action="store_true", help="있는 파일도 덮는다")
    s.add_argument("--dry-run", action="store_true")
    s.add_argument("--no-writing-rule", action="store_true", help="문체 규칙(cld-writing.md)을 깔지 않는다")
    s.add_argument("--upgrade-harness", action="store_true", help="하네스 사본만 갱신한다")
    s.add_argument("--upgrade-copies", action="store_true",
                   help="스킬 · 에이전트 복사본 · Cursor 스킬 .mdc · Codex 안내 파일 가운데 원본과 다른 것만 바꾸고(.cldbak) 훅 matcher · 옛 꼴 명령을 고친다. 도구의 cld.py 로 돈다")
    s.add_argument("--force-rules", action="store_true", help="--upgrade-copies 때 규칙(.claude/rules/cld-*.md · Cursor 변환의 규칙 .mdc)도 바꾼다")
    s.add_argument("--adopt", action="store_true", help="기존 문서에 붙는다(문서 틀을 만들지 않는다)")
    s.add_argument("--master-plan", default="")
    s.add_argument("--session-prompts", default="")
    s.add_argument("--handover", default="")
    s.add_argument("--tasks-dir", default="tasks")
    s.add_argument("--changelog", default="CHANGELOG.md")
    s.add_argument("--plan-state-column", default="상태", help="Phase 표에서 상태를 읽는 열")
    s.add_argument("--rules", default="", help="깔 규칙(쉼표): process,git,verification,writing — 기본 전부")
    s.set_defaults(fn=cmd_init)

    s = sub.add_parser("status", help="폐루프 상태 요약")
    s.add_argument("--short", action="store_true")
    s.set_defaults(fn=cmd_status)

    s = sub.add_parser("prompt", help="Phase 세션 프롬프트")
    s.add_argument("action", choices=["build"])
    s.add_argument("phase")
    s.add_argument("--mode", choices=["🔴", "🟡", "🟢", "red", "yellow", "green"])
    s.add_argument("--out", default="")
    s.set_defaults(fn=cmd_prompt)

    s = sub.add_parser("handover", help="인수인계 항목 신설 · 검사")
    s.add_argument("action", choices=["new", "check"])
    s.add_argument("--phase", default=None)
    s.add_argument("--title", default="")
    s.add_argument("--date", default="")
    s.set_defaults(fn=cmd_handover)

    s = sub.add_parser("patch", help="정확한 자리 치환(줄 끝 보존 · 전부 또는 전무)")
    s.add_argument("spec")
    s.add_argument("--check", action="store_true")
    s.add_argument("--root-dir", default="")
    s.set_defaults(fn=cmd_patch)

    s = sub.add_parser("gates", help="설정의 게이트 — run(돈다) · plan(돌지 않고 고른 것 · 뺀 것 · 이유) · list")
    s.add_argument("action", choices=["run", "plan", "list"])
    s.add_argument("--out", default="")
    s.add_argument("--only", default="", help="쉼표로 이름")
    s.add_argument("--changed", default="", metavar="BASE",
                   help="BASE 대비 바뀐 파일(작업 트리 · 추적 안 된 파일 포함 · --tree 면 BASE..REV)에 watches 가 맞는 게이트와 watches 없는 게이트만")
    s.add_argument("--tree", default="", metavar="REV", help="<out>/tree 에 REV 의 깨끗한 트리를 풀고 그 트리(커밋된 설정)로 돈다")
    s.add_argument("--eol", choices=["repo", "checkout"], default=None,
                   help="--tree 의 줄 끝: repo(기본 · core.autocrlf 끔) · checkout(체크아웃과 같다)")
    s.add_argument("--overlay", action="store_true",
                   help="--tree 위에 작업 트리의 바뀐 파일(HEAD 대비 · 추적 안 된 파일 포함)을 올리고 지운 파일은 지운다")
    s.set_defaults(fn=cmd_gates)

    s = sub.add_parser("tree", help="커밋을 깨끗한 트리로 푼다")
    s.add_argument("rev")
    s.add_argument("--out", required=True)
    s.add_argument("--repo", default="")
    s.add_argument("--subst", default="", help="Windows 짧은 드라이브(예: T:)")
    s.set_defaults(fn=cmd_tree)

    s = sub.add_parser("verify", help="검증 범위 · 검증 장부")
    s.add_argument("--out", default="", help=argparse.SUPPRESS)        # 0.2.x 꼴 `verify --out F scope a b` 도 받는다
    s.add_argument("--scratch", default="", help=argparse.SUPPRESS)
    vs = s.add_subparsers(dest="action", required=True)
    v = vs.add_parser("scope", help="커밋 · 바뀐 파일 · 제안 관점 · 에이전트 공통 규칙")
    v.add_argument("base", nargs="?", default=None, help="기점(없으면 검증 장부 마지막 줄의 head)")
    v.add_argument("head", nargs="?", default="HEAD")
    v.add_argument("--out", default=argparse.SUPPRESS,
                   help="쓸 파일(없으면 표준 출력 · [verify] evidence_dir 가 있으면 <그 폴더>/V-NN_<head>/scope.md)")
    v.add_argument("--scratch", default=argparse.SUPPRESS)
    v.set_defaults(fn=cmd_verify)
    v = vs.add_parser("record", help="검증 장부([verify] ledger)에 한 줄을 붙인다")
    v.add_argument("--base", required=True)
    v.add_argument("--head", required=True)
    v.add_argument("--gates", required=True, metavar="DIR", help="head 커밋에서 돈 gates run --out 폴더(summary.json)")
    v.add_argument("--red", type=int, required=True)
    v.add_argument("--yellow", type=int, required=True)
    v.add_argument("--white", type=int, required=True)
    v.add_argument("--lenses", type=int, required=True, help="띄운 관점(검토 에이전트) 수")
    v.add_argument("--carry", default="", help="이월 과제(쉼표 — 예: T-12,T-13)")
    v.add_argument("--evidence", default="", help="증거 경로(없으면 --gates 폴더)")
    v.add_argument("--date", default="", help="YYYY-MM-DD(기본 오늘)")
    v.set_defaults(fn=cmd_verify)

    s = sub.add_parser("check", help="끝내기 점검(do-confirm · 읽기만) — 인수인계 · 판정 줄 · 계획 행 · CHANGELOG · 게이트 증거 · 판정 기준 · 크기")
    s.add_argument("--phase", default=None, help="인수인계 항목 id(없으면 맨 위)")
    s.add_argument("--gates", default=None, metavar="DIR", help="마지막 gates run --out 폴더(summary.json)")
    s.add_argument("--base", default=None, metavar="REV",
                   help="HEAD 대신 대 볼 커밋 — 이미 커밋한 일을 점검할 때 이 세션이 시작한 커밋을 준다. HEAD 의 조상이 아니면 갈라진 기점과 대 본다")
    s.set_defaults(fn=cmd_check)

    s = sub.add_parser("merge", help="머지 점검(읽기만) — 두 쪽과 결과를 대 보고 빠진 글 · 겹친 글 · 남은 충돌 표시를 찾는다")
    s.add_argument("action", choices=["check"])
    s.add_argument("rev", nargs="?", default=None, help="머지 커밋(없으면 풀고 있는 머지, 그것도 없으면 HEAD)")
    s.set_defaults(fn=cmd_merge)

    s = sub.add_parser("ship", help="출하 점검(do-confirm · 읽기만)")
    s.add_argument("action", choices=["check"])
    s.add_argument("version")
    s.add_argument("--gates", default=None, metavar="DIR",
                   help="HEAD 에서 돈 gates run --out 폴더(summary.json) — 전부 돈 실행, 또는 --base-gates 와 함께 --changed <장부 head> 실행")
    s.add_argument("--base-gates", default=None, metavar="DIR",
                   help="검증 장부 마지막 head 에서 전부 돈 gates run --out 폴더 — --gates 가 --changed <그 head> 실행일 때 짝으로 준다")
    s.set_defaults(fn=cmd_ship)

    s = sub.add_parser("doctor", help="설치 진단(읽기만) — 하네스 판 · 복사본 · 규칙 · Cursor 변환 · 훅 · pre-push 훅 · code_paths · 문서 셋 · Python")
    s.set_defaults(fn=cmd_doctor)

    s = sub.add_parser("githook", help="로컬 pre-push 훅(기본 브랜치로 가는 푸시를 git 이 막는다) — install · remove · status")
    s.add_argument("action", choices=["install", "remove", "status"])
    s.set_defaults(fn=cmd_githook)

    s = sub.add_parser("worktree", help="딸린 워크트리에 주 작업 폴더의 .cld · .claude 를 깐다(주 작업 폴더의 하네스로 부른다)")
    s.add_argument("action", choices=["setup"])
    s.add_argument("--target", default="", help="깔 워크트리(기본: --root · 지금 폴더)")
    s.add_argument("--from", dest="source", default="", help="주 작업 폴더의 설정 루트(설정을 하위 폴더에 둔 저장소만)")
    s.add_argument("--dry-run", action="store_true")
    s.set_defaults(fn=cmd_worktree)

    s = sub.add_parser("hook", help="Claude Code 훅 진입점(stdin JSON)")
    s.add_argument("which", choices=["session-start", "pre-bash", "stop", "pre-compact"])
    s.set_defaults(fn=cmd_hook)
    return p


MODE_ALIAS = {"red": "🔴", "yellow": "🟡", "green": "🟢"}


def main(argv: list[str]) -> int:
    _utf8_stdout()
    a = build_parser().parse_args(argv)
    if getattr(a, "mode", None) in MODE_ALIAS:
        a.mode = MODE_ALIAS[a.mode]
    try:
        return a.fn(a)
    except (cfgmod.ConfigError, prompt.PromptError, homod.HandoverError, patch.PatchError, tree.TreeError,
            evidence.EvidenceError, ledger.LedgerError, FileNotFoundError, ValueError, RuntimeError) as e:
        if getattr(a, "cmd", "") == "hook":   # 훅은 세션을 막지 않는다
            return 0
        print(f"오류: {e}", file=sys.stderr)
        return 2
