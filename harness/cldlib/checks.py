# -*- coding: utf-8 -*-
"""끝내기 · 출하 do-confirm — ``cld.py check`` · ``cld.py ship check <version>``. 아무것도 고치지 않는다.

항목마다 ✓ · ✗ · ⚠ · ℹ 를 찍는다. ✗ 가 하나라도 있으면 exit 1 이다(``exit_code``).

``check``(디벨롭 세션이 끝낼 때 · 계획 §S4):
    1 인수인계 항목이 ``handover check`` 를 통과하고 HEAD 판의 같은 id 항목과 다르다(T-23 · 판정 줄은 2 가 본다)
    2 «다음 사람에게» 에 판정 줄이 있다
    3 마스터 플랜의 그 Phase 행 상태 칸이 HEAD 판과 다르다  4 CHANGELOG 에 이번 변경이 더한 글이 있다(``[Unreleased]`` ·
      판을 끊었으면 새 판 절도 — 옮긴 글은 세지 않는다 · T-17)
    5 게이트 증거가 지금의 작업 트리의 것이고 전부 PASS 다(``evidence.worktree_problem``). 고른 게이트가 0 개여도 바뀐 파일이 모두
      ``code_paths`` 밖이면 ✓ 다(``_docs_only`` · 사용자 결정 2026-12-20 · T-58)
    6 판정 기준(시험 · 게이트 정의 · 완료 기준)을 건드렸으면 ⚠  7 인수인계 항목 · 이번 변경이 CHANGELOG 에 더한 글(4 와 같은 수)이 크면 ⚠
``ship check``(출하 직전):
    1 판 파일  2 CHANGELOG 의 ``## [<version>]``  3 작업 트리가 깨끗하다  4 장부 마지막 검증 뒤 미검증 코드 커밋이 없다
    5 HEAD 에서 전부 돈 실행 하나, 또는 장부 head 에서 전부 돈 실행(``--base-gates``) + HEAD 에서 ``--changed <장부 head>``
      실행(코드 내용 같음 · S8 T-43) · 전부 PASS  6 태그(없으면 ℹ 와 명령 — 태그는 사용자가 단다)

«HEAD 판» 은 그 문서가 든 git 저장소의 HEAD 다. 저장소 밖 문서(다른 git 저장소)는 그 저장소의 HEAD 와 대 본다.
git 밖 문서이거나 HEAD 에 없는 문서는 대 보지 못했다고 ℹ 로 적는다(✓ 를 내지 않는다).

``check --base <rev>`` 는 이미 커밋한 일을 점검한다(A-03). 1 · 3 · 4 · 6 · 7 이 HEAD 대신 그 커밋의 판과 대 본다(``Base``).
주지 않으면 HEAD 와 대 본다.
"""
from __future__ import annotations

import difflib
import fnmatch
import os
import re
import tomllib
from collections import Counter
from dataclasses import dataclass
from typing import Optional

from . import evidence, gates as gatesmod, handover, ledger, mdtext, tree
from .config import CONFIG_REL, Config
from .status import PhaseRow, phase_rows

OK, FAIL, WARN, INFO = "✓", "✗", "⚠", "ℹ"
UNRELEASED_RE = re.compile(r"^##\s*\[Unreleased\]", re.IGNORECASE)
RELEASE_RE = re.compile(r"^##\s+\[(v?\d[^\]]*)\]")    # 판 절 머리(``## [0.3.0] - 2026-12-07``) — T-17. 숫자로 시작하는 이름만
CRITERIA_TITLE = "완료 기준"      # 마스터 플랜의 완료 기준 절(``_criteria``)
CRITERIA_EXACT_RE = re.compile(r"(?:[\d.]+\s*)?완료\s*기준")   # 번호를 뗀 제목이 «완료 기준» 인 머리(«0.2 완료 기준»)
CRITERIA_MSG = "판정 기준을 건드렸다. 판정 줄을 «지금 필요»로 할지 검토한다"
HYPHEN_STEP_RE = re.compile(r"(?P<token>.+)-C\d+[0-9A-Za-z]*")   # 하이픈 커밋 단계 id(``P1-C1`` · ``P5-C1b``) — T-29
RULE_RE = re.compile(r"(?:-[ \t]*){3,}|(?:\*[ \t]*){3,}|(?:_[ \t]*){3,}")   # 구분선(틀의 ``---`` · ``***`` · ``___``) — 항목 구간 끝에서 뗀다(T-39)


@dataclass(frozen=True)
class Item:
    """점검 한 항목. ``mark`` 는 ✓ · ✗ · ⚠ · ℹ."""

    no: int
    mark: str
    title: str
    detail: str


def exit_code(items: list[Item]) -> int:
    return 1 if any(i.mark == FAIL for i in items) else 0


def render(head: str, items: list[Item]) -> str:
    out = [head]
    out += [f"  {i.no} {i.mark} {i.title}: {i.detail}" for i in items]
    n = {m: sum(i.mark == m for i in items) for m in (FAIL, WARN)}
    out.append(f"결과: ✗ {n[FAIL]} · ⚠ {n[WARN]} — {'통과' if not n[FAIL] else '실패'}(exit {exit_code(items)})")
    return "\n".join(out)


def _text(path: str) -> tuple[Optional[str], str]:
    """(본문, 못 읽은 까닭). 줄 끝은 LF 로, 앞 BOM 은 뗀다."""
    try:
        with open(path, "rb") as f:
            return f.read().decode("utf-8").replace("\r\n", "\n").lstrip("﻿"), ""
    except FileNotFoundError:
        return None, f"없다: {path}"
    except UnicodeDecodeError:
        return None, f"UTF-8 이 아니다: {path}"
    except OSError as e:
        return None, f"읽지 못했다: {path} error={e}"


def _at_head(path: str) -> tuple[Optional[str], str]:
    """(그 문서 저장소의 HEAD 판 본문, 못 읽은 까닭 — «HEAD 판과 대 보지 못했다(<까닭>)»). git 밖 · HEAD 에 없음 · UTF-8 아님이면 본문이 None."""
    try:
        raw = tree.file_at_head(path)
    except tree.TreeError:
        return None, f"HEAD 판과 대 보지 못했다(git 밖 문서: {os.path.basename(path)})"
    if raw is None:
        return None, f"HEAD 판과 대 보지 못했다(HEAD 에 {os.path.basename(path)} 가 없다 — 새 문서 · 추적 안 함)"
    try:
        return raw.decode("utf-8").replace("\r\n", "\n").lstrip("﻿"), ""   # 지금 판(_text)처럼 BOM 을 뗀다
    except UnicodeDecodeError:
        return None, f"HEAD 판과 대 보지 못했다(HEAD 판 {os.path.basename(path)} 가 UTF-8 이 아니다)"


