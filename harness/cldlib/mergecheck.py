# -*- coding: utf-8 -*-
"""머지 점검 — ``cld.py merge check [<머지 커밋>]``. 읽기만 한다. 충돌을 풀지 않는다(푸는 법은 스킬 ``cld-merge``).

머지 앞의 두 쪽과 머지 결과를 대 본다. 두 쪽을 «우리 쪽»(머지를 시작한 브랜치)과 «들어온 쪽» 이라 부른다. 충돌을 푸는 중이면
두 쪽은 HEAD 와 MERGE_HEAD 이고 결과는 작업 트리다. 머지 커밋이면 첫째 · 둘째 부모와 그 커밋이다. 기점은 두 쪽의 공통 조상이다.

항목(✗ 가 하나라도 있으면 exit 1):
    1 충돌 표시 · 풀지 않은 파일  2 인수인계 항목  3 Phase 행  4 과제 번호 · 과제 문서  5 검증 장부  6 판 표기  7 세션 프롬프트 절
    8 문서의 빠진 글 · 겹친 글  9 그 밖의 파일

겹침은 정의 자리의 id 로 센다(표식 아래 항목 · Phase 표 · 머리 첫 칸이 ``ID`` 인 표 · 판 절 이름 …). 같은 줄이 여러 번 나오는 것은
문서에서 정당하다(네 칸 머리 · 표 머리). 결과의 수가 두 쪽의 많은 쪽보다 크면 겹침이다. 한쪽에 있던 id 가 결과에 없고 다른 쪽이
지운 것도 아니면 빠짐이다.

빠진 글은 줄로 본다(``lost``). 한쪽만 손댄 자리의 새 줄과 양쪽이 그대로 둔 기점 줄은 결과에 있어야 한다. 양쪽이 같은 기점 줄을 고친
자리는 골라야 하므로 결과에 없는 줄을 ⚠ 로 보인다. 문서가 아닌 파일은 고쳐 쓰는 일이 정당하므로 빠진 줄도 ⚠ 다. 번호를 다시 매긴 것은
빠진 글이 아니다(``_key``). 남은 줄이 제 절에 있는지는 인수인계와 세션 프롬프트에서 본다(``_scattered``).
"""
from __future__ import annotations

import difflib
import os
import re
from collections import Counter
from dataclasses import dataclass
from typing import Callable, Iterable, Iterator, Optional

from . import handover, ledger, mdtext, tree
from .checks import FAIL, INFO, OK, RELEASE_RE, UNRELEASED_RE, WARN, Item
from .config import Config
from .status import phase_rows

# 충돌 표시 줄 — 크기는 속성 conflict-marker-size 로 커질 수 있다. «=» 만 있는 줄은 딱 일곱 개만 본다(구분선과 가른다)
MARKER_RE = re.compile(rb"(?:<{7,} .*|>{7,} .*|\|{7,}(?: .*)?|={7})")
TASK_FILE_RE = re.compile(r"(T-\d+)((?:-[^/]*)?\.md)", re.IGNORECASE)
TASK_CELL_RE = re.compile(r"\[?\**(T-\d+)\b", re.IGNORECASE)
SEPARATOR_RE = re.compile(r"\|?[-| :]+\|?")
NUMBER_RE = re.compile(r"\b([TV])-\d+")                                      # 다시 매길 수 있는 번호(과제 · 장부)
HEAD_ID_RE = re.compile(r"^##\s+[^\s.]+(?:\s+C\d+[0-9A-Za-z]*)?\.\s+")       # 절 머리의 id
NAMED_HEAD_RE = re.compile(r"^##\s+(?:\[([^\]]+)\]|([^\s.]+(?:\s+C\d+[0-9A-Za-z]*)?)\.\s)")   # 이름이 있는 절 머리(판 절 · id 절)
ORDINAL_RE = re.compile(r"^(\|?\s*)(?:[①-⓿❶-➓㉑-㉟㊱-㊿]+\s*|\d+\s*(?=\|)|\d+\.\s+)")   # 표 첫 칸의 순번 기호 · 숫자만 든 첫 칸 · 번호 목록
WORD_RE = re.compile(r"[^\W\d_]")
LONG_LINE = 40                                      # 겹친 글로 볼 줄의 최소 글자 수 — 짧은 줄은 정당하게 겹친다
SHOWN = 6                                           # 항목마다 보이는 줄 · 파일 수
LIMITS = ("보지 못하는 것: 풀면서 고쳐 쓴 글의 뜻 · 바꾼 번호를 가리키는 다른 글 · 다른 파일로 옮긴 글 · 같은 줄이 여러 번 나오는 글의 자리 · "
          "한쪽이 이름을 바꾼 문서 · 문서가 아닌 파일의 뜻(게이트가 본다) · squash 와 rebase 로 합친 커밋(부모가 하나다)")
SHALLOW = "얕은 클론이라 부모나 공통 조상을 알 수 없다 — `git fetch --unshallow` 로 이력을 받은 뒤 다시 돈다"


class MergeError(ValueError):
    """점검할 머지를 찾지 못했다."""


@dataclass(frozen=True)
class Sides:
    """점검할 머지 하나. 커밋은 모두 전체 해시다."""

    base: Optional[str]          # 공통 조상. 없으면(이력이 이어지지 않는 머지) None
    ours: str
    theirs: str
    result: Optional[str]        # 머지 커밋. 충돌을 푸는 중이면 None(작업 트리를 본다)
    bases: int = 1               # 공통 조상의 수(둘 이상이면 첫째를 쓴다)


@dataclass(frozen=True)
class Texts:
    """문서 하나의 네 판. 그 판에 없거나 글로 읽지 못하면 None."""

    base: Optional[str]
    ours: Optional[str]
    theirs: Optional[str]
    result: Optional[str]


