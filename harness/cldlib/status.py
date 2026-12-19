# -*- coding: utf-8 -*-
"""폐루프 상태 요약 — 마스터 플랜의 Phase 표 · 인수인계 맨 위 항목 · 세션 프롬프트 절 유무.

마스터 플랜의 Phase 표는 머리에 ``Phase`` 와 상태 열(기본 ``상태`` — 설정 ``[plan] state_column``)이 있는 첫 표다.
상태 칸(볼드 뗌)이 ``[plan] done_regex``(기본: 첫 낱말이 ``완료``)에 맞으면 끝난 행이다. 끝나지 않은 첫 행이 «다음» 이다.
상태 칸에 «완료» 가 있는데 끝난 행으로 세지 않은 행은 ℹ 로 알린다(정규식이 실사용 꼴과 어긋났을 수 있다).
기존 문서에 붙인 저장소는 상태가 «내용» 칸 머리에 있을 수 있다 — 그때 ``state_column = "내용"``.
문서 셋이 여럿이면 활성 셋마다 한 묶음을 낸다(``collect_all`` · ``render_all``).

S4: 마스터 플랜의 일정 표(머리에 «목표일» 이 있는 첫 표 · «실제» 칸이 있어야 한다)에서 «실제» 칸이 비었는데 목표일이 오늘보다
앞인 행을 ⚠ 로, 바깥 대기 표(머리에 «막는 단계» 가 있는 첫 표)에서 «처리» 칸이 빈 행 수와 가장 오래된 요청을 낸다. 날짜는
``YYYY-MM-DD`` · ``MM-DD``(두 자리 · 오늘과 가장 가까운 해)다. 인수인계 맨 위 항목의 판정 줄 값도 보인다. 검증 장부(저장소에 하나)는
셋과 무관하게 한 줄로 낸다(``collect_repo`` — 셈은 ``ship check`` 4 와 같은 ``ledger.since``).
"""
from __future__ import annotations

import datetime as _dt
import re
from collections import Counter
from dataclasses import dataclass
from typing import Optional

from . import handover, ledger, mdtext, tree
from .config import DEFAULT_DONE_REGEX, Config

DONE_WORD_RE = re.compile(r"(?<!미)완료|\bdone\b|✅", re.IGNORECASE)    # 끝난 것 같은데 세지 않은 행(«미완료» 만 뺀다 · «구현완료» 는 센다)
# Phase 칸 앞의 순번 기호 토큰(``⑤ P5 C2`` 의 ``⑤`` — 동그라미 · 괄호 숫자 등). 순번 열이 없는 표가 Phase 칸에 함께 쓴다(T-29)
ORDINAL_PREFIX_RE = re.compile(r"((?:[①-⓿❶-➓㉑-㉟㊱-㊿]+\s+)+)(\S.*)")
# YYYY-MM-DD 또는 MM-DD(가까운 해) — 두 자리 꼴만(«1-2일» 은 날짜가 아니다 · «12-01까지» 는 날짜다). 뒤에 «일» 이 오면 기간이다
DATE_RE = re.compile(r"(?<![\d-])(?:(\d{4})-)?(\d{2})-(\d{2})(?![\d-]|일)")
LATE_SHOWN = 3                                                          # 목표일 지남 줄을 몇 개까지 보이나


@dataclass(frozen=True)
class PhaseRow:
    order: str
    phase: str
    what: str
    state: str
    done: bool = False


def _cells(line: str) -> list[str]:
    return [c.strip() for c in line.strip().strip("|").split("|")]


def _split_ordinal(cell: str) -> tuple[str, str]:
    """(앞 순번 기호, 나머지 id). 칸 전체가 읽히는 id 면 떼지 않는다(``④`` 만 든 칸 · 순번 기호가 id 인 커밋 단계 ``④ C2``)."""
    m = None if _readable(cell) else ORDINAL_PREFIX_RE.fullmatch(cell)
    return (m.group(1).strip(), m.group(2)) if m else ("", cell)


