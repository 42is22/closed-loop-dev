# -*- coding: utf-8 -*-
"""``.cld/config.toml`` 을 찾고 읽는다.

설정은 대상 저장소 루트의 ``.cld/config.toml`` 하나다. 없으면 하네스 명령은 멈추고(ConfigError),
훅은 사건 cwd 와 ``CLAUDE_PROJECT_DIR`` 어디에서도 못 찾을 때 조용히 아무것도 하지 않는다(설치하지 않은 저장소를 방해하지 않는다).
파일이 있는데 읽지 못하면 하네스 명령은 멈추고, git 가드 훅만 기본 규칙(``GUARD_GIT_DEFAULT``)으로 돈다.

문서 셋(마스터 플랜 · 세션 프롬프트 · 인수인계)은 ``[docs]``(기본 셋)와 ``[docsets.<이름>]``(더 두는 셋)이다.
``tasks_dir`` · ``changelog`` 는 저장소 공통이라 ``[docs]`` 에만 둔다. 문서 경로는 저장소 루트 기준 상대 경로이거나
절대 경로(저장소 밖 문서)다.
"""
from __future__ import annotations

import dataclasses
import os
import re
import tomllib
from dataclasses import dataclass, field
from typing import Optional

CONFIG_REL = os.path.join(".cld", "config.toml")
GUARD_GIT_DEFAULT = True      # guard.git_write 기본값. 설정을 못 읽을 때 git 가드도 이 값으로 돈다
DEFAULT_SET_NAME = "main"     # [docs] name 기본값
DEFAULT_DONE_REGEX = r"^\W*(완료|done|✅)"   # [plan] done_regex 기본값: 상태 칸(볼드 뗌)의 첫 낱말이 완료면 끝난 행
DOCSET_KEYS = ("master_plan", "session_prompts", "handover", "state_column", "done_regex", "active", "decisions")
GATE_KEYS = ("name", "cmd", "group", "expect", "timeout", "cwd", "env",
             "reject", "count", "count_min", "count_eq", "watches", "needs_git")
# 표마다 읽는 키(T-13). 여기 없는 키는 읽지 않고 ℹ 로 알린다. [docsets.<이름>] 은 _docsets 가 거부하고, [verify.lenses] 는 키가 glob 이다
KNOWN_KEYS: dict[str, tuple[str, ...]] = {
    "project": ("name", "lang"),
    "docs": ("master_plan", "session_prompts", "handover", "tasks_dir", "changelog", "name", "active", "decisions"),
    "plan": ("state_column", "done_regex"),
    "prompt": ("header_max_lines", "ultracode_keyword", "total_warn_lines"),
    "handover": ("max_section_lines", "max_section_chars", "max_head_chars", "require_verdict", "required_lines"),
    "guard": ("git_write", "allow_commit", "push_branches", "extra_deny"),
    "hooks": ("session_start", "stop_reminder", "code_paths"),
    "verify": ("heavy_processes", "required_lenses", "lenses", "ledger", "evidence_dir", "criteria_paths"),
    "ship": ("version_file",),
    "issues": ("repo",),
}
TOP_KEYS = (*KNOWN_KEYS, "docsets", "gates")
SET_NAME_RE = re.compile(r"\w[\w.-]*")   # 셋 이름: 글자 · 숫자 · _ 로 시작하고 . · - 를 섞는 낱말(한글 가능 · 빈칸 · | · 앞 - 를 막는다)
# [verify] required_lenses 기본값: glob 적중과 무관하게 늘 내는 검증 관점. [] 를 주면 끈다(0.2.0 동작)
DEFAULT_REQUIRED_LENSES = (
    "게이트가 타지 않는 입구 — 스위치 · 설정 조각 · 도구 인자 · 설치 · 배포 경로",
    "출력 값 밖 — 창 · 자원 · 예외 경로",
    "환경 · 툴체인 변화 — 잠금 파일 · 빌드 스크립트 · 인터프리터 판",
)
# [issues] repo 의 꼴: gh 의 -R 인자와 같다(<owner>/<name> · GitHub Enterprise 면 앞에 <host>/)
ISSUES_REPO_RE = re.compile(r"(?:[\w.-]+/)?[\w.-]+/[\w.-]+", re.ASCII)
DEFAULT_LEDGER = "docs/cld-verify-ledger.md"     # [verify] ledger 기본값(저장소에 하나 — 검증 범위는 커밋이고 커밋은 셋을 가리지 않는다)
# [verify] criteria_paths 기본값: `check` 가 «판정 기준을 건드렸다» 로 보는 경로(fnmatch — * 는 / 도 넘는다)
DEFAULT_CRITERIA_PATHS = ("tests/**", "**/test_*.py", "test_*.py", "baseline/**")   # «test_*.py» — **/ 는 / 가 있어야 맞는다


