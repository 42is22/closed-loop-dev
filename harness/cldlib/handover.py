# -*- coding: utf-8 -*-
"""인수인계 — 항목 신설(맨 위) · 네 칸 검사.

약속(templates/handover.md):
    - 문서에 ``<!-- cld:handover-insert -->`` 표식이 한 번 있다. 새 항목은 표식 바로 아래(= 맨 위)에 들어간다. 최신이 위다.
    - 항목은 ``## <id>. <제목> (<상태>)`` 절이고, 네 칸 ``### 깨지기 쉬운 것`` · ``### 되돌리는 법`` ·
      ``### 🔴 믿지 말 것`` · ``### 🔴 다음 사람에게`` 를 이 순서로 가진다(🔴 표시는 있어도 없어도 된다).
    - 빈 칸은 «없음» 이라고 적는다. 비워 두면 안 쓴 것인지 없는 것인지 모른다.
    - 틀의 자리표시(``{{…}}``)가 남으면 안 된다.
    - 커밋 단계마다 항목 하나를 둔다(``## P4 C2.``). 같은 커밋 단계를 다시 하면 그 항목을 고친다.
    - 표식 뒤의 ``## `` 머리 가운데 id 를 읽지 못한 것(«변경 이력» 절 빼고)은 «못 읽는 머리» 로 경고한다.
    - «다음 사람에게» 칸의 판정 줄(``VERDICT_RE``)을 읽는다. 설정 ``[handover] require_verdict`` 가 참이면 없을 때 실패다.
      글자 수 · 머리 길이 상한은 경고다(설정 ``max_section_chars`` · ``max_head_chars``).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional

from . import mdtext

MARKER = "<!-- cld:handover-insert -->"
CELLS = ("깨지기 쉬운 것", "되돌리는 법", "믿지 말 것", "다음 사람에게")
PLACEHOLDER_RE = re.compile(r"\{\{[^}]+\}\}")
TAIL_TITLES = ("변경 이력",)      # 표식 뒤에 오지만 항목이 아닌 절(틀의 끝 절)
# 판정 줄 — «다음 사람에게» 칸 안의 «독립 검증: 지금 필요» · «독립 검증: 출하 전으로 미룸»(규칙 cld-process)
VERDICT_RE = re.compile(r"독립\s*검증\s*[:：]\s*(지금 필요|출하 전으로 미룸)")

ENTRY_TEMPLATE = """## {sid}. {title} (**진행 중 — {date}**)

{{{{한두 문장: 이 커밋 · Phase 가 무엇을 바꿨나(자세한 것은 CHANGELOG)}}}}

### 깨지기 쉬운 것

| 무엇 | 어떻게 깨지나 | 지키는 장치 |
|---|---|---|
| {{{{다음 사람이 모르고 깨뜨릴 수 있는 것 — 없으면 «없음» 한 줄}}}} | | |

### 되돌리는 법

{{{{이 커밋만 되돌리려면 무엇을 되돌리나 · 재빌드 · 데이터 이동이 필요한가}}}}

### 🔴 믿지 말 것

| 어디 | 무엇이 틀렸나 |
|---|---|
| {{{{이번에 틀린 것으로 밝혀진 문서 · 주석 · 가정 — 없으면 «없음»}}}} | |

### 🔴 다음 사람에게

{{{{구체적 지시. «조심하라» 가 아니라 «이 함수를 쓰라». 게이트 결과 표는 여기 끝에 둔다}}}}

