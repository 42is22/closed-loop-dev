# -*- coding: utf-8 -*-
"""커밋 하나를 깨끗한 트리로 푼다 — 독립 검증은 작업 트리가 아니라 커밋을 검증한다. 게이트 증거용 저장소 상태도 읽는다.

``check`` · ``ship check`` · ``status`` 가 쓰는 git 읽기(문서의 HEAD 판 · 커밋 목록 · 태그)도 여기 둔다. 모두 읽기만 한다.

``git archive <rev>`` 의 tar 를 파이썬 tarfile 로 푼다(tar 명령이 없어도 된다). 추적하지 않는 파일(데이터 · 캐시 · 키)은
들어가지 않는다 — 그것이 요점이다. 줄 끝은 두 가지다(S3 실측: ``git archive`` 는 체크아웃과 같은 줄 끝 규칙을 따른다).

- ``repo``(기본): ``-c core.autocrlf=false`` — ``core.autocrlf`` 만 끈다. ``.gitattributes`` 의 ``text`` · ``eol`` 규칙은
  git 이 그대로 적용한다(``eol=crlf`` 는 CRLF · ``text=auto`` 는 ``core.eol`` — Git for Windows 기본 CRLF). 저장된 바이트와 다를 수 있다.
- ``checkout``: 저장소 설정 그대로 — 체크아웃과 같은 줄 끝(``core.autocrlf`` · ``.gitattributes``).

``git archive`` 는 ``.gitattributes`` 의 ``export-ignore`` 파일을 빼고 ``export-subst`` 를 치환한다(커밋을 풀 때만 —
``--overlay`` 는 트리 id 를 풀어 치환하지 않는다). 그래서 풀린 트리는 «추적 파일 전부» 와 다를 수 있다.
경로는 설정 루트(``repo``) 기준이다. 설정 루트가 git 최상위의 하위 폴더면 archive · 바뀐 파일 · 덧씌우기가 모두 그 폴더로 한정된다.
Windows 에서 경로가 길면(260자) 빌드 · 설치 도구가 엉뚱하게 실패한다. ``--subst X:`` 로 짧은 드라이브에 올린다.
"""
from __future__ import annotations

import hashlib
import io
import os
import re
import stat
import subprocess
import tarfile
import tempfile
from dataclasses import dataclass
from typing import Optional

from . import config as cfgmod

EOL_MODES = ("repo", "checkout")


class TreeError(RuntimeError):
    """트리를 풀거나 git 으로 저장소 상태를 읽지 못했다."""


@dataclass(frozen=True)
class RepoState:
    """게이트를 돌 때의 저장소 상태(summary.json 증거). git 저장소가 아니거나 커밋이 없으면 셋 다 None 이다."""

    head: Optional[str]          # HEAD 커밋 해시
    dirty: Optional[bool]        # 작업 트리가 HEAD 와 다른가(추적 파일 변경 또는 추적 안 된 파일)
    # sha256(`git diff HEAD --binary` 바이트 + NUL + 추적 안 된 파일 목록(NUL 구분) + 그 파일마다 lstat 크기 · 수정 시각) — 저장소 전체
    dirty_digest: Optional[str]
    error: Optional[str] = None  # HEAD 는 읽었는데 diff · 목록을 읽지 못했으면 그 사유(dirty · dirty_digest 는 None)


def _git(repo: str, *args: str, ctx: str = "", env: Optional[dict[str, str]] = None, stdin: Optional[bytes] = None,
         timeout: int = 120) -> bytes:
    """git 을 인자 목록으로 부르고 stdout 바이트를 돌려준다. 실패하면 TreeError(맥락 또는 명령 · stderr).

    stdout · stderr · 입력은 파이프가 아니라 임시 파일로 주고받는다(``_hash_diff`` 와 같다). 파이프면 git 이 띄운 필터
    (smudge · clean)가 stderr 를 쥔 동안 Windows 의 ``subprocess.run`` 이 시간 초과 뒤에도 막힌다(T-26). 시간이 넘으면
    Windows 는 ``taskkill /T`` 로 git 과 그 자식(필터 · ``cmd\\git.exe`` 감싸개가 띄운 진짜 git)을 끊는다. MSYS 셸이 띄운
    손자(``sleep`` 등)는 부모 고리가 끊겨 남을 수 있다. 자격 증명 프롬프트를 끈다(GIT_TERMINAL_PROMPT=0 · 입력 없으면 DEVNULL).
    """
    what = ctx or "git " + " ".join(args[:3])
    env = dict(os.environ if env is None else env, GIT_TERMINAL_PROMPT="0")
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err, tempfile.TemporaryFile() as inp:
        if stdin is not None:
            inp.write(stdin)
            inp.seek(0)
        try:
            p = subprocess.Popen(["git", "-C", repo, *args], stdout=out, stderr=err,
                                 stdin=subprocess.DEVNULL if stdin is None else inp, env=env)
        except (OSError, ValueError) as e:   # ValueError: 인자의 NUL(설정 code_paths 의 \u0000 · S12 다섯째 반증 A-nul)
            raise TreeError(f"git 을 부르지 못했다: {e}") from None
        try:
            code = p.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            note = ""
            if os.name == "nt":    # git 이 띄운 필터와 cmd\git.exe 가 띄운 진짜 git 까지 끊는다(T-26 ②)
                try:
                    subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True, timeout=30)
                except (OSError, subprocess.TimeoutExpired) as e:
                    note = f" · 하위 프로세스를 끊지 못했다(git 만 끊는다): {e}"
            p.kill()
            p.wait()
            raise TreeError(f"git 시간 초과 {timeout}s: {what}{note}") from None
        if code != 0:
            err.seek(0)
            raise TreeError(f"git 실패: {what} error={err.read().decode('utf-8', 'replace').strip()[:200]}")
        out.seek(0)
        return out.read()