@dataclass(frozen=True)
class Base:
    """``check --base <rev>`` 가 대 보는 판.

    ``ref`` 는 ``<rev>`` 와 HEAD 의 공통 조상이다. ``<rev>`` 가 HEAD 의 조상이면 그 커밋이다. main 처럼 앞서 나간 커밋을 그대로 쓰면
    그쪽이 고친 글이 «이번 변경» 으로 보여, 문서를 하나도 안 고친 세션이 통과한다. 충돌을 푸는 중이면 들어온 쪽(MERGE_HEAD)도 함께 본다.
    """

    rev: str                     # 사용자가 준 글자
    commit: str                  # 그 커밋
    ref: str                     # 대 보는 커밋
    refs: int                    # 공통 조상의 수(둘 이상이면 첫째를 쓴다)
    commits: int                 # ref 뒤 HEAD 까지의 커밋 수
    merges: int                  # 그 가운데 ref 에 없던 글을 들여온 머지 커밋 수
    pending: bool                # 풀고 있는 머지가 ref 에 없던 글을 들여온다
    aside: bool                  # ref 가 HEAD 의 첫 부모 이력에 없다(머지로 들어온 쪽이다). 이때는 첫 부모 쪽의 글이 이번 변경이 된다
    root: str                    # 설정 루트 — 같은 작업 트리의 문서만 ref 와 대 본다

    def covers(self, path: str) -> bool:
        """이 문서를 ``ref`` 와 대 보는가. 다른 저장소나 다른 워크트리의 문서면 거짓이다(그쪽 HEAD 와 대 본다)."""
        return tree.same_worktree(os.path.dirname(os.path.abspath(path)), self.root)


def find_base(cfg: Config, rev: str) -> Base:
    """``--base`` 를 커밋으로 푼다. 커밋이 아니거나 HEAD 와 이력이 이어지지 않으면 TreeError(틀린 값이 «대 보지 못함» 이 되지 않게 먼저 멈춘다)."""
    commit = tree.resolve(cfg.root, rev)
    refs = tree.merge_bases(cfg.root, commit, "HEAD", *tree.merge_heads(cfg.root))
    if not refs:
        raise tree.TreeError(f"--base {rev}({commit[:12]})와 HEAD 의 공통 조상이 없다 — 대 볼 판을 정할 수 없다(얕은 클론이면 이력을 더 받는다)")
    ref = refs[0]
    after = tree.parents_after(cfg.root, ref)
    merges = sum(any(p in after for p in ps[1:]) for ps in after.values())   # ref 에 이미 든 쪽을 들인 머지는 세지 않는다(들어온 쪽이 기준일 때)
    at: Optional[str] = tree.resolve(cfg.root, "HEAD")
    while at in after:
        at = next(iter(after[at]), None)
    pending = any(not tree.is_ancestor(cfg.root, h, ref) for h in tree.merge_heads(cfg.root))
    return Base(rev, commit, ref, len(refs), len(after), merges, pending, at != ref, cfg.root)


def base_lines(cfg: Config, base: Base) -> list[str]:
    """출력 머리에 붙는 줄 — 무엇과 대 보는지 밝힌다."""
    same = base.commit == base.ref
    what = f"{base.rev} = {base.ref[:12]}" if same else (
        f"{base.rev}({base.commit[:12]})는 HEAD 의 조상이 아니다. 갈라진 기점 {base.ref[:12]} 와 대 본다")
    out = [f"  기준: {what} · 그 뒤 커밋 {base.commits}개"]
    if base.refs > 1:
        out.append(f"  ⚠ 공통 조상이 {base.refs}개다 — 첫째만 쓴다")
    if not base.commits:
        out.append("  ℹ HEAD 에 이 기준 뒤의 커밋이 없다 — 아직 커밋하지 않은 변경만 본다")
    if base.merges:
        out.append(f"  ⚠ 그 사이에 머지 커밋이 {base.merges}개 있다 — 들어온 글도 이번 변경으로 센다. 항목마다 이 세션의 글인지 본다")
    if base.aside:                                        # 부모의 순서만으로는 어느 쪽이 이 세션의 브랜치인지 알 수 없다(PR 머지로 빨리 감은 브랜치)
        out.append("  ℹ 기준이 머지로 들어온 쪽이다 — 머지의 첫 부모 쪽 글을 모두 이번 변경으로 센다. 그쪽이 이 세션의 브랜치가 아니면 그 머지 커밋을 기준으로 준다")
    if base.pending:
        out.append("  ⚠ 풀고 있는 머지가 들여온 글도 이번 변경으로 센다 — 항목마다 이 세션의 글인지 본다")
    away = [os.path.basename(p) for p in dict.fromkeys((cfg.handover, cfg.master_plan, cfg.changelog)) if p and not base.covers(cfg.path(p))]
    if away:
        out.append(f"  ℹ 이 작업 트리 밖의 문서는 그쪽 HEAD 와 대 본다: {' · '.join(away)}")
    return out


def _at(path: str, base: Optional[Base]) -> tuple[Optional[str], str, str]:
    """(대 볼 판의 본문, 못 읽은 까닭, 그 판의 이름). 기준이 없으면 HEAD 판이다."""
    if base is None:
        return (*_at_head(path), "HEAD 판")
    if not base.covers(path):
        return (*_at_head(path), "그쪽 HEAD 판")
    name, label = os.path.basename(path), f"기준({base.ref[:12]}) 판"
    raw = tree.file_at_head(path, base.ref)
    if raw is None:
        why = "기준에 {} 가 없다 — 새 문서이거나 이름을 바꿨다" if tree.file_at_head(path) is not None else "기준과 HEAD 어디에도 {} 가 없다 — 추적 안 함"
        return None, f"{label}과 대 보지 못했다({why.format(name)})", label
    try:
        return raw.decode("utf-8").replace("\r\n", "\n").lstrip("\ufeff"), "", label
    except UnicodeDecodeError:
        return None, f"{label}과 대 보지 못했다({name} 가 UTF-8 이 아니다)", label


def _away_hint(path: str, base: Optional[Base]) -> str:
    """기준을 줬는데 다른 저장소의 HEAD 와 같다고 나온 문서의 안내. 커밋한 문서는 그 저장소에서 기준을 알 수 없다."""
    return "" if base is None or base.covers(path) else (
        " · 이 작업 트리 밖의 문서라 그쪽 HEAD 와 대 봤다. 이미 커밋했으면 바뀐 것을 볼 수 없다(그 문서를 커밋하기 전에 돈다)")