class ConfigError(RuntimeError):
    """설정이 없거나 틀렸다."""


@dataclass(frozen=True)
class Gate:
    """게이트 한 단계. ``cmd`` 는 인자 목록이다(셸을 거치지 않는다).

    판정 순서는 시간 초과 · exit 코드 · ``reject`` · ``expect`` · ``count`` 다(``gates.judge``).
    """

    name: str
    cmd: tuple[str, ...]
    group: int = 1
    expect: str = ""          # 정규식 — 비어 있지 않으면 출력에 있어야 통과
    timeout: int = 1800       # 초
    cwd: str = "."            # 저장소 루트 기준
    env: tuple[tuple[str, str], ...] = ()
    reject: str = ""          # 정규식 — 비어 있지 않으면 출력에 없어야 통과(공허 통과 문구: «Ran 0 tests» 등)
    count: str = ""           # 정규식 — 첫 그룹으로 수를 뽑는다(마지막 일치). 못 뽑으면 실패
    count_min: Optional[int] = None   # 뽑은 수의 하한(count 필요)
    count_eq: Optional[int] = None    # 뽑은 수가 이 값이어야 한다(count 필요)
    watches: tuple[str, ...] = ()     # glob(fnmatch · [verify.lenses] 와 같다) — `gates run --changed` 때 고르는 데 쓴다. 없으면 늘 돈다
    needs_git: bool = False   # `gates run --tree` 때 GIT_DIR · GIT_WORK_TREE · CLD_TREE_REV 를 넣는다


@dataclass(frozen=True)
class DocSet:
    """문서 셋 하나. 경로는 설정에 적힌 그대로(저장소 루트 기준 상대 경로 또는 절대 경로)다."""

    name: str
    master_plan: str
    session_prompts: str
    handover: str
    state_column: str         # 마스터 플랜 Phase 표에서 상태를 읽는 열
    done_regex: str           # 상태 칸이 이 정규식에 맞으면 끝난 행(대소문자 무시 · search)
    active: bool = True       # 끝난 셋은 false — status · 훅이 보지 않는다(--set 으로는 고를 수 있다)
    default: bool = False     # [docs] 에서 온 기본 셋인가
    decisions: str = ""       # 결정 기록 문서(0.3.0). 비면 마스터 플랜 안의 «결정 기록» 절이다


