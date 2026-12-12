# -*- coding: utf-8 -*-
"""검증 장부 — 독립 검증 한 번을 Markdown 표 한 줄로 남긴다.

장부는 저장소에 하나다(설정 ``[verify] ledger`` · 기본 ``docs/cld-verify-ledger.md``). 문서 셋과 무관하다 —
검증 범위는 커밋이고 커밋은 셋을 가리지 않는다. 표의 머리는 ``HEADER`` 다(«Phase» · «상태» 를 함께 쓰지 않는다 —
하네스가 Phase 표로 읽지 않게). 줄은 ``cld.py verify record`` 가 표 끝에 붙인다. 손으로 적은 줄(도입 전 마지막
검증)도 읽는다. 범위 칸은 ``<base>..<head>`` 다. 마지막 줄의 head 가 «검증된 마지막 커밋» 이다
(``verify scope`` 의 기본 base · ``ship check`` 4 · ``status``). 그 head 는 커밋 해시나 태그여야 한다 —
HEAD · 브랜치는 움직이므로 «검증 뒤 커밋 0» 이 된다(``since`` 가 거부한다).
장부 파일이 없는 옛 저장소에서 ``status`` · ``ship check`` 는 ℹ 안내만 낸다. ``verify scope`` 는 base 를 달라고 멈춘다(exit 2).
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from typing import Optional

from . import mdtext, tree
from .config import Config

HEADER = ("ID", "날짜", "범위", "게이트", "🔴", "🟡", "⚪", "관점", "이월", "증거")
DOC_TEMPLATE = """# 검증 장부

- 독립 검증 한 번이 한 줄이다. 줄은 `cld.py verify record` 가 표 끝에 붙인다. 도입 전 마지막 검증은 손으로 적어도 된다.
- 범위는 `<base>..<head>` 다. 마지막 줄의 head 가 다음 검증의 기점(`verify scope` 의 기본 base)이고, `ship check` 가 보는 «검증된 마지막 커밋» 이다.