def find(repo: str, rev: Optional[str] = None) -> Sides:
    """점검할 머지를 찾는다. ``rev`` 가 없으면 풀고 있는 머지, 그것도 없으면 HEAD 의 머지 커밋이다.

    Raises:
        MergeError: 풀고 있는 머지도 머지 커밋도 아니다 · 부모가 셋 이상이다 · 머지가 아닌 일(rebase 등)을 푸는 중이다 ·
            얕은 클론이라 두 쪽이나 기점을 알 수 없다.
    """
    heads = tree.merge_heads(repo) if rev is None else ()
    if heads:
        ours, others, result = tree.resolve(repo, "HEAD"), list(heads), None
    else:
        work = tree.other_work(repo) if rev is None else None
        if work:
            raise MergeError(f"머지가 아니라 {work} 을(를) 하는 중이다 — 들어온 쪽을 알 수 없어 보지 못한다")
        result = tree.resolve(repo, "HEAD" if rev is None else rev)
        ours, *others = tree.parents(repo, result) or [result]
        if ours == result and tree.shallow(repo):
            raise MergeError(SHALLOW)
        if not others:
            last = tree.last_merge(repo)
            raise MergeError((f"{rev} 는 머지 커밋이 아니다(부모가 하나다)" if rev else "풀고 있는 머지가 없고 HEAD 도 머지 커밋이 아니다")
                             + (f" — 최근 머지 커밋은 {last[:12]} 다: `merge check {last[:12]}`" if last else "")
                             + ". 앞으로 감기(fast-forward)는 점검할 것이 없다. squash 와 rebase 로 합친 커밋은 두 쪽을 알 수 없어 보지 못한다")
    if len(others) > 1:
        raise MergeError(f"부모가 {len(others) + 1}개인 머지는 보지 못한다(둘만 본다)")
    bases = tree.merge_bases(repo, ours, others[0])
    if not bases and tree.shallow(repo):
        raise MergeError(SHALLOW)
    return Sides(bases[0] if bases else None, ours, others[0], result, len(bases))


def check(cfg: Config, sides: Sides) -> list[Item]:
    """머지 하나를 점검한다."""
    v = _View(cfg, sides)
    return [*_markers(v), *_handovers(v), *_plans(v), *_tasks(v), *_ledger(v), *_versions(v), *_prompts(v), *_texts(v), *_files(v),
            Item(9, INFO, "한계", LIMITS)]


def render_head(sides: Sides) -> str:
    """출력 머리 — 무엇과 무엇을 대 보는가."""
    what = f"머지 커밋 {sides.result[:12]}" if sides.result else "충돌을 푸는 중(작업 트리)"
    base = "없음(이력이 이어지지 않는다)" if sides.base is None else sides.base[:12]
    more = f"(⚠ 공통 조상이 {sides.bases}개다 — 첫째를 쓴다)" if sides.bases > 1 else ""
    return f"merge check — {what}\n  우리 쪽 {sides.ours[:12]} · 들어온 쪽 {sides.theirs[:12]} · 기점 {base}{more}"


class _View:
    """두 쪽과 결과를 읽는 창. 설정 루트 아래의 파일만 본다(경로는 설정 루트 기준). 판 이름은 base · ours · theirs · result 다."""

    def __init__(self, cfg: Config, sides: Sides) -> None:
        self.cfg, self.sides, self.repo = cfg, sides, cfg.root
        base = sides.base or tree.empty_tree(self.repo)
        self.ours_changed = set(tree.diff_paths(self.repo, base, sides.ours))
        self.theirs_changed = set(tree.diff_paths(self.repo, base, sides.theirs))
        # 결과가 기점 · 우리 쪽 · 들어온 쪽과 다른 파일
        self.vs_base, self.vs_ours, self.vs_theirs = (
            set(tree.diff_paths(self.repo, rev, *((sides.result,) if sides.result else ()))) for rev in (base, sides.ours, sides.theirs))
        self.both = self.ours_changed & self.theirs_changed
        self.unmerged = tree.unmerged(self.repo) if sides.result is None else []
        self.tasks_dir = self.rel(cfg.tasks_dir)
        self.version = self.rel(cfg.ship_version_file)
        paths = [p for f in ("master_plan", "session_prompts", "handover", "decisions") for p in self.docs(f)]
        self.known = {r for p in (*paths, cfg.changelog, cfg.ledger) if (r := self.rel(p)) is not None}
        self._raw: dict[tuple[str, str], Optional[bytes]] = {}

    def docs(self, field: str) -> list[str]:
        """모든 문서 셋(비활성 포함)의 ``field`` 문서."""
        return [getattr(ds, field) for ds in self.cfg.docsets]

    def rel(self, path: str) -> Optional[str]:
        """설정의 경로를 설정 루트 기준 ``/`` 경로로. 이 저장소의 설정 루트 밖이면 None."""
        if not path:
            return None
        try:
            r = os.path.relpath(os.path.realpath(self.cfg.path(path)), os.path.realpath(self.repo))
        except ValueError:                      # Windows 에서 드라이브가 다르다
            return None
        return None if r == ".." or r.startswith(".." + os.sep) else r.replace(os.sep, "/")

    def raw(self, side: str, rel: Optional[str]) -> Optional[bytes]:
        """그 판의 파일 내용. 없으면 None."""
        if rel is None:
            return None
        if (side, rel) not in self._raw:
            rev = getattr(self.sides, side)
            self._raw[side, rel] = tree.blob(self.repo, rev, rel) if rev else self._disk(rel) if side == "result" else None
        return self._raw[side, rel]

    def _disk(self, rel: str) -> Optional[bytes]:
        path = os.path.join(self.repo, rel)
        if not os.path.isfile(path):
            return None
        with open(path, "rb") as f:
            return f.read()

    def texts(self, rel: str) -> Texts:
        return self.texts_at(rel, rel, rel, rel)

    def texts_at(self, base: Optional[str], ours: Optional[str], theirs: Optional[str], result: Optional[str]) -> Texts:
        return Texts(*(_decode(self.raw(side, p)) for side, p in zip(("base", "ours", "theirs", "result"), (base, ours, theirs, result))))

    def files(self, side: str) -> list[str]:
        """그 판의 파일 경로 전부. 충돌을 푸는 중의 결과는 아직 ``git add`` 하지 않은 새 파일도 든다."""
        rev = getattr(self.sides, side)
        if rev:
            return tree.tree_files(self.repo, rev)
        return tree.worktree_files(self.repo) if side == "result" else []

    def markers(self, rel: str) -> int:
        """결과에는 있고 두 쪽 어디에도 없는 충돌 표시 줄의 수. 문서가 예로 든 표시는 두 쪽에도 있으므로 세지 않는다."""
        have, ours, theirs = (Counter(l for l in (self.raw(s, rel) or b"").splitlines() if MARKER_RE.fullmatch(l)) for s in ("result", "ours", "theirs"))
        return sum((have - (ours | theirs)).values())

    def is_task(self, rel: str) -> bool:
        """과제 문서(``T-<번호>….md``)인가. 이 문서는 경로가 아니라 이름으로 짝짓는다(4)."""
        return self.tasks_dir is not None and rel.startswith(self.tasks_dir + "/") and TASK_FILE_RE.fullmatch(_name(rel)) is not None

    def is_doc(self, rel: str) -> bool:
        """8 이 보는 문서인가 — 설정이 적은 문서와 과제 폴더의 글(인덱스)."""
        return rel in self.known or (self.tasks_dir is not None and rel.startswith(self.tasks_dir + "/") and rel.endswith(".md") and not self.is_task(rel))