@dataclass(frozen=True)
class Config:
    """읽은 설정. 경로는 설정에 적힌 그대로(저장소 루트 기준 상대 경로 또는 절대 경로) 둔다.

    ``master_plan`` · ``session_prompts`` · ``handover`` · ``plan_state_column`` · ``plan_done_regex`` 는
    ``set_name`` 셋을 가리킨다. ``load`` 가 돌려주는 값은 기본 셋을 가리키고, 다른 셋은 ``using`` 으로 바꿔 본다.
    """

    root: str
    project: str
    lang: str
    master_plan: str
    session_prompts: str
    handover: str
    tasks_dir: str
    changelog: str
    header_max_lines: int
    ultracode_keyword: str
    handover_max_lines: int
    guard_git: bool
    guard_extra_deny: tuple[str, ...]
    hook_session_start: bool
    hook_stop_reminder: bool
    code_paths: tuple[str, ...]
    heavy_processes: tuple[str, ...]
    lenses: tuple[tuple[str, str], ...]      # (glob, 관점 이름)
    gates: tuple[Gate, ...] = field(default_factory=tuple)
    plan_state_column: str = "상태"          # 마스터 플랜 Phase 표에서 상태를 읽는 열(기존 문서에 붙일 때 바꾼다)
    required_lenses: tuple[str, ...] = DEFAULT_REQUIRED_LENSES   # 늘 내는 검증 관점(빈 튜플이면 끈다)
    plan_done_regex: str = DEFAULT_DONE_REGEX                    # 끝난 행 판정(셋마다 덮어쓴다)
    set_name: str = DEFAULT_SET_NAME                             # 문서 필드가 가리키는 셋
    docsets: tuple[DocSet, ...] = ()                             # 기본 셋이 맨 앞
    notes: tuple[str, ...] = ()                                  # 읽지 않은 키(T-13) — 하네스 명령이 ℹ 로 알린다
    # S4 — 모두 선택이다. 키가 없으면 0.2.x 와 같다(판정 줄 검사 끔 · 크기는 경고만)
    prompt_total_warn_lines: int = 200                           # 조립본이 이 줄 수를 넘으면 prompt build 가 경고한다
    handover_max_chars: int = 3000                               # 항목 글자 수 권고 상한(넘으면 경고 · check 7 의 CHANGELOG 상한도 이 값)
    handover_max_head: int = 200                                 # 항목 머리 한 줄 글자 수 권고 상한(넘으면 경고)
    handover_require_verdict: bool = False                       # 판정 줄(«독립 검증: …»)이 없으면 handover check 실패
    handover_required_lines: tuple[str, ...] = ()                # 항목에 있어야 하는 줄의 정규식(없으면 실패)
    ledger: str = DEFAULT_LEDGER                                 # 검증 장부(저장소 루트 기준 상대 경로 또는 절대 경로)
    evidence_dir: str = ""                                       # 비지 않으면 verify scope 의 기본 --out 이 <여기>/V-NN_<head>/scope.md
    criteria_paths: tuple[str, ...] = DEFAULT_CRITERIA_PATHS     # check 6 — 판정 기준 경로
    ship_version_file: str = "VERSION"                           # ship check 1 — 판 파일
    decisions: str = ""                                          # 0.3.0 — set_name 셋의 결정 기록 문서(비면 마스터 플랜 안의 «결정 기록» 절)
    # 0.6.0 — 둘 다 없으면 커밋 · 푸시를 모두 막는다(0.5.0 과 같다). git_write = false 면 보지 않는다(gitallow)
    guard_allow_commit: bool = False                             # 에이전트의 새 커밋을 연다
    guard_push_branches: tuple[str, ...] = ()                    # 에이전트가 푸시할 수 있는 원격 브랜치 이름의 glob(fnmatch)
    issues_repo: str = ""                                        # 이슈 접수 저장소(스킬 cld-issue). 비면 쓰지 않는다. 하네스는 보이기만 한다

    def path(self, rel: str) -> str:
        """저장소 루트 기준 상대 경로를 절대 경로로. 절대 경로(저장소 밖 문서)는 그대로 둔다."""
        return os.path.normpath(os.path.join(self.root, rel))

    def docset(self, name: Optional[str] = None) -> DocSet:
        """이름의 셋. 이름이 None 이면 기본 셋이다. 모르는 이름(빈 문자열 포함)이면 셋 이름 목록과 함께 ConfigError."""
        if name is None:
            return next(d for d in self.docsets if d.default)
        for d in self.docsets:
            if d.name == name:
                return d
        raise ConfigError(f"모르는 문서 셋: {name!r} — 있는 셋: {', '.join(d.name for d in self.docsets)}")

    def active_sets(self) -> tuple[DocSet, ...]:
        """활성 셋(기본 셋이 먼저)."""
        return tuple(d for d in self.docsets if d.active)

    def using(self, ds: DocSet) -> "Config":
        """문서 필드가 ``ds`` 를 가리키는 설정. 나머지 값은 그대로다."""
        return dataclasses.replace(self, master_plan=ds.master_plan, session_prompts=ds.session_prompts, handover=ds.handover,
                                   plan_state_column=ds.state_column, plan_done_regex=ds.done_regex, set_name=ds.name,
                                   decisions=ds.decisions)


def _fs(path: str) -> str:
    """파일 시스템 호출에 줄 경로. Windows 에서 길면(240자 넘음) ``\\\\?\\`` 접두를 붙인다(T-19 ③).

    긴 경로 설정(LongPathsEnabled)이 꺼진 Windows 는 260자 넘는 경로의 isfile · open 이 실패한다. 그러면 훅이 설정을
    못 찾아 가드가 꺼진다(플러그인 설치). 접두를 붙인 절대 경로는 그 설정과 상관없이 열린다. 다른 OS · 짧은 경로는 그대로다.
    """
    if os.name != "nt" or len(path) <= 240 or path.startswith("\\\\?\\"):
        return path
    full = os.path.abspath(path)
    return "\\\\?\\UNC\\" + full[2:] if full.startswith("\\\\") else "\\\\?\\" + full