def _row(rows: list[PhaseRow], sid: str, hyphen: bool = True) -> Optional[PhaseRow]:
    """Phase 표에서 ``sid`` 행 — 전체 id 로 먼저, 없으면 첫 토큰(커밋 단계 ``P4 C2`` 의 ``P4``), 그래도 없으면
    하이픈 커밋 단계의 앞 토큰(``P1-C1`` 의 ``P1`` · T-29 · ``hyphen``). 정확한 행을 먼저 찾으므로 ``4M-C1`` 행이 있으면 그 행이다."""
    first = sid.split()[0]
    hy = HYPHEN_STEP_RE.fullmatch(first) if hyphen else None
    for want in dict.fromkeys((sid, first, *((hy.group("token"),) if hy else ()))):
        hit = next((r for r in rows if r.phase == want), None)
        if hit:
            return hit
    return None


def _section(text: str, is_head) -> Optional[list[str]]:
    """``is_head(level, title)`` 가 참인 첫 머리 아래 줄(같거나 높은 단계의 다음 머리 앞까지 · 울타리 밖 머리만). 없으면 None."""
    lines = mdtext.split_lines(text)
    heads = [(i, len(m.group(1)), m.group(2)) for i, line in mdtext.unfenced(lines) if (m := mdtext.HEADING_RE.match(line))]
    hit = next(((i, lv) for i, lv, t in heads if is_head(lv, t)), None)
    if hit is None:
        return None
    start, level = hit
    end = next((i for i, lv, _t in heads if i > start and lv <= level), len(lines))
    return lines[start + 1:end]


def unreleased(text: str) -> Optional[list[str]]:
    """CHANGELOG 의 ``## [Unreleased]`` 절 본문 줄. 절이 없으면 None."""
    return _section(text, lambda lv, t: lv == 2 and bool(UNRELEASED_RE.match("## " + t)))


def _release_names(text: str) -> list[str]:
    """CHANGELOG 의 판 절 이름(``## [0.3.0] - …`` 의 ``0.3.0`` · ``[Unreleased]`` 빼고 · 울타리 밖 머리만)."""
    names: list[str] = []
    for _i, line in mdtext.unfenced(mdtext.split_lines(text)):
        m = RELEASE_RE.match(line)
        if m and not UNRELEASED_RE.match(line):
            names.append(m.group(1))
    return names


def _changelog_change(now: str, head: Optional[str]) -> tuple[Optional[list[str]], list[str], list[str], int]:
    """(지금 ``[Unreleased]`` 본문 · HEAD 판보다 늘어난 판 절 이름 · HEAD 판 ``[Unreleased]`` 줄 · 이번 변경이 더한 글자 수).

    판 절이 늘지 않은 보통 변경은 S4 그대로다 — HEAD 판 ``[Unreleased]`` 대비 줄 단위 diff 의 더한 줄.
    판을 끊는 커밋은 ``[Unreleased]`` 의 글을 새 판 절로 옮긴다(T-17). 그때는 ``[Unreleased]`` 와, 이름 수가 바뀐 판 절(새로 생긴 ·
    이름을 바꿔 사라진 · 같은 이름이 는 절)의 글만 줄 다중 집합으로 HEAD 판과 대 본다. 그래서 옮긴 글 · 옮기며 바꾼 순서 ·
    판 절 이름 바꿈은 더한 글이 아니고, 그대로인 옛 판 절(검증 한 줄 · 끝의 링크 정의)의 고침도 세지 않는다
    (사용자 결정 2026-12-07 — check 7 과 같은 뜻). ``head`` 가 None(대 보지 못함)이면 판 절을 가리지 못하므로
    ``[Unreleased]`` 만 보고 HEAD 쪽은 빈 것으로 센다.
    """
    sec = unreleased(now)
    if head is None:
        return sec, [], [], _added_chars([], _solid(sec or []))
    old = _solid(unreleased(head) or [])
    before, after = Counter(_release_names(head)), Counter(_release_names(now))
    new_rel = list((after - before).elements())
    if not new_rel:
        return sec, [], old, _added_chars(old, _solid(sec or []))
    moved = set(new_rel) | set((before - after).elements())     # 이름 수가 바뀐 판 절 — 옮긴 글이 들고 나는 자리
    have = Counter(old + _solid(_changelog_body(head, moved)))
    added = 0
    for line in _solid(sec or []) + _solid(_changelog_body(now, moved)):
        if have[line] > 0:
            have[line] -= 1
        else:
            added += len(line)
    return sec, new_rel, old, added


def _changelog_body(text: str, names: set[str]) -> list[str]:
    """이름이 ``names`` 에 든 판 절(``RELEASE_RE``)의 본문 줄을 모두 잇는다(울타리 밖 머리 기준 · 같은 이름 절도 모두)."""
    lines = mdtext.split_lines(text)
    heads = [(i, len(m.group(1)), line) for i, line in mdtext.unfenced(lines) if (m := mdtext.HEADING_RE.match(line))]
    out: list[str] = []
    for k, (i, level, line) in enumerate(heads):
        rel = RELEASE_RE.match(line)
        if level == 2 and rel and rel.group(1) in names:
            end = next((j for j, lv, _l in heads[k + 1:] if lv <= 2), len(lines))
            out += lines[i + 1:end]
    return out


def _release_section(text: str, name: str) -> Optional[list[str]]:
    """``## [<name>]`` 판 절 본문 줄. 없으면 None."""
    def is_head(level: int, title: str) -> bool:
        m = RELEASE_RE.match("## " + title)
        return level == 2 and m is not None and m.group(1) == name
    return _section(text, is_head)


def _criteria(text: str) -> Optional[list[str]]:
    """마스터 플랜의 완료 기준 절 — 번호를 뗀 제목이 «완료 기준» 인 첫 절(틀: «### 0.2 완료 기준»). 없으면 머리에 «완료 기준» 이
    든 첫 절. «## 0. 목표와 완료 기준» 전체를 잡으면 §0.1 · §0.3 변경에 거짓 ⚠ 가 나고, 가장 깊은 머리를 고르면 아래 단계의
    «완료 기준» 머리에 §0.2 변경을 놓친다(S4 검토 · 재검토)."""
    exact = _section(text, lambda lv, t: bool(CRITERIA_EXACT_RE.fullmatch(t.strip())))
    return exact if exact is not None else _section(text, lambda lv, t: CRITERIA_TITLE in t)


