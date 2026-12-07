# -*- coding: utf-8 -*-
"""커밋 하나를 깨끗한 트리로 푼다 — 독립 검증은 작업 트리가 아니라 커밋을 검증한다. 게이트 증거용 저장소 상태도 읽는다.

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
import subprocess
import tarfile
import tempfile
from dataclasses import dataclass
from typing import Optional

EOL_MODES = ("repo", "checkout")


class TreeError(RuntimeError):
    """트리를 풀거나 git 으로 저장소 상태를 읽지 못했다."""


@dataclass(frozen=True)
class RepoState:
    """게이트를 돌 때의 저장소 상태(summary.json 증거). git 저장소가 아니거나 커밋이 없으면 셋 다 None 이다."""

    head: Optional[str]          # HEAD 커밋 해시
    dirty: Optional[bool]        # 작업 트리가 HEAD 와 다른가(추적 파일 변경 또는 추적 안 된 파일)
    dirty_digest: Optional[str]  # sha256(`git diff HEAD --binary` 바이트 + NUL + 추적 안 된 파일 목록(NUL 구분)) — 저장소 전체
    error: Optional[str] = None  # HEAD 는 읽었는데 diff · 목록을 읽지 못했으면 그 사유(dirty · dirty_digest 는 None)


def _git(repo: str, *args: str, ctx: str = "", env: Optional[dict[str, str]] = None, stdin: Optional[bytes] = None,
         timeout: int = 120) -> bytes:
    """git 을 인자 목록으로 부르고 stdout 바이트를 돌려준다. 실패하면 TreeError(맥락 또는 명령 · stderr)."""
    try:
        r = subprocess.run(["git", "-C", repo, *args], capture_output=True, env=env, input=stdin, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise TreeError(f"git 을 부르지 못했다: {e}") from None
    if r.returncode != 0:
        err = r.stderr.decode("utf-8", "replace").strip()[:200]
        raise TreeError(f"git 실패: {ctx or 'git ' + ' '.join(args[:3])} error={err}")
    return r.stdout


def _paths(out: bytes) -> list[str]:
    """``-z`` 출력의 경로 목록. surrogateescape 로 풀어 바이트로 되돌릴 수 있게 둔다(UTF-8 이 아닌 이름도 잃지 않는다)."""
    return [p for p in out.decode("utf-8", "surrogateescape").split("\0") if p]


def _untracked(repo: str) -> list[str]:
    """추적 안 된 파일(.gitignore 제외) — 설정 루트 기준 · 그 아래만."""
    return _paths(_git(repo, "ls-files", "--others", "--exclude-standard", "-z"))


def _diff_names(repo: str, *revs: str, filt: str = "", ctx: str = "") -> list[str]:
    """``git diff --name-only`` — 설정 루트 기준(``--relative`` · 그 아래만) · 이름 바꿈은 옛 · 새 경로 둘 다."""
    extra = (f"--diff-filter={filt}",) if filt else ()
    return _paths(_git(repo, "diff", "--name-only", "--no-renames", "--relative", *extra, "-z", *revs, "--", ctx=ctx))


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


def git_dir(repo: str) -> str:
    """저장소의 git 폴더 절대 경로(worktree 면 그 worktree 의 폴더)."""
    return _git(repo, "rev-parse", "--absolute-git-dir").decode("utf-8", "surrogateescape").strip()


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
    except TreeError as e:
        return RepoState(head, None, None, str(e))
    h.update(b"\0" + untracked)
    return RepoState(head, nonempty or bool(untracked), h.hexdigest())


def resolve(repo: str, rev: str) -> str:
    """rev 의 커밋 해시. 커밋이 아니면 TreeError(«git 실패: rev=…»)."""
    return _git(repo, "rev-parse", "--verify", f"{rev}^{{commit}}", ctx=f"rev={rev}", timeout=60).decode("ascii").strip()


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
