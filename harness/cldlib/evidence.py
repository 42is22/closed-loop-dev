# -*- coding: utf-8 -*-
"""게이트 증거(``<out>/summary.json``)를 읽고 판정한다 — ``check`` · ``ship check`` · ``verify record`` 가 쓴다.

필드 계약은 README «게이트» 표다(S3 · ``gates.run`` 이 쓴다). 여기서는 그 가운데 판정에 쓰는 필드만 읽는다.
판정은 둘이다.

- 작업 트리의 증거(``worktree_problem`` · ``check`` 5): 게이트가 지금의 작업 트리에서 돌았나. HEAD 와 지문이 같아야 한다.
  ``--only`` 로 고른 일부 실행은 끝내기 증거가 아니다(``--changed`` 는 watches 로 고른 정당한 선택 — S3 결정).
- 커밋의 증거(``commit_problem`` · ``verify record`` · ``ship check`` 5): 게이트가 커밋 하나에서 돌았나. 시험한 커밋
  (``--tree`` 면 그 rev, 아니면 head)이 맞고, 덧씌움이 아니며, ``--tree`` 가 아니면 작업 트리가 깨끗해야 한다
  (사용자 결정 2026-12-07). 출하 증거는 HEAD 에서 전부 돈 실행(``selected_by = all``) 하나이거나, 장부 마지막 head 에서
  전부 돈 실행과 HEAD 에서 ``--changed <그 head>`` 로 돈 실행의 짝이다(``ship_pair_problem`` · 사용자 결정 2026-12-09 · T-43).
  짝이면 ``--changed`` 기점(``changed_base``)이 장부 head 이고 두 커밋의 코드 내용이 같아야 한다. 짝의 HEAD 쪽은 고른
  게이트 0 개도 받는다(사용자 결정 2026-12-11 · S8 — 바뀐 파일이 어느 watches 에도 맞지 않은 기록 커밋).

어느 쪽이든 끝나지 않은 실행 · 고른 게이트 0 · FAIL 이 하나라도 있는 실행은 증거가 아니다. 0 개를 받는 자리는 둘뿐이다. 짝의 HEAD
쪽과, 문서만 바꾼 ``--changed`` 실행을 보는 ``check`` 5 다(사용자 결정 2026-12-20 · T-58 · ``checks._docs_only``). 게이트를 부른 설정 루트
(``source_root`` · 없으면 ``--tree`` 가 아닌 실행의 ``root``)가 지금 설정 루트여야 한다(한 git 저장소에 설정 루트가 둘이면
다른 프로젝트의 증거를 받지 않는다). 같은 폴더인지는 철자가 아니라 실체로 본다.
폴더가 달라도 같은 저장소의 다른 워크트리면 받는다(A-02 · 0.6.0). git 공통 폴더(``git_common_dir``)와 저장소 안 자리
(``git_prefix``)가 모두 같아야 한다. 이 두 값이 없는 증거(옛 증거 · 하위 모듈이나 sparse-checkout 파일이 빠진 폴더의 실행)는 전처럼
폴더로만 본다. 게이트를 건너뛴 ``--changed`` 증거도 받지 않는다. ``watches`` 는 정의 지문에 없어 워크트리마다 다를 수 있다.
무시된 파일(데이터 · 기준선)은 워크트리마다 다를 수 있고 지문에 없으므로, 부르는 쪽이 어느 폴더에서 돌았는지를 출력에 보인다(``where``).
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from typing import Optional

from . import tree
from .config import strip_git_prefix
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
    changed_base: Optional[str] = None   # --changed 기점을 실행 때 푼 커밋 해시(S8 — 0.4.0 앞 증거에는 없다)
    gates_digest: Optional[str] = None   # 게이트 정의 지문(T-25 ③ — 0.4.1 앞 증거에는 없다)
    git_common_dir: Optional[str] = None # 부른 설정 루트의 git 공통 폴더(A-02 — 0.6.0 앞 증거에는 없다)
    git_prefix: Optional[str] = None     # 부른 설정 루트의 저장소 안 자리(최상위면 빈 문자열)
    changed_files: Optional[tuple[str, ...]] = None   # --changed 의 바뀐 파일(T-58 — 0.6.0 앞 증거에는 없다)

    @property
    def empty_changed(self) -> bool:
        """끝까지 돌았고 ``--changed`` 로 고른 게이트가 0 개인 실행인가(끝나지 않은 실행도 gates 가 비었다)."""
        return bool(self.finished) and not self.gates and self.selected_by.startswith("changed:")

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
    files = _opt(js, "changed_files", list, path)
    return Summary(path=path, root=_opt(js, "root", str, path), source_root=_opt(js, "source_root", str, path),
                   head=_opt(js, "head", str, path), dirty=_opt(js, "dirty", bool, path),
                   dirty_digest=_opt(js, "dirty_digest", str, path), state_error=_opt(js, "state_error", str, path),
                   tree=_opt(js, "tree", str, path), overlay=bool(_opt(js, "overlay", bool, path)),
                   finished=_opt(js, "finished", str, path), selected_by=str(js.get("selected_by") or ""),
                   gates=tuple(gates), skipped=len(skipped) if isinstance(skipped, list) else 0,
                   changed_base=_opt(js, "changed_base", str, path), gates_digest=_opt(js, "gates_digest", str, path),
                   git_common_dir=_opt(js, "git_common_dir", str, path), git_prefix=_opt(js, "git_prefix", str, path),
                   changed_files=None if files is None else tuple(map(str, files)))


_same_dir = tree.same_dir


def _source(s: Summary) -> Optional[str]:
    """게이트를 부른 설정 루트. S3 판의 --tree 증거는 남기지 않았다(None — 대 보지 못한다)."""
    return s.source_root or (s.root if s.tree is None else None)


def _other_worktree(s: Summary, root: str) -> bool:
    """증거가 ``root`` 와 같은 저장소 · 같은 자리의 다른 워크트리 것인가. 자리를 남기지 않은 증거면 거짓."""
    if s.git_common_dir is None or s.git_prefix is None:
        return False
    now = tree.seat(root)
    return (now is not None and _same_dir(s.git_common_dir, now.common)
            and strip_git_prefix(s.git_prefix, now.prefix, os.name == "nt") == "")


def where(s: Summary, root: str) -> str:
    """증거가 어느 폴더에서 돌았는지(``check`` 5 · ``ship check`` 5 출력의 꼬리). 폴더를 남기지 않은 증거면 빈 문자열."""
    src = _source(s)
    if src is None:
        return ""
    return " · 이 폴더에서 돌았다" if _same_dir(src, root) else f" · 다른 워크트리에서 돌았다({src})"


def _run_problem(s: Summary, root: Optional[str], allow_empty: bool = False, digest: Optional[str] = None) -> Optional[str]:
    """실행 자체가 증거가 못 되는 까닭(끝나지 않음 · 0개 · FAIL · 다른 설정 루트). 없으면 None.

    ``allow_empty`` 는 고른 게이트 0 개도 받는다. ``ship check`` 5 짝의 HEAD 쪽(``--changed <장부 head>`` · S8)과, ``check`` 5 가 문서만
    바꾼 실행인지 이어서 볼 때(T-58)만 참이다.
    """
    if not s.finished:
        return "끝나지 않은 실행이다(finished 가 null) — 게이트를 끝까지 다시 돈다"
    if not s.gates and not allow_empty:
        return f"고른 게이트가 0 이다({s.selected_by}) — 돈 게이트가 없는 실행은 증거가 아니다"
    failed = [g.name for g in s.gates if not g.ok]
    if failed:
        return f"FAIL {len(failed)}/{len(s.gates)}: {', '.join(failed[:5])}"
    src = _source(s)
    if root is not None and src is not None and not _same_dir(src, root):
        if not _other_worktree(s, root):
            tail = "" if s.git_common_dir else "(저장소 자리를 남기지 않았다 — 0.6.0 앞 하네스이거나, 하위 모듈 · sparse-checkout 파일이 빠진 폴더다)"
            return f"다른 설정 루트에서 돈 증거다: 증거 source_root={src} · 지금 {root}{tail}"
        if s.skipped and s.selected_by.startswith("changed:"):
            return (f"다른 워크트리({src})에서 게이트 {s.skipped}개를 건너뛴 --changed 증거다 — 그 폴더의 watches 로 골랐다. "
                    "이 폴더에서 다시 돈다")
    if root is not None and src is None and s.tree is not None:
        return "부른 설정 루트를 남기지 않은 --tree 증거다(source_root 없음) — 이 하네스로 게이트를 다시 돈다"
    if digest is not None and s.gates_digest is not None and s.gates_digest != digest:   # T-25 ③ — 필드 없는 옛 증거는 호출자가 ℹ
        return (f"게이트 정의가 지금 설정과 다르다(증거 {s.gates_digest[:12]} · 지금 {digest[:12]}) — "
                "지금 설정으로 게이트를 다시 돈다")
    return None


def worktree_problem(s: Summary, now: RepoState, root: Optional[str] = None, digest: Optional[str] = None,
                     allow_empty: bool = False) -> Optional[str]:
    """게이트가 지금의 작업 트리(HEAD + 미커밋 변경)에서 돌았나. 아니면 그 까닭.

    ``--tree`` 실행은 그 rev 가 HEAD 이고, 작업 트리가 HEAD 와 다르면 ``--overlay`` 여야 한다.
    ``root`` 를 주면 ``--tree`` 가 아닌 실행의 root 가 그 폴더여야 한다. ``allow_empty`` 는 ``_run_problem`` 에 넘긴다.
    """
    why = _run_problem(s, root, allow_empty, digest)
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
    if s.dirty_digest != now.dirty_digest and root is not None and not _same_dir(_source(s) or root, root):
        return (f"다른 워크트리({_source(s)})에서 돈 증거인데 미커밋 변경이 여기와 다르다 — 추적하지 않는 파일은 내용이 같아도 "
                "다른 것으로 본다. 이 폴더에서 게이트를 다시 돈다")
    if s.dirty_digest != now.dirty_digest:
        return ("게이트 뒤 작업 트리가 바뀌었다(dirty_digest 다름) — 코드 · 문서를 다 쓴 뒤 게이트를 마지막으로 다시 돈다"
                "(게이트가 저장소 안에 산출물을 쓰면 .gitignore 에 넣는다)")
    if s.tree is not None and not s.overlay and now.dirty:
        return "--tree HEAD 는 커밋만 시험했다 — 작업 트리 변경을 넣으려면 --overlay 로 돈다"
    return None


def base_problem(s: Summary, base: str) -> Optional[str]:
    """``--changed`` 실행의 기점이 커밋 ``base``(전체 해시)인가. 아니면 그 까닭. 전부 돈 실행은 기점이 없어도 된다.

    기점이 다르면 고른 게이트가 이번 변경을 덜 봤을 수 있다. 앞 커밋이어도 같다(되돌린 변경은 앞 기점에서 보이지 않는다).
    """
    if not s.selected_by.startswith("changed:") or s.changed_base == base:
        return None
    have = "기점 커밋을 남기지 않았다(changed_base 없음)" if s.changed_base is None else f"기점이 {s.changed_base[:12]} 다"
    return f"--changed 실행의 {have} — 대 보는 판은 {base[:12]} 다. `gates run --changed {base[:12]}` 로 다시 돈다"


def commit_problem(s: Summary, commit: str, need_all: bool = False, root: Optional[str] = None,
                   allow_empty: bool = False, digest: Optional[str] = None) -> Optional[str]:
    """게이트가 커밋 ``commit``(전체 해시) 하나에서 돌았나. 아니면 그 까닭(사용자 결정 2026-12-07 — 커밋의 증거만).
    ``allow_empty`` 는 ``_run_problem`` 에 넘긴다(짝의 HEAD 쪽만)."""
    why = _run_problem(s, root, allow_empty, digest)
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
        return (f"전부 돈 실행이 아니다({s.selected_by}) — 출하 증거는 HEAD 에서 --only · --changed 없이 돈 실행이거나, "
                "장부 마지막 head 에서 전부 돈 폴더(--base-gates)와 함께 준 `--changed <장부 head>` 실행이다")
    return None


def pair_head_problem(head_run: Summary, ledger_head: str, head: str, same_code: bool,
                      root: Optional[str] = None, digest: Optional[str] = None) -> Optional[str]:
    """``ship check`` 5 짝의 HEAD 쪽과 그 사이 코드. 없으면 None(사용자 결정 2026-12-09 · T-43 ⓪ 둘째).

    장부 head 의 전부 실행(``pair_base_problem``)보다 먼저 본다. 여기서 걸리면 장부 head 에서 긴 전부 실행을 다시 돌아도
    짝이 서지 않기 때문이다(S8 검토). 코드 내용 다름을 맨 앞에 본다. 증거를 다시 돌아도 풀리지 않는 사유다(S8 다시 검토).

    Args:
        head_run: HEAD 에서 ``--changed <장부 head>`` 로 돈 실행(``--gates``). 고른 게이트 0 개도 받는다(2026-12-11).
        ledger_head: 장부 마지막 줄 head 의 커밋 해시(전체).
        head: 지금 HEAD 커밋 해시(전체).
        same_code: 장부 head 와 HEAD 의 코드(``code_paths``) 내용이 같은가(``ledger.since`` · ``ship check`` 4 와 같은 기준).
    """
    if not same_code:
        return (f"장부 head({ledger_head[:12]})와 HEAD 의 코드 내용이 다르다 — 그 사이 코드 커밋은 독립 검증이 보지 않았다"
                "(4 도 ✗). 그 커밋까지 검증을 다시 하고 장부 줄을 더한다")
    if not head_run.selected_by.startswith("changed:"):
        return (f"HEAD 의 증거(--gates)가 --changed 실행이 아니다({head_run.selected_by or '고른 방법 없음'}) — "
                f"짝의 HEAD 쪽은 `gates run --changed {ledger_head[:12]}` 로 돈다")
    why = commit_problem(head_run, head, root=root, allow_empty=True, digest=digest)
    if why:
        return f"HEAD 의 증거(--gates): {why}"
    if head_run.changed_base is None:
        return ("HEAD 의 증거(--gates)가 --changed 기점 커밋을 남기지 않았다(summary.json changed_base 없음 — 0.4.0 앞 하네스이거나 "
                f"기점을 커밋으로 풀지 못했다) — 이 하네스로 `gates run --changed {ledger_head[:12]}` 를 다시 돈다")
    if head_run.changed_base != ledger_head:
        return (f"HEAD 의 증거(--gates)의 --changed 기점({head_run.changed_base[:12]})이 장부 head({ledger_head[:12]})가 아니다 — "
                f"`gates run --changed {ledger_head[:12]}` 로 다시 돈다")
    return None


def pair_base_problem(base: Summary, ledger_head: str, root: Optional[str] = None, digest: Optional[str] = None) -> Optional[str]:
    """``ship check`` 5 짝의 장부 head 쪽(``--base-gates``). 장부 head 커밋에서 ``--only`` · ``--changed`` 없이 돈 실행이어야 한다."""
    why = commit_problem(base, ledger_head, root=root, digest=digest)
    if why:
        return f"장부 head 의 증거(--base-gates): {why}"
    if base.selected_by != "all":
        return (f"장부 head 의 증거(--base-gates)가 전부 돈 실행이 아니다({base.selected_by}) — "
                f"장부 head({ledger_head[:12]})에서 --only · --changed 없이 돈 폴더를 준다")
    return None


def ship_pair_problem(base: Summary, head_run: Summary, ledger_head: str, head: str, same_code: bool,
                      root: Optional[str] = None) -> Optional[str]:
    """``ship check`` 5 의 짝 증거가 출하 증거가 못 되는 까닭. 없으면 None. 코드 · HEAD 쪽을 먼저, 장부 head 쪽을 뒤에 본다."""
    return pair_head_problem(head_run, ledger_head, head, same_code, root) or pair_base_problem(base, ledger_head, root)