def _solid(lines: list[str]) -> list[str]:
    """빈 줄을 빼고 줄 끝 공백을 뗀 줄 — 빈 줄만 더하거나 지운 것은 바뀐 것이 아니다."""
    return [l.rstrip() for l in lines if l.strip()]


def _added_chars(old: list[str], new: list[str]) -> int:
    """``old`` 에 없던 ``new`` 줄의 글자 수(줄 단위 diff 의 insert · replace 쪽)."""
    sm = difflib.SequenceMatcher(None, old, new, autojunk=False)
    return sum(len(l) for tag, _i1, _i2, j1, j2 in sm.get_opcodes() if tag in ("insert", "replace") for l in new[j1:j2])


def _gate_changes(cfg: Config, base: Optional[Base] = None) -> tuple[list[str], str]:
    """(HEAD 나 ``base`` 대비 바뀐 게이트 «이름(칸 · 칸)» · «+이름» · «-이름», 대 보지 못한 까닭)."""
    path = os.path.join(cfg.root, CONFIG_REL)
    now_t, why = _text(path)
    if now_t is None:
        return [], f"설정을 읽지 못했다({why})"
    head_t, hwhy, _label = _at(path, base)
    if head_t is None:
        return [], hwhy

    def gates(t: str) -> dict[str, dict]:
        out: dict[str, dict] = {}
        try:
            raw = tomllib.loads(t).get("gates", [])
        except tomllib.TOMLDecodeError:
            return {}
        for k, g in enumerate(raw if isinstance(raw, list) else [], 1):
            if isinstance(g, dict):
                name = str(g.get("name") or f"gate{k}")
                out[name if name not in out else f"{name}#{k}"] = g
        return out

    a, b = gates(head_t), gates(now_t)
    ch = [f"+{n}" for n in b if n not in a] + [f"-{n}" for n in a if n not in b]
    for n in (n for n in b if n in a):
        keys = sorted(k for k in set(a[n]) | set(b[n]) if a[n].get(k) != b[n].get(k))
        if keys:
            ch.append(f"{n}({' · '.join(keys)})")
    return ch, ""


def check(cfg: Config, phase: Optional[str], gates_dir: Optional[str], base: Optional[Base] = None) -> tuple[str, list[Item]]:
    """끝내기 점검. ``cfg`` 는 고른 문서 셋을 가리키는 설정이다. ``base`` 를 주면 HEAD 대신 그 판과 대 본다. (항목 id, 항목 목록)을 돌려준다."""
    items: list[Item] = []
    ho_path = cfg.path(cfg.handover)
    ho, why = _text(ho_path)
    res: Optional[handover.CheckResult] = None
    sid = mdtext.norm_id(phase) if phase else None
    # 1 · 2 인수인계 항목과 판정 줄
    if ho is None:
        items.append(Item(1, FAIL, "인수인계 항목", f"인수인계를 읽지 못했다 — {why}"))
    else:
        try:
            sid = handover.entry(ho, sid).id
            res = handover.check(ho, sid, cfg.handover_max_lines, max_chars=cfg.handover_max_chars, max_head=cfg.handover_max_head,
                                 require_verdict=False, required_lines=cfg.handover_required_lines)
            if not res.ok:
                items.append(Item(1, FAIL, "인수인계 항목", f"{sid} · " + " · ".join(res.problems[:3])))
            else:
                same, hwhy = _entry_unchanged(ho_path, ho, sid, base)
                if same:
                    unread = handover.unread_heads(ho)     # 새 항목 머리를 못 읽는 꼴로 썼으면 원인부터 보인다
                    items.append(Item(1, FAIL, "인수인계 항목", f"{sid} · {_at(ho_path, base)[2]}과 같다 — 이번 세션의 항목이 아니다. "
                                      "`handover new --phase <id> --title <제목>` 으로 이 단계의 항목을 넣거나, 같은 단계를 다시 했으면 그 항목을 고친다"
                                      + (f" · {handover.unread_warning(unread)}" if unread else "") + _away_hint(ho_path, base)))
                elif same is None:
                    items.append(Item(1, INFO, "인수인계 항목", f"{sid} · 네 칸 OK — {hwhy}"))
                else:
                    items.append(Item(1, OK, "인수인계 항목", f"{sid} · 네 칸 OK"))
        except handover.HandoverError as e:
            items.append(Item(1, FAIL, "인수인계 항목", str(e)))
    if res is None:
        items.append(Item(2, FAIL, "판정 줄", "인수인계 항목을 읽지 못했다"))
    elif res.verdict:
        items.append(Item(2, OK, "판정 줄", f"독립 검증: {res.verdict}"))
    else:
        items.append(Item(2, FAIL, "판정 줄", "«다음 사람에게» 칸에 «독립 검증: 지금 필요» 또는 «독립 검증: 출하 전으로 미룸» 이 없다"))
    items.append(_plan_row(cfg, sid, base))
    items.append(_changelog(cfg, base))
    items.append(_gates(cfg, gates_dir, base))
    items.append(_criteria_item(cfg, base))
    items.append(_size(cfg, res, base))
    return sid or "?", items


def _entry_unchanged(path: str, now: str, sid: str, base: Optional[Base] = None) -> tuple[Optional[bool], str]:
    """(지금 항목 ``sid`` 가 HEAD 판(``base`` 를 주면 그 판)의 같은 id 항목과 같은가, 대 보지 못한 까닭) — T-23.

    두 판의 구간에 같은 규칙(``_entry_body``)을 건다(T-39). 빈 줄 · 줄 끝 공백 · 구간 끝 구분선만 다르면 같다. HEAD 판에 그 id
    절이 없으면(새 항목) 같지 않다. HEAD 판에서 항목으로 읽지 못하면(표식이 없다 · 그 절이 표식 위에 있다) 표식과 상관없이 같은
    id 절 모두와 대 본다. HEAD 판과 대 보지 못하면(git 밖 문서 · HEAD 에 없는 문서) None 이다.
    """
    head, why, _label = _at(path, base)
    if head is None:
        return None, why
    try:
        olds = [handover.entry(head, sid)]
    except handover.HandoverError:
        olds = [s for s in mdtext.sections(head) if s.id == sid]     # 틀의 앞 절(`## 1.`)과 겹쳐도 같은 것이 하나라도 있으면 같다
    mine = _entry_body(mdtext.split_lines(now), handover.entry(now, sid))
    lines = mdtext.split_lines(head)
    return any(_entry_body(lines, s) == mine for s in olds), ""