def _paths(out: bytes) -> list[str]:
    """``-z`` 출력의 경로 목록. surrogateescape 로 풀어 바이트로 되돌릴 수 있게 둔다(UTF-8 이 아닌 이름도 잃지 않는다)."""
    return [p for p in out.decode("utf-8", "surrogateescape").split("\0") if p]


def _prefix(repo: str) -> tuple[str, bool]:
    """(git 최상위 기준 설정 루트의 자리 — 최상위면 빈 문자열, ``core.ignorecase``)."""
    prefix = _git(repo, "rev-parse", "--show-prefix", timeout=60).decode("utf-8", "surrogateescape").rstrip("\n")
    return prefix, _git(repo, "config", "--bool", "--default", "false", "--get", "core.ignorecase", timeout=60).strip() == b"true"


def _named(repo: str, out: bytes) -> list[str]:
    """``_rel`` 과 같되 설정 루트 밖의 경로를 버리지 않고 ``:/<최상위 기준 경로>`` 로 낸다."""
    prefix, ic = _prefix(repo)
    return [cfgmod.strip_git_prefix(p, prefix, ic) or ":/" + p for p in _paths(out)]


def _rel(repo: str, out: bytes) -> list[str]:
    """git 최상위 기준 ``-z`` 경로 목록을 설정 루트 기준으로 바꾼다(그 아래만). 접두는 ``cfgmod.strip_git_prefix`` 로 뗀다.

    ``--relative`` · 하위 폴더의 ``ls-files`` 는 접두(``--show-prefix`` · 디스크 꼴)로 색인 경로를 가른다. 디스크와 색인의
    대소문자가 다르면 바뀐 파일이 비고 추적 파일이 «추적 안 됨» 으로 나온다(T-53 · S10 의 ``hooks._changed`` · ``verify.scope`` 와 같은 뿌리).
    """
    prefix, ic = _prefix(repo)
    return [r for p in _paths(out) for r in [cfgmod.strip_git_prefix(p, prefix, ic)] if r]


def _untracked(repo: str) -> list[str]:
    """추적 안 된 파일(.gitignore 제외) — 설정 루트 기준 · 그 아래만."""
    return _rel(repo, _git(repo, "ls-files", "--others", "--exclude-standard", "--full-name", "-z", "--", ":/"))


def _diff_names(repo: str, *revs: str, filt: str = "", ctx: str = "") -> list[str]:
    """``git diff --name-only`` — 설정 루트 기준(그 아래만 · ``_rel``) · 이름 바꿈은 옛 · 새 경로 둘 다.

    ``diff.relative`` 는 ``-c`` 로 끈다(``_hash_diff`` 와 같다). ``--no-relative`` 는 git 2.28 부터라 옛 git 에서 깨진다(S12 검토).
    """
    extra = (f"--diff-filter={filt}",) if filt else ()
    return _rel(repo, _git(repo, "-c", "diff.relative=false", "diff", "--name-only", "--no-renames", *extra, "-z", *revs, "--",
                           ctx=ctx))


def worktree_changes(repo: str) -> list[str]:
    """작업 트리가 HEAD 와 다른 경로 — 추적 파일의 변경 · 지움(이름 바꿈은 옛 · 새 경로 둘 다)과 추적 안 된 파일(.gitignore 제외)."""
    return sorted(set(_diff_names(repo, "HEAD")) | set(_untracked(repo)))


def changed_paths(repo: str, base: str, rev: Optional[str] = None, overlay: bool = False) -> list[str]:
    """``gates run --changed <base>`` 의 바뀐 파일. 이름 바꿈은 옛 경로와 새 경로를 둘 다 낸다.

    Args:
        repo: 저장소 루트.
        base: 견줄 기점 rev.
        rev: ``--tree`` 의 커밋. 없으면 base 대비 작업 트리(추적 파일)와 추적 안 된 파일이다.
        overlay: ``--tree`` 위에 작업 트리를 올렸으면 참 — base..rev 에 작업 트리 변경(HEAD 대비)을 더한다.
    """
    if rev is None:
        out = _diff_names(repo, base, ctx=f"git diff base={base}") + _untracked(repo)
    else:
        out = _diff_names(repo, base, rev, ctx=f"git diff base={base}")
        if overlay:
            out += worktree_changes(repo)
    return sorted(set(out))