def _name(rel: str) -> str:
    return rel.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]


def _decode(raw: Optional[bytes]) -> Optional[str]:
    """UTF-8 글이면 LF 본문(앞 BOM 을 뗀다), 아니면 None."""
    if raw is None or b"\0" in raw:
        return None
    try:
        return raw.decode("utf-8").replace("\r\n", "\n").lstrip("\ufeff")
    except UnicodeDecodeError:
        return None


def _solid(text: Optional[str]) -> list[str]:
    """빈 줄을 빼고 줄 끝 공백을 뗀 줄."""
    return [l.rstrip() for l in (text or "").split("\n") if l.strip()]


def _key(line: str) -> str:
    """대 볼 때 쓰는 줄 — 다시 매길 수 있는 번호(과제 · 장부 번호 · ``## <id>.`` 절 머리의 id · 순번)를 지운다."""
    return NUMBER_RE.sub(r"\1-#", ORDINAL_RE.sub(r"\1", HEAD_ID_RE.sub("## #. ", line)))


def _shown(xs: Iterable[str], n: int = SHOWN) -> str:
    xs = list(xs)
    return " · ".join(xs[:n]) + (f" 외 {len(xs) - n}" if len(xs) > n else "")


def _cut(line: str) -> str:
    line = line.strip()
    return f"«{line[:70]}{'…' if len(line) > 70 else ''}»"


def _markers(v: _View) -> list[Item]:
    t = "충돌 표시"
    hits = [f"{rel}({n}줄)" for rel in sorted((v.vs_ours & v.vs_theirs) | set(v.unmerged)) if (n := v.markers(rel))]   # 한쪽과 같은 파일에는 새 표시가 없다
    bad = [f"충돌 표시가 남은 파일 {len(hits)}개: {_shown(hits)}"] if hits else []
    if v.unmerged:
        bad.append(f"git 이 아직 충돌로 보는 파일 {len(v.unmerged)}개: {_shown(v.unmerged)} — 다 풀었으면 `git add` 한다")
    out = [Item(1, FAIL, t, " · ".join(bad)) if bad else Item(1, OK, t, "남은 표시 없음" + ("" if v.sides.result else " · 풀지 않은 파일 없음"))]
    if v.sides.result is None:
        changed, new = tree.unstaged(v.repo)
        late = sorted((set(changed) - set(v.unmerged)) | {p for p in new if v.is_task(p) or v.is_doc(p)})
        if late:
            out.append(Item(1, WARN, t, f"아직 올리지 않은 고침 {len(late)}개: {_shown(late)} — 커밋에 들지 않는다. 지운 파일과 새 파일도 `git add` 한다"))
    seat = tree.seat(v.repo)
    if seat and seat.prefix:
        out.append(Item(1, INFO, t, f"설정 루트({seat.prefix}) 밖의 파일은 보지 않았다 — `git diff --check` 로 본다"))
    return out


# ── 정의 자리의 id(2 ~ 7)

def _compare(base: Iterable[str], ours: Iterable[str], theirs: Iterable[str], result: Iterable[str]) -> tuple[list[str], list[str]]:
    """(겹친 id, 빠진 id). 겹침은 결과의 수가 두 쪽의 많은 쪽보다 큰 것이다. 빠짐은 한쪽에 있던 id 가 결과에 없는 것이고,
    기점에 있던 id 를 다른 쪽이 지웠으면 빠짐이 아니다."""
    b, o, t, r = (Counter(x) for x in (base, ours, theirs, result))
    twice = [f"{k}({r[k]}번)" for k in r if r[k] > max(o[k], t[k], 1)]
    gone = [k for k in dict.fromkeys([*o, *t]) if not r[k] and not (b[k] and not (o[k] and t[k]))]
    return twice, gone