def _entry_body(lines: list[str], sec: mdtext.Section) -> list[str]:
    """``check`` 1 이 대 보는 항목 구간 — 문서의 표식 줄이 구간 안에 있으면 그 앞에서 자르고(``_solid``) 끝의 구분선을 뗀다.

    문서의 표식 줄은 ``handover`` 가 항목을 찾는 줄(첫 표식 줄)이다. 지금 판과 HEAD 판에 같은 규칙을 건다(T-39). 표식 뒤의 항목에는
    그 줄이 들 수 없으므로 정상 경로는 자르지 않는다. 항목 안의 다른 표식 줄(인용)은 본문이다. 한쪽만 자르면 인용한 표식이 든
    항목(꼴 ㉮)과 HEAD 의 «항목 · 표식 · ---» 에서 표식 줄만 항목 위로 옮긴 문서(꼴 ㉯)에서 안 고친 항목이 «다르다» 로 공허 통과한다.
    """
    mark = next((i for i, l in enumerate(lines) if l.strip() == handover.MARKER), -1)
    body = _solid(lines[sec.start:mark if sec.start < mark < sec.end else sec.end])
    while body and RULE_RE.fullmatch(body[-1].strip()):
        body.pop()
    return body


def _plan_row(cfg: Config, sid: Optional[str], base: Optional[Base] = None) -> Item:
    t = "계획 행"
    if not sid:
        return Item(3, FAIL, t, "Phase 를 모른다 — 인수인계 항목이 없으면 --phase 를 준다")
    path = cfg.path(cfg.master_plan)
    now, why = _text(path)
    if now is None:
        return Item(3, FAIL, t, f"마스터 플랜을 읽지 못했다 — {why}")
    row = _row(phase_rows(now, cfg.plan_state_column, cfg.plan_done_regex), sid)
    if row is None:
        return Item(3, FAIL, t, f"Phase 표(«Phase · {cfg.plan_state_column}» 열)에 {sid} 행이 없다")
    head, hwhy, label = _at(path, base)
    if head is None:
        return Item(3, INFO, t, f"{row.phase} 상태 «{row.state[:60]}» — {hwhy}")
    # HEAD 판에서는 지금 판이 찾은 행의 id 로 찾는다 — 하이픈 폴백은 지금 판이 그 폴백으로 찾았을 때만(새 정확한 행 ``P1-C2`` 를 HEAD 의 ``P1`` 과 대 보지 않는다)
    via_hyphen = row.phase not in (sid, sid.split()[0])
    old = _row(phase_rows(head, cfg.plan_state_column, cfg.plan_done_regex), row.phase if via_hyphen else sid, hyphen=False)
    if old is None:
        return Item(3, OK, t, f"{row.phase} 새 행 · 상태 «{row.state[:60]}»")
    if old.state == row.state:
        return Item(3, FAIL, t, f"{row.phase} 상태 칸이 {label}과 같다: «{row.state[:60]}» — 이 Phase 행의 상태를 고친다{_away_hint(path, base)}")
    return Item(3, OK, t, f"{row.phase} «{old.state[:40]}» → «{row.state[:60]}»")


def _changelog(cfg: Config, base: Optional[Base] = None) -> Item:
    t = "CHANGELOG"
    path = cfg.path(cfg.changelog)
    now, why = _text(path)
    if now is None:
        return Item(4, FAIL, t, f"CHANGELOG 를 읽지 못했다 — {why}")
    head, hwhy, label = _at(path, base)
    sec, new_rel, old, added = _changelog_change(now, head)
    if sec is None and not new_rel:
        return Item(4, FAIL, t, "## [Unreleased] 절이 없다 — 이 변경을 그 절에 적는다")
    if head is None:
        return Item(4, INFO, t, f"[Unreleased] {sum(1 for l in sec or [] if l.strip())}줄 — {hwhy}")
    where = "[Unreleased]" + "".join(f" · 새 판 절 [{n}]" for n in new_rel)
    if added == 0:
        if new_rel and not any(_solid(_release_section(now, n) or []) for n in new_rel):
            what = f"{where} 이 비었다"
        elif new_rel:
            what = f"{where} 에 {label}에 없던 글이 없다(판 절로 옮기기만 했거나 이름만 바꿨다)"
        else:
            what = "[Unreleased] 가 " + (f"{label}과 같다" if old == _solid(sec or []) else f"{label}에 없던 글이 없다(지우기만 했다)")
        return Item(4, FAIL, t, f"{what} — 이 변경(무엇 · 왜 · 운용 영향 · 롤백 · 게이트)을 적는다{_away_hint(path, base)}")
    moved = f" · {label}에서 옮긴 글은 세지 않았다" if new_rel else ""
    return Item(4, OK, t, f"{where} 에 더한 글 {added}자{moved}")


def _loose(spec: tuple[str, ...]) -> tuple[str, ...]:
    """pathspec 을 넓게 읽은 것 — 대소문자를 가리지 않고 ``**/`` 가 빈 폴더에도 맞는다. 매직(``:``)이 붙은 항목은 그대로 둔다."""
    wide = lambda p: (p,) if p.startswith(":") else (p, ":(icase)" + p.replace(os.sep, "/"), ":(glob,icase)" + p.replace(os.sep, "/"))
    return tuple(x for p in spec for x in wide(p))


