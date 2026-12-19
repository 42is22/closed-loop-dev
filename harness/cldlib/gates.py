# -*- coding: utf-8 -*-
"""설정의 게이트를 돌린다 — 같은 group 은 동시에, group 은 오름차순으로.

판정(``judge``): 시간 초과 · exit 코드 · ``reject``(출력에 있으면 실패) · ``expect``(출력에 있어야 통과) ·
``count``(수를 뽑아 ``count_min`` · ``count_eq`` 와 대 본다) 순서다. 앞에서 실패하면 그 사유를 쓴다.
선택(``select``): 전부 · ``--only`` · ``--changed <base>``(바뀐 파일에 ``watches`` 가 맞는 게이트와 ``watches`` 없는 게이트).
``gates plan`` 은 돌지 않고 같은 ``select`` 로 고른 것 · 뺀 것 · 이유를 표로 낸다(S8 · T-43). ``--changed`` 에서 ``watches`` 를 단
게이트가 0 개면 선택에 ⚠ 를 싣는다(``Selection.warnings`` — plan · run 이 같은 글을 낸다).
출력: ``<out>/<name>.log`` (stdout+stderr) · ``<out>/summary.txt`` (한 줄씩 — 이름 · 판정 · exit · 초 · 마지막 판정 줄) ·
``<out>/summary.json`` (증거 — 하네스 판 · HEAD · 작업 트리 지문 · git 공통 폴더와 저장소 안 자리 · 고른 방법 · ``--changed`` 기점 커밋과 바뀐 파일 · 게이트별 결과와 소요).
게이트 명령은 인자 목록으로 부른다(셸을 거치지 않는다).
"""
from __future__ import annotations

import datetime as _dt
import fnmatch
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Optional

from . import __version__
from . import tree as treemod
from .config import Config, Gate

VERDICT_HINT = re.compile(r"(통과|PASS|OK|FAIL|실패|불일치|일치|error|passed|failed)", re.IGNORECASE)
REPLACE_TRIES = 5    # summary.json 바꿔 달기 시도(0.2초 간격)
NO_WATCHES_WARN = "watches 를 단 게이트가 없어 전부 고른다 — 게이트에 watches 를 달아야 --changed 가 바뀐 파일로 좁힌다"   # S8 T-43 ②
ONLY_SKIP_REASON = "--only 에 없음"
# 지문에 넣는 칸 — 판정 · 돌리는 것에 닿는 칸. group(순서) · timeout(PASS 의 뜻이 같다) · watches(고르기)는 넣지 않는다(T-25 ③)
DIGEST_FIELDS = ("name", "cmd", "cwd", "env", "expect", "reject", "count", "count_min", "count_eq", "needs_git")


def definition_digest(gates: tuple[Gate, ...]) -> str:
    """설정의 게이트 정의 전부(고른 것만이 아니다)의 sha256. 읽은 Gate 값으로 만든다 — 기본값 · 줄 끝 · TOML 철자는
    지문을 바꾸지 않는다. 게이트 순서와 env 순서도 바꾸지 않는다(정렬). 단 이름 없는 게이트는 자리 번호 이름(gate1 · …)을 받아 순서가 지문에 든다(S12 비평 INV-3). 경로 칸(cwd)은 설정 글자 그대로다(루트와 무관)."""
    rows = sorted(json.dumps({k: (sorted(g.env) if k == "env" else getattr(g, k)) for k in DIGEST_FIELDS},
                             ensure_ascii=False, sort_keys=True) for g in gates)
    return hashlib.sha256("\n".join(rows).encode("utf-8", "surrogatepass")).hexdigest()


@dataclass(frozen=True)
class GateResult:
    name: str
    ok: bool
    exit: Optional[int]
    seconds: float
    note: str
    count: Optional[int] = None   # count 칸으로 뽑은 수(칸이 없거나 못 뽑으면 None)
    reason: str = ""              # 고른 이유(summary.json selected_reason)


@dataclass(frozen=True)
class Selection:
    """돌릴 게이트와 고른 이유. ``by`` 는 ``all`` · ``only:<이름들>`` · ``changed:<base>`` 다.
    ``warnings`` 는 선택에 붙는 ⚠ 글(``--changed`` 인데 ``watches`` 를 단 게이트가 0 개 — ``gates plan`` · ``gates run`` 이 낸다)."""

    by: str
    run: tuple[tuple[Gate, str], ...]               # (게이트, 고른 이유) — 설정 순서
    skipped: tuple[tuple[Gate, str], ...] = ()      # (게이트, 건너뛴 이유) — --changed 의 watches 밖 · --only 밖
    warnings: tuple[str, ...] = ()


