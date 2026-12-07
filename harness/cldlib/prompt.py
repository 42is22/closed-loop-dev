# -*- coding: utf-8 -*-
"""Phase 세션 프롬프트 조립 — 머리 + 공통 블록 + Phase 블록 (+ 🔴 · 🟡 면 다중 에이전트 블록).

약속(templates/session-prompts.md):
    - 공통 블록 ```cld-common``` 과 다중 에이전트 블록 ```cld-multi``` 는 문서에 하나씩 있다.
    - Phase 절 ``## <id>. <제목>`` 안에 ``권고 모드: X`` 한 줄 · ```cld-head```(머리 — 선택) · ```cld-body```(본문)가 있다.
      Phase 절은 ```cld-body``` 를 가진 절로 찾는다(틀의 ``## 0. 쓰는 법`` · ``## 1. 공통 블록`` 은 Phase 0 · 1 이 아니다).
    - 기본 셋이 아닌 문서 셋이면 기본 머리 둘째 줄에 셋 안내를 넣는다. 사람이 쓴 머리에 셋 이름이 없으면 알리기만 한다.
    - 머리는 ``header_max_lines`` 줄 안쪽이다(구분선 포함).
    - 🔴 세션만 머리 첫 줄에 울트라코드 낱말을 둔다. 🟢 · 🟡 프롬프트 어디에도 그 낱말이 없어야 한다(낱말이 모드를 켠다).
    - 모드는 ``--mode`` 가 이기고, 없으면 ``권고 모드:`` 줄이다. 문서 머리 첫 줄의 첫 모드 이모지가 그 모드와 다르면
      그 이모지를 바꾸고 첫 줄 끝에 모드 변경 문구를 붙인다(한 프롬프트에 두 모드 지시가 섞이지 않게 · 거부하지 않는다).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional

from . import mdtext

SEP = "=" * 74


class PromptError(ValueError):
    """프롬프트를 만들 수 없다(문서 형식 · 모드 · 길이)."""


@dataclass(frozen=True)
class Built:
    text: str
    mode: str
    head_lines: int
    total_lines: int
    parts: tuple[str, ...]
    notes: tuple[str, ...] = ()       # 조립하며 바꾼 것(예: 머리 첫 줄의 모드) — 명령줄이 알린다


def _default_head(project: str, sid: str, title: str, mode: str, set_name: Optional[str] = None) -> str:
    how = {"🔴": "모든 실질 작업을 워크플로로 돌린다(맨 끝 «다중 에이전트 운용»)",
           "🟡": "구현은 MAX 로 하고, 구현 뒤 검토에서만 워크플로를 한 번 돌린다(맨 끝 «다중 에이전트 운용»)",
           "🟢": "MAX 로 돈다(워크플로 없이)"}[mode]
    docset = (f"   문서 셋 {set_name}: 인수인계는 `cld.py --set {set_name} handover …` 로 다룬다.\n" if set_name else "")
    return (f"{mode} 이번 세션 = {project} · {sid} — {title}. {how}.\n" + docset +
            f"   아래는 공통 블록 → {sid} 블록 순서다. 할 일은 {sid} 블록의 «■ 이번 세션» 절이다.\n")


def _first_mode(line: str) -> Optional[str]:
    """줄에서 처음 나오는 모드 이모지. 없으면 None."""
    hits = [(line.find(m), m) for m in mdtext.MODES if m in line]
    return min(hits)[1] if hits else None


def _retarget_first_line(first: str, old: str, new: str, keyword: str) -> str:
    """머리 첫 줄의 첫 모드 이모지 ``old`` 를 ``new`` 로 바꾸고 모드 변경 문구를 붙인다.

    ``new`` 가 🔴 가 아니면 줄 앞의 울트라코드 낱말(``<낱말> · `` 꼴)을 뗀다. 다른 자리의 낱말은 build 의 검사가 막는다.
    """
    line = first.replace(old, new, 1)
    if new != "🔴":
        line = re.sub(rf"^\s*{re.escape(keyword)}\s*·?\s*", "", line, count=1, flags=re.IGNORECASE)
    return f"{line.rstrip()} (모드 변경: 이번 세션은 {new} 다. 머리의 다른 모드 문구보다 이 표시가 우선한다)"


def build(doc_text: str, sid: str, project: str, mode: Optional[str] = None, header_max_lines: int = 10,
          keyword: str = "ultracode", set_name: Optional[str] = None) -> Built:
    """``doc_text``(세션 프롬프트 문서)에서 ``sid`` Phase 의 프롬프트를 만든다.

    ``set_name`` 은 기본 셋이 아닌 문서 셋의 이름이다(기본 셋이면 None).
    """
    sid = mdtext.norm_id(sid)
    try:
        sec = mdtext.find_section(doc_text, sid, with_block="cld-body")
        common = mdtext.block(doc_text, "cld-common")
        body = mdtext.block(doc_text, "cld-body", sec)
        head = mdtext.optional_block(doc_text, "cld-head", sec)
        declared = mdtext.section_mode(doc_text, sec)
    except mdtext.DocError as e:
        raise PromptError(str(e)) from None
    use = mode or declared
    if use not in mdtext.MODES:
        raise PromptError(f"절 {sid} 에 «권고 모드: 🔴|🟡|🟢» 줄이 없고 --mode 도 없다")
    notes: list[str] = []
    if head is None:
        head = _default_head(project, sid, sec.title, use, set_name)
    else:
        if set_name and set_name not in head:
            notes.append(f"머리(cld-head)에 문서 셋 이름 «{set_name}» 이 없다 — 받는 세션이 `cld.py --set {set_name}` 을 모를 수 있다")
        first, sep, rest = head.partition("\n")
        head_mode = _first_mode(first)
        if head_mode is not None and head_mode != use:
            head = _retarget_first_line(first, head_mode, use, keyword) + sep + rest
            src = "--mode" if mode else "«권고 모드» 줄"
            notes.append(f"머리 첫 줄의 모드 {head_mode} 를 {use} 로 바꿨다({src} 를 따른다)")
    kw = keyword.lower()
    if use == "🔴":
        first, _, rest = head.partition("\n")
        if kw not in first.lower():
            head = f"{keyword} · {first}\n{rest}" if rest else f"{keyword} · {first}\n"
    parts = ["head", "common", sid]
    chunks = [head.rstrip("\n") + "\n\n" + SEP + "\n", common, SEP + "\n", body]
    if use in ("🔴", "🟡"):
        try:
            multi = mdtext.block(doc_text, "cld-multi")
        except mdtext.DocError as e:
            raise PromptError(f"{use} 세션은 다중 에이전트 블록이 필요하다: {e}") from None
        chunks += [SEP + "\n", multi]
        parts.append("multi")
    text = "\n".join(c.rstrip("\n") + "\n" for c in chunks)
    head_lines = len(head.rstrip("\n").split("\n")) + 2       # 머리 + 빈 줄 + 구분선
    if head_lines > header_max_lines:
        raise PromptError(f"머리가 {head_lines}줄이다(상한 {header_max_lines} — 빈 줄 · 구분선 포함). 끝난 단계 · 이력 · 일화를 뺀다")
    if use != "🔴":
        for i, line in enumerate(text.split("\n"), 1):
            if kw in line.lower():
                raise PromptError(f"{use} 프롬프트에 «{keyword}» 낱말이 있다(줄 {i}) — 그 낱말은 🔴 모드를 켠다: {line.strip()[:80]}")
    return Built(text=text, mode=use, head_lines=head_lines, total_lines=len(text.rstrip("\n").split("\n")), parts=tuple(parts),
                 notes=tuple(notes))