def _by_id(no: int, title: str, v: _View, rel: str, ids: Callable[[str], list[str]], what: str) -> Item:
    """문서 하나의 id 겹침 · 빠짐 항목. 대 보지 못했으면 ✓ 를 내지 않는다."""
    x = v.texts(rel)
    if x.ours is None and x.theirs is None:
        return Item(no, INFO, title, f"{rel} — 두 쪽 모두 추적하지 않거나 UTF-8 글이 아니라 보지 못했다")
    if x.result is None:
        both = x.ours is not None and x.theirs is not None
        return Item(no, FAIL if both else WARN, title, f"{rel} — 결과에 없거나 UTF-8 글이 아니다")
    if v.markers(rel):
        return Item(no, INFO, title, f"{rel} — 충돌 표시를 먼저 푼다(1)")
    got = [ids(s) if s is not None else [] for s in (x.base, x.ours, x.theirs, x.result)]
    twice, gone = _compare(*got)
    bad = ([f"같은 {what} {_shown(twice)}"] if twice else []) + ([f"빠진 {what} {_shown(gone)}"] if gone else [])
    if bad:
        return Item(no, FAIL, title, f"{rel} — " + " · ".join(bad))
    if not got[3]:
        return Item(no, INFO, title, f"{rel} — 읽은 {what} 0개")
    return Item(no, OK, title, f"{rel} — {what} {len(got[3])}개 · 겹침 없음 · 빠짐 없음")


def _outside(no: int, title: str, paths: Iterable[str]) -> list[Item]:
    names = [_name(p) for p in dict.fromkeys(paths) if p]
    return [Item(no, INFO, title, f"설정 루트 밖의 문서라 보지 않았다: {_shown(names)}")] if names else []


def _docs(no: int, title: str, v: _View, paths: Iterable[str], ids: Callable[[str], list[str]], what: str) -> list[Item]:
    """설정이 적은 문서들의 id 항목. 이 머지가 고치지 않은 문서와 이 저장소 밖 문서는 한 줄로 묶는다."""
    where = {p: v.rel(p) for p in paths if p}
    rels = list(dict.fromkeys(r for r in where.values() if r is not None))
    touched = [r for r in rels if r in v.ours_changed | v.theirs_changed | v.vs_base]
    idle = [_name(r) for r in rels if r not in touched]
    return ([_by_id(no, title, v, r, ids, what) for r in touched]
            + ([Item(no, INFO, title, f"이 머지가 고치지 않은 문서: {_shown(idle)}")] if idle else [])
            + _outside(no, title, (p for p, r in where.items() if r is None)))


def _section_ids(text: str) -> list[str]:
    return [s.id for s in mdtext.sections(text) if s.id]


def _scattered(x: Texts) -> tuple[list[str], list[str]]:
    """한쪽이 절 하나에 둔 글이 결과의 그 절에 있지 않은 절의 id — (한쪽만 새로 쓴 절, 그 밖의 절).

    git 은 같은 틀의 새 절 둘을 여러 조각의 충돌로 쪼갠다. 조각마다 둘 다 남기면 줄은 모두 있는데 두 절이 섞인다. 한쪽만 새로 쓴 절은
    풀면서 고칠 까닭이 없으므로 그 글이 결과의 한 절에 모두 있어야 한다(id 는 바꿨을 수 있다). 다만 다른 쪽이 고치거나 지운 기점 줄은 뺀다
    (있던 절의 id 만 바꾼 것일 수 있다). 그 밖의 절은 두 쪽을 합쳐 한 번만 나오는 줄이 여러 절로 흩어졌거나, 기점에 있던 절이면 그 id 의
    절 밖에 있는지 본다. 여러 번 나오는 줄(네 칸 머리 · «없음»)은 어느 절의 것인지 알 수 없다.
    """
    def parts(text: Optional[str]) -> list[tuple[str, list[str]]]:
        lines = mdtext.split_lines(text or "")
        return [(s.id, [_key(l) for l in _solid("\n".join(lines[s.start:s.end])) if WORD_RE.search(l)]) for s in mdtext.sections(text or "") if s.id]

    got = [(sid, Counter(ls)) for sid, ls in parts(x.result)]
    home = {l: n for n, (_sid, have) in enumerate(got) for l in have}
    old, cb = set(_section_ids(x.base or "")), Counter(map(_key, _solid(x.base)))
    seen = Counter(_key(l) for s in (x.ours, x.theirs) for l in _solid(s))
    whole: list[str] = []
    spread: list[str] = []
    for mine, yours in ((x.ours, x.theirs), (x.theirs, x.ours)):
        others, cy = old | set(_section_ids(yours or "")), Counter(map(_key, _solid(yours)))
        for sid, ls in parts(mine):
            if sid not in others:
                need = Counter(l for l in ls if cy[l] or not cb[l])
                whole += [sid] if all(need - have for _sid, have in got) else []
                continue
            at = {home[l] for l in ls if seen[l] == 1 and l in home}
            own = {n for n, (s, _have) in enumerate(got) if s == sid} if sid in old else set()
            if len(at) > 1 or own and at - own:
                spread.append(sid)
    return whole, spread


def _mixed_sections(no: int, title: str, v: _View, paths: Iterable[str], what: str) -> list[Item]:
    """이 머지가 고친 문서마다 ``_scattered`` 를 본다."""
    out: list[Item] = []
    for rel in dict.fromkeys(r for p in paths if (r := v.rel(p)) in v.both):
        x = v.texts(rel)
        if None in (x.ours, x.theirs, x.result) or v.markers(rel):
            continue
        whole, spread = _scattered(x)
        if whole:
            out.append(Item(no, FAIL, title, f"{rel} — 한쪽이 새로 쓴 글이 한 {what}에 모두 있지 않다: {_shown(whole)}. 빠졌거나 다른 {what}과 섞였다"))
        if spread:
            out.append(Item(no, WARN, title, f"{rel} — 한쪽이 한 {what}에 둔 글이 다른 {what}에 있다: {_shown(spread)}. 제 {what}에 있는지 본다"))
    return out