def changed_in(repo: str, base: str, paths: tuple[str, ...]) -> list[str]:
    """``base`` 와 다른 파일 가운데 ``paths``(설정 루트 기준 pathspec)에 맞는 것. 맞추는 일은 git 이 한다(``ship check`` 4 와 같은 뜻).

    ``changed_paths`` 보다 넓게 본다. ``paths`` 가 가리키면 설정 루트 밖의 파일(``../lib``)도 들고, 작업 트리에서는 되돌렸지만
    색인에 올려 둔 변경도 든다(그대로 커밋하면 들어간다).
    """
    diff = ("-c", "diff.relative=false", "diff", "--name-only", "--no-renames", "-z")
    out = b"".join((_git(repo, *diff, base, "--", *paths, ctx=f"git diff base={base}"),
                    _git(repo, *diff, "--cached", base, "--", *paths, ctx=f"git diff --cached base={base}"),
                    _git(repo, "ls-files", "--others", "--exclude-standard", "--full-name", "-z", "--", *paths)))
    return sorted(set(_named(repo, out)))


def git_dir(repo: str) -> str:
    """저장소의 git 폴더 절대 경로(worktree 면 그 worktree 의 폴더)."""
    return _git(repo, "rev-parse", "--absolute-git-dir").decode("utf-8", "surrogateescape").strip()


@dataclass(frozen=True)
class Place:
    """저장소 폴더가 놓인 자리."""

    branch: str                  # 브랜치 이름. 비면 분리된 HEAD 다
    main: Optional[str]          # 딸린 워크트리면 주 작업 폴더(bare 면 공용 git 폴더). 주 작업 폴더 자신이면 None


def place(repo: str) -> Optional[Place]:
    """브랜치와 딸린 워크트리인지를 읽는다. git 저장소가 아니면 None, 그 밖의 실패는 TreeError 다.

    주 저장소가 사라진 워크트리의 오류(``not a git repository: <경로>``)는 «저장소가 아님» 과 다르므로 TreeError 로 둔다.
    세션 시작 훅이 부르므로 시간 상한을 짧게 둔다.
    """
    env = dict(os.environ, LC_ALL="C")       # 오류 문구로 가르므로 번역을 끈다
    try:
        out = _git(repo, "rev-parse", "--git-dir", "--git-common-dir", env=env, timeout=5)
    except TreeError as e:
        if "not a git repository (or any" in str(e):
            return None
        raise
    own, common = (os.path.realpath(os.path.join(repo, p)) for p in out.decode("utf-8", "surrogateescape").splitlines())
    branch = _git(repo, "branch", "--show-current", env=env, timeout=5).decode("utf-8", "replace").strip()
    if os.path.normcase(own) == os.path.normcase(common):
        return Place(branch, None)
    return Place(branch, os.path.dirname(common) if os.path.basename(common) == ".git" else common)


@dataclass(frozen=True)
class Seat:
    """설정 루트가 저장소의 어디인가. 같은 저장소의 다른 워크트리를 가려낸다(게이트 증거 · A-02)."""

    common: str                  # git 공통 폴더의 절대 경로(워크트리끼리 같다)
    prefix: str                  # git 최상위 기준 자리(``--show-prefix`` · 최상위면 빈 문자열 · 아니면 «sub/»)


def seat(repo: str) -> Optional[Seat]:
    """``repo`` 의 자리. 읽지 못하면(git 저장소가 아님 · git 없음) None."""
    try:
        out = _git(repo, "rev-parse", "--git-common-dir", "--show-prefix", timeout=60).decode("utf-8", "surrogateescape")
    except TreeError:
        return None
    common, prefix = (out.split("\n") + [""])[:2]
    return Seat(os.path.realpath(os.path.join(repo, common)), prefix)


def incomplete(repo: str) -> bool:
    """작업 트리 지문이 보지 못하는 것이 이 폴더에 있는가: 받지 않은 하위 모듈 · sparse-checkout 이 뺀 파일 · 변경을 숨긴 파일
    (``assume-unchanged``). git 이 읽지 못하면 있다고 본다."""
    try:
        rows = _git(repo, "ls-files", "-s", "-v", "-z", "--", ":/", timeout=60).decode("utf-8", "surrogateescape").split("\0")
    except TreeError:
        return True
    # «<표시> <mode> <해시> <단계>\t<repo 기준 경로>» · S 는 뺀 파일 · 소문자는 변경을 숨긴 파일 · 160000 은 하위 모듈이다
    return any(r[:1] == "S" or r[:1].islower() or (r[2:8] == "160000" and not os.path.exists(os.path.join(repo, r.partition("\t")[2], ".git")))
               for r in rows)