| ID | 날짜 | 범위 | 게이트 | 🔴 | 🟡 | ⚪ | 관점 | 이월 | 증거 |
|---|---|---|---|---|---|---|---|---|---|
"""
ID_RE = re.compile(r"V-(\d+)")
RANGE_RE = re.compile(r"([^\s`]*)\.\.([^\s`]+)")


class LedgerError(ValueError):
    """장부 형식이 약속과 다르다."""


@dataclass(frozen=True)
class Row:
    """장부 한 줄. ``base`` · ``head`` 는 범위 칸에 적힌 rev(짧은 해시 · 태그)다."""

    id: str
    date: str
    base: str
    head: str
    line: int          # 문서의 줄 번호(0 기준)


def _cells(line: str) -> list[str]:
    """표 줄의 칸. ``\\|`` 는 칸 경계가 아니라 글자다(``_cell`` 이 그렇게 쓴다)."""
    body = line.strip()
    body = body[1:] if body.startswith("|") else body
    body = body[:-1] if body.endswith("|") and not body.endswith("\\|") else body
    return [c.strip().replace("\\|", "|") for c in re.split(r"(?<!\\)\|", body)]


def _table(lines: list[str]) -> tuple[int, int, list[str]]:
    """(머리 줄 번호, 표 끝 줄 번호(마지막 행 다음), 머리 칸). 머리에 «ID» 와 «범위» 가 있는 첫 표. 없으면 LedgerError."""
    for i, line in mdtext.unfenced(lines):
        if not line.lstrip().startswith("|") or i + 1 >= len(lines):
            continue
        head = _cells(line)
        if "ID" in head and "범위" in head and re.fullmatch(r"\|?[-| :]+\|?", lines[i + 1].strip()):
            end = i + 2
            while end < len(lines) and lines[end].lstrip().startswith("|"):
                end += 1
            return i, end, head
    raise LedgerError(f"장부에 «{' | '.join(HEADER)}» 머리의 표가 없다")


def rows(text: str) -> list[Row]:
    """장부의 줄(위에서 아래 — 마지막이 최신). 범위 칸을 읽지 못하는 줄이 있으면 LedgerError(줄 번호 · 내용)."""
    lines = mdtext.split_lines(text)
    h, end, head = _table(lines)
    iid, idate, irange = head.index("ID"), (head.index("날짜") if "날짜" in head else None), head.index("범위")
    out: list[Row] = []
    for k in range(h + 2, end):
        c = _cells(lines[k])
        c += [""] * (len(head) - len(c))
        m = RANGE_RE.search(c[irange])
        if not m:
            raise LedgerError(f"장부 줄 {k + 1} 의 범위 칸을 읽지 못했다(<base>..<head> 여야 한다): {lines[k].strip()[:120]}")
        out.append(Row(id=c[iid], date=c[idate] if idate is not None else "", base=m.group(1), head=m.group(2), line=k))
    return out


def next_id(rs: list[Row]) -> str:
    """다음 ID(``V-NN``) — 있는 ``V-<수>`` 가운데 가장 큰 수 + 1."""
    nums = [int(m.group(1)) for r in rs if (m := ID_RE.fullmatch(r.id))]
    return f"V-{max(nums, default=0) + 1:02d}"


def _cell(v: str) -> str:
    """표 칸 글 — 줄바꿈은 거부하고 ``|`` 는 이스케이프한다."""
    if "\n" in v or "\r" in v:
        raise LedgerError(f"장부 칸에 줄바꿈을 넣을 수 없다: {v!r}")
    return v.replace("|", "\\|").strip() or "없음"


def append(text: str, cells: tuple[str, ...]) -> str:
    """표 끝에 줄을 붙인 문서 텍스트(줄 끝은 LF — 호출자가 보존). ``text`` 가 비었으면 ``DOC_TEMPLATE`` 로 시작한다."""
    if len(cells) != len(HEADER):
        raise LedgerError(f"장부 칸 수가 {len(cells)} 다({len(HEADER)} 여야 한다)")
    lines = mdtext.split_lines(text if text.strip() else DOC_TEMPLATE)
    _, end, head = _table(lines)
    if head != list(HEADER):            # 칸 수만 같고 순서가 다르면 붙인 줄이 엉뚱한 칸에 들어가 장부 전체를 못 읽게 된다
        raise LedgerError(f"장부 표의 머리가 «{' | '.join(head)}» 다 — 줄을 붙이려면 «{' | '.join(HEADER)}»(이 순서)여야 한다")
    row = "| " + " | ".join(_cell(c) for c in cells) + " |"
    return "\n".join(lines[:end] + [row] + lines[end:])


def read(cfg: Config) -> tuple[Optional[bytes], str]:
    """(장부 원본 바이트, 본문(LF)). 장부 파일이 없으면 (None, ""). 읽지 못하면 LedgerError(경로)."""
    path = cfg.path(cfg.ledger)
    try:
        with open(path, "rb") as f:
            raw = f.read()
    except FileNotFoundError:
        return None, ""
    except OSError as e:
        raise LedgerError(f"검증 장부를 읽지 못했다: path={path} error={e}") from None
    try:
        return raw, raw.decode("utf-8").replace("\r\n", "\n").lstrip("﻿")   # BOM 은 뗀다(PowerShell 이 붙인다)
    except UnicodeDecodeError as e:
        raise LedgerError(f"검증 장부가 UTF-8 이 아니다: path={path} error={e}") from None


def code_pathspec(cfg: Config) -> tuple[str, ...]:
    """«코드» pathspec(설정 루트 기준). ``code_paths`` 가 비면 저장소 전부다. 어느 쪽이든 저장소 안 장부 파일은 뺀다 —
    검증 뒤 장부를 커밋하는 커밋이 «미검증 코드 커밋» 이 되면 ship check 4 가 영영 통과하지 못한다."""
    base = cfg.code_paths or (".",)
    try:
        rel = os.path.relpath(cfg.path(cfg.ledger), cfg.root)
    except ValueError:                       # Windows 에서 드라이브가 다르다 — 저장소 밖
        rel = ".."
    if rel == ".." or rel.startswith(".." + os.sep):
        return tuple(base)
    return (*base, ":(exclude,literal)" + rel.replace(os.sep, "/"))


@dataclass(frozen=True)
class Since:
    """장부 마지막 검증 뒤 — ``status`` 와 ``ship check`` 4 가 함께 쓴다."""

    row: Row
    head: str                     # 장부 head 의 커밋 해시
    now: str                      # 지금 HEAD
    descendant: bool              # HEAD 가 장부 head 의 자손(같음 포함)인가
    same_code: bool               # 두 커밋의 코드 pathspec 내용이 같은가(squash · rebase 도 같으면 검증된 코드다)
    commits: tuple[str, ...]      # 장부 head..HEAD(자손일 때만)
    code: tuple[str, ...]         # 그 가운데 코드 pathspec 을 바꾼 커밋
    missing: tuple[str, ...] = ()  # code_paths 가운데 HEAD · 장부 head 어디에도 추적 파일이 없는 항목(T-25 ①)


def since(cfg: Config, row: Row) -> Since:
    """장부 줄 ``row`` 뒤의 커밋과 코드 내용 비교. head 가 움직이는 ref(HEAD · 브랜치)면 TreeError.

    ``code_paths`` 가 장부 head 와 HEAD 어디에서도 추적 파일에 맞지 않으면 TreeError 다 — 빈 pathspec 의 내용은 늘 «같다» 라서
    미검증 코드가 통과한다(S4 재검토 · 틀 기본 ``["src"]`` 를 그대로 둔 저장소 · 대소문자가 다른 경로).
    """
    lh = tree.fixed_commit(cfg.root, row.head)
    now = tree.resolve(cfg.root, "HEAD")
    spec = code_pathspec(cfg)
    if cfg.code_paths and not (tree.tracked_any(cfg.root, now, cfg.code_paths) or tree.tracked_any(cfg.root, lh, cfg.code_paths)):
        raise tree.TreeError(f"code_paths {list(cfg.code_paths)} 가 추적 파일에 하나도 맞지 않는다 — 코드 커밋을 셀 수 없다. "
                             "[hooks] code_paths 를 저장소의 코드 폴더로 고친다(대소문자도 같게)")
    desc = tree.is_ancestor(cfg.root, lh, now)
    return Since(row=row, head=lh, now=now, descendant=desc, same_code=tree.same_content(cfg.root, lh, now, spec),
                 commits=tuple(tree.rev_list(cfg.root, lh)) if desc else (),
                 code=tuple(tree.rev_list(cfg.root, lh, paths=spec)) if desc else (), missing=missing_paths(cfg, (now, lh)))


def missing_paths(cfg: Config, revs: tuple[str, ...]) -> tuple[str, ...]:
    """``code_paths`` 의 글자 항목 가운데 ``revs`` 어디에도 맞는 추적 파일이 없는 것(T-25 ①).

    glob 항목(``*`` · ``?`` · ``[`` 가 든 것)은 보지 않는다. ``git ls-tree`` 는 glob 을 글자로 맞추지만 코드 커밋을 세는
    ``git rev-list`` 는 glob 으로 읽는다 — 보면 세고 있는 항목을 «세지 않았다» 고 알린다(S12 비평 INV-2).
    """
    return tuple(p for p in cfg.code_paths if not any(c in p for c in "*?[")
                 and not any(tree.tracked_any(cfg.root, r, (p,)) for r in revs))


def missing_note(missing: tuple[str, ...]) -> str:
    """맞는 추적 파일이 없는 code_paths 항목 알림(ship check 4 ⚠ · status · doctor 가 같은 글을 쓴다)."""
    return (f"code_paths 의 {list(missing)} 는 추적 파일에 맞지 않는다 — 그 경로의 커밋은 코드로 세지 않았다. "
            "[hooks] code_paths 를 고친다(대소문자도 같게)")
