# -*- coding: utf-8 -*-
"""폐루프 상태 요약 — 마스터 플랜의 Phase 표 · 인수인계 맨 위 항목 · 세션 프롬프트 절 유무.

마스터 플랜의 Phase 표는 머리에 ``Phase`` 와 상태 열(기본 ``상태`` — 설정 ``[plan] state_column``)이 있는 첫 표다.
상태 칸(볼드 뗌)이 ``[plan] done_regex``(기본: 첫 낱말이 ``완료``)에 맞으면 끝난 행이다. 끝나지 않은 첫 행이 «다음» 이다.
상태 칸에 «완료» 가 있는데 끝난 행으로 세지 않은 행은 ℹ 로 알린다(정규식이 실사용 꼴과 어긋났을 수 있다).
기존 문서에 붙인 저장소는 상태가 «내용» 칸 머리에 있을 수 있다 — 그때 ``state_column = "내용"``.
문서 셋이 여럿이면 활성 셋마다 한 묶음을 낸다(``collect_all`` · ``render_all``).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional

from . import handover, mdtext
from .config import DEFAULT_DONE_REGEX, Config

DONE_WORD_RE = re.compile(r"(?<!미)완료|\bdone\b|✅", re.IGNORECASE)    # 끝난 것 같은데 세지 않은 행(«미완료» 만 뺀다 · «구현완료» 는 센다)


@dataclass(frozen=True)
class PhaseRow:
    order: str
    phase: str
    what: str
    state: str
    done: bool = False


def _cells(line: str) -> list[str]:
    return [c.strip() for c in line.strip().strip("|").split("|")]


def phase_rows(plan_text: str, state_col: str = "상태", done_regex: str = DEFAULT_DONE_REGEX) -> list[PhaseRow]:
    """Phase 표의 행. 표가 없으면 빈 목록. ``done_regex`` 는 볼드를 뗀 상태 칸에 search 한다(대소문자 무시)."""
    done_re = re.compile(done_regex, re.IGNORECASE)
    lines = mdtext.split_lines(plan_text)
    for i, line in enumerate(lines):
        if not line.lstrip().startswith("|"):
            continue
        head = _cells(line)
        if "Phase" in head and state_col in head and i + 1 < len(lines) and re.fullmatch(r"\|?[-| :]+\|?", lines[i + 1].strip()):
            ip, ist = head.index("Phase"), head.index(state_col)
            io = 0
            iw = next((k for k, h in enumerate(head) if h in ("무엇", "내용", "범위")), ip)
            rows: list[PhaseRow] = []
            for row in lines[i + 2:]:
                if not row.lstrip().startswith("|"):
                    break
                c = _cells(row)
                if len(c) < len(head):
                    c += [""] * (len(head) - len(c))
                rows.append(PhaseRow(order=c[io], phase=mdtext.norm_id(c[ip].replace("*", "")), what=c[iw], state=c[ist],
                                     done=bool(done_re.search(c[ist].replace("*", "").strip()))))
            return rows
    return []


@dataclass(frozen=True)
class Status:
    rows: tuple[PhaseRow, ...]
    next_phase: Optional[PhaseRow]
    handover_top: Optional[str]
    handover_ok: Optional[bool]
    prompt_section: Optional[bool]
    notes: tuple[str, ...]
    infos: tuple[str, ...] = ()


def _read(path: str) -> tuple[Optional[str], str]:
    """(본문, 못 읽은 까닭). 못 읽으면 본문이 None 이다. UTF-8 이 아닌 문서도 그 셋 안의 경고로 머문다(다른 셋을 지우지 않는다)."""
    try:
        with open(path, encoding="utf-8") as f:
            return f.read(), ""
    except UnicodeDecodeError:
        return None, " — UTF-8 이 아니다(문서는 UTF-8 로 저장한다)"
    except OSError:
        return None, ""


def collect(cfg: Config) -> Status:
    notes: list[str] = []
    plan, why = _read(cfg.path(cfg.master_plan)) if cfg.master_plan else (None, "")
    if plan is None:
        notes.append(f"마스터 플랜을 읽지 못했다: {cfg.master_plan or '(설정 없음)'}{why}")
    rows = tuple(phase_rows(plan, cfg.plan_state_column, cfg.plan_done_regex)) if plan else ()
    if plan is not None and not rows:
        notes.append(f"마스터 플랜에 «Phase · {cfg.plan_state_column}» 열이 있는 표가 없다")
    nxt = next((r for r in rows if not r.done), None)
    infos: list[str] = []
    odd = [r.phase for r in rows if not r.done and DONE_WORD_RE.search(r.state)]
    if odd:
        infos.append(f"상태 칸에 «완료» 가 있는데 끝난 행으로 세지 않은 Phase {len(odd)}개: {' · '.join(odd[:3])} — "
                     "끝난 Phase 면 설정 done_regex 를 고친다")
    top, ok = None, None
    ho, why = _read(cfg.path(cfg.handover)) if cfg.handover else (None, "")
    if ho is None:
        notes.append(f"인수인계 문서를 읽지 못했다: {cfg.handover or '(설정 없음)'}{why}")
    else:
        try:
            ents = handover.entries(ho)
            if ents:
                top = f"{ents[0].id}. {ents[0].title}"
                ok = handover.check(ho, None, cfg.handover_max_lines).ok
            unread = handover.unread_heads(ho)
            if unread:
                notes.append(f"인수인계: {handover.unread_warning(unread)}")
        except handover.HandoverError as e:
            notes.append(f"인수인계: {e}")
    sp, why = _read(cfg.path(cfg.session_prompts)) if cfg.session_prompts else (None, "")
    has_prompt: Optional[bool] = None
    if sp is None:
        notes.append(f"세션 프롬프트 문서를 읽지 못했다: {cfg.session_prompts or '(설정 없음)'}{why}")
    elif "```cld-common" not in sp:
        infos.append("세션 프롬프트 문서가 아직 cld 블록 형식이 아니다 — `prompt build` 는 공통 블록을 ```cld-common 으로 옮긴 뒤 된다")
    elif nxt is not None and nxt.phase:
        ids, broken = _phase_section_ids(sp)
        want = [nxt.phase, nxt.phase.split()[0]]                     # 전체 id 먼저, 없으면 첫 토큰
        hit = next((w for w in want if w in ids or w in broken), None)
        hidden = next((w for w in want if w in _raw_heads(sp)), None) if hit is None else None
        if hit in broken:                                           # 절은 있는데 울타리가 깨졌다 — «절이 없다» 로 오진하지 않는다
            notes.append(f"세션 프롬프트 문서의 `## {hit}. …` 절에 닫히지 않은 울타리가 있다 — `prompt build {hit}` 가 줄 번호를 알린다")
        elif hidden is not None:                                    # 앞 절의 닫히지 않은 울타리가 머리를 삼켰다
            notes.append(f"세션 프롬프트 문서의 `## {hidden}. …` 머리가 울타리 안에 있다 — 앞 절의 울타리가 닫히지 않았을 수 있다")
        else:
            has_prompt = hit is not None
    return Status(rows=rows, next_phase=nxt, handover_top=top, handover_ok=ok, prompt_section=has_prompt, notes=tuple(notes),
                  infos=tuple(infos))


def _phase_section_ids(doc_text: str) -> tuple[set[str], set[str]]:
    """(```cld-body 를 가진 절(Phase 절)의 id, 울타리가 닫히지 않아 가르지 못한 절의 id)."""
    lines = mdtext.split_lines(doc_text)
    ids: set[str] = set()
    broken: set[str] = set()
    for s in mdtext.sections(doc_text):
        if not s.id:
            continue
        try:
            if mdtext.has_block(lines, s, "cld-body"):
                ids.add(s.id)
        except mdtext.DocError:
            broken.add(s.id)
    return ids, broken


def _raw_heads(doc_text: str) -> set[str]:
    """울타리와 무관하게 줄 머리에서 읽은 절 id(울타리에 삼켜진 머리를 찾는 데만 쓴다)."""
    return {mdtext.norm_id(m.group("id")) for line in mdtext.split_lines(doc_text) if (m := mdtext.SECTION_RE.match(line))}


def _readable(sid: str) -> bool:
    m = mdtext.SECTION_RE.match(f"## {sid}. x")
    return bool(m) and mdtext.norm_id(m.group("id")) == sid


def _heading_hint(phase: str) -> str:
    """«절이 없다» 경고의 머리 안내 — 하네스가 다시 읽을 수 있는 꼴(전체 → 첫 토큰)을 보인다. 둘 다 못 읽으면 id 꼴을 안내한다."""
    for sid in (phase, phase.split()[0]):
        if _readable(sid):
            return f"`## {sid}. …` 절(```cld-body 를 가진 절)이 없다"
    return f"Phase «{phase}» 의 절이 없다 — 하네스가 읽는 id 꼴(`P5` · `P5 C1`)로 Phase 칸과 절 머리를 맞춘다"


def collect_all(cfg: Config, name: Optional[str] = None) -> list[tuple[Config, Status]]:
    """셋마다 (그 셋을 가리키는 설정, 상태). ``name`` 이 있으면 그 셋 하나, 없으면 활성 셋 전부다."""
    sets = (cfg.docset(name),) if name is not None else cfg.active_sets()
    return [(view, collect(view)) for view in (cfg.using(ds) for ds in sets)]


def _body(cfg: Config, st: Status, short: bool) -> list[str]:
    """한 셋의 상태 줄(머리 · 하네스 줄 빼고). 줄마다 두 칸 들여 쓴다."""
    out: list[str] = []
    done = sum(1 for r in st.rows if r.done)
    out.append(f"  Phase {done}/{len(st.rows)} 완료")
    if st.next_phase:
        n = st.next_phase
        if n.what == n.state:   # 상태가 «내용» 칸 머리에 있는 표(state_column = 내용)
            out.append(f"  다음: {n.order} {n.phase} — {n.state.replace('**', '')[:100]}")
        else:
            out.append(f"  다음: {n.order} {n.phase} — {n.what[:70]} (상태: {n.state[:40]})")
        if st.prompt_section is False:
            out.append(f"  ⚠ 세션 프롬프트 문서에 {_heading_hint(n.phase)} — cld-prompt 로 만든다")
    elif st.rows:
        out.append("  다음: 없음(모든 Phase 완료)")
    if st.handover_top:
        mark = "네 칸 OK" if st.handover_ok else "⚠ 네 칸 검사 실패 — `cld.py handover check`"
        out.append(f"  인수인계 맨 위: {st.handover_top[:90]} · {mark}")
    for n in st.notes:
        out.append(f"  ⚠ {n}")
    for n in st.infos:
        out.append(f"  ℹ {n}")
    if not short:
        out.append(f"  문서: 마스터 플랜 {cfg.master_plan} · 세션 프롬프트 {cfg.session_prompts} · 인수인계 {cfg.handover}")
    return out


HARNESS_LINE = "  하네스: python .cld/harness/cld.py [--set <셋>] <status|prompt|handover|gates|patch|tree|verify|doctor>"


def render(cfg: Config, st: Status, short: bool = False) -> str:
    out = [f"[closed-loop-dev] {cfg.project} — 폐루프 상태", *_body(cfg, st, short)]
    if not short:
        out.append(HARNESS_LINE)
    return "\n".join(out)


def render_all(cfg: Config, pairs: list[tuple[Config, Status]], short: bool = False) -> str:
    """셋 묶음을 잇는다. 설정에 셋이 하나뿐이면 ``render`` 와 같다(옛 출력)."""
    if len(cfg.docsets) <= 1 and len(pairs) == 1:
        return render(pairs[0][0], pairs[0][1], short)
    out = [f"[closed-loop-dev] {cfg.project} — 폐루프 상태"]
    if not pairs:
        out.append("  ⚠ 활성 문서 셋이 없다 — 셋을 보려면 `cld.py --set <이름> status`. 있는 셋: "
                   + ", ".join(d.name for d in cfg.docsets))
    for view, st in pairs:
        ds = view.docset(view.set_name)
        tag = " (기본)" if ds.default else ""
        tag += "" if ds.active else " (비활성)"
        out.append(f"  ■ 문서 셋 {ds.name}{tag}")
        out += ["  " + line for line in _body(view, st, short)]
    if not short:
        out.append(HARNESS_LINE)
    return "\n".join(out)