def same_dir(a: str, b: str) -> bool:
    """같은 폴더인가 — 철자가 아니라 실체로(8.3 짧은 이름 · 정션 · 심볼릭 링크로 불러도 같다)."""
    try:
        return os.path.samefile(a, b)
    except OSError:                      # 한쪽이 없다(지운 사본 트리 등) — 실경로 철자로 대 본다
        return os.path.normcase(os.path.realpath(a)) == os.path.normcase(os.path.realpath(b))


def same_repo(a: str, b: str) -> bool:
    """두 폴더가 같은 git 저장소(공통 폴더)의 작업 폴더인가."""
    one, two = seat(a), seat(b)
    return one is not None and two is not None and same_dir(one.common, two.common)


def same_worktree(a: str, b: str) -> bool:
    """두 폴더가 같은 작업 트리(최상위 폴더) 안인가. 같은 저장소의 다른 워크트리면 거짓이다. 어느 쪽이든 git 작업 트리가 아니면 거짓."""
    try:
        one, two = (_git(d, "rev-parse", "--show-toplevel", timeout=60).decode("utf-8", "surrogateescape").rstrip("\n") for d in (a, b))
    except TreeError:
        return False
    return same_dir(one, two)


DIFF_TIMEOUT = 600   # 초 — repo_state 의 git diff HEAD


def _hash_diff(repo: str, h: "hashlib._Hash") -> bool:
    """``git diff HEAD --binary``(저장소 전체)을 임시 파일로 받아 조각으로 ``h`` 에 넣는다.

    파이프가 아니라 파일로 받아야 시간 초과(``DIFF_TIMEOUT``)가 걸린다 — 파이프 읽기는 git 이 끝날 때까지 막힌다.
    큰 바이너리 변경도 메모리에 담지 않는다. ``diff.relative`` 설정을 끄고(하위 폴더 설정 루트에서도 저장소 전체),
    자격 증명 프롬프트를 끈다(stdin 없음 · GIT_TERMINAL_PROMPT=0).

    Returns:
        diff 가 비지 않았나.
    """
    args = ["git", "-C", repo, "-c", "diff.relative=false", "diff", "HEAD", "--binary", "--no-ext-diff", "--no-textconv",
            "--no-color", "--"]
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0")
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        try:
            p = subprocess.Popen(args, stdout=out, stderr=err, stdin=subprocess.DEVNULL, env=env)
        except OSError as e:
            raise TreeError(f"git 을 부르지 못했다: {e}") from None
        try:
            code = p.wait(timeout=DIFF_TIMEOUT)
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait()
            raise TreeError(f"git diff HEAD 시간 초과 {DIFF_TIMEOUT}s") from None
        if code != 0:
            err.seek(0)
            raise TreeError(f"git 실패: git diff HEAD --binary error={err.read().decode('utf-8', 'replace').strip()[:200]}")
        out.seek(0)
        nonempty = False
        for chunk in iter(lambda: out.read(1 << 20), b""):
            nonempty = True
            h.update(chunk)
    return nonempty


def repo_state(repo: str) -> RepoState:
    """HEAD 해시와 작업 트리 지문(저장소 전체). git 이 없거나 저장소 · 커밋이 아니면 셋 다 None.

    HEAD 는 읽었는데 diff · 목록을 읽지 못하면(객체 손상 등) dirty · dirty_digest 를 None 으로 두고 ``error`` 에 사유를 적는다.
    게이트 실행을 막지 않는다 — 증거가 «모름» 이라는 사실을 summary.json 에 남긴다.
    """
    try:
        head = _git(repo, "rev-parse", "--verify", "HEAD^{commit}").decode("ascii").strip()
    except TreeError:
        return RepoState(None, None, None)
    h = hashlib.sha256()
    try:
        nonempty = _hash_diff(repo, h)
        untracked = _git(repo, "ls-files", "--others", "--exclude-standard", "--full-name", "-z", "--", ":/")
        h.update(b"\0" + untracked)
        _hash_untracked(repo, untracked, h)
    except TreeError as e:
        return RepoState(head, None, None, str(e))
    return RepoState(head, nonempty or bool(untracked), h.hexdigest())


def _hash_untracked(repo: str, listing: bytes, h: "hashlib._Hash") -> None:
    """추적 안 된 파일(``--full-name`` 목록 — 저장소 최상위 기준)마다 ``lstat`` 의 크기 · 수정 시각(ns)을 ``h`` 에 넣는다.

    이름만 넣으면 게이트 뒤에 고친 새 파일을 지문이 보지 못한다(S4 검토). 내용을 읽지 않는 까닭: 잠긴 파일 · 폴더를 가리키는
    링크 · 끊긴 링크 하나가 지문 전체를 «모름» 으로 만들고, 파일이 많으면 느리다(S4 재검토). 링크는 따라가지 않고 대상 글을
    넣는다(git 이 링크를 보는 뜻과 같다). 목록 뒤 사라진 파일은 «없음» 표식을 넣는다. «sub/» 꼴(안쪽 저장소)은 이름만 든다.
    """
    if not listing:
        return
    top = _git(repo, "rev-parse", "--show-toplevel", timeout=60).decode("utf-8", "surrogateescape").strip()
    for p in _paths(listing):
        if p.endswith("/"):
            continue
        full = os.path.join(top, p)
        try:
            st = os.lstat(full)
        except OSError:
            h.update(b"\0-")
            continue
        h.update(f"\0{st.st_size}:{st.st_mtime_ns}".encode("ascii"))
        if stat.S_ISLNK(st.st_mode):
            try:
                h.update(os.readlink(full).encode("utf-8", "surrogateescape"))
            except OSError:
                h.update(b"?")