def strip_git_prefix(path: str, prefix: str, ignorecase: bool) -> Optional[str]:
    """git 최상위 기준 경로에서 설정 루트의 접두(``rev-parse --show-prefix``)를 뗀다. 설정 루트 밖이면 None(T-15).

    ``ignorecase``(git ``core.ignorecase``)가 참이면 접두의 대소문자를 가리지 않는다. ``--show-prefix`` 는 디스크의
    대소문자로 낸다. ``status`` 의 추적 파일과 ``diff`` 는 색인의 대소문자로, 추적하지 않는 파일은 디스크의 대소문자로 낸다.
    그래서 대소문자를 가리지 않는 파일 시스템에서는 접두와 경로의 대소문자가 다를 수 있다.
    다르면 바뀐 파일이 하나도 없는 것으로 보였다(S10 검토 🔴).
    """
    head = path[:len(prefix)]
    if head == prefix or (ignorecase and head.lower() == prefix.lower()):
        return path[len(prefix):]
    return None


def find_root(start: str) -> Optional[str]:
    """``start`` 에서 위로 올라가며 ``.cld/config.toml`` 이 있는 폴더를 찾는다. 없으면 None."""
    cur = os.path.abspath(start)
    while True:
        if os.path.isfile(_fs(os.path.join(cur, CONFIG_REL))):
            return cur
        parent = os.path.dirname(cur)
        if parent == cur:
            return None
        cur = parent


def _get(d: dict, dotted: str, default):
    node = d
    for k in dotted.split("."):
        if not isinstance(node, dict) or k not in node:
            return default
        node = node[k]
    return node


def _gate(raw: dict, idx: int, path: str) -> Gate:
    # 이름은 로그 파일 이름 · 출력 · summary.json 에 글자로 들어간다. 0.2.2 는 f-string 으로 글자가 된 값을 썼다 — 같게 둔다
    name = str(raw.get("name") or f"gate{idx}")
    cmd = raw.get("cmd")
    if not isinstance(cmd, list) or not cmd or not all(isinstance(c, str) for c in cmd):
        raise ConfigError(f"게이트 cmd 는 문자열 목록이어야 한다(셸을 거치지 않는다): gate={name} cmd={cmd!r} path={path}")
    env = raw.get("env", {})
    if not isinstance(env, dict):
        raise ConfigError(f"게이트 env 는 표여야 한다: gate={name} env={env!r} path={path}")
    group = raw.get("group", 1)
    timeout = raw.get("timeout", 1800)
    if not isinstance(group, int) or not isinstance(timeout, int) or timeout <= 0:
        raise ConfigError(f"게이트 group · timeout 은 정수(timeout > 0)여야 한다: gate={name} group={group!r} timeout={timeout!r} path={path}")
    # S3 칸 — 틀리면 공허 게이트가 되므로 읽을 때 막는다(목록 자리의 문자열은 T-09). expect 도 같다(T-28 — 0.3.0 까지는
    # str() 로 읽어 목록이 글자 클래스 정규식이 되어 늘 통과했고, 틀린 정규식은 judge 의 트레이스백이었다)
    expect = _regex(raw.get("expect", ""), f"게이트 {name} expect", path)
    reject = _regex(raw.get("reject", ""), f"게이트 {name} reject", path)
    count = _regex(raw.get("count", ""), f"게이트 {name} count", path)
    if count and re.compile(count).groups < 1:
        raise ConfigError(f"게이트 count 정규식에 그룹이 없다 — 수를 뽑을 그룹 하나를 둔다(예: 'Ran (\\d+) tests'): gate={name} count={count!r} path={path}")
    bounds: dict[str, Optional[int]] = {k: raw.get(k) for k in ("count_min", "count_eq")}
    for k, v in bounds.items():
        if v is not None and (isinstance(v, bool) or not isinstance(v, int)):
            raise ConfigError(f"게이트 {k} 는 정수여야 한다: gate={name} {k}={v!r} path={path}")
        if v is not None and not count:
            raise ConfigError(f"게이트 {k} 는 count(수를 뽑는 정규식)와 함께 쓴다: gate={name} path={path}")
    watches = _strs(raw.get("watches", []), f"게이트 {name} watches", path)
    needs_git = raw.get("needs_git", False)
    if not isinstance(needs_git, bool):
        raise ConfigError(f"게이트 needs_git 은 true 또는 false 여야 한다: gate={name} needs_git={needs_git!r} path={path}")
    return Gate(name=name, cmd=tuple(cmd), group=group, expect=expect, timeout=timeout,
                cwd=str(raw.get("cwd", ".")), env=tuple((str(k), str(v)) for k, v in env.items()),
                reject=reject, count=count, count_min=bounds["count_min"], count_eq=bounds["count_eq"],
                watches=tuple(watches), needs_git=needs_git)