def select(cfg: Config, only: Optional[list[str]] = None, changed: Optional[list[str]] = None, base: str = "") -> Selection:
    """돌릴 게이트를 고른다(``gates run`` · ``gates plan`` 이 함께 쓴다).

    Args:
        cfg: 설정.
        only: 이름 목록(``--only``). 설정에 없는 이름이면 ValueError. 목록에 없는 게이트는 ``skipped`` 다(S8).
        changed: 바뀐 파일(``--changed`` · 저장소 루트 기준). None 이면 고르지 않는다. ``watches`` 는 fnmatch 로 대 본다
            (``[verify.lenses]`` 와 같다 — ``*`` 는 ``/`` 도 넘는다). ``watches`` 를 단 게이트가 0 개면 전부 고르고 ⚠ 를 싣는다.
        base: ``--changed`` 의 기점(``by`` 에 적는다).
    """
    if only:
        missing = sorted(set(only) - {g.name for g in cfg.gates})
        if missing:
            raise ValueError(f"설정에 없는 게이트: {missing}")
        return Selection("only:" + ",".join(only), tuple((g, "only") for g in cfg.gates if g.name in only),
                         tuple((g, ONLY_SKIP_REASON) for g in cfg.gates if g.name not in only))
    if changed is None:
        return Selection("all", tuple((g, "all") for g in cfg.gates))
    run: list[tuple[Gate, str]] = []
    skipped: list[tuple[Gate, str]] = []
    for g in cfg.gates:
        if not g.watches:
            run.append((g, "watches 없음 — 늘 돈다"))
            continue
        hit = next(((f, p) for p in g.watches for f in changed if fnmatch.fnmatch(f, p)), None)
        if hit:
            run.append((g, f"watches 적중: {hit[0]} ~ {hit[1]}"))
        else:
            skipped.append((g, f"watches 에 맞는 바뀐 파일 없음(바뀐 파일 {len(changed)})"))
    warn = () if not cfg.gates or any(g.watches for g in cfg.gates) else (NO_WATCHES_WARN,)   # 게이트 0 개는 require_gates 가 거부한다
    return Selection(f"changed:{base}", tuple(run), tuple(skipped), warn)


def require_gates(cfg: Config, sel: Selection) -> None:
    """돌릴 게이트가 없는 설정이면 ValueError(``gates run`` · ``gates plan`` 이 같은 글로 exit 2). ``--changed`` 로 고른 0 개는 정당하다."""
    if not cfg.gates or (not sel.run and not sel.by.startswith("changed:")):   # --changed 로 고른 0개는 정당하다(cli 가 ⚠)
        raise ValueError("돌릴 게이트가 없다 — .cld/config.toml 의 [[gates]] 를 채운다")


def _count(pat: str, text: str) -> tuple[Optional[int], str]:
    """``pat`` 의 마지막 일치에서 첫 그룹을 정수로 뽑는다. 못 뽑으면 (None, 까닭)."""
    last = None
    for last in re.finditer(pat, text):
        pass
    if last is None:
        return None, ""
    raw = last.group(1)
    try:
        return int(raw), ""
    except (TypeError, ValueError):   # 그룹이 일치에 들지 않았다(None) · 정수가 아닌 글
        return None, f" — 마지막 일치의 그룹 {raw!r} 은 정수가 아니다"


def judge(g: Gate, code: Optional[int], timed_out: bool, text: str) -> tuple[bool, str, Optional[int]]:
    """게이트 하나를 판정한다 — 시간 초과 · exit 코드 · reject · expect · count 순서. 앞에서 실패하면 그 사유를 쓴다.

    Returns:
        (통과, 사유 또는 마지막 판정 줄, 뽑은 수). 수는 ``count`` 칸이 있으면 판정과 무관하게 뽑아 둔다(증거).
    """
    n, why = _count(g.count, text) if g.count else (None, "")
    hint = next((l.strip() for l in reversed(text.splitlines()) if VERDICT_HINT.search(l)), "")
    if timed_out:
        return False, f"시간 초과 {g.timeout}s", n
    if code != 0:
        return False, hint[:160], n
    if g.reject:
        m = re.search(g.reject, text)
        if m:
            return False, f"금지 문구: {m.group(0)[:80]!r}", n
    if g.expect and not re.search(g.expect, text):
        return False, f"기대 문구 없음 expect={g.expect!r}", n
    if g.count:
        if n is None:
            return False, f"수 없음 count={g.count!r}{why}", None
        if g.count_min is not None and n < g.count_min:
            return False, f"수 {n}, 기대 ≥{g.count_min}", n
        if g.count_eq is not None and n != g.count_eq:
            return False, f"수 {n}, 기대 = {g.count_eq}", n
        return True, (f"수 {n} · {hint}" if hint else f"수 {n}")[:160], n
    return True, hint[:160], n