def resolve(repo: str, rev: str) -> str:
    """rev 의 커밋 해시. 커밋이 아니면 TreeError(«git 실패: rev=…»)."""
    return _git(repo, "rev-parse", "--verify", f"{rev}^{{commit}}", ctx=f"rev={rev}", timeout=60).decode("ascii").strip()


def _tracked_name(d: str, name: str, rev: str) -> str:
    """``d`` 폴더에서 ``name`` 의 ``rev`` 판 추적 철자. 대소문자만 다른 추적 파일 하나가 있으면 그 이름(Windows · macOS 에서 설정
    철자와 추적 철자가 다를 수 있다 — S4 재검토), 아니면 ``name`` 그대로. 색인이 아니라 ``rev`` 의 트리에서 찾는다 — 철자를 바꾼
    커밋의 앞 판도 읽는다(S12 넷째 반증 A-edge1). 파일(blob) 항목만 보고 ``lower`` 로 대 본다 — 폴더 항목이면 ``git show`` 가
    트리 목록을 본문으로 내고, ``casefold`` 는 파일 시스템보다 넓다(``straße`` · ``strasse`` · 다섯째 반증 B-casefold-dir)."""
    try:
        out = _paths(_git(d, "ls-tree", "-z", rev, "--", ".", timeout=60))
    except TreeError:
        return name
    hits = [p for head, _, p in (e.partition("\t") for e in out)
            if head.split(" ")[1:2] == ["blob"] and "/" not in p and p.lower() == name.lower()]
    return hits[0] if len(hits) == 1 else name


def file_at_head(path: str, rev: str = "HEAD") -> Optional[bytes]:
    """파일이 든 git 저장소(저장소 밖 문서면 그 문서의 저장소)의 ``rev``(기본 HEAD) 판 바이트.

    ``rev`` 에 그 경로가 없으면(새 파일 · 추적 안 함 · 커밋 없음) None 이다. 파일이 든 폴더가 git 작업 트리가 아니면 TreeError.
    """
    d, name = os.path.split(os.path.abspath(path))
    _git(d, "rev-parse", "--is-inside-work-tree", ctx=f"git 밖 문서: {path}", timeout=60)
    for n in dict.fromkeys((name, _tracked_name(d, name, rev))):
        try:
            r = subprocess.run(["git", "-C", d, "show", f"{rev}:./{n}"], capture_output=True, timeout=60)
        except (OSError, subprocess.TimeoutExpired) as e:
            raise TreeError(f"git 을 부르지 못했다: {e}") from None
        if r.returncode == 0:
            return r.stdout
    return None


def doc_dirty(path: str) -> Optional[bool]:
    """파일이 그 git 저장소의 HEAD 와 다른가(고침 · 추적 안 함 — 대소문자 무시). 파일이 든 폴더가 git 작업 트리가 아니면 None."""
    d, name = os.path.split(os.path.abspath(path))
    try:
        out = _git(d, "status", "--porcelain", "--untracked-files=all", "--", f":(icase,literal)./{name}", timeout=60)
    except TreeError:
        return None
    return bool(out.strip())


def tracked_any(repo: str, rev: str, paths: tuple[str, ...]) -> bool:
    """``rev`` 에 ``paths``(설정 루트 기준 경로)에 맞는 추적 파일이 하나라도 있는가."""
    out = _git(repo, "ls-tree", "-r", "--name-only", "-z", rev, "--", *paths, ctx=f"git ls-tree {rev[:12]}", timeout=120)
    return bool(out.strip(b"\0"))


def tracked_match(repo: str, path: str) -> bool:
    """추적 파일 가운데 pathspec ``path``(설정 루트 기준 · glob 포함)에 맞는 것이 있는가. glob 을 읽는 점이 ``tracked_any`` 와 다르다."""
    return bool(_git(repo, "ls-files", "-z", "--", path, timeout=120).strip(b"\0"))


def rev_list(repo: str, base: str, head: str = "HEAD", paths: tuple[str, ...] = ()) -> list[str]:
    """``base..head`` 커밋 해시(최신이 먼저). ``paths`` 를 주면 그 경로(설정 루트 기준 pathspec)를 바꾼 커밋만."""
    extra = ("--", *paths) if paths else ()
    return _git(repo, "rev-list", f"{base}..{head}", *extra, ctx=f"git rev-list {base}..{head}", timeout=120).decode("ascii").split()


