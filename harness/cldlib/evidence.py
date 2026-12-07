# -*- coding: utf-8 -*-
"""게이트 증거(``<out>/summary.json``)를 읽고 판정한다 — ``check`` · ``ship check`` · ``verify record`` 가 쓴다.

필드 계약은 README «게이트» 표다(S3 · ``gates.run`` 이 쓴다). 여기서는 그 가운데 판정에 쓰는 필드만 읽는다.
판정은 둘이다.

- 작업 트리의 증거(``worktree_problem`` · ``check`` 5): 게이트가 지금의 작업 트리에서 돌았나. HEAD 와 지문이 같아야 한다.
  ``--only`` 로 고른 일부 실행은 끝내기 증거가 아니다(``--changed`` 는 watches 로 고른 정당한 선택 — S3 결정).
- 커밋의 증거(``commit_problem`` · ``verify record`` · ``ship check`` 5): 게이트가 커밋 하나에서 돌았나. 시험한 커밋
  (``--tree`` 면 그 rev, 아니면 head)이 맞고, 덧씌움이 아니며, ``--tree`` 가 아니면 작업 트리가 깨끗해야 한다
  (사용자 결정 2026-12-07). 출하 증거는 전부 돈 실행(``selected_by = all``)이어야 한다.

어느 쪽이든 끝나지 않은 실행 · 고른 게이트 0 · FAIL 이 하나라도 있는 실행은 증거가 아니다. 게이트를 부른 설정 루트
(``source_root`` · 없으면 ``--tree`` 가 아닌 실행의 ``root``)가 지금 설정 루트여야 한다(한 git 저장소에 설정 루트가 둘이면
다른 프로젝트의 증거를 받지 않는다). 같은 폴더인지는 철자가 아니라 실체로 본다.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from typing import Optional

from .tree import RepoState


class EvidenceError(ValueError):
    """summary.json 이 없거나 계약과 다르다."""


@dataclass(frozen=True)
class GateEv:
    name: str
    ok: bool


@dataclass(frozen=True)
class Summary:
    """summary.json 의 판정 필드."""

    path: str
    root: Optional[str]
    source_root: Optional[str]    # 게이트를 부른 설정 루트(S4 — 없으면 root 를 쓴다)
    head: Optional[str]
    dirty: Optional[bool]
    dirty_digest: Optional[str]
    state_error: Optional[str]
    tree: Optional[str]
    overlay: bool
    finished: Optional[str]
    selected_by: str
    gates: tuple[GateEv, ...]
    skipped: int

    @property
    def passed(self) -> int:
        return sum(g.ok for g in self.gates)

    @property
    def tally(self) -> str:
        """판정 요약(``41/41``). 전부 돈 실행이 아니면 고른 방법을 붙인다(``3/3 · changed:abc``)."""
        tail = "" if self.selected_by == "all" else f" · {self.selected_by}"
        return f"{self.passed}/{len(self.gates)}{tail}"


def _opt(js: dict, key: str, kind: type, path: str):
    v = js.get(key)
    if v is not None and (not isinstance(v, kind) or (kind is int and isinstance(v, bool))):
        raise EvidenceError(f"summary.json 의 {key} 꼴이 틀렸다: value={v!r} path={path}")
    return v


def load(gates_dir: str) -> Summary:
    """``<gates_dir>/summary.json`` 을 읽는다. 없거나 꼴이 틀리면 EvidenceError(경로와 필드를 밝힌다)."""
    path = os.path.join(gates_dir, "summary.json")
    try:
        with open(path, encoding="utf-8") as f:
            js = json.load(f)
    except FileNotFoundError:
        raise EvidenceError(f"게이트 증거가 없다: {path} — `cld.py gates run --out <폴더>` 가 쓴다") from None
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as e:
        raise EvidenceError(f"summary.json 을 읽지 못했다: path={path} error={e}") from None
    if not isinstance(js, dict) or not isinstance(js.get("gates"), list):
        raise EvidenceError(f"summary.json 꼴이 틀렸다(gates 목록 없음): path={path}")
    gates = []
    for g in js["gates"]:
        if not isinstance(g, dict) or not isinstance(g.get("ok"), bool):
            raise EvidenceError(f"summary.json 의 gates 원소 꼴이 틀렸다: value={g!r} path={path}")
        gates.append(GateEv(str(g.get("name")), g["ok"]))
    skipped = js.get("skipped", [])
    return Summary(path=path, root=_opt(js, "root", str, path), source_root=_opt(js, "source_root", str, path),
                   head=_opt(js, "head", str, path), dirty=_opt(js, "dirty", bool, path),
                   dirty_digest=_opt(js, "dirty_digest", str, path), state_error=_opt(js, "state_error", str, path),
                   tree=_opt(js, "tree", str, path), overlay=bool(_opt(js, "overlay", bool, path)),
                   finished=_opt(js, "finished", str, path), selected_by=str(js.get("selected_by") or ""),
                   gates=tuple(gates), skipped=len(skipped) if isinstance(skipped, list) else 0)


def _same_dir(a: str, b: str) -> bool:
    """같은 폴더인가 — 철자가 아니라 실체로(8.3 짧은 이름 · 정션 · 심볼릭 링크로 불러도 같다)."""
    try:
        return os.path.samefile(a, b)
    except OSError:                      # 한쪽이 없다(지운 사본 트리 등) — 실경로 철자로 대 본다
        return os.path.normcase(os.path.realpath(a)) == os.path.normcase(os.path.realpath(b))


def _run_problem(s: Summary, root: Optional[str]) -> Optional[str]:
    """실행 자체가 증거가 못 되는 까닭(끝나지 않음 · 0개 · FAIL · 다른 설정 루트). 없으면 None."""
    if not s.finished:
        return "끝나지 않은 실행이다(finished 가 null) — 게이트를 끝까지 다시 돈다"
    if not s.gates:
        return f"고른 게이트가 0 이다({s.selected_by}) — 돈 게이트가 없는 실행은 증거가 아니다"
    failed = [g.name for g in s.gates if not g.ok]
    if failed:
        return f"FAIL {len(failed)}/{len(s.gates)}: {', '.join(failed[:5])}"
    src = s.source_root or (s.root if s.tree is None else None)   # S3 판의 --tree 증거는 부른 루트를 남기지 않았다 — 대 보지 못한다
    if root is not None and src is not None and not _same_dir(src, root):
        return f"다른 설정 루트에서 돈 증거다: 증거 source_root={src} · 지금 {root}"
    if root is not None and src is None and s.tree is not None:
        return "부른 설정 루트를 남기지 않은 --tree 증거다(source_root 없음) — 이 하네스로 게이트를 다시 돈다"
    return None


def worktree_problem(s: Summary, now: RepoState, root: Optional[str] = None) -> Optional[str]:
    """게이트가 지금의 작업 트리(HEAD + 미커밋 변경)에서 돌았나. 아니면 그 까닭.

    ``--tree`` 실행은 그 rev 가 HEAD 이고, 작업 트리가 HEAD 와 다르면 ``--overlay`` 여야 한다.
    ``root`` 를 주면 ``--tree`` 가 아닌 실행의 root 가 그 폴더여야 한다.
    """
    why = _run_problem(s, root)
    if why:
        return why
    if s.selected_by.startswith("only:"):
        return f"일부 게이트만 돈 실행이다({s.selected_by}) — 끝낼 때는 --only 없이 돈다(--changed 는 된다)"
    if now.head is None:
        return "지금 저장소의 HEAD 를 읽지 못했다(git 저장소 · 커밋이 아니다)"
    if s.head != now.head:
        return f"다른 커밋에서 돈 증거다: 증거 head={str(s.head)[:12]} · 지금 HEAD={now.head[:12]}"
    if s.tree is not None and s.tree != now.head:
        return f"다른 커밋을 시험한 증거다(--tree {s.tree[:12]}) — 지금 HEAD 는 {now.head[:12]}"
    if s.dirty_digest is None or now.dirty_digest is None:
        why = s.state_error or now.error or "지문 없음"
        return f"작업 트리 지문이 없어 대 보지 못했다: {why}"
    if s.dirty_digest != now.dirty_digest:
        return ("게이트 뒤 작업 트리가 바뀌었다(dirty_digest 다름) — 코드 · 문서를 다 쓴 뒤 게이트를 마지막으로 다시 돈다"
                "(게이트가 저장소 안에 산출물을 쓰면 .gitignore 에 넣는다)")
    if s.tree is not None and not s.overlay and now.dirty:
        return "--tree HEAD 는 커밋만 시험했다 — 작업 트리 변경을 넣으려면 --overlay 로 돈다"
    return None


def commit_problem(s: Summary, commit: str, need_all: bool = False, root: Optional[str] = None) -> Optional[str]:
    """게이트가 커밋 ``commit``(전체 해시) 하나에서 돌았나. 아니면 그 까닭(사용자 결정 2026-12-07 — 커밋의 증거만)."""
    why = _run_problem(s, root)
    if why:
        return why
    tested = s.tree or s.head
    if tested != commit:
        what = f"--tree {s.tree[:12]}" if s.tree else f"head {str(s.head)[:12]}"
        return f"다른 커밋을 시험한 증거다({what}) — 기대 {commit[:12]}"
    if s.overlay:
        return "--overlay 실행은 커밋이 아니라 작업 트리를 시험했다 — `gates run --tree <rev>` 로 다시 돈다"
    if s.tree is None and s.dirty is not False:
        state = "모름" if s.dirty is None else "더러움"
        return f"작업 트리가 깨끗하지 않은 채 돈 증거다(dirty={state}) — 깨끗한 트리에서 돌거나 `gates run --tree <rev>` 로 돈다"
    if need_all and s.selected_by != "all":
        return f"전부 돈 실행이 아니다({s.selected_by}) — 출하 증거는 --only · --changed 없이 돈다"
    return None