def load(start: str = ".") -> Config:
    """설정을 읽는다. 없으면 ConfigError."""
    root = find_root(start)
    if root is None:
        raise ConfigError(f"{CONFIG_REL} 을 찾지 못했다(시작={os.path.abspath(start)}) — 먼저 `cld.py init` 을 돌린다")
    path = os.path.join(root, CONFIG_REL)
    try:
        with open(_fs(path), "rb") as f:
            data = f.read()
    except OSError as e:
        raise ConfigError(f"설정을 읽지 못했다: path={path} error={e}") from None
    return parse(data, root, path)


def parse(data: bytes, root: str, path: str) -> Config:
    """설정 파일 바이트를 ``load`` 와 같은 규칙으로 읽는다. 틀리면 ConfigError. 커밋된 설정(``verify record`` 힌트가 보는
    HEAD 판)도 이 규칙으로 읽어야 그 판으로 ``gates run --tree`` 를 돌 수 있다(S12 셋째 반증).

    Args:
        data: 설정 파일 바이트.
        root: 설정 루트(``.cld`` 의 부모).
        path: 오류 문구에 쓸 설정 경로.

    Returns:
        읽은 설정.
    """
    try:
        d = tomllib.loads(data.decode("utf-8"))   # tomllib.load 와 같다(BOM 은 TOMLDecodeError)
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as e:   # UTF-8 이 아닌 파일(cp949 · UTF-16)은 UnicodeDecodeError 다
        hint = " — 설정은 UTF-8 로 저장한다" if isinstance(e, UnicodeDecodeError) else ""
        raise ConfigError(f"설정을 읽지 못했다: path={path} error={e}{hint}") from None
    gates_raw = d.get("gates", [])
    if not isinstance(gates_raw, list):
        raise ConfigError(f"[[gates]] 는 표의 배열이어야 한다: path={path}")
    lenses_raw = _get(d, "verify.lenses", {})
    if not isinstance(lenses_raw, dict):
        raise ConfigError(f"[verify.lenses] 는 표여야 한다(glob = 관점): path={path}")
    extra_deny = _str_list(d, "guard.extra_deny", [], path)
    for pat in extra_deny:
        try:
            re.compile(pat)
        except (re.error, OverflowError, RecursionError) as e:   # 반복 수가 너무 큰 꼴 · 너무 깊은 중첩도 틀린 정규식이다
            raise ConfigError(f"guard.extra_deny 의 정규식이 틀렸다: pattern={pat!r} error={e} path={path}") from None
    required = _str_list(d, "verify.required_lenses", list(DEFAULT_REQUIRED_LENSES), path)
    # 목록 자리의 문자열은 글자로 쪼개져 조용히 받아들여졌다("src" → s · r · c). 이제 설정 오류다(T-09)
    lists = {k: _str_list(d, k, [], path) for k in ("hooks.code_paths", "verify.heavy_processes")}
    lists["verify.criteria_paths"] = _str_list(d, "verify.criteria_paths", list(DEFAULT_CRITERIA_PATHS), path)
    lists["handover.required_lines"] = [_regex(p, "handover.required_lines", path)
                                        for p in _str_list(d, "handover.required_lines", [], path)]
    git_write = _get(d, "guard.git_write", GUARD_GIT_DEFAULT)
    if not isinstance(git_write, bool):      # "" · [] · 0 을 거짓으로 읽으면 가드가 조용히 꺼진다(T-06)
        raise ConfigError(f"guard.git_write 는 true 또는 false 여야 한다: value={git_write!r} path={path}")
    allow_commit = _get(d, "guard.allow_commit", False)
    if not isinstance(allow_commit, bool):   # "false" 를 참으로 읽으면 커밋이 조용히 열린다
        raise ConfigError(f"guard.allow_commit 은 true 또는 false 여야 한다: value={allow_commit!r} path={path}")
    lists["guard.push_branches"] = _str_list(d, "guard.push_branches", [], path)
    if not all(p.strip() for p in lists["guard.push_branches"]):
        raise ConfigError(f"guard.push_branches 에 빈 이름이 있다: value={lists['guard.push_branches']!r} path={path}")
    verdict = _get(d, "handover.require_verdict", False)
    if not isinstance(verdict, bool):        # T-06 과 같은 꼴 — "" · 0 을 거짓으로 읽어 검사가 조용히 꺼지지 않게
        raise ConfigError(f"handover.require_verdict 는 true 또는 false 여야 한다: value={verdict!r} path={path}")
    # S4 키 — 꼴이 틀리면 검사가 조용히 꺼지거나(장부 «5» · 판 파일 «») 엉뚱한 경로를 본다. 읽을 때 막는다
    for key, default in (("verify.ledger", DEFAULT_LEDGER), ("ship.version_file", "VERSION"), ("verify.evidence_dir", ""),
                         ("docs.decisions", "")):
        v = _get(d, key, default)
        may_empty = key in ("verify.evidence_dir", "docs.decisions")
        if not isinstance(v, str) or (not may_empty and not v.strip()):
            raise ConfigError(f"{key} 는 {'' if may_empty else '비지 않은 '}문자열(경로)이어야 한다: value={v!r} path={path}")
    issues_repo = _get(d, "issues.repo", "")
    if not isinstance(issues_repo, str) or (issues_repo and not ISSUES_REPO_RE.fullmatch(issues_repo)):   # 주소 · 빈칸이면 gh 가 엉뚱한 곳을 본다
        raise ConfigError(f"issues.repo 는 '<owner>/<name>' 꼴 문자열이어야 한다(주소가 아니다): value={issues_repo!r} path={path}")
    for key in ("prompt.total_warn_lines", "handover.max_section_chars", "handover.max_head_chars"):
        v = _get(d, key, 1)
        if isinstance(v, bool) or not isinstance(v, int) or v < 0:
            raise ConfigError(f"{key} 는 0 이상의 정수여야 한다: value={v!r} path={path}")
    try:
        cfg = _build(d, root, gates_raw, lenses_raw, extra_deny, required, lists, path)
    except (TypeError, ValueError, AttributeError, OverflowError) as e:   # 값 꼴이 틀렸다(예: 정수 칸에 글자 · inf). 훅이 «설정 오류» 로 알 수 있게 바꾼다
        raise ConfigError(f"설정 값의 꼴이 틀렸다: path={path} error={e}") from None
    return dataclasses.replace(cfg, docsets=_docsets(d, cfg, path), notes=_unknown_keys(d, path))