def phase_rows(plan_text: str, state_col: str = "상태", done_regex: str = DEFAULT_DONE_REGEX) -> list[PhaseRow]:
    """Phase 표의 행. 표가 없으면 빈 목록. ``done_regex`` 는 볼드를 뗀 상태 칸에 search 한다(대소문자 무시).

    Phase 칸 앞의 순번 기호는 떼고 id 만 둔다(T-29 · ``⑤ P5 C2`` → ``P5 C2`` · 칸 전체가 id 인 ``④ C2`` 는 그대로). Phase 칸이 첫 칸이면
    그 순번 기호를 ``order`` 로 쓴다(«다음» 에 Phase 칸을 두 번 찍지 않는다).
    """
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
                num, pid = _split_ordinal(mdtext.norm_id(c[ip].replace("*", "")))
                rows.append(PhaseRow(order=num if ip == io and num else c[io], phase=pid, what=c[iw], state=c[ist],
                                     done=bool(done_re.search(c[ist].replace("*", "").strip()))))
            return rows
    return []


def _date(cell: str, today: _dt.date) -> Optional[_dt.date]:
    """칸에서 처음 나오는 날짜. ``MM-DD`` 는 ``today`` 와 가장 가까운 해(작년 · 올해 · 내년)로 읽는다 —
    12월에 적은 «01-10» 은 내년 1월이다. 없거나 틀린 날짜면 None."""
    m = DATE_RE.search(cell)
    if not m:
        return None
    years = (int(m.group(1)),) if m.group(1) else (today.year - 1, today.year, today.year + 1)
    cands = []
    for y in years:
        try:
            cands.append(_dt.date(y, int(m.group(2)), int(m.group(3))))
        except ValueError:
            continue
    return min(cands, key=lambda d: abs((d - today).days)) if cands else None


def _table_rows(text: str, want: str) -> Optional[tuple[list[str], list[list[str]]]]:
    """머리 칸 가운데 하나가 ``want`` 를 담은 첫 표의 (머리, 행). 칸이 모두 빈 행(틀의 빈 줄)은 뺀다. 표가 없으면 None."""
    lines = mdtext.split_lines(text)
    for i, line in mdtext.unfenced(lines):
        if not line.lstrip().startswith("|") or i + 1 >= len(lines):
            continue
        head = _cells(line)
        if any(want in h for h in head) and re.fullmatch(r"\|?[-| :]+\|?", lines[i + 1].strip()):
            rows: list[list[str]] = []
            for row in lines[i + 2:]:
                if not row.lstrip().startswith("|"):
                    break
                c = _cells(row) + [""] * len(head)
                if any(x.strip() for x in c):
                    rows.append(c[:len(head)])
            return head, rows
    return None


def _col(head: list[str], *words: str) -> Optional[int]:
    """머리에서 ``words`` 가운데 하나로 시작하는 첫 칸."""
    return next((k for k, h in enumerate(head) if h.replace("*", "").strip().startswith(words)), None)


def schedule_late(plan_text: str, today: _dt.date) -> list[tuple[str, int]]:
    """일정 표에서 «실제» 칸이 비었는데 목표일이 오늘보다 앞인 행의 (단계, 지난 날 수).

    «실제» 칸이 없는 표는 끝난 행을 가를 근거가 없어 판정하지 않는다. 단계는 «단계» · «Phase» 칸(없으면 첫 칸)이다.
    """
    t = _table_rows(plan_text, "목표일")
    if t is None:
        return []
    head, rows = t
    it, ia = _col(head, "목표일"), _col(head, "실제")
    if it is None or ia is None:
        return []
    ist = next((k for k in (_col(head, "단계"), _col(head, "Phase")) if k is not None), 0)
    out: list[tuple[str, int]] = []
    for c in rows:
        d = _date(c[it], today)
        if d is not None and d < today and not c[ia].strip():
            out.append((c[ist].replace("**", "").strip(), (today - d).days))
    return out