def _docs_only(cfg: Config, s: evidence.Summary, base: str, given: bool) -> tuple[Optional[str], str]:
    """(고른 게이트 0 개인 ``--changed`` 실행을 끝내기 증거로 받지 못하는 까닭, 받을 때 보일 글) — T-58.

    바뀐 파일이 모두 ``code_paths`` 밖이어야 한다(사용자 결정 2026-12-20). 근거는 그 실행의 summary 다. 부르는 쪽이 HEAD 와 작업 트리
    지문이 지금과 같음을 먼저 본다. 그래서 코드가 섞였는지는 지금의 작업 트리에서 git 으로 세도 그 실행과 같은 답이다.
    설정 파일이 바뀌었으면 받지 않는다. 무엇이 코드이고 게이트인지를 정하는 파일이라 이 판정의 근거가 함께 바뀐다.

    ``given`` 은 ``base`` 를 ``--base`` 로 받았는가다. 아니면 HEAD 뒤만 본 것이므로 그 사실을 글에 적는다.
    """
    why = evidence.base_problem(s, base)
    if why:
        return why, ""
    if s.changed_files is None:
        return "바뀐 파일 목록(changed_files)이 없는 증거다 — 이 하네스로 다시 돈다", ""
    if not s.changed_files:
        return f"기점 {base[:12]} 대비 바뀐 파일이 없다", ""
    if not cfg.code_paths:
        return "[hooks] code_paths 가 비어 문서만 바꿨는지 가릴 수 없다", ""
    if CONFIG_REL.replace(os.sep, "/") in s.changed_files:
        return f"{CONFIG_REL} 이 바뀌었다(코드 · 게이트를 정하는 파일이다)", ""
    spec = ledger.code_pathspec(cfg)
    try:
        code, near = tree.changed_in(cfg.root, base, spec), tree.changed_in(cfg.root, base, _loose(spec))
        missing = [p for p in cfg.code_paths if not tree.tracked_match(cfg.root, p)]
        untracked = tree.file_at_head(os.path.join(cfg.root, CONFIG_REL), base) is None
    except tree.TreeError as e:
        return f"[hooks] code_paths 로 문서만 바꿨는지 가릴 수 없다({e})", ""
    if code:
        return f"바뀐 파일에 코드가 섞였다({len(code)}개: {' · '.join(code[:3])})", ""
    if near:
        return f"code_paths 와 대소문자나 `**` 만 다르게 맞는 파일이 바뀌었다({len(near)}개: {' · '.join(near[:3])}) — 코드인지 가릴 수 없다", ""
    if missing:                                           # 철자가 틀린 경로면 코드를 문서로 본다
        return f"[hooks] code_paths 의 {missing} 에 맞는 추적 파일이 없어 문서만 바꿨는지 가릴 수 없다", ""
    if gatesmod.select(cfg, changed=list(s.changed_files), base=base).run:
        return "지금 설정의 watches 로는 고를 게이트가 있다", ""
    names = sorted(s.changed_files, key=lambda p: (p.lower().endswith(".md"), p))      # 문서가 아닌 이름을 먼저 — code_paths 가 좁은지 보인다
    shown = " · ".join(names[:3]) + (f" 외 {len(names) - 3}" if len(names) > 3 else "")
    notes = ("" if given else " · HEAD 뒤의 변경만 봤다(이 세션이 이미 커밋한 코드가 있으면 `check --base <시작 커밋>`)") + (
        f" · {CONFIG_REL} 은 추적하지 않아 바뀌었는지 보지 못했다" if untracked else "")
    return None, f"돈 게이트 없음({s.selected_by}) — 바뀐 파일 {len(names)}개가 모두 code_paths 밖이다: {shown}{notes}"


def _gates(cfg: Config, gates_dir: Optional[str], base: Optional[Base] = None) -> Item:
    t = "게이트 증거"
    if not gates_dir:
        return Item(5, FAIL, t, f"게이트 증거 없음 — `gates run --changed {base.ref[:12] if base else 'HEAD'} --out <폴더>`를 "
                     "마지막으로 돈 뒤 `check --gates <폴더>`")
    try:
        s = evidence.load(gates_dir)
    except evidence.EvidenceError as e:
        return Item(5, FAIL, t, str(e))
    now, digest = tree.repo_state(cfg.root), gatesmod.definition_digest(cfg.gates)
    why = evidence.worktree_problem(s, now, cfg.root, digest)
    what = f"{s.tally} PASS"
    if why and s.empty_changed:                           # 0 개 — 나머지 조건을 모두 지나고 문서만 바꿨으면 받는다(T-58)
        more = evidence.worktree_problem(s, now, cfg.root, digest, allow_empty=True)
        if more is None:
            more, what = _docs_only(cfg, s, base.ref if base else str(now.head), base is not None)
        why = None if more is None else f"{why}. {more} — 문서만 바꾼 실행이 아니면 --changed 없이 다시 돈다"
    elif why is None and base:
        why = evidence.base_problem(s, base.ref)
    if why:
        return Item(5, FAIL, t, why)
    skip = f" · 건너뜀 {s.skipped}" if s.skipped else ""
    return Item(5, OK, t, f"{what}{skip} · HEAD {str(s.head)[:12]} · 작업 트리 지문 같음{evidence.where(s, cfg.root)}")


def _criteria_item(cfg: Config, base: Optional[Base] = None) -> Item:
    """판정 기준 변경. 대 본 것만 «변경 없음» 에 적는다. 대 보지 못한 것이 있으면 ✓ 가 아니라 ℹ 다."""
    t = "판정 기준 변경"
    hits: list[str] = []
    seen: list[str] = []
    notes: list[str] = []
    try:
        changed = tree.changed_paths(cfg.root, base.ref) if base else tree.worktree_changes(cfg.root)
        hits += [f for f in changed if any(fnmatch.fnmatch(f, p) for p in cfg.criteria_paths)]
        seen.append("criteria_paths")
    except tree.TreeError as e:
        notes.append(f"바뀐 파일을 git 으로 읽지 못했다({e})")
    gch, gwhy = _gate_changes(cfg, base)
    if gch:
        hits.append("게이트 " + " · ".join(gch))
    elif gwhy:
        notes.append(f"[[gates]] 는 {gwhy}")
    else:
        seen.append("[[gates]]")
    path = cfg.path(cfg.master_plan)
    now, _ = _text(path)
    crit = _criteria(now) if now is not None else None
    if crit is None:
        notes.append("마스터 플랜에 «완료 기준» 머리의 절이 없다")
    else:
        head, hwhy, _label = _at(path, base)
        if head is None:
            notes.append(f"«완료 기준» 절은 {hwhy}")
        elif _solid(_criteria(head) or []) != _solid(crit):
            hits.append("마스터 플랜 «완료 기준» 절")
        else:
            seen.append("완료 기준 절")
    tail = f" (ℹ {' · '.join(notes)})" if notes else ""
    if hits:
        shown = " · ".join(hits[:8]) + (f" 외 {len(hits) - 8}" if len(hits) > 8 else "")
        return Item(6, WARN, t, f"{CRITERIA_MSG}: {shown}{tail}")
    if notes:
        return Item(6, INFO, t, f"대 본 것({' · '.join(seen) or '없음'})은 변경 없음 — " + " · ".join(notes))
    return Item(6, OK, t, f"변경 없음({' · '.join(seen)})")