def _unknown_keys(d: dict, path: str) -> tuple[str, ...]:
    """읽지 않는 키를 알림 문구로 모은다(T-13).

    옛 설정 호환(계획 §0.2)을 깨지 않으려고 오류로 막지 않는다. 하네스 명령이 stderr 에 ℹ 로 낸다(훅은 내지 않는다).
    ``[docs]`` 아래의 하위 표 · ``[docsets.<이름>]`` 의 모르는 키는 ``_docsets`` 가 설정 오류로 막으므로 여기서 세지 않는다.
    """
    notes: list[str] = []
    top = sorted(set(d) - set(TOP_KEYS))
    if top:
        notes.append(f"설정 최상위의 모르는 표 · 키 {top} 는 읽지 않는다 — 쓸 수 있는 표: {', '.join(TOP_KEYS)} path={path}")
    for table, keys in KNOWN_KEYS.items():
        t = d.get(table)
        if t is not None and not isinstance(t, dict):   # [[hooks]] · guard = false 꼴 — 표 전체를 읽지 않는다
            notes.append(f"[{table}] 는 표여야 하는데 {type(t).__name__} 다 — 읽지 않고 기본값으로 돈다 path={path}")
        if not isinstance(t, dict):
            continue
        extra = sorted(k for k in set(t) - set(keys) if not (table == "docs" and isinstance(t[k], dict)))
        if extra:
            hint = " · 기본 셋의 state_column · done_regex 는 [plan] 에 둔다" if table == "docs" and {"state_column", "done_regex"} & set(extra) else ""
            notes.append(f"[{table}] 의 모르는 키 {extra} 는 읽지 않는다 — 쓸 수 있는 키: {', '.join(keys)}{hint} path={path}")
    gates_raw = d.get("gates")
    for i, g in enumerate(gates_raw if isinstance(gates_raw, list) else [], 1):
        extra = sorted(set(g) - set(GATE_KEYS)) if isinstance(g, dict) else []
        if extra:
            name = g.get("name") or f"gate{i}"
            notes.append(f"[[gates]] {name} 의 모르는 키 {extra} 는 읽지 않는다 — 쓸 수 있는 키: {', '.join(GATE_KEYS)} path={path}")
    return tuple(notes)


