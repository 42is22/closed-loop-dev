# -*- coding: utf-8 -*-
"""로컬 ``pre-push`` 훅 — 기본 브랜치로 가는 푸시를 git 이 막게 한다(0.6.0). 깔기 · 지우기 · 상태.

가드(``hooks``)는 Claude Code 의 명령만 본다. 이 훅은 그 클론에서 git 을 부르는 모든 도구와 사람에게 듣는다.
훅은 POSIX sh 글 하나다(Git for Windows 도 제 sh 로 돌린다). 파이썬도 하네스 사본도 부르지 않으므로 하네스가 깨져도 막는다.

- 막는 것: 원격 쪽 ref 가 ``main`` · ``master`` · 그 원격의 기본 브랜치(``refs/remotes/<원격>/HEAD`` 를 받아 둔 클론)인 푸시와 삭제.
  주소로 푸시하면 모든 원격의 기본 브랜치를 본다. 저장소를 읽지 못하면 막는다.
  이슈 브랜치와 태그는 막지 않는다.
- 지나가기: ``git -c cld.push=<브랜치> push …``. 그 명령 한 번에만 듣는다. 설정 파일에 남긴 값과 ``GIT_CONFIG_COUNT`` 환경 변수의
  값은 보지 않는다(뒤에 연 도구가 물려받는다).
- 이미 있는 훅과 ``core.hooksPath`` 는 건드리지 않고 알린다.

git 은 훅 폴더를 워크트리끼리 함께 쓴다. 저장소마다 한 번 깔면 된다(실측 2026-12-19 · git 2.53).
실수를 막는 장치이지 보안 경계가 아니다. ``--no-verify`` · 훅을 깔지 않은 클론 · GitHub API 는 막지 못한다.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from . import copies, tree

NAME = "pre-push"
MARK = "cld:pre-push"
PASS_KEY = "cld.push"
HEAD = f"#!/bin/sh\n# {MARK} "     # 이렇게 시작하는 훅만 우리 것으로 본다(남의 훅에 검사를 합친 글은 우리 것이 아니다)
HOOK = HEAD + f"""- closed-loop-dev 가 깐 훅. 지우기: cld.py githook remove
# 기본 브랜치로 가는 푸시를 막는다. 원격 쪽 ref 로 판정한다. 한 번만 지나가기: git -c {PASS_KEY}=<브랜치> push ...
set -f
tab=$(printf '\\t')
# GIT_CONFIG_COUNT 는 값을 읽을 때만 지운다. Codex 샌드박스는 이 변수로 safe.directory 를 준다
pass=$(unset GIT_CONFIG_COUNT; git config --show-scope --get {PASS_KEY} 2>/dev/null)
[ $? -gt 1 ] && old=1 || old=
case $pass in
  "command$tab"*) pass=${{pass#"command$tab"}} ;;
  *) pass= ;;
esac
remotes=$(git remote) || {{
  echo "[cld] 저장소를 읽지 못해 푸시를 막았다 (git remote failed in pre-push)" >&2
  exit 1
}}
for r in $remotes; do
  [ "$r" = "$1" ] && remotes=$r
done
defaults="main master"
for r in $remotes; do
  d=$(git symbolic-ref -q "refs/remotes/$r/HEAD") && defaults="$defaults ${{d#"refs/remotes/$r/"}}"
done
blocked=
while read -r line; do
  ref=${{line% *}}
  ref=${{ref##* }}
  case $ref in refs/heads/*) name=${{ref#refs/heads/}} ;; *) continue ;; esac
  [ "$name" = "$pass" ] && continue
  for d in $defaults; do
    [ "$name" = "$d" ] && blocked=$name
  done
done
[ -z "$blocked" ] && exit 0
{{
  echo "[cld] '$blocked' 푸시를 막았다. 기본 브랜치 푸시는 사용자가 한다. 에이전트는 이슈 브랜치로 푸시하고 PR 을 만든다."
  echo "[cld] blocked: push to '$blocked'. To pass once (user only):"
  echo "      git -c {PASS_KEY}=$blocked push <remote> $blocked"
  [ -n "$old" ] && echo "[cld] 이 git 은 그 값을 읽지 못한다(2.26 이상이 필요하다). git 을 올리거나 훅을 지운다: cld.py githook remove"
}} >&2
exit 1
"""

State = Literal["깔림", "없음", "다름", "남의 훅", "hooksPath"]


@dataclass(frozen=True)
class HookState:
    """훅 자리의 상태. ``다름`` 은 우리 훅인데 지금 글과 다르거나(옛 판 · 고침) 실행 권한이 없는 것이다."""

    state: State
    path: str          # 훅 파일 경로(hooksPath 면 그 설정 값)


def state(root: str) -> HookState:
    """저장소의 pre-push 훅 상태. git 저장소가 아니면 TreeError."""
    path = os.path.join(root, tree._git(root, "rev-parse", "--git-path", f"hooks/{NAME}", timeout=30).decode("utf-8", "surrogateescape").rstrip("\n"))
    path = os.path.normpath(path)
    unset = "cld:unset"                               # 빈 값으로 둔 것(훅 끄기)도 설정이다
    custom = tree._git(root, "config", "--default", unset, "--get", "core.hooksPath", timeout=30).decode("utf-8", "surrogateescape").rstrip("\n")
    if custom != unset:
        return HookState("hooksPath", custom or "(빈 값)")
    if not os.path.lexists(path):
        return HookState("없음", path)
    try:
        data = Path(path).read_bytes()
    except OSError:                                   # 폴더 · 끊긴 링크 · 권한 — 우리 것인지 모르므로 건드리지 않는다
        return HookState("남의 훅", path)
    if not data.replace(b"\r\n", b"\n").startswith(HEAD.encode("utf-8")):
        return HookState("남의 훅", path)
    return HookState("깔림" if data == HOOK.encode("utf-8") and os.access(path, os.X_OK) else "다름", path)


def unknown_default(root: str) -> str:
    """기본 브랜치를 모르는 원격이 있으면 알릴 글. 없으면 빈 문자열.

    훅과 가드는 ``refs/remotes/<원격>/HEAD`` 로만 안다. ``git clone`` 은 이 ref 를 만들고 ``git remote add`` 는 만들지 않는다.
    """
    refs = tree._git(root, "for-each-ref", "--format=%(refname)", "refs/remotes", timeout=30).decode("utf-8", "surrogateescape").splitlines()
    names = tree._git(root, "remote", timeout=30).decode("utf-8", "surrogateescape").splitlines()
    gone = [n for n in names if f"refs/remotes/{n}/HEAD" not in refs]
    return (f"원격 {' · '.join(gone)} 의 기본 브랜치를 몰라 main · master 만 막는다 — `git remote set-head <원격> -a` 로 알려 준다") if gone else ""


def _left_alone(st: HookState) -> str:
    if st.state == "hooksPath":
        return (f"core.hooksPath 가 설정되어 있다({st.path}) — 건드리지 않았다. git 은 그 폴더의 훅만 돌린다. "
                f"함께 쓰려면 그 폴더에서 README «로컬 pre-push 훅» 의 합치는 법을 따른다")
    return f"이미 다른 {NAME} 훅이 있다({st.path}) — 건드리지 않았다. 함께 쓰려면 README «로컬 pre-push 훅» 의 합치는 법을 따른다"


def install(root: str) -> tuple[bool, str]:
    """훅을 깐다. 우리 훅이 다르면 백업하고 바꾼다. (깔려 있나, 알릴 글)."""
    st = state(root)
    if st.state in ("남의 훅", "hooksPath"):
        return False, _left_alone(st)
    if st.state == "깔림":
        return True, f"이미 깔려 있다: {st.path}" + _warn(root)
    note = copies._replace(st.path, HOOK.encode("utf-8"), dry=False)
    os.chmod(st.path, 0o755)
    return True, f"깔았다: {st.path}{note} — 모든 워크트리에 듣는다. 사용자의 기본 브랜치 푸시: git -c {PASS_KEY}=<브랜치> push <원격> <브랜치>" + _warn(root)


def _warn(root: str) -> str:
    text = unknown_default(root)
    return f"\n⚠ {text}" if text else ""


def remove(root: str) -> tuple[bool, str]:
    """우리 훅을 지운다. 고친 훅이면 백업을 남긴다. (훅이 없나, 알릴 글)."""
    st = state(root)
    if st.state in ("남의 훅", "hooksPath"):
        return False, _left_alone(st)
    if st.state == "없음":
        return True, f"깔린 훅이 없다: {st.path}"
    bak = copies.backup(st.path) if st.state == "다름" else None
    os.remove(st.path)
    return True, f"지웠다: {st.path}" + (f" · 백업 {os.path.basename(bak)}" if bak else "")
