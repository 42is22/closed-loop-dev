# -*- coding: utf-8 -*-
"""설치 진단 — 읽기만 한다. 하네스 판 · 복사본 · 규칙 · Cursor 변환 · Codex 안내 파일 · 훅 · pre-push 훅 · code_paths · 문서 셋 · Python 을 표로 낸다.

설정을 읽으면 경고가 있어도 exit 0 이다. 설정이 없거나 깨졌으면 다른 명령처럼 exit 2 로 멈춘다.

도구(플러그인 · 클론)의 ``harness/cld.py`` 로 돈다: ``python <도구>/harness/cld.py --root <저장소> doctor``.
대상 저장소의 ``.cld/harness`` 사본으로 돌면 원본이 없어 복사본 · 규칙 · Cursor · Codex 행은 ℹ «원본 없음» 이다.
"""
from __future__ import annotations

import os
import sys
from dataclasses import dataclass

from . import __version__, copies, githook, handover, ledger, tree
from .config import Config

OK, WARN, INFO = "✓", "⚠", "ℹ"


@dataclass(frozen=True)
class Row:
    """표 한 행. ``items`` 는 표 아래에 따로 적을 파일 목록이다."""

    name: str
    mark: str
    detail: str
    items: tuple[str, ...] = ()


def _harness_row(cfg: Config) -> Row:
    copy_dir = os.path.join(cfg.root, ".cld", "harness")
    have = copies.harness_version(copy_dir)
    run_at = os.path.join(copies.TOOL_ROOT, "harness")
    detail = f"실행 {__version__}({run_at}) · 사본 {have or '없음'}(.cld/harness)"
    if have is None:
        return Row("하네스 판", WARN, detail + " — `init --target <저장소> --upgrade-harness`")
    k_run, k_have = copies.version_key(__version__), copies.version_key(have)
    if have == __version__:
        return Row("하네스 판", OK, detail)
    if k_run and k_have and k_have > k_run:
        return Row("하네스 판", WARN, detail + " — 실행 중인 하네스가 사본보다 낡았다")
    return Row("하네스 판", WARN, detail + " — 사본이 다르다. `init --target <저장소> --upgrade-harness`")


def _diff_row(name: str, diffs: list[copies.CopyDiff], none_hint: str, fix: str) -> Row:
    if not diffs or all(d.state == "없음" for d in diffs):
        return Row(name, INFO, none_hint)
    same = sum(d.state == "같음" for d in diffs)
    other = [d for d in diffs if d.state != "같음"]
    detail = f"같음 {same} · 다름 {sum(d.state == '다름' for d in diffs)} · 없음 {sum(d.state == '없음' for d in diffs)}"
    items = tuple(f"{d.state}{f'(줄 {d.line_delta:+d})' if d.state == '다름' else ''} {d.rel}" for d in other)
    return Row(name, WARN if other else OK, detail + (f" — {fix}" if other else ""), items)


def _docs_rows(cfg: Config) -> list[Row]:
    rows: list[Row] = []
    for ds in cfg.docsets:
        missing = [p for p in (ds.master_plan, ds.session_prompts, ds.handover) if not p or not os.path.isfile(cfg.path(p))]
        if ds.decisions and not os.path.isfile(cfg.path(ds.decisions)):   # 결정 기록 문서(0.3.0 · 비면 마스터 플랜 안)
            missing.append(ds.decisions)
        unread: list[str] = []
        note = ""
        if ds.handover and os.path.isfile(cfg.path(ds.handover)):
            try:
                with open(cfg.path(ds.handover), encoding="utf-8") as f:
                    unread = handover.unread_heads(f.read())
            except (OSError, UnicodeDecodeError, handover.HandoverError) as e:
                note = f" · 인수인계를 읽지 못했다: {e}"
        tag = ("기본" if ds.default else "") + ("" if ds.active else (" · " if ds.default else "") + "비활성")
        name = f"문서 셋 {ds.name}" + (f"({tag})" if tag else "")
        detail = (f"없는 문서 {len(missing)}" if missing else ("네 문서 있음(결정 기록 포함)" if ds.decisions else "세 문서 있음")) + f" · 못 읽는 머리 {len(unread)}" + note
        items = tuple(f"없음 {p or '(설정 없음)'}" for p in missing) + tuple(f"못 읽는 머리 «{h[:60]}»" for h in unread[:3])
        rows.append(Row(name, WARN if (missing or unread or note) else OK, detail, items))
    return rows


def _githook_row(cfg: Config) -> Row:
    """로컬 pre-push 훅(0.6.0). 에이전트의 푸시를 연 저장소에 우리 훅이 없으면 ⚠, 열지 않은 저장소면 ℹ 다."""
    name = "pre-push"
    try:
        st = githook.state(cfg.root)
        unknown = githook.unknown_default(cfg.root) if st.state == "깔림" else ""
    except tree.TreeError as e:
        return Row(name, INFO, f"git 저장소의 훅 자리를 읽지 못했다: {e}")
    if st.state == "깔림":
        return Row(name, WARN if unknown else OK, unknown or f"기본 브랜치로 가는 푸시를 막는다({st.path})")
    what = {"없음": "훅 없음 — `githook install`", "다름": f"옛 판이거나 고친 훅이다({st.path}) — `githook install`(백업을 남긴다). 직접 합친 훅이면 돌지 말고 README 의 합치는 법으로 나눈다",
            "남의 훅": f"다른 훅이 있다({st.path}) — cld 는 건드리지 않는다. 기본 브랜치 푸시를 막는지 직접 본다",
            "hooksPath": f"core.hooksPath = {st.path} — cld 는 건드리지 않는다. 기본 브랜치 푸시를 막는지 직접 본다"}[st.state]
    return Row(name, WARN if cfg.guard_push_branches or st.state == "다름" else INFO, what)