"""
# require_verdict 가 참일 때만 «다음 사람에게» 끝에 넣는다(옛 설정의 «네 칸 채우기 → check OK» 흐름을 바꾸지 않는다).
# 글이 VERDICT_RE 에 맞지 않게 쓴다 — 채우기 전에 판정으로 읽히면 안 된다
VERDICT_SLOT = "{{판정 줄 — «독립 검증» 과 쌍점 뒤에 지금 필요 · 출하 전으로 미룸 가운데 하나와 이유 한 줄}}"


class HandoverError(ValueError):
    """인수인계 문서 형식이 약속과 다르다."""


@dataclass(frozen=True)
class CheckResult:
    section: str
    ok: bool
    problems: tuple[str, ...]
    warnings: tuple[str, ...]
    lines: int
    chars: int = 0                    # 항목 글자 수(끝 빈 줄 뗌)
    head_chars: int = 0               # 항목 머리 한 줄 글자 수
    verdict: Optional[str] = None     # «다음 사람에게» 칸의 판정 값(지금 필요 · 출하 전으로 미룸). 없으면 None


def new_entry(doc_text: str, sid: str, title: str, date: str, verdict_slot: bool = False) -> str:
    """표식 아래에 새 항목을 넣은 문서 텍스트를 돌려준다(줄 끝은 호출자가 보존).

    ``verdict_slot`` 이 참이면(설정 ``require_verdict``) «다음 사람에게» 끝에 판정 줄 자리표시를 넣는다.
    """
    if doc_text.count(MARKER) != 1:
        raise HandoverError(f"표식 {MARKER} 이 {doc_text.count(MARKER)}개다(1 이어야 한다)")
    sid = mdtext.norm_id(sid)
    m = mdtext.SECTION_RE.match(f"## {sid}. x")
    if not m or mdtext.norm_id(m.group("id")) != sid:          # 하네스가 다시 읽지 못할 머리를 만들지 않는다
        raise HandoverError(f"Phase id 꼴이 틀렸다: {sid!r} — 공백 · 마침표 없는 토큰(P4 · 7E · 4M-C1)이거나 "
                            "커밋 단계 «<토큰> C<숫자>»(P4 C2 · P5 C1b)다")
    if any(s.id == sid for s in entries(doc_text)):          # 표식 앞의 틀 절(## 0. · ## 1.)은 항목이 아니다
        raise HandoverError(f"절 `## {sid}. …` 이 이미 있다 — 같은 커밋 단계를 다시 하면 그 항목을 고친다")
    entry = ENTRY_TEMPLATE.format(sid=sid, title=title, date=date).rstrip("\n")
    if verdict_slot:
        entry += "\n" + VERDICT_SLOT
    return doc_text.replace(MARKER, MARKER + "\n\n" + entry + "\n", 1)


def _after_marker(doc_text: str) -> list[mdtext.Section]:
    """표식 뒤의 ``## `` 절 전부(id 를 못 읽은 절 포함). 표식이 없으면 HandoverError."""
    lines = mdtext.split_lines(doc_text)
    try:
        mline = next(i for i, l in enumerate(lines) if l.strip() == MARKER)
    except StopIteration:
        raise HandoverError(f"표식 {MARKER} 이 없다") from None
    return [s for s in mdtext.sections(doc_text) if s.start > mline]


def entries(doc_text: str) -> list[mdtext.Section]:
    """표식 뒤의 항목 절(최신이 먼저). 표식이 없으면 HandoverError."""
    return [s for s in _after_marker(doc_text) if s.id]


def unread_heads(doc_text: str) -> list[str]:
    """표식 뒤의 ``## `` 머리 가운데 id 를 읽지 못한 것의 제목(«변경 이력» 같은 끝 절은 뺀다)."""
    return [s.title for s in _after_marker(doc_text) if not s.id and s.title.strip() not in TAIL_TITLES]


def unread_warning(heads: list[str]) -> str:
    """못 읽는 머리 경고 한 줄(앞의 셋을 보인다)."""
    shown = " · ".join(f"«{h[:40]}»" for h in heads[:3])
    return (f"못 읽는 머리 {len(heads)}개: {shown} — 절은 `## <id>. <제목>`(커밋 단계는 `## P4 C2.`)이어야 "
            "하네스가 항목으로 읽는다")


def entry(doc_text: str, sid: Optional[str] = None) -> mdtext.Section:
    """항목 하나(``sid`` 가 없으면 맨 위). 항목이 없거나 그 id 가 없으면 HandoverError."""
    ents = entries(doc_text)
    if not ents:
        raise HandoverError("인수인계 항목이 하나도 없다")
    if sid is None:
        return ents[0]
    sid = mdtext.norm_id(sid)
    hits = [s for s in ents if s.id == sid]
    if not hits:
        raise HandoverError(f"항목 `## {sid}. …` 이 없다")
    return hits[0]


def _cell_heads(lines: list[str]) -> list[tuple[str, int]]:
    """항목 줄에서 네 칸 머리(``### …``)의 (칸 이름, 줄 번호)."""
    found: list[tuple[str, int]] = []
    for i, line in enumerate(lines):
        if line.startswith("### "):
            for c in CELLS:
                if c in line:
                    found.append((c, i))
    return found