def pending_waits(plan_text: str, today: _dt.date) -> Optional[tuple[int, str]]:
    """바깥 대기 표에서 «처리» 칸이 빈 행 수와 가장 오래된 요청(«날짜 «무엇»»). 표가 없으면 None."""
    t = _table_rows(plan_text, "막는 단계")
    if t is None:
        return None
    head, rows = t
    idone, iask = _col(head, "처리"), _col(head, "요청")
    open_rows = [c for c in rows if idone is None or not c[idone].strip()]
    dated = [(d, c[0]) for c in open_rows if iask is not None and (d := _date(c[iask], today)) is not None]
    oldest = min(dated) if dated else None
    return len(open_rows), (f"{oldest[0].isoformat()} «{oldest[1][:30]}»" if oldest else "")


@dataclass(frozen=True)
class Status:
    rows: tuple[PhaseRow, ...]
    next_phase: Optional[PhaseRow]
    handover_top: Optional[str]
    handover_ok: Optional[bool]
    prompt_section: Optional[bool]
    notes: tuple[str, ...]
    infos: tuple[str, ...] = ()
    verdict: Optional[str] = None                       # 인수인계 맨 위 항목의 판정 값(없으면 None)
    late: tuple[tuple[str, int], ...] = ()              # 일정 표 — 목표일이 지난 (단계, 날 수)
    waits: Optional[tuple[int, str]] = None             # 바깥 대기 표 — (처리 전 행 수, 가장 오래된 요청)


def _read(path: str) -> tuple[Optional[str], str]:
    """(본문, 못 읽은 까닭). 못 읽으면 본문이 None 이다. UTF-8 이 아닌 문서도 그 셋 안의 경고로 머문다(다른 셋을 지우지 않는다)."""
    try:
        with open(path, encoding="utf-8") as f:
            return f.read(), ""
    except UnicodeDecodeError:
        return None, " — UTF-8 이 아니다(문서는 UTF-8 로 저장한다)"
    except OSError:
        return None, ""


def collect(cfg: Config, today: Optional[_dt.date] = None) -> Status:
    """한 셋의 상태. ``today`` 는 일정 판정의 오늘(시험에서 주입한다 · 없으면 오늘)."""
    today = today or _dt.date.today()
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
    top, ok, verdict = None, None, None
    ho, why = _read(cfg.path(cfg.handover)) if cfg.handover else (None, "")
    if ho is None:
        notes.append(f"인수인계 문서를 읽지 못했다: {cfg.handover or '(설정 없음)'}{why}")
    else:
        try:
            ents = handover.entries(ho)
            if ents:
                top = f"{ents[0].id}. {ents[0].title}"
                r = handover.check(ho, None, cfg.handover_max_lines)
                ok, verdict = r.ok, r.verdict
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
        hidden = next((w for w in want if w in _swallowed_heads(sp)), None) if hit is None else None
        if hit in broken:                                           # 절은 있는데 울타리가 깨졌다 — «절이 없다» 로 오진하지 않는다
            notes.append(f"세션 프롬프트 문서의 `## {hit}. …` 절에 닫히지 않은 울타리가 있다 — `prompt build {hit}` 가 줄 번호를 알린다")
        elif hidden is not None:                                    # 앞 절의 닫히지 않은 울타리가 머리를 삼켰다
            notes.append(f"세션 프롬프트 문서의 `## {hidden}. …` 머리가 울타리 안에 있다 — 앞 절의 울타리가 닫히지 않았을 수 있다")
        else:
            has_prompt = hit is not None
    return Status(rows=rows, next_phase=nxt, handover_top=top, handover_ok=ok, prompt_section=has_prompt, notes=tuple(notes),
                  infos=tuple(infos), verdict=verdict, late=tuple(schedule_late(plan, today)) if plan else (),
                  waits=pending_waits(plan, today) if plan else None)