def _code_paths_row(cfg: Config) -> Row:
    """code_paths 항목마다 HEAD 에 맞는 추적 파일이 있나(T-25 ① · Stop 훅 · status · ship check 4 가 같은 경로를 쓴다)."""
    if not cfg.code_paths:
        return Row("code_paths", INFO, "비어 있다 — status · ship check 는 장부 밖 전부를 코드로 본다 · Stop 알림은 꺼진다")
    try:
        if not tree.tracked_any(cfg.root, "HEAD", cfg.code_paths):   # ship check 4 · status 가 멈추는 조건과 같다(S12 넷째 반증 D-doctor)
            return Row("code_paths", WARN, f"code_paths {list(cfg.code_paths)} 가 HEAD 의 추적 파일에 하나도 맞지 않는다 — "
                                           "ship check 4 · status 가 코드 커밋을 셀 수 없다. [hooks] code_paths 를 고친다(대소문자도 같게)")
        missing = ledger.missing_paths(cfg, ("HEAD",))
    except tree.TreeError as e:
        return Row("code_paths", INFO, f"HEAD 와 대 보지 못했다: {e}")
    if missing:
        return Row("code_paths", WARN, ledger.missing_note(missing))
    globs = [p for p in cfg.code_paths if any(c in p for c in "*?[")]
    if globs:
        return Row("code_paths", OK, f"글자 항목 {len(cfg.code_paths) - len(globs)} 개 모두 HEAD 의 추적 파일에 맞는다 · "
                                     f"glob 항목 {globs} 는 보지 않는다")
    return Row("code_paths", OK, f"{len(cfg.code_paths)} 항목 모두 HEAD 의 추적 파일에 맞는다")


def run(cfg: Config) -> list[Row]:
    """진단 행 목록. 아무것도 고치지 않는다."""
    rows = [_harness_row(cfg)]
    k_run = copies.version_key(__version__)
    k_have = copies.version_key(copies.harness_version(os.path.join(cfg.root, ".cld", "harness")))
    older = k_run is not None and k_have is not None and k_run < k_have      # 낡은 도구 — 갱신을 권하면 사본을 내린다
    if copies.has_sources():
        stale = "이 도구가 사본보다 낡았다 — 새 판의 cld.py 로 doctor 를 다시 돈다"
        rows.append(_diff_row("복사본", copies.compare_copies(cfg.root), "복사본 없음(플러그인 설치면 정상)",
                              stale if older else "`init --target <저장소> --upgrade-copies`"))
        rows.append(_diff_row("규칙", copies.compare_rules(cfg), "깔린 cld 규칙 없음",
                              stale if older else "손으로 합치거나 `init --target <저장소> --upgrade-copies --force-rules`"))
        rows.append(_diff_row("Cursor", copies.compare_cursor(cfg), "Cursor 변환 없음(.cursor/rules/cld-*.mdc)",
                              stale if older else "`init --target <저장소> --upgrade-copies`(규칙 .mdc 는 --force-rules)"))
        codex = copies.compare_codex(cfg.root)
        hand = any(d.state in ("표식 없음", "표식 깨짐", "읽지 못함") for d in codex)
        rows.append(_diff_row("Codex", codex, "Codex 안내 파일 없음(.agents/skills/cld-* · `install.py --codex`)",
                              stale if older else "`init --target <저장소> --upgrade-copies`" + (f". AGENTS.md: {copies.AGENTS_HINT}" if hand else "")))
    else:
        hint = "원본 없음 — 대상 저장소의 하네스 사본으로 돌았다. 도구(플러그인 · 클론)의 harness/cld.py 로 doctor 를 돈다"
        rows += [Row("복사본", INFO, hint), Row("규칙", INFO, hint), Row("Cursor", INFO, hint), Row("Codex", INFO, hint)]
    ok, detail = copies.hook_state(cfg.root)
    rows.append(Row("훅", OK if ok else WARN, detail))
    rows.append(_githook_row(cfg))
    rows.append(_code_paths_row(cfg))
    rows += _docs_rows(cfg)
    v = sys.version_info
    rows.append(Row("Python", OK if v >= (3, 11) else WARN, f"{v.major}.{v.minor}.{v.micro}" + ("" if v >= (3, 11) else " — 3.11 이상이 필요하다")))
    return rows


def render(cfg: Config, rows: list[Row]) -> str:
    out = [f"[closed-loop-dev] doctor — {cfg.root}", "", "| 행 | 판정 | 자세히 |", "|---|---|---|"]
    out += [f"| {r.name} | {r.mark} | {r.detail.replace('|', chr(92) + '|')} |" for r in rows]   # matcher 의 | 가 표를 깨지 않게
    for r in rows:
        if r.items:
            out += ["", f"{r.name}:"] + [f"  - {i}" for i in r.items]
    warn = sum(r.mark == WARN for r in rows)
    out += ["", f"⚠ {warn}개 행 — 위 «자세히» 의 명령을 본다(doctor 는 고치지 않는다)" if warn else "✓ 경고 없음"]
    return "\n".join(out)