def parents_after(repo: str, base: str) -> dict[str, list[str]]:
    """``base`` 뒤 HEAD 까지의 커밋마다 부모 해시(첫 부모가 먼저)."""
    out = _git(repo, "rev-list", "--parents", f"{base}..HEAD", "--", ctx=f"git rev-list {base}..HEAD", timeout=120).decode("ascii")
    return {commit: ps for commit, *ps in map(str.split, out.splitlines())}


def subject(repo: str, rev: str) -> str:
    """커밋의 짧은 해시와 제목 한 줄."""
    return _git(repo, "log", "-1", "--format=%h %s", rev, ctx=f"git log rev={rev}", timeout=60).decode("utf-8", "replace").strip()


def tag_commit(repo: str, tag: str) -> Optional[str]:
    """태그가 가리키는 커밋 해시. 태그가 없으면 None."""
    try:
        return _git(repo, "rev-parse", "--verify", f"refs/tags/{tag}^{{commit}}", timeout=60).decode("ascii").strip()
    except TreeError:
        return None


HEX_RE = re.compile(r"[0-9a-fA-F]{4,64}")     # SHA-1(40) · SHA-256(64) 저장소


def fixed_commit(repo: str, rev: str) -> str:
    """움직이지 않는 rev(16진 해시 · 태그)의 커밋 해시. HEAD · 브랜치처럼 움직이는 ref 면 TreeError.

    장부의 head 가 «HEAD» 면 늘 지금 HEAD 로 풀려 «미검증 커밋 0» 이 된다(S4 검토 — 공허 통과). 16진 글자로만 된 가지 이름은
    풀린 해시가 그 글자로 시작하지 않으므로 거부한다.
    """
    if HEX_RE.fullmatch(rev):
        try:
            full = resolve(repo, rev)
        except TreeError:
            raise TreeError(f"장부 head «{rev}» 를 이 저장소에서 찾지 못했다 — squash 로 지운 가지의 커밋이면 그 커밋을 태그로 묶거나 "
                            "squash 커밋을 head 로 하는 줄을 장부에 더한다") from None
        if full.lower().startswith(rev.lower()):
            return full
    at = tag_commit(repo, rev)
    if at is None:
        raise TreeError(f"움직이는 ref 거나 없는 rev 다: {rev!r} — 장부의 범위 칸은 커밋 해시 또는 태그로 적는다")
    return at