# --tree 때 모든 게이트의 환경에서 지운다 — 호출자(git 훅 · 셸)의 저장소 지정이 깨끗한 트리 격리를 깨지 않게
GIT_LOCATING_ENV = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES",
                    "GIT_COMMON_DIR", "GIT_NAMESPACE", "GIT_PREFIX")


def _run_one(cfg: Config, g: Gate, out_dir: str, git_env: tuple[tuple[str, str], ...]) -> GateResult:
    log = os.path.join(out_dir, f"{g.name}.log")
    env = dict(os.environ)
    env.pop("CLD_TREE_REV", None)       # 부른 쪽(중첩 실행 · 셸)의 옛 값이 새지 않게 — --tree 의 needs_git 게이트만 받는다(S12 비평 INV-1)
    if git_env:                         # --tree 때만 비어 있지 않다(GIT_DIR · GIT_WORK_TREE · CLD_TREE_REV)
        for k in GIT_LOCATING_ENV:
            env.pop(k, None)
        # 트리 위 폴더로 .git 을 찾아 올라가지 않게 한다(--out 이 어떤 git 작업 트리 안이어도 그 저장소를 잡지 않는다)
        ceiling = os.path.dirname(os.path.abspath(cfg.root))
        env["GIT_CEILING_DIRECTORIES"] = os.pathsep.join(filter(None, (ceiling, env.get("GIT_CEILING_DIRECTORIES"))))
    env.setdefault("PYTHONIOENCODING", "utf-8")
    env.update(dict(g.env))
    if g.needs_git:
        env.update(dict(git_env))
    cwd = cfg.path(g.cwd)
    t0 = time.monotonic()
    try:
        with open(log, "wb") as f:
            p = subprocess.run(list(g.cmd), cwd=cwd, env=env, stdout=f, stderr=subprocess.STDOUT, timeout=g.timeout)
        code: Optional[int] = p.returncode
        timed_out = False
    except subprocess.TimeoutExpired:
        code, timed_out = None, True
    except OSError as e:
        with open(log, "ab") as f:
            f.write(f"\n[cld] 실행 실패: {e}\n".encode("utf-8"))
        return GateResult(g.name, False, None, time.monotonic() - t0, f"실행 실패: {e}")
    dt = time.monotonic() - t0
    text = Path(log).read_bytes().replace(b"\x00", b"").decode("utf-8", errors="replace")
    ok, note, n = judge(g, code, timed_out, text)
    return GateResult(g.name, ok, code, dt, note, n)


def _now() -> str:
    return _dt.datetime.now().astimezone().isoformat(timespec="seconds")


def _write_json(path: str, obj: dict) -> None:
    """summary.json 을 고유한 임시 파일에 쓰고 바꿔 단다(중간에 죽어도 반쯤 쓴 파일이 남지 않는다).

    UTF-8 이 아닌 파일 이름(surrogateescape 로 푼 경로)은 ``\\udcXX`` 이스케이프로 적는다. Windows 에서 다른 프로그램이
    summary.json 을 열고 있으면 바꿔 달기가 막힌다 — 짧게 다시 해 보고, 그래도 안 되면 경로를 담은 RuntimeError(exit 2).
    """
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix="summary.", suffix=".cldtmp")
    with open(fd, "w", encoding="utf-8", errors="backslashreplace", newline="\n") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
        f.write("\n")
    for _ in range(REPLACE_TRIES):
        try:
            os.replace(tmp, path)
            return
        except PermissionError as e:
            last = e
            time.sleep(0.2)
    raise RuntimeError(f"summary.json 을 바꿔 달지 못했다(다른 프로그램이 열고 있다): path={path} 시도={REPLACE_TRIES} "
                       f"error={last} — 새 내용은 {tmp} 에 있다")