def collect_repo(cfg: Config) -> str:
    """저장소 단위 한 줄 — 검증 장부의 마지막 검증 뒤 커밋 수(코드 커밋 수). 장부가 없으면 ℹ 안내.

    읽지 못하면 그 까닭을 ⚠ 로 낸다(세션 시작 훅이 부르므로 예외를 내지 않는다 — 장부 · git 오류만 받는다).
    """
    try:
        raw, text = ledger.read(cfg)
        if raw is None:
            return f"ℹ 검증 장부 없음({cfg.ledger}) — 독립 검증 뒤 `cld.py verify record` 가 만든다"
        rs = ledger.rows(text)
        if not rs:
            return f"ℹ 검증 장부에 줄이 없다({cfg.ledger})"
        s = ledger.since(cfg, rs[-1])
    except (ledger.LedgerError, tree.TreeError) as e:
        return f"⚠ 검증 장부: {e}"
    where = f"직전 {s.row.id}({s.row.date} · ..{s.row.head})"
    basis = "" if cfg.code_paths else " — code_paths 가 비어 장부 밖 전부"
    basis += f" · ⚠ {ledger.missing_note(s.missing)}" if s.missing else ""   # T-25 ①
    if not s.descendant:                          # ship check 4 와 같은 판정: 코드 내용이 같으면 미검증 코드는 없다
        if s.same_code:
            return f"검증: HEAD 는 {where} 의 자손이 아니지만 코드 내용이 같다(미검증 코드 0{basis})"
        return f"⚠ 검증: HEAD 가 {where} 의 자손이 아니고 코드 내용이 다르다{basis}"
    return f"검증: {where} 뒤 커밋 {len(s.commits)}개(코드 {len(s.code)}개{basis})"


def collect_place(cfg: Config) -> str:
    """설정 루트의 위치 한 줄 — 브랜치 · 딸린 워크트리인가. git 저장소가 아니면 빈 문자열(옛 출력). git 오류는 ⚠ 로 적는다."""
    try:
        p = tree.place(cfg.root)
    except tree.TreeError as e:
        return f"⚠ 위치: 브랜치를 읽지 못했다 — {e}"
    if p is None:
        return ""
    line = "위치: " + (f"브랜치 {p.branch}" if p.branch else "브랜치 없음(분리된 HEAD)")
    if p.main:
        line += f" · 딸린 워크트리(주 작업 폴더 {p.main}) — 지시 없이 열렸으면 역할을 사용자에게 묻는다"
    return line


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


def _raw_heads(doc_text: str) -> Counter[str]:
    """울타리와 무관하게 줄 머리에서 읽은 절 id 와 그 수(울타리에 삼켜진 머리를 찾는 데만 쓴다)."""
    return Counter(mdtext.norm_id(m.group("id")) for line in mdtext.split_lines(doc_text) if (m := mdtext.SECTION_RE.match(line)))