def is_ancestor(repo: str, a: str, b: str) -> bool:
    """``a`` 가 ``b`` 의 조상(같음 포함)인가."""
    try:
        r = subprocess.run(["git", "-C", repo, "merge-base", "--is-ancestor", a, b], capture_output=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise TreeError(f"git 을 부르지 못했다: {e}") from None
    if r.returncode not in (0, 1):
        raise TreeError(f"git 실패: git merge-base --is-ancestor {a[:12]} {b[:12]} error={r.stderr.decode('utf-8', 'replace').strip()[:200]}")
    return r.returncode == 0


def same_content(repo: str, a: str, b: str, paths: tuple[str, ...]) -> bool:
    """두 커밋에서 ``paths``(설정 루트 기준 pathspec)의 내용이 같은가."""
    try:
        r = subprocess.run(["git", "-C", repo, "diff", "--quiet", "--no-ext-diff", "--no-textconv", a, b, "--", *paths],
                           capture_output=True, timeout=600)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise TreeError(f"git 을 부르지 못했다: {e}") from None
    if r.returncode not in (0, 1):
        raise TreeError(f"git 실패: git diff --quiet {a[:12]} {b[:12]} error={r.stderr.decode('utf-8', 'replace').strip()[:200]}")
    return r.returncode == 0


def merge_heads(repo: str) -> tuple[str, ...]:
    """풀고 있는 머지가 들여오는 커밋(``MERGE_HEAD`` 의 줄). 머지 중이 아니면 빈 튜플."""
    at = _git(repo, "rev-parse", "--git-path", "MERGE_HEAD", timeout=60).decode("utf-8", "surrogateescape").rstrip("\n")
    try:
        with open(os.path.join(repo, at), encoding="ascii") as f:
            return tuple(f.read().split())
    except FileNotFoundError:
        return ()


def parents(repo: str, rev: str) -> list[str]:
    """커밋의 부모 해시(첫 부모가 먼저)."""
    return _git(repo, "rev-list", "--parents", "-n", "1", rev, "--", ctx=f"git rev-list rev={rev}", timeout=60).decode("ascii").split()[1:]


def last_merge(repo: str) -> Optional[str]:
    """HEAD 의 첫 부모 이력에서 가장 최근 머지 커밋. 없으면 None."""
    return next(iter(_git(repo, "rev-list", "--merges", "--first-parent", "-n", "1", "HEAD", "--", timeout=120).decode("ascii").split()), None)


# 머지가 아닌 일이 남기는 파일 — 이때의 HEAD 는 풀고 있는 일의 결과가 아니다
OTHER_WORK = (("rebase-merge", "rebase"), ("rebase-apply", "rebase"), ("CHERRY_PICK_HEAD", "cherry-pick"), ("REVERT_HEAD", "revert"),
              ("SQUASH_MSG", "squash 머지"))


def other_work(repo: str) -> Optional[str]:
    """끝내지 않은 rebase · cherry-pick · revert · squash 머지의 이름. 없으면 None."""
    args = [a for name, _what in OTHER_WORK for a in ("--git-path", name)]
    at = _git(repo, "rev-parse", *args, timeout=60).decode("utf-8", "surrogateescape").splitlines()
    return next((what for path, (_name, what) in zip(at, OTHER_WORK) if os.path.exists(os.path.join(repo, path))), None)


def merge_bases(repo: str, a: str, *others: str) -> list[str]:
    """``a`` 와 ``others`` 를 모두 합친 것의 가장 가까운 공통 조상. 이력이 이어지지 않으면 빈 목록, 여럿이면(엇갈린 머지) 모두."""
    try:
        r = subprocess.run(["git", "-C", repo, "merge-base", "--all", a, *others], capture_output=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise TreeError(f"git 을 부르지 못했다: {e}") from None
    if r.returncode not in (0, 1) or (r.returncode == 1 and r.stderr.strip()):
        raise TreeError(f"git 실패: git merge-base --all {' '.join(x[:12] for x in (a, *others))} "
                        f"error={r.stderr.decode('utf-8', 'replace').strip()[:200]}")
    return r.stdout.decode("ascii").split()


def empty_tree(repo: str) -> str:
    """빈 트리의 id(해시 종류는 저장소를 따른다). 공통 조상이 없는 머지의 기점으로 쓴다."""
    return _git(repo, "hash-object", "-t", "tree", "--stdin", stdin=b"", timeout=60).decode("ascii").strip()


def diff_paths(repo: str, a: str, b: Optional[str] = None) -> list[str]:
    """두 커밋(``b`` 가 없으면 ``a`` 와 작업 트리의 추적 파일)이 다른 경로. 설정 루트 기준이고 그 아래만이다."""
    return sorted(set(_diff_names(repo, a, *((b,) if b else ()))))


def unmerged(repo: str) -> list[str]:
    """git 이 아직 충돌로 보는 파일(설정 루트 기준). 설정 루트 밖의 파일은 ``:/<최상위 기준 경로>`` 로 낸다."""
    out = _git(repo, "ls-files", "-u", "-z", "--full-name", "--", ":/", timeout=60)
    tops = sorted({row.partition("\t")[2] for row in _paths(out)})
    return _named(repo, "\0".join(tops).encode("utf-8", "surrogateescape"))


def unstaged(repo: str) -> tuple[list[str], list[str]]:
    """(색인과 작업 트리가 다른 추적 파일, 추적 안 된 파일). 둘 다 그대로 커밋하면 들어가지 않는다. 설정 루트 기준이고 그 아래만이다."""
    return _diff_names(repo), _untracked(repo)


def shallow(repo: str) -> bool:
    """이력을 일부만 받은 클론인가. 부모나 공통 조상이 없다고 나와도 믿을 수 없다."""
    return _git(repo, "rev-parse", "--is-shallow-repository", timeout=60).strip() == b"true"


def blob(repo: str, rev: str, rel: str) -> Optional[bytes]:
    """``rev`` 의 파일 내용(``rel`` 은 설정 루트 기준). 그 판에 그 파일이 없으면 None."""
    try:
        r = subprocess.run(["git", "-C", repo, "cat-file", "blob", f"{rev}:./{rel}"], capture_output=True, timeout=120)
    except (OSError, ValueError, subprocess.TimeoutExpired) as e:
        raise TreeError(f"git 을 부르지 못했다: {e}") from None
    return r.stdout if r.returncode == 0 else None


def tree_files(repo: str, rev: str) -> list[str]:
    """``rev`` 의 추적 파일 경로(설정 루트 기준 · 그 아래만)."""
    return _paths(_git(repo, "ls-tree", "-r", "--name-only", "-z", rev, "--", ".", ctx=f"git ls-tree {rev[:12]}", timeout=120))


def worktree_files(repo: str) -> list[str]:
    """작업 트리에 있는 추적 파일과 추적 안 된 파일(``.gitignore`` 제외) — 설정 루트 기준 · 그 아래만."""
    out = _paths(_git(repo, "ls-files", "-c", "-o", "--exclude-standard", "-z", "--", ".", timeout=120))
    return sorted({p for p in out if os.path.lexists(os.path.join(repo, p))})


def _overlay_tree(repo: str, full: str) -> str:
    """``full`` 커밋 위에 작업 트리의 바뀐 파일을 올린 트리 id(``worktree_changes`` · 지운 파일은 지운다).

    임시 인덱스(GIT_INDEX_FILE)에서 한다 — 저장소의 인덱스 · 작업 트리는 건드리지 않는다. git 이 커밋할 때와 같이
    정규화하므로(core.autocrlf · .gitattributes) 어느 줄 끝 모드에서도 줄 끝이 섞이지 않는다. HEAD 대비 지운 경로
    (작업 트리에서 지운 파일 · ``git rm --cached`` 로 추적을 끊은 파일)는 디스크에 있어도 뺀다. 나머지 바뀐 파일과
    .gitignore 되지 않은 추적 안 된 파일은 올린다. 바뀐 파일은 HEAD 대비라 ``full`` 은 HEAD 여야 뜻이 있다(cli 가 막는다).
    대가로 참조 없는 객체가 ``.git/objects`` 에 남는다(gc 가 치운다).
    """
    gone = set(_diff_names(repo, "HEAD", filt="D"))
    keep = [p for p in worktree_changes(repo) if p not in gone and not p.endswith("/")]   # «sub/» 는 추적 안 된 안쪽 저장소다
    nul = lambda ps: b"".join(p.encode("utf-8", "surrogateescape") + b"\0" for p in ps)
    split = ("-c", "core.splitIndex=false")      # 임시 인덱스가 .git 에 sharedindex 파일을 남기지 않게
    with tempfile.TemporaryDirectory(prefix="cld_overlay_") as tmp:
        env = dict(os.environ, GIT_INDEX_FILE=os.path.join(tmp, "index"))
        _git(repo, *split, "read-tree", full, ctx="git read-tree (overlay)", env=env)
        if gone:
            _git(repo, *split, "update-index", "--force-remove", "-z", "--stdin", ctx="git update-index --force-remove (overlay)",
                 env=env, stdin=nul(sorted(gone)), timeout=1800)
        if keep:
            _git(repo, *split, "update-index", "--add", "--remove", "--replace", "-z", "--stdin", ctx="git update-index --add (overlay)",
                 env=env, stdin=nul(keep), timeout=1800)
        return _git(repo, *split, "write-tree", ctx="git write-tree (overlay)", env=env).decode("ascii").strip()


def extract(repo: str, rev: str, out_dir: str, eol: str = "repo", overlay: bool = False) -> str:
    """``rev`` 를 ``out_dir`` 에 푼다. out_dir 은 없거나 비어 있어야 한다. 풀린 커밋 해시를 돌려준다.

    Args:
        repo: 저장소 루트.
        rev: 풀 커밋.
        out_dir: 풀 폴더(없거나 비어 있어야 한다 — 지우지 않는다).
        eol: ``repo``(기본) 또는 ``checkout`` — 모듈 설명.
        overlay: 참이면 rev 위에 작업 트리의 바뀐 파일을 올린다(``_overlay_tree``).
    """
    if eol not in EOL_MODES:
        raise TreeError(f"줄 끝 모드가 틀렸다: eol={eol!r} — {' · '.join(EOL_MODES)}")
    if os.path.exists(out_dir) and os.listdir(out_dir):
        raise TreeError(f"출력 폴더가 비어 있지 않다: {out_dir} — 새 폴더를 쓴다(지우지 않는다)")
    full = resolve(repo, rev)
    target = _overlay_tree(repo, full) if overlay else full
    eol_args = ("-c", "core.autocrlf=false") if eol == "repo" else ()
    data = _git(repo, *eol_args, "archive", "--format=tar", target, ctx=f"rev={rev}", timeout=1800)
    os.makedirs(out_dir, exist_ok=True)
    try:
        with tarfile.open(fileobj=io.BytesIO(data)) as tf:
            try:
                tf.extractall(out_dir, filter="data")
            except TypeError:   # 3.11.4 전 — filter 인자가 없다(git archive 출력은 저장소 안 경로만 담는다)
                tf.extractall(out_dir)
    except tarfile.TarError as e:   # 트리 밖을 가리키는 링크 등(filter="data" 가 거부한다)
        raise TreeError(f"트리를 풀지 못했다: rev={rev} error={e} — 일부만 풀렸을 수 있다: {out_dir}") from None
    return full


def subst(letter: str, target: str) -> None:
    """Windows ``subst`` 로 짧은 드라이브를 매핑한다(검증이 끝나면 ``subst X: /d`` 로 푼다)."""
    if os.name != "nt":
        raise TreeError("subst 는 Windows 전용이다")
    letter = letter.rstrip(":\\/").upper()
    if len(letter) != 1 or not letter.isalpha():
        raise TreeError(f"드라이브 문자가 틀렸다: {letter!r}")
    if os.path.exists(f"{letter}:\\"):
        raise TreeError(f"{letter}: 가 이미 있다 — 다른 문자를 쓴다")
    r = subprocess.run(["subst", f"{letter}:", os.path.abspath(target)], capture_output=True, text=True, timeout=30)
    if r.returncode != 0:
        raise TreeError(f"subst 실패: {r.stdout.strip()} {r.stderr.strip()}")