def run(cfg: Config, out_dir: str, only: Optional[list[str]] = None, *, sel: Optional[Selection] = None,
        git_env: tuple[tuple[str, str], ...] = (), tree_rev: Optional[str] = None, eol: Optional[str] = None,
        overlay: bool = False, state: Optional[treemod.RepoState] = None, source_root: Optional[str] = None,
        changed_base: Optional[str] = None, changed_files: Optional[list[str]] = None) -> list[GateResult]:
    """게이트를 돌려 결과 목록을 돌려준다.

    Args:
        cfg: 게이트를 돌 설정(``--tree`` 면 풀린 트리의 설정 — 루트가 그 트리다).
        out_dir: 로그 · summary 폴더.
        only: 이름 목록(``sel`` 이 없을 때만 쓴다).
        sel: ``select`` 의 결과. 없으면 ``select(cfg, only)``.
        git_env: ``needs_git`` 게이트에 넣는 환경(``--tree`` 때 GIT_DIR · GIT_WORK_TREE · CLD_TREE_REV). 비어 있지 않으면 모든 게이트의
            환경에서 호출자의 ``GIT_LOCATING_ENV`` 를 먼저 지운다.
        tree_rev · eol · overlay: ``--tree`` 로 푼 커밋 · 줄 끝 · 덧씌움(summary.json ``tree`` · ``eol`` · ``overlay``).
        state: 저장소 상태(summary.json ``head`` · ``dirty`` · ``dirty_digest`` · ``state_error``). 없으면 ``cfg.root`` 에서 읽는다.
        source_root: 게이트를 부른 설정 루트(summary.json ``source_root`` — ``--tree`` 면 ``root`` 는 풀린 트리다). 없으면 ``cfg.root``.
        changed_base: ``--changed`` 의 기점을 실행 때 푼 커밋 해시(summary.json ``changed_base`` · ``ship check`` 5 가 장부 head 와
            대 본다 · S8). ``--changed`` 가 아니거나 커밋으로 풀지 못했으면 None.
        changed_files: ``--changed`` 의 바뀐 파일(summary.json ``changed_files`` · ``check`` 5 가 문서만 바꾼 실행을 가린다 · T-58).
            ``--changed`` 가 아니면 None.
    """
    sel = sel or select(cfg, only)
    require_gates(cfg, sel)
    state = state or treemod.repo_state(cfg.root)
    gates = [g for g, _ in sel.run]
    reasons = [why for _, why in sel.run]
    os.makedirs(out_dir, exist_ok=True)
    summary = os.path.join(out_dir, "summary.txt")
    seat = treemod.seat(source_root or cfg.root)
    if (tree_rev is None or overlay) and treemod.incomplete(source_root or cfg.root):
        seat = None      # 파일이 빠진 폴더의 실행은 그 폴더의 증거로만 쓴다
    evidence = {
        "harness": __version__,
        "root": cfg.root,
        "source_root": source_root or cfg.root,
        "git_common_dir": seat.common if seat else None,      # 둘이 같으면 다른 워크트리의 증거도 받는다(A-02 · evidence)
        "git_prefix": seat.prefix if seat else None,
        "tree": tree_rev,
        "eol": (eol or "repo") if tree_rev else None,
        "overlay": overlay,
        "head": state.head,
        "dirty": state.dirty,
        "dirty_digest": state.dirty_digest,
        "state_error": state.error,
        "started": _now(),
        "finished": None,          # 끝나기 전에 멈추면 null 로 남는다(앞 실행의 summary.json 을 먼저 덮는다)
        "selected_by": sel.by,
        "changed_base": changed_base,
        "changed_files": changed_files,
        "gates_digest": definition_digest(cfg.gates),   # T-25 ③ — 이 실행을 부른 설정의 게이트 정의 전부
        "gates": [],
        "skipped": [{"name": g.name, "reason": why} for g, why in sel.skipped],
    }
    _write_json(os.path.join(out_dir, "summary.json"), evidence)
    results: list[GateResult] = []
    with open(summary, "w", encoding="utf-8") as s:
        s.write(f"start {time.strftime('%Y-%m-%d %H:%M:%S')} root={cfg.root}\n")
        for g, why in sel.skipped:
            s.write(f"[SKIP] {g.name} :: {why}\n")
    for grp in sorted({g.group for g in gates}):
        idx = [i for i, g in enumerate(gates) if g.group == grp]     # 이름이 같은 게이트도 제 이유를 잃지 않게 순번으로 잇는다
        with ThreadPoolExecutor(max_workers=len(idx)) as ex:
            res = list(ex.map(lambda i: _run_one(cfg, gates[i], out_dir, git_env), idx))
        res = [GateResult(r.name, r.ok, r.exit, r.seconds, r.note, r.count, reasons[i]) for i, r in zip(idx, res)]
        results += res
        with open(summary, "a", encoding="utf-8") as s:
            for r in res:
                s.write(f"[{'PASS' if r.ok else 'FAIL'}] group={grp} {r.name} exit={r.exit} {r.seconds:.0f}s :: {r.note}\n")
    with open(summary, "a", encoding="utf-8") as s:
        s.write(f"done {time.strftime('%H:%M:%S')} pass={sum(r.ok for r in results)}/{len(results)}\n")
    evidence["finished"] = _now()
    evidence["gates"] = [{"name": r.name, "ok": r.ok, "exit": r.exit, "seconds": round(r.seconds, 3), "note": r.note,
                          "count": r.count, "selected_reason": r.reason} for r in results]
    _write_json(os.path.join(out_dir, "summary.json"), evidence)
    return results