def _regex(pat: object, key: str, path: str) -> str:
    """정규식 문자열 키를 읽고 컴파일해 본다. 틀리면 ConfigError."""
    if not isinstance(pat, str):
        raise ConfigError(f"{key} 는 정규식 문자열이어야 한다: value={pat!r} path={path}")
    try:
        re.compile(pat)
    except (re.error, OverflowError, RecursionError) as e:
        raise ConfigError(f"{key} 의 정규식이 틀렸다: pattern={pat!r} error={e} path={path}") from None
    return pat


def _docsets(d: dict, cfg: Config, path: str) -> tuple[DocSet, ...]:
    """``[docs]``(기본 셋)와 ``[docsets.<이름>]`` 을 읽는다. 기본 셋이 맨 앞이다.

    셋 이름은 ``SET_NAME_RE`` 낱말이다(``--set <이름>`` 과 프롬프트 안내 줄 · doctor 표에 그대로 들어간다).
    """
    name = _get(d, "docs.name", DEFAULT_SET_NAME)
    active = _get(d, "docs.active", True)
    if not isinstance(name, str) or not SET_NAME_RE.fullmatch(name) or not isinstance(active, bool):
        raise ConfigError(f"[docs] name 은 글자 · 숫자 · _ 로 시작하는 낱말(. · - 섞기 가능 · 빈칸 없음), active 는 true · false 여야 한다: name={name!r} active={active!r} path={path}")
    docs_t = d.get("docs", {})
    if not isinstance(docs_t, dict):
        raise ConfigError(f"[docs] 는 표여야 한다: path={path}")
    sub = [k for k, v in docs_t.items() if isinstance(v, dict)]
    if sub:                                  # [docs.x] · docs.docsets.x 꼴은 셋이 되지 않는다 — 조용히 버리지 않는다
        raise ConfigError(f"[docs] 아래의 표 {sub} 는 쓰지 않는다 — 셋은 [docsets.<이름>] 표로 둔다: path={path}")
    done = _regex(cfg.plan_done_regex, "plan.done_regex", path)
    sets = [DocSet(name=name, master_plan=cfg.master_plan, session_prompts=cfg.session_prompts, handover=cfg.handover,
                   state_column=cfg.plan_state_column, done_regex=done, active=active, default=True, decisions=cfg.decisions)]
    raw = d.get("docsets", {})
    if not isinstance(raw, dict):
        raise ConfigError(f"[docsets] 는 [docsets.<이름>] 표여야 한다: path={path}")
    for sname, t in raw.items():
        where = f"[docsets.{sname}]"
        if not isinstance(t, dict):
            raise ConfigError(f"{where} 는 표여야 한다: path={path}")
        if not SET_NAME_RE.fullmatch(sname):
            raise ConfigError(f"{where} 의 이름은 글자 · 숫자 · _ 로 시작하는 낱말이어야 한다(. · - 섞기 가능 · 빈칸 없음 — `--set <이름>` 으로 고른다): name={sname!r} path={path}")
        if any(s.name == sname for s in sets):
            raise ConfigError(f"{where} 의 이름이 다른 셋과 겹친다(기본 셋 이름은 [docs] name · 기본 {DEFAULT_SET_NAME!r}): path={path}")
        common = [k for k in ("tasks_dir", "changelog") if k in t]
        if common:
            raise ConfigError(f"{where} 에 {common} 를 둘 수 없다 — 저장소 공통이라 [docs] 에만 둔다: path={path}")
        unknown = sorted(set(t) - set(DOCSET_KEYS))
        if unknown:
            raise ConfigError(f"{where} 에 모르는 키 {unknown} — 쓸 수 있는 키: {', '.join(DOCSET_KEYS)} path={path}")
        docs = {k: t.get(k) for k in ("master_plan", "session_prompts", "handover")}
        bad = [k for k, v in docs.items() if not isinstance(v, str) or not v.strip()]
        if bad:
            raise ConfigError(f"{where} 에 문서 경로 {bad} 가 없다(비지 않은 문자열): path={path}")
        col = t.get("state_column", cfg.plan_state_column)
        on = t.get("active", True)
        dec = t.get("decisions", "")          # 셋마다 따로다 — [docs] decisions 를 물려받지 않는다(셋의 마스터 플랜에 제 결정 절이 있다)
        if not isinstance(col, str) or not isinstance(on, bool) or not isinstance(dec, str):
            raise ConfigError(f"{where} state_column · decisions 는 문자열, active 는 true · false 여야 한다: state_column={col!r} "
                              f"decisions={dec!r} active={on!r} path={path}")
        sets.append(DocSet(name=sname, state_column=col, done_regex=_regex(t.get("done_regex", done), f"{where} done_regex", path),
                           active=on, decisions=dec, **docs))
    return tuple(sets)