def _swallowed_heads(doc_text: str) -> set[str]:
    """절로 읽히지 않는 머리의 id — 줄 머리에서 읽은 수가 울타리 밖 절(``mdtext.sections``)의 수보다 많은 id(T-29).

    울타리에 삼켜진 머리가 여기 든다. 같은 id 의 절이 울타리 밖에 따로 있어도(틀의 ``## 1. 공통 블록`` 과 Phase ``1``) 수로 가른다.
    울타리 밖에 있지만 cld-body 가 없는 절은 여기 들지 않는다. 그 절은 «절이 없다» 로 알린다. 다만 같은 id 의 머리가 닫힌 울타리
    안(예시)에도 있으면 수가 넘쳐 여기 든다 — 수로는 닫힌 예시와 삼킨 울타리를 가르지 못한다(그때는 울타리 경고가 먼저다).
    """
    return set(_raw_heads(doc_text) - Counter(s.id for s in mdtext.sections(doc_text)))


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
        verdict = f"판정 «{st.verdict}»" if st.verdict else "판정 줄 없음"
        out.append(f"  인수인계 맨 위: {st.handover_top[:90]} · {mark} · {verdict}")
    for stage, days in st.late[:LATE_SHOWN]:
        out.append(f"  ⚠ 목표일 지남 {days}일: {stage[:60]}")
    if len(st.late) > LATE_SHOWN:
        out.append(f"  ⚠ 목표일 지남 외 {len(st.late) - LATE_SHOWN}개 — 마스터 플랜 일정 표")
    if st.waits and st.waits[0]:
        oldest = f" · 가장 오래된 요청 {st.waits[1]}" if st.waits[1] else ""
        out.append(f"  ℹ 바깥 대기 {st.waits[0]}건(처리 전){oldest}")
    for n in st.notes:
        out.append(f"  ⚠ {n}")
    for n in st.infos:
        out.append(f"  ℹ {n}")
    if not short:
        out.append(f"  문서: 마스터 플랜 {cfg.master_plan} · 세션 프롬프트 {cfg.session_prompts} · 인수인계 {cfg.handover}"
                   f" · 결정 기록 {cfg.decisions or '마스터 플랜 안의 «결정 기록» 절'}")
    return out


HARNESS_LINE = "  하네스: python .cld/harness/cld.py [--set <셋>] <status|prompt|handover|check|merge|ship|gates|patch|tree|verify|doctor>"


def _issues_line(cfg: Config) -> list[str]:
    """이슈 접수 저장소 줄. 설정에 없으면 빈 목록(옛 출력). GitHub 에 접속하지 않으므로 이슈 수는 모른다고 적는다."""
    if not cfg.issues_repo:
        return []
    return [f"  ℹ 이슈 접수: {cfg.issues_repo} — 열린 이슈는 여기서 세지 않는다(스킬 cld-issue)"]


def _head(cfg: Config, place: Optional[str]) -> list[str]:
    """머리 줄과 위치 줄. 위치 줄을 맨 앞에 두어 세션 시작 문맥을 잘라도 남게 한다."""
    return [f"[closed-loop-dev] {cfg.project} — 폐루프 상태", *([f"  {place}"] if place else [])]


def render(cfg: Config, st: Status, short: bool = False, repo: Optional[str] = None, place: Optional[str] = None) -> str:
    """한 셋의 상태. ``repo`` 는 ``collect_repo`` 의 저장소 단위 줄, ``place`` 는 ``collect_place`` 의 위치 줄(없으면 내지 않는다)."""
    out = [*_head(cfg, place), *_body(cfg, st, short), *_issues_line(cfg)]
    if repo:
        out.append(f"  {repo}")
    if not short:
        out.append(HARNESS_LINE)
    return "\n".join(out)


def render_all(cfg: Config, pairs: list[tuple[Config, Status]], short: bool = False, repo: Optional[str] = None,
               place: Optional[str] = None) -> str:
    """셋 묶음을 잇는다. 설정에 셋이 하나뿐이면 ``render`` 와 같다(옛 출력). ``repo`` 는 셋 묶음 뒤에 한 번 낸다."""
    if len(cfg.docsets) <= 1 and len(pairs) == 1:
        return render(pairs[0][0], pairs[0][1], short, repo, place)
    out = _head(cfg, place)
    if not pairs:
        out.append("  ⚠ 활성 문서 셋이 없다 — 셋을 보려면 `cld.py --set <이름> status`. 있는 셋: "
                   + ", ".join(d.name for d in cfg.docsets))
    for view, st in pairs:
        ds = view.docset(view.set_name)
        tag = " (기본)" if ds.default else ""
        tag += "" if ds.active else " (비활성)"
        out.append(f"  ■ 문서 셋 {ds.name}{tag}")
        out += ["  " + line for line in _body(view, st, short)]
    out += _issues_line(cfg)
    if repo:
        out.append(f"  {repo}")
    if not short:
        out.append(HARNESS_LINE)
    return "\n".join(out)