def _handovers(v: _View) -> list[Item]:
    def ids(text: str) -> list[str]:
        try:
            return [s.id for s in handover.entries(text)]
        except handover.HandoverError:          # 표식이 없다 — 절 전부를 본다
            return _section_ids(text)
    t, paths = "인수인계 항목", v.docs("handover")
    out = _docs(2, t, v, paths, ids, "항목") + _mixed_sections(2, t, v, paths, "항목")
    for rel in dict.fromkeys(r for p in paths if (r := v.rel(p)) in v.ours_changed | v.theirs_changed):
        x = v.texts(rel)
        ours, theirs, n = (sum(l.strip() == handover.MARKER for l in (s or "").split("\n")) for s in (x.ours, x.theirs, x.result))
        if x.result is not None and n != 1 and 1 in (ours, theirs) and not v.markers(rel):
            out.append(Item(2, FAIL, t, f"{rel} — 표식 {handover.MARKER} 이 {n}개다(하나여야 한다)"))
    return out


def _plans(v: _View) -> list[Item]:
    def ids(text: str) -> list[str]:
        return [r.phase for r in phase_rows(text, v.cfg.plan_state_column, v.cfg.plan_done_regex) if r.phase]
    return _docs(3, "Phase 행", v, v.docs("master_plan"), ids, "Phase 행")


def _prompts(v: _View) -> list[Item]:
    t, paths = "세션 프롬프트", v.docs("session_prompts")
    return _docs(7, t, v, paths, _section_ids, "절") + _mixed_sections(7, t, v, paths, "절")


def _ledger(v: _View) -> list[Item]:
    def ids(text: str) -> list[str]:
        try:
            return [r.id for r in ledger.rows(text)]
        except ledger.LedgerError:
            return []
    return _docs(5, "검증 장부", v, (v.cfg.ledger,), ids, "검증 줄")


def _id_rows(text: str) -> list[str]:
    """머리 첫 칸이 ``ID`` 인 표의 과제 번호(과제의 정의 자리). 대기표처럼 같은 과제를 다시 가리키는 표는 세지 않는다."""
    lines = mdtext.split_lines(text)
    out: list[str] = []
    inside = False
    for i, line in mdtext.unfenced(lines):
        cell = _first_cell(line)
        if cell is None:
            inside = False
        elif i + 1 < len(lines) and SEPARATOR_RE.fullmatch(lines[i + 1].strip()):
            inside = cell.replace("*", "").strip().upper() == "ID"
        elif inside and (m := TASK_CELL_RE.match(cell)):
            out.append(m.group(1).upper())
    return out


def _first_cell(line: str) -> Optional[str]:
    """표 행의 첫 칸. 표 행이 아니면 None."""
    return ledger._cells(line)[0] if line.lstrip().startswith("|") else None


def _tasks(v: _View) -> list[Item]:
    """4 과제 — 번호가 겹치거나 빠졌는가, 과제 문서의 글이 빠졌는가, 인덱스의 정의 행."""
    t, folder = "과제 번호", v.tasks_dir
    if folder is None:
        return _outside(4, t, (v.cfg.tasks_dir,))
    paths = {side: [p for p in v.files(side) if v.is_task(p)] for side in ("base", "ours", "theirs", "result")}
    at = {side: {_name(p): p for p in ps} for side, ps in paths.items()}          # 글은 이름으로 짝짓는다. 번호는 경로마다 센다
    if not any(at.values()):
        return [Item(4, INFO, t, f"{folder}/ — 과제 문서(T-<번호>….md)가 없다"), *_docs(4, "과제 인덱스", v, (f"{v.cfg.tasks_dir}/README.md",), _id_rows, "과제 행")]
    number = lambda p: TASK_FILE_RE.fullmatch(_name(p)).group(1).upper()
    twice, gone = _compare(*(list(map(number, paths[side])) for side in ("base", "ours", "theirs", "result")))
    pairs = [p for p in paths["result"] if any(w.startswith(number(p) + "(") for w in twice)]
    bad = ([f"같은 번호의 문서 {_shown(twice)}: {_shown(pairs)}"] if twice else []) + ([f"빠진 번호 {_shown(gone)}"] if gone else [])
    out = []
    for name, x in _task_texts(v, at):
        if x.result is None:
            bad.append(f"결과에 없는 문서 {name}")
        else:
            out += _lost_items(4, "과제 문서", name, x, FAIL)
    head = Item(4, FAIL if bad else OK, t, f"{folder}/ — " + (" · ".join(bad) or f"과제 문서 {len(paths['result'])}개 · 겹침 없음 · 빠짐 없음"))
    return [head, *out, *_docs(4, "과제 인덱스", v, (f"{v.cfg.tasks_dir}/README.md",), _id_rows, "과제 행")]


def _task_texts(v: _View, at: dict[str, dict[str, str]]) -> Iterator[tuple[str, Texts]]:
    """이 머지가 고친 과제 문서의 (이름, 네 판). 폴더를 옮긴 문서(``archive/``)는 이름으로, 번호를 다시 매긴 문서는 번호 뒤의 이름으로 찾는다."""
    changed = {_name(p) for p in v.ours_changed | v.theirs_changed if v.is_task(p)}
    tail = lambda name: TASK_FILE_RE.fullmatch(name).group(2)
    fresh = {tail(n): n for n in at["result"] if n not in at["ours"] and n not in at["theirs"]}
    for name in sorted(changed):
        base, ours, theirs = (at[side].get(name) for side in ("base", "ours", "theirs"))
        if base and not (ours and theirs) and not _edited(v, base, ours or theirs):
            continue                                            # 한쪽이 지웠고 다른 쪽은 고치지 않았다
        result = at["result"].get(name) or at["result"].get(fresh.get(tail(name), ""))
        if result is None or not v.markers(result):
            yield name, v.texts_at(base, ours, theirs, result)