def _verdict(lines: list[str], found: list[tuple[str, int]]) -> Optional[str]:
    """«다음 사람에게» 칸(그 칸이 한 번만 있을 때) 안의 판정 값. 없으면 None.

    자리표시가 남은 줄과 두 값을 함께 든 줄(규칙 문장을 옮겨 적은 줄)은 판정이 아니다. 울타리 안 줄도 보지 않는다.
    """
    heads = [i for c, i in found if c == CELLS[3]]
    if len(heads) != 1:
        return None
    nxt = [i for _, i in found if i > heads[0]]
    for _i, line in mdtext.unfenced(lines, heads[0] + 1, min(nxt) if nxt else len(lines)):
        vals = {m.group(1) for m in VERDICT_RE.finditer(line)}
        if len(vals) == 1 and not PLACEHOLDER_RE.search(line):
            return vals.pop()
    return None


def check(doc_text: str, sid: Optional[str] = None, max_lines: int = 80, *, max_chars: Optional[int] = None,
          max_head: Optional[int] = None, require_verdict: bool = False, required_lines: tuple[str, ...] = ()) -> CheckResult:
    """항목(기본 맨 위) 하나의 네 칸을 검사한다.

    Args:
        doc_text: 인수인계 문서.
        sid: 항목 id(없으면 맨 위).
        max_lines: 비지 않은 줄 수 권고 상한(넘으면 경고).
        max_chars: 항목 글자 수 권고 상한(넘으면 경고). None 이면 보지 않는다.
        max_head: 머리 한 줄 글자 수 권고 상한(넘으면 경고). None 이면 보지 않는다.
        require_verdict: 참이면 «다음 사람에게» 칸에 판정 줄(``VERDICT_RE``)이 없을 때 실패.
        required_lines: 항목에 있어야 하는 줄의 정규식. 항목 본문 전체에 ``re.M`` 으로 search 한다(``^`` · ``$`` 는 줄 경계).
            맞는 데가 없으면 실패.
    """
    sec = entry(doc_text, sid)
    lines = mdtext.split_lines(doc_text)[sec.start:sec.end]
    problems: list[str] = []
    warnings: list[str] = []
    found = _cell_heads(lines)
    names = [c for c, _ in found]
    for c in CELLS:
        if names.count(c) == 0:
            problems.append(f"칸 «{c}» 이 없다")
        elif names.count(c) > 1:
            problems.append(f"칸 «{c}» 이 {names.count(c)}번 나온다")
    order = [c for c in names if c in CELLS]
    if not problems and order != list(CELLS):
        problems.append(f"칸 순서가 다르다: {' → '.join(order)}")
    if not problems:
        idx = [i for _, i in found] + [len(lines)]
        for k, c in enumerate(CELLS):
            body = [l for l in lines[idx[k] + 1:idx[k + 1]] if l.strip() and not re.fullmatch(r"\|?[-| :]+\|?", l.strip())]
            body = [l for l in body if not re.fullmatch(r"\|\s*무엇\s*\|.*|\|\s*어디\s*\|.*", l.strip())]
            if not body:
                problems.append(f"칸 «{c}» 이 비었다 — 없으면 «없음» 이라고 적는다")
    for i, line in enumerate(lines):
        if PLACEHOLDER_RE.search(line):
            problems.append(f"자리표시가 남았다(항목 줄 {i + 1}): {line.strip()[:70]}")
    verdict = _verdict(lines, found)
    if require_verdict and verdict is None:
        problems.append("판정 줄이 없다 — «다음 사람에게» 칸에 «독립 검증: 지금 필요» 또는 «독립 검증: 출하 전으로 미룸» 을 이유와 함께 적는다")
    body = "\n".join(lines).rstrip()
    for pat in required_lines:
        if not re.search(pat, body, re.M):
            problems.append(f"있어야 하는 줄이 없다(설정 handover.required_lines): {pat}")
    n = len([l for l in lines if l.strip()])
    if n > max_lines:
        warnings.append(f"항목이 {n}줄이다(권고 {max_lines} — 한 쪽). 넘으면 리포트가 섞인 것이다 — 조사 · 측정은 docs/RPT 로 보낸다")
    if max_chars is not None and len(body) > max_chars:
        warnings.append(f"항목이 {len(body)}자다(권고 {max_chars} — 설정 handover.max_section_chars). 조사 · 측정 · 경위는 CHANGELOG · docs/RPT 로 보낸다")
    if max_head is not None and len(lines[0]) > max_head:
        warnings.append(f"항목 머리가 {len(lines[0])}자다(권고 {max_head} — 설정 handover.max_head_chars). 결과 한 줄만 머리에 둔다")
    unread = unread_heads(doc_text)
    if unread:
        warnings.append(unread_warning(unread))
    return CheckResult(section=sec.id, ok=not problems, problems=tuple(problems), warnings=tuple(warnings), lines=n,
                       chars=len(body), head_chars=len(lines[0]), verdict=verdict)