def _size(cfg: Config, res: Optional[handover.CheckResult], base: Optional[Base] = None) -> Item:
    t = "크기"
    over: list[str] = []
    have: list[str] = []
    if res is not None:
        have.append(f"인수인계 {res.lines}줄 · {res.chars}자")
        if res.lines > cfg.handover_max_lines:
            over.append(f"인수인계 {res.lines}줄 > {cfg.handover_max_lines}")
        if res.chars > cfg.handover_max_chars:
            over.append(f"인수인계 {res.chars}자 > {cfg.handover_max_chars}")
        if res.head_chars > cfg.handover_max_head:
            over.append(f"인수인계 머리 {res.head_chars}자 > {cfg.handover_max_head}")
    path = cfg.path(cfg.changelog)
    now, _ = _text(path)
    if now is not None:
        head = _at(path, base)[0]
        sec, new_rel, _old, added = _changelog_change(now, head)      # 판 커밋이면 새 판 절에 더한 글도(T-17 · 4 와 같은 수)
        if sec is not None or new_rel:
            have.append(f"CHANGELOG +{added}자")
            if added > cfg.handover_max_chars:      # 사용자 결정 2026-12-07 — 이번 변경이 더한 글 · 인수인계와 같은 상한
                over.append(f"CHANGELOG [Unreleased] 에 더한 글 {added}자 > {cfg.handover_max_chars}")
    if over:
        return Item(7, WARN, t, " · ".join(over) + " — 조사 · 측정 · 경위는 docs/RPT 로 보낸다")
    return Item(7, OK, t, " · ".join(have) or "잴 것이 없다")


def ship_check(cfg: Config, version: str, gates_dir: Optional[str], base_gates_dir: Optional[str] = None) -> list[Item]:
    """출하 점검(아무것도 고치지 않는다 · 태그는 사용자가 단다).

    Args:
        gates_dir: HEAD 에서 돈 ``gates run --out`` 폴더(전부 돈 실행, 또는 ``--changed <장부 head>`` 실행).
        base_gates_dir: 장부 마지막 head 에서 전부 돈 폴더(``--base-gates`` · 짝 증거 · S8).
    """
    items: list[Item] = []
    version = version[1:] if re.fullmatch(r"v\d.*", version) else version   # T-24 ③ — 인자의 앞 v 는 뗀다(1 · 2 · 6)
    vf = cfg.path(cfg.ship_version_file)
    v, why = _text(vf)                                    # _text 가 BOM 을 뗀다(PowerShell 의 UTF-8 BOM)
    if v is None and why.startswith("없다"):
        items.append(Item(1, INFO, "판 파일", f"{cfg.ship_version_file} — {why}"))
    elif v is None:                                       # 있는데 못 읽으면(UTF-16 등) 판을 대 보지 못한 것이다 — 넘기지 않는다
        items.append(Item(1, FAIL, "판 파일", f"{why} — 판 파일은 UTF-8 로 쓴다"))
    elif v.strip() in (version, f"v{version}"):           # 판 파일의 앞 v 도 받는다(T-24 ③ · 옛 «v» 판 파일)
        items.append(Item(1, OK, "판 파일", f"{cfg.ship_version_file} = {v.strip()}"))   # 문구는 맞은 글 그대로(S12 검토)
    else:
        items.append(Item(1, FAIL, "판 파일", f"{cfg.ship_version_file} 는 «{v.strip()[:40]}» 다(기대 {version})"))
    cl, why = _text(cfg.path(cfg.changelog))
    if cl is None:
        items.append(Item(2, FAIL, "CHANGELOG", why))
    else:
        hit = next((m.group(1) for _i, l in mdtext.unfenced(mdtext.split_lines(cl))
                    for m in [re.match(rf"^##\s*\[(v?{re.escape(version)})\]", l)] if m), None)
        items.append(Item(2, OK if hit else FAIL, "CHANGELOG", f"## [{hit or version}] 절이 {'있다' if hit else '없다'}"))
        rest = [l for l in unreleased(cl) or [] if l.strip()]
        if rest:
            items.append(Item(2, INFO, "CHANGELOG", f"[Unreleased] 가 비지 않았다({len(rest)}줄) — 출하할 판의 절로 옮겼는지 본다"))
    state = tree.repo_state(cfg.root)
    if state.head is None:
        items.append(Item(3, FAIL, "작업 트리", "git 저장소 · 커밋이 아니다"))
    elif state.dirty is None:
        items.append(Item(3, FAIL, "작업 트리", f"깨끗한지 읽지 못했다 — {state.error}"))
    elif state.dirty:
        try:
            shown = " · ".join(tree.worktree_changes(cfg.root)[:5])
        except tree.TreeError:
            shown = ""
        items.append(Item(3, FAIL, "작업 트리", f"깨끗하지 않다 — {shown or '설정 루트 밖 변경'}"))
    else:
        items.append(Item(3, OK, "작업 트리", "깨끗하다"))
    items += _verified(cfg, state.head)
    items += _ship_gates(cfg, gates_dir, base_gates_dir, state.head)
    items.append(_tag(cfg, version, state.head))
    return items


def _verified(cfg: Config, head: Optional[str]) -> list[Item]:
    """장부 마지막 검증 뒤 미검증 코드 커밋. 판정은 코드 pathspec 의 내용이다(``ledger.since``) —
    검증한 head 와 HEAD 의 코드 내용이 같으면 그 사이 커밋 · squash · rebase 와 무관하게 검증된 코드다."""
    t = "검증"
    try:
        raw, text = ledger.read(cfg)
        if raw is None:
            return [Item(4, INFO, t, f"검증 장부가 없다({cfg.ledger}) — 출하 직전 독립 검증 뒤 `verify record` 가 만든다. 미검증 커밋을 대 보지 못했다")]
        rs = ledger.rows(text)
    except ledger.LedgerError as e:
        return [Item(4, FAIL, t, str(e))]
    if not rs:
        return [Item(4, FAIL, t, f"검증 장부에 줄이 없다({cfg.ledger})")]
    if head is None:
        return [Item(4, FAIL, t, "HEAD 를 읽지 못했다")]
    last = rs[-1]
    try:
        s = ledger.since(cfg, last)
        behind = not s.descendant and tree.is_ancestor(cfg.root, s.now, s.head)
    except tree.TreeError as e:
        return [Item(4, FAIL, t, f"{last.id} 의 head «{last.head}» 를 쓰지 못했다 — {e}")]
    basis = "code_paths" if cfg.code_paths else "code_paths 가 비어 장부 밖 전부"
    warn = [Item(4, WARN, t, ledger.missing_note(s.missing))] if s.missing else []   # T-25 ① 일부 항목 불일치
    where = f"{last.id}({last.date} · ..{last.head})"
    if s.same_code:
        if s.head == s.now:
            return [Item(4, OK, t, f"{where} 이 HEAD 를 검증했다")] + warn
        if s.descendant:
            return [Item(4, OK, t, f"{where} 뒤 커밋 {len(s.commits)}개 — 코드({basis}) 내용이 검증한 head 와 같다")] + warn
        return [Item(4, OK, t, f"HEAD 는 {where} 의 자손이 아니지만(squash · rebase) 코드({basis}) 내용이 같다")] + warn
    if not s.descendant:
        why = "HEAD 가 검증한 head 보다 앞 커밋이다" if behind else "HEAD 가 검증한 head 의 자손이 아니다"
        return [Item(4, FAIL, t, f"{why}({where}) — 코드({basis}) 내용이 다르다")] + warn
    shown = " · ".join(tree.subject(cfg.root, c)[:60] for c in s.code[:5]) or "(경로 기록상 없음 — 병합 커밋을 본다)"
    return [Item(4, FAIL, t, f"미검증 코드 커밋 {len(s.code)}개({last.id} 뒤 · {basis}): {shown}")] + warn