def _edited(v: _View, base: str, side: Optional[str]) -> bool:
    """한쪽에만 남은 문서의 내용이 기점과 다른가."""
    return side is not None and v.raw("base", base) != (v.raw("ours", side) or v.raw("theirs", side))


# ── 판 표기(6)

def _versions(v: _View) -> list[Item]:
    out: list[Item] = []
    rel = v.version
    x = v.texts(rel) if rel is not None else Texts(None, None, None, None)
    b, o, t, r = (_solid(s) for s in (x.base, x.ours, x.theirs, x.result))
    if (o or t) and not v.markers(rel):
        say = lambda mark, what: out.append(Item(6, mark, "판 파일", f"{rel} {what}"))
        if not r:
            say(FAIL, "이 비었거나 결과에 없다")
        elif len(r) > max(len(o), len(t), 1):
            say(FAIL, f"에 판이 {len(r)}줄이다: {_shown(r)} — 하나만 남긴다")
        elif o != t and o != b and t != b:
            say(WARN, f"= {_shown(r)} — 양쪽이 고쳤다(우리 쪽 {_shown(o)} · 들어온 쪽 {_shown(t)}). 고른 판이 맞는지, 다른 판 표기도 같은지 본다")
        elif r != (o if t == b else t):
            say(FAIL, f"= {_shown(r)} — 한쪽만 고친 판 {_shown(o if t == b else t)} 이(가) 결과에 없다")
        else:
            say(OK, f"= {_shown(r)}")
    out += _docs(6, "CHANGELOG", v, (v.cfg.changelog,), lambda text: [s for s, _l in _release_lines(text, heads=True)], "판 절")
    log = v.rel(v.cfg.changelog)
    mixed = _mixed(v.texts(log)) if log in v.both and not v.markers(log) else []
    if mixed:
        out.append(Item(6, WARN, "CHANGELOG", f"{log} — 한쪽의 [Unreleased] 글 {len(mixed)}줄이 그쪽이 끊지 않은 판 절에 들어갔다: "
                                              f"{_shown(map(_cut, mixed))}. 그 판에 싣는 글이 맞는지 본다"))
    return out


def _release_lines(text: Optional[str], heads: bool = False) -> list[tuple[str, str]]:
    """CHANGELOG 줄마다 (그 줄이 든 판 절의 이름, 줄). ``heads`` 면 판 절 머리 줄만, 아니면 머리 줄과 빈 줄을 뺀 줄이다."""
    name, out = "", []
    for _i, line in mdtext.unfenced(mdtext.split_lines(text or "")):
        m = RELEASE_RE.match(line)
        if m or UNRELEASED_RE.match(line):
            name = m.group(1) if m else "Unreleased"
            if heads:
                out.append((name, line))
        elif not heads and line.strip():
            out.append((name, line.rstrip()))
    return out


def _mixed(x: Texts) -> list[str]:
    """한쪽이 ``[Unreleased]`` 에 더한 글 가운데, 그쪽이 끊지 않은 판 절(다른 쪽이 끊은 판 · 이미 나간 판)에 들어간 줄."""
    old = set(_solid(x.base))
    names = lambda text: {n for n, _l in _release_lines(text, heads=True)}
    out: list[str] = []
    for mine, yours in ((x.ours, x.theirs), (x.theirs, x.ours)):
        mine_lines, other = _release_lines(mine), set(_solid(yours))
        cut = names(mine) - names(x.base) | {"", "Unreleased"}
        new = {l for n, l in mine_lines if n == "Unreleased"} - old - other
        out += [l for n, l in _release_lines(x.result) if l in new and n not in cut]
    return out


# ── 빠진 글 · 겹친 글(4 · 8 · 9)

@dataclass(frozen=True)
class Lost:
    """한 파일에서 빠진 줄과 겹친 줄."""

    sure: tuple[str, ...]        # 한쪽만 손댄 자리의 새 줄 — 빠졌다
    gone: tuple[str, ...]        # 양쪽이 그대로 둔 기점 줄 — 빠졌다
    pick: tuple[str, ...]        # 양쪽이 고친 자리의 줄 — 골랐는지 사람이 본다
    twice: tuple[str, ...]       # 두 쪽이 더한 것을 모두 합친 수보다 많은 긴 줄 · 표의 행(첫 칸) — 겹쳤다
    maybe: tuple[str, ...]       # 두 쪽의 많은 쪽보다 많은 긴 줄 — 양쪽이 같은 글을 더했다
    back: tuple[str, ...]        # 한쪽이 지우거나 고친 기점 줄 — 결과에 되살아났다


def _hunks(base: list[str], side: list[str]) -> list[tuple[int, int, list[str]]]:
    """(기점 시작, 기점 끝, 새 줄). 줄 수가 같은 바꿈은 줄마다 나눈다 — 이웃한 표의 행을 저마다 가른다."""
    out: list[tuple[int, int, list[str]]] = []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, base, side, autojunk=False).get_opcodes():
        if tag == "replace" and i2 - i1 == j2 - j1:
            out += [(i1 + k, i1 + k + 1, [side[j1 + k]]) for k in range(i2 - i1)]
        elif tag != "equal":
            out.append((i1, i2, side[j1:j2]))
    return out


def _same_place(i1: int, i2: int, a: int, z: int) -> bool:
    """두 쪽이 같은 기점 줄에 손댔는가. 같은 자리에 저마다 끼워 넣은 글은 둘 다 남아야 하므로 아니다."""
    return a < i1 < z if i1 == i2 else max(i1, a) < min(i2, z)


