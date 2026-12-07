# -*- coding: utf-8 -*-
"""``.cld/config.toml`` 을 찾고 읽는다.

설정은 대상 저장소 루트의 ``.cld/config.toml`` 하나다. 없으면 하네스 명령은 멈추고(ConfigError),
훅은 조용히 아무것도 하지 않는다(설치하지 않은 저장소를 방해하지 않는다).
파일이 있는데 읽지 못하면 하네스 명령은 멈추고, git 가드 훅만 기본 규칙(``GUARD_GIT_DEFAULT``)으로 돈다.
"""
from __future__ import annotations

import os
import re
import tomllib
from dataclasses import dataclass, field
from typing import Optional

CONFIG_REL = os.path.join(".cld", "config.toml")
GUARD_GIT_DEFAULT = True      # guard.git_write 기본값. 설정을 못 읽을 때 git 가드도 이 값으로 돈다
# [verify] required_lenses 기본값: glob 적중과 무관하게 늘 내는 검증 관점. [] 를 주면 끈다(0.2.0 동작)
DEFAULT_REQUIRED_LENSES = (
    "게이트가 타지 않는 입구 — 스위치 · 설정 조각 · 도구 인자 · 설치 · 배포 경로",
    "출력 값 밖 — 창 · 자원 · 예외 경로",
    "환경 · 툴체인 변화 — 잠금 파일 · 빌드 스크립트 · 인터프리터 판",
)


class ConfigError(RuntimeError):
    """설정이 없거나 틀렸다."""


@dataclass(frozen=True)
class Gate:
    """게이트 한 단계. ``cmd`` 는 인자 목록이다(셸을 거치지 않는다)."""

    name: str
    cmd: tuple[str, ...]
    group: int = 1
    expect: str = ""          # 정규식 — 비어 있지 않으면 출력에 있어야 통과
    timeout: int = 1800       # 초
    cwd: str = "."            # 저장소 루트 기준
    env: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class Config:
    """읽은 설정. 경로는 모두 저장소 루트 기준 상대 경로 그대로 둔다."""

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

    def path(self, rel: str) -> str:
        """저장소 루트 기준 상대 경로를 절대 경로로."""
        return os.path.normpath(os.path.join(self.root, rel))


def find_root(start: str) -> Optional[str]:
    """``start`` 에서 위로 올라가며 ``.cld/config.toml`` 이 있는 폴더를 찾는다. 없으면 None."""
    cur = os.path.abspath(start)
    while True:
        if os.path.isfile(os.path.join(cur, CONFIG_REL)):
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


def _gate(raw: dict, idx: int) -> Gate:
    name = raw.get("name") or f"gate{idx}"
    cmd = raw.get("cmd")
    if not isinstance(cmd, list) or not cmd or not all(isinstance(c, str) for c in cmd):
        raise ConfigError(f"게이트 cmd 는 문자열 목록이어야 한다(셸을 거치지 않는다): gate={name} cmd={cmd!r}")
    env = raw.get("env", {})
    if not isinstance(env, dict):
        raise ConfigError(f"게이트 env 는 표여야 한다: gate={name}")
    group = raw.get("group", 1)
    timeout = raw.get("timeout", 1800)
    if not isinstance(group, int) or not isinstance(timeout, int) or timeout <= 0:
        raise ConfigError(f"게이트 group · timeout 은 정수(timeout > 0)여야 한다: gate={name} group={group!r} timeout={timeout!r}")
    return Gate(name=name, cmd=tuple(cmd), group=group, expect=str(raw.get("expect", "")), timeout=timeout,
                cwd=str(raw.get("cwd", ".")), env=tuple((str(k), str(v)) for k, v in env.items()))


def load(start: str = ".") -> Config:
    """설정을 읽는다. 없으면 ConfigError."""
    root = find_root(start)
    if root is None:
        raise ConfigError(f"{CONFIG_REL} 을 찾지 못했다(시작={os.path.abspath(start)}) — 먼저 `cld.py init` 을 돌린다")
    path = os.path.join(root, CONFIG_REL)
    try:
        with open(path, "rb") as f:
            d = tomllib.load(f)
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as e:   # UTF-8 이 아닌 파일(cp949 · UTF-16)은 UnicodeDecodeError 다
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
    try:
        return _build(d, root, gates_raw, lenses_raw, extra_deny, required)
    except (TypeError, ValueError, AttributeError, OverflowError) as e:   # 값 꼴이 틀렸다(예: 정수 칸에 글자 · inf). 훅이 «설정 오류» 로 알 수 있게 바꾼다
        raise ConfigError(f"설정 값의 꼴이 틀렸다: path={path} error={e}") from None


def _str_list(d: dict, dotted: str, default: list[str], path: str) -> list[str]:
    """문자열 목록 키를 읽는다. 목록이 아니거나 문자열이 아닌 원소가 있으면 ConfigError."""
    v = _get(d, dotted, default)
    if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
        raise ConfigError(f"{dotted} 는 문자열 목록이어야 한다: value={v!r} path={path}")
    return v


def _build(d: dict, root: str, gates_raw: list, lenses_raw: dict, extra_deny: list[str], required: list[str]) -> Config:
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
        guard_git=bool(_get(d, "guard.git_write", GUARD_GIT_DEFAULT)),
        guard_extra_deny=tuple(extra_deny),
        hook_session_start=bool(_get(d, "hooks.session_start", True)),
        hook_stop_reminder=bool(_get(d, "hooks.stop_reminder", True)),
        code_paths=tuple(str(x) for x in _get(d, "hooks.code_paths", [])),
        heavy_processes=tuple(str(x) for x in _get(d, "verify.heavy_processes", [])),
        lenses=tuple((str(k), str(v)) for k, v in lenses_raw.items()),
        gates=tuple(_gate(g, i) for i, g in enumerate(gates_raw, 1)),
        plan_state_column=str(_get(d, "plan.state_column", "상태")),
        required_lenses=tuple(required),
    )