def _ship_gates(cfg: Config, gates_dir: Optional[str], base_dir: Optional[str], head: Optional[str]) -> list[Item]:
    """5 게이트 증거. HEAD 에서 전부 돈 실행 하나(지금 흐름)이거나, ``--base-gates`` 와 함께 준 짝 증거다(S8 T-43 ⑥).

    HEAD 의 실행이 전부 돈 실행이면 짝을 보지 않는다(``--base-gates`` 를 줬으면 ℹ). 아니면 ``--base-gates`` 가 있어야 짝으로 본다.
    """
    t = "게이트 증거"
    if not gates_dir:
        return [Item(5, FAIL, t, "게이트 증거 없음 — HEAD 에서 전부 돈 `gates run --out <폴더>` 뒤 `ship check <판> --gates <폴더>`"
                     "(또는 HEAD 에서 `gates run --changed <장부 head>` 로 돈 폴더를 --gates, 장부 head 에서 전부 돈 폴더를 --base-gates 로)")]
    if head is None:
        return [Item(5, FAIL, t, "HEAD 를 읽지 못했다")]
    try:
        s = evidence.load(gates_dir)
    except evidence.EvidenceError as e:
        return [Item(5, FAIL, t, str(e))]
    digest = gatesmod.definition_digest(cfg.gates)
    if s.selected_by == "all" or not base_dir:
        why = evidence.commit_problem(s, head, need_all=True, root=cfg.root, digest=digest)
        if why and base_dir and (s.tree or s.head) != head:   # 전부 돈 실행이 HEAD 밖 커밋을 시험했다 — 두 폴더를 바꿔 줬을 수 있다
            why += " — --gates 는 HEAD 의 실행이다(--base-gates 와 바꿔 주지 않았는지 본다)"
        elif why and s.finished and not s.gates and s.selected_by.startswith("changed:"):   # 0 개 사유는 짝 안내가 없다
            why += " — --changed 실행은 장부 head 에서 전부 돈 폴더를 --base-gates 로 함께 줄 때만 짝으로 받는다"
        if why:
            return [Item(5, FAIL, t, why)]
        out = [Item(5, OK, t, f"{s.tally} PASS · {head[:12]}{evidence.where(s, cfg.root)}")] + _digest_notes(cfg, (s,))
        if base_dir:
            out.append(Item(5, INFO, t, "--base-gates 는 보지 않았다 — --gates 가 HEAD 에서 전부 돈 실행이다"))
        return out
    try:
        raw, text = ledger.read(cfg)
        rs = ledger.rows(text) if raw is not None and text.strip() else []
    except ledger.LedgerError as e:
        return [Item(5, FAIL, t, f"짝 증거의 장부 head 를 읽지 못했다 — {e}")]
    if not rs:
        what = "검증 장부가 없다" if raw is None else "검증 장부에 줄이 없다"
        return [Item(5, FAIL, t, f"{what}({cfg.ledger}) — 짝 증거(--base-gates)는 장부 마지막 head 에서 전부 돈 실행이다")]
    last = rs[-1]
    try:
        since = ledger.since(cfg, last)
    except tree.TreeError as e:
        return [Item(5, FAIL, t, f"{last.id} 의 head «{last.head}» 를 쓰지 못했다 — {e}")]
    why = evidence.pair_head_problem(s, since.head, head, since.same_code, cfg.root, digest)   # 장부 head 의 긴 실행보다 먼저
    if why:
        return [Item(5, FAIL, t, why)]
    try:
        base = evidence.load(base_dir)
    except evidence.EvidenceError as e:
        return [Item(5, FAIL, t, f"--base-gates: {e}")]
    why = evidence.pair_base_problem(base, since.head, cfg.root, digest)
    if why:
        return [Item(5, FAIL, t, why)]
    skip = f" · 건너뜀 {s.skipped}" if s.skipped else ""
    return [Item(5, OK, t, f"짝 — {last.id} head {since.head[:12]} {base.tally} PASS + HEAD {head[:12]} {s.tally}{skip} · "
                           f"코드 내용 같음 · 장부 head 쪽{evidence.where(base, cfg.root)[2:]} · HEAD 쪽{evidence.where(s, cfg.root)[2:]}")] + _digest_notes(cfg, (base, s))


def _digest_notes(cfg: Config, runs: tuple[evidence.Summary, ...]) -> list[Item]:
    """5 의 ℹ — 지문이 없는 옛 증거 · 추적하지 않는 설정(check 6 의 «대 보지 못했다» 와 같은 판정 · T-25 ③)."""
    t = "게이트 증거"
    out = [Item(5, INFO, t, f"게이트 정의 지문이 없는 증거다({r.path}) — 0.4.1 앞 하네스다. 정의를 지금 설정과 대 보지 못했다")
           for r in runs if r.gates_digest is None]
    _t, why = _at_head(os.path.join(cfg.root, CONFIG_REL))
    if why:
        out.append(Item(5, INFO, t, f"게이트 정의는 지금 작업 트리의 설정과만 대 봤다 — 설정이 커밋에 묶이지 않는다: {why}"))
    return out


def _tag(cfg: Config, version: str, head: Optional[str]) -> Item:
    t = "태그"
    tag = f"v{version}"
    at = tree.tag_commit(cfg.root, tag)
    if at is None:
        return Item(6, INFO, t, f"{tag} 가 없다 — 사용자가 단다: git tag -a {tag} -m \"<한 줄 요약>\"")
    if head is not None and at != head:
        return Item(6, WARN, t, f"{tag} 가 HEAD 가 아니라 {at[:12]} 를 가리킨다")
    return Item(6, OK, t, f"{tag} = HEAD")