def _row_head(line: str) -> Optional[tuple[str, ...]]:
    """같은 것을 적은 줄인지 가르는 열쇠 — 표 행은 순번 칸을 뺀 앞 두 칸(검증 장부는 번호 · 날짜 · 범위 세 칸), 절 머리는 판 이름이나 id 다.
    그 밖의 줄은 None."""
    if m := NAMED_HEAD_RE.match(line):
        return "##", m.group(1) or m.group(2)
    if not line.lstrip().startswith("|"):
        return None
    cells = ledger._cells(ORDINAL_RE.sub(r"\1", line))
    cells = cells if cells[0] else cells[1:]
    return tuple(cells[:3 if cells and ledger.ID_RE.fullmatch(cells[0]) else 2])


def lost(x: Texts) -> Lost:
    """네 판에서 빠진 줄과 겹친 줄을 가린다(빈 줄 · 줄 끝 공백 · 번호 다시 매김은 보지 않는다)."""
    rb, ro, rt, rr = (_solid(s) for s in (x.base, x.ours, x.theirs, x.result))
    b, o, t, r = ([_key(l) for l in ls] for ls in (rb, ro, rt, rr))
    raw = {_key(l): l for l in (*rr, *ro, *rt)}
    base_raw = {_key(l): l for l in rb}
    cb, co, ct, cr = (Counter(ls) for ls in (b, o, t, r))
    ho, ht = _hunks(b, o), _hunks(b, t)
    kept = {_row_head(l) for l in rr}
    sure: list[str] = []
    pick: list[str] = []
    for mine, yours, cm, cy, other in ((ho, ht, co, ct, rt), (ht, ho, ct, co, ro)):
        rows = {_row_head(l) for l in other if not cb[_key(l)]} & kept - {None}       # 다른 쪽이 새로 쓰거나 고친 행 · 머리
        for i1, i2, new in mine:
            clash = x.base is None or any(_same_place(i1, i2, a, z) for a, z, _n in yours)
            for l in new:
                if cr[l] < cm[l] - max(0, cb[l] - cy[l]):       # 다른 쪽이 지운 수는 뺀다
                    (pick if clash or _row_head(raw[l]) in rows else sure).append(raw[l])
    limit = lambda l: max(co[l], ct[l], co[l] + ct[l] - cb[l])
    gone = [raw.get(l) or base_raw[l] for l in cb if WORD_RE.search(l) and cr[l] < cb[l] - max(0, cb[l] - co[l]) - max(0, cb[l] - ct[l])]
    back = [raw[l] for l in cb if WORD_RE.search(l) and min(co[l], ct[l]) < cb[l] and cr[l] > max(0, min(co[l], ct[l]), co[l] + ct[l] - cb[l])]
    forms: tuple[dict[str, set[str]], dict[str, set[str]]] = ({}, {})
    for have, key, line in [(have, k, l) for have, ks, ls in zip(forms, (o, t), (ro, rt)) for k, l in zip(ks, ls)]:
        have.setdefault(key, set()).add(line)
    there = set(rr)
    for l in co:                                                # 번호만 다른 줄을 양쪽이 저마다 더했다 — 열쇠가 같아 하나가 빠져도 위에서 보이지 않는다
        if co[l] > cb[l] < ct[l] and forms[0][l] != forms[1][l] and cr[l] < co[l] + ct[l] - cb[l]:
            pick += sorted((forms[0][l] | forms[1][l]) - there)
    long = [l for l in cr if len(l) >= LONG_LINE]
    twice = [raw[l] for l in long if cr[l] > max(limit(l), 1)]
    cb, co, ct, cr = (Counter(c for l in ls if (c := _first_cell(l)) and WORD_RE.search(c)) for ls in (rb, ro, rt, rr))
    moved = any(TASK_CELL_RE.match(c) and not (co[c] or ct[c]) for c in cr)      # 과제 번호를 다시 매겼으면 새 번호마다의 행 수가 달라진다(겹침은 4 가 센다)
    twice += [f"| {c} | 행 {n}개" for c, n in cr.items() if (co[c] or ct[c]) and n > limit(c) and not (moved and not cb[c] and TASK_CELL_RE.match(c))]
    cb, co, ct, cr = (Counter(ls) for ls in (b, o, t, r))
    maybe = [raw[l] for l in long if max(co[l], ct[l], 1) < cr[l] <= limit(l)]
    return Lost(tuple(dict.fromkeys(sure)), tuple(g for g in gone if g not in sure and g not in pick),
                tuple(dict.fromkeys(p for p in pick if p not in sure)), tuple(twice), tuple(maybe), tuple(back))


def _lost_items(no: int, title: str, name: str, x: Texts, mark: str) -> list[Item]:
    """파일 하나의 빠진 글 · 겹친 글. 걸린 것만 낸다. ``mark`` 는 빠짐과 겹침이 분명할 때의 표시다(문서 ✗ · 그 밖 ⚠)."""
    if x.base is not None and (x.ours is None) != (x.theirs is None):
        return [Item(no, WARN, title, f"{name} — {'우리 쪽' if x.ours is None else '들어온 쪽'}에는 글이 없고(지웠거나 옮겼거나 UTF-8 글이 아니다) "
                                      f"다른 쪽은 고쳤다. 결과에는 {'없다' if x.result is None else '있다'}. 고친 글이 갈 곳을 본다")]
    if x.result is None:
        return []
    g = lost(x)
    rows = [(mark, g.sure, "한쪽만 손댄 자리의 글 {}줄이 결과에 없다: {}"), (mark, g.gone, "양쪽이 그대로 둔 글 {}줄이 결과에 없다: {}"),
            (WARN, g.pick, "양쪽이 고친 자리에서 결과에 없는 글 {}줄: {}. 버린 것이 맞는지 본다"),
            (mark, g.twice, "겹친 글 {}줄: {}"), (WARN, g.maybe, "양쪽이 똑같이 더한 글 {}줄이 결과에 두 번 있다: {}"),
            (WARN, g.back, "한쪽이 지우거나 고친 글 {}줄이 결과에 되살아났다: {}")]
    return [Item(no, m, title, f"{name} — " + say.format(len(ls), _shown(map(_cut, ls)))) for m, ls, say in rows if ls]