def _strs(v: object, key: str, path: str) -> list[str]:
    """문자열 목록 값. 목록이 아니거나(문자열 하나 포함 — T-09) 문자열이 아닌 원소가 있으면 ConfigError."""
    if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
        raise ConfigError(f"{key} 는 문자열 목록이어야 한다: value={v!r} path={path}")
    return v


def _str_list(d: dict, dotted: str, default: list[str], path: str) -> list[str]:
    """문자열 목록 키를 읽는다. 목록이 아니거나 문자열이 아닌 원소가 있으면 ConfigError."""
    return _strs(_get(d, dotted, default), dotted, path)


def _build(d: dict, root: str, gates_raw: list, lenses_raw: dict, extra_deny: list[str], required: list[str],
           lists: dict[str, list[str]], path: str) -> Config:
    """읽은 TOML 사전으로 Config 를 만든다. 값 꼴 오류(TypeError · ValueError)는 ``load`` 가 ConfigError 로 바꾼다."""
    return Config(
        root=root,
        project=str(_get(d, "project.name", os.path.basename(root))),
        lang=str(_get(d, "project.lang", "ko")),
        master_plan=str(_get(d, "docs.master_plan", "")),
        session_prompts=str(_get(d, "docs.session_prompts", "")),
        handover=str(_get(d, "docs.handover", "")),
        tasks_dir=str(_get(d, "docs.tasks_dir", "tasks")),
        changelog=str(_get(d, "docs.changelog", "CHANGELOG.md")),
        header_max_lines=int(_get(d, "prompt.header_max_lines", 10)),
        ultracode_keyword=str(_get(d, "prompt.ultracode_keyword", "ultracode")),
        handover_max_lines=int(_get(d, "handover.max_section_lines", 80)),
        guard_git=_get(d, "guard.git_write", GUARD_GIT_DEFAULT),
        guard_extra_deny=tuple(extra_deny),
        hook_session_start=bool(_get(d, "hooks.session_start", True)),
        hook_stop_reminder=bool(_get(d, "hooks.stop_reminder", True)),
        code_paths=tuple(lists["hooks.code_paths"]),
        heavy_processes=tuple(lists["verify.heavy_processes"]),
        lenses=tuple((str(k), str(v)) for k, v in lenses_raw.items()),
        gates=tuple(_gate(g, i, path) for i, g in enumerate(gates_raw, 1)),
        plan_state_column=str(_get(d, "plan.state_column", "상태")),
        required_lenses=tuple(required),
        plan_done_regex=_get(d, "plan.done_regex", DEFAULT_DONE_REGEX),
        set_name=str(_get(d, "docs.name", DEFAULT_SET_NAME)),
        prompt_total_warn_lines=int(_get(d, "prompt.total_warn_lines", 200)),
        handover_max_chars=int(_get(d, "handover.max_section_chars", 3000)),
        handover_max_head=int(_get(d, "handover.max_head_chars", 200)),
        handover_require_verdict=_get(d, "handover.require_verdict", False),
        handover_required_lines=tuple(lists["handover.required_lines"]),
        ledger=str(_get(d, "verify.ledger", DEFAULT_LEDGER)),
        evidence_dir=str(_get(d, "verify.evidence_dir", "")),
        criteria_paths=tuple(lists["verify.criteria_paths"]),
        ship_version_file=str(_get(d, "ship.version_file", "VERSION")),
        decisions=str(_get(d, "docs.decisions", "")),
        issues_repo=_get(d, "issues.repo", ""),
        guard_allow_commit=_get(d, "guard.allow_commit", False),
        guard_push_branches=tuple(lists["guard.push_branches"]),
    )