def _texts(v: _View) -> list[Item]:
    """8 문서의 글. 한쪽만 고친 문서의 결과가 그 판 그대로면 볼 것이 없다. 기점 그대로인 것은 9 가 낸다."""
    t = "문서의 글"
    same = (v.ours_changed - v.theirs_changed - v.vs_ours) | (v.theirs_changed - v.ours_changed - v.vs_theirs)
    rels = sorted(p for p in (v.ours_changed | v.theirs_changed) - same if v.is_doc(p) and p in v.vs_base | v.both)
    bad = [i for p in rels if not v.markers(p) for i in _lost_items(8, t, p, v.texts(p), FAIL)]
    left = [p for p in rels if v.markers(p)]
    if left:
        bad.append(Item(8, INFO, t, f"충돌 표시가 남아 대 보지 못한 문서: {_shown(left)}"))
    unread = [p for p in rels if p not in left and v.texts(p).result is None]
    had = lambda p: [s for s in ("ours", "theirs") if v.raw(s, p) is not None]
    lost_docs = [p for p in unread if len(had(p)) == 2]                  # 한쪽이 지운 문서는 위에서 ⚠ 로 냈고, 양쪽이 지웠으면 볼 것이 없다
    if lost_docs:
        bad.append(Item(8, FAIL, t, f"결과에 없거나 UTF-8 글이 아니어서 대 보지 못한 문서 {len(lost_docs)}개: {_shown(lost_docs)}"))
    n = len(rels) - len(unread)
    return bad or [Item(8, OK, t, f"대 본 문서 {n}개 — 빠진 글 없음 · 겹친 글 없음" if n else "양쪽이 함께 고치거나 머지하며 고친 문서가 없다")]


def _files(v: _View) -> list[Item]:
    """9 그 밖의 파일. 한쪽만 고친 파일은 그쪽 판이 결과여야 한다. 양쪽이 고친 파일은 한쪽 판을 통째로 고르지 않았는지 본다."""
    t = "그 밖의 파일"
    seen = lambda p: not v.is_task(p) and p != v.version                  # 4 와 6 이 본 파일은 뺀다
    one = {p for p in (v.ours_changed - v.theirs_changed) & v.vs_ours | (v.theirs_changed - v.ours_changed) & v.vs_theirs if seen(p)}
    dropped = sorted(one - v.vs_base)
    other = sorted(p for p in one & v.vs_base if not v.is_doc(p))
    both = sorted(p for p in v.both if seen(p) and not v.is_doc(p))
    cut = {p for p in both if (v.raw("ours", p) is None) != (v.raw("theirs", p) is None)}      # 한쪽이 지우고 다른 쪽이 고쳤다
    whole = [f"{p}({'들어온 쪽' if p in v.vs_ours else '우리 쪽'} 그대로)" for p in both if p not in cut and (p in v.vs_ours) != (p in v.vs_theirs)]
    out: list[Item] = []
    plain = lambda side, p: (v.raw(side, p) or b"").replace(b"\r\n", b"\n")
    fresh: dict[str, list[str]] = {}                                      # 결과에만 있는 파일(이름마다)
    for q in set(v.files("result")).difference(*map(v.files, ("base", "ours", "theirs"))) if dropped else ():
        fresh.setdefault(_name(q), []).append(q)
    moved = {p: q for p in dropped if v.raw("base", p) is None for q in sorted(fresh.get(_name(p), ()))     # 폴더 이름을 바꾼 쪽으로 git 이 옮긴 새 파일
             if plain("result", q) == plain("ours" if p in v.ours_changed else "theirs", p)}
    dropped = [p for p in dropped if p not in moved]
    if moved:
        out.append(Item(9, INFO, t, f"자리를 옮긴 새 파일 {len(moved)}개: {_shown(f'{p} → {q}' for p, q in moved.items())}"))
    if dropped:
        out.append(Item(9, FAIL, t, f"한쪽만 고쳤는데 결과가 기점 그대로인 파일 {len(dropped)}개: {_shown(dropped)}"))
    if other:
        out.append(Item(9, WARN, t, f"한쪽만 고쳤는데 결과가 그 판과 다른 파일 {len(other)}개: {_shown(other)} — 머지하며 고친 것이 맞는지 본다"))
    if whole:
        out.append(Item(9, WARN, t, f"양쪽이 고쳤는데 결과가 한쪽 판 그대로인 파일 {len(whole)}개: {_shown(whole)} — 다른 쪽의 변경이 하나도 없다"))
    mixed = [p for p in both if (p in cut or p in v.vs_ours and p in v.vs_theirs) and not v.markers(p)]
    absent = [p for p in mixed if p not in cut and v.raw("result", p) is None]
    unread = [p for p in mixed if p not in cut and p not in absent and v.texts(p).result is None]
    if absent:
        out.append(Item(9, WARN, t, f"양쪽이 고쳤는데 결과에 없는 파일 {len(absent)}개: {_shown(absent)} — 지운 것이 맞는지 본다"))
    for p in mixed:
        out += _lost_items(9, t, p, v.texts(p), WARN)
    if unread:
        out.append(Item(9, INFO, t, f"글로 읽지 못해 대 보지 못한 파일 {len(unread)}개(UTF-8 글이 아니다): {_shown(unread)}"))
    return out or [Item(9, OK, t, f"양쪽이 고친 파일 {len(both)}개 · 한쪽만 고친 파일 {len(v.ours_changed ^ v.theirs_changed)}개 — 빠진 변경 없음")]
