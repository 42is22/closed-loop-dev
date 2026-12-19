# -*- coding: utf-8 -*-
"""closed-loop-dev 하네스 시험 — 표준 라이브러리 unittest.

    python -m unittest discover -s tests -v
git 이 필요한 사례(tree · verify scope)는 이 저장소가 git 저장소이고 커밋이 있을 때만 돈다(아니면 skip).
"""
from __future__ import annotations

import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "harness"))

from cldlib import checks, cli, config, handover, hooks, initcmd, ledger, mdtext, mergecheck, patch, prompt, status  # noqa: E402

CLD = os.path.join(ROOT, "harness", "cld.py")
PRE_MATCHER = "Bash|PowerShell|EnterWorktree|Agent"     # hooks.json PreToolUse matcher(T-47)
GUARD_TAIL = "; exit $LASTEXITCODE"                      # PreToolUse 명령 꼬리(T-18)


def _env(**extra: str) -> dict[str, str]:
    """하네스 프로세스에 줄 환경. 물려받은 CLAUDE_PROJECT_DIR 을 지운다.

    훅은 사건 cwd 에서 설정을 못 찾으면 CLAUDE_PROJECT_DIR 에서 다시 찾는다(T-19). Claude Code 안에서 시험을 돌리면 그 값이
    이 저장소(설정 있음)라 «설정 없음» 시험이 이 저장소의 설정을 잡는다(공허한 통과). 시험이 주면 그 값을 쓴다.
    """
    env = {k: v for k, v in os.environ.items() if k.upper() != "CLAUDE_PROJECT_DIR"}
    env.update(extra)
    return env


def _run(args: list[str], cwd: str, stdin: str = "", extra_env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, CLD, *args], cwd=cwd, input=stdin, capture_output=True, text=True,
                          encoding="utf-8", env=_env(PYTHONIOENCODING="utf-8", **(extra_env or {})), timeout=120)


class InitedRepo(unittest.TestCase):
    """init 을 돈 임시 저장소(각 시험마다 새로)."""

    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp(prefix="cld_test_")
        self.res = initcmd.run(self.tmp, "Demo 프로젝트", slug="demo", date="2026-09-30")

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def cfg(self) -> config.Config:
        return config.load(self.tmp)


class TestInit(InitedRepo):
    def test_files_and_no_overwrite(self):
        made = {d for d, w in self.res if w == "만듦"}
        for rel in ("docs/PLN-demo_master_plan-20260930.md", "docs/GDE-demo_phase_session_prompts-20260930.md",
                    "docs/GDE-demo_phase_handover-20260930.md", "tasks/README.md", ".cld/config.toml",
                    ".claude/rules/cld-process.md", ".claude/rules/cld-git.md", ".cld/harness"):
            self.assertIn(rel, made)
        self.assertTrue(os.path.isfile(os.path.join(self.tmp, ".cld", "harness", "cldlib", "prompt.py")))
        again = initcmd.run(self.tmp, "Demo 프로젝트", slug="demo", date="2026-09-30")
        self.assertTrue(all(w.startswith("건너뜀") for _, w in again), again)

    def test_placeholders_filled(self):
        for rel in ("docs/PLN-demo_master_plan-20260930.md", ".cld/config.toml", ".claude/rules/cld-process.md"):
            text = Path(os.path.join(self.tmp, rel)).read_text(encoding="utf-8")
            self.assertNotRegex(text, r"\{\{[A-Z0-9_]+\}\}", rel)
        cfg = self.cfg()
        self.assertEqual(cfg.project, "Demo 프로젝트")
        self.assertTrue(os.path.isfile(cfg.path(cfg.handover)))

    def test_master_plan_subsections_in_order(self):
        text = Path(self.tmp, "docs", "PLN-demo_master_plan-20260930.md").read_text(encoding="utf-8")
        self.assertEqual(re.findall(r"^### (2\.\d+) ", text, re.M), ["2.1", "2.2", "2.3"])   # 번호 순서 = 물리 순서

    def test_status_reads_template(self):
        st = status.collect(self.cfg())
        self.assertEqual([r.phase for r in st.rows], ["P1"])
        self.assertEqual(st.next_phase.phase, "P1")
        self.assertTrue(st.prompt_section)
        self.assertIsNone(st.handover_top)          # 항목 없음
        self.assertEqual(st.notes, ())


class TestPrompt(InitedRepo):
    def doc(self) -> str:
        cfg = self.cfg()
        return Path(cfg.path(cfg.session_prompts)).read_text(encoding="utf-8")

    def test_build_green(self):
        b = prompt.build(self.doc(), "P1", "Demo")
        self.assertEqual(b.mode, "🟢")
        self.assertEqual(b.parts, ("head", "common", "P1"))
        self.assertIn("■ 먼저 읽을 것", b.text)
        self.assertIn("P1 을 수행한다", b.text)
        self.assertNotIn("다중 에이전트 운용 —", b.text)
        self.assertLessEqual(b.head_lines, 10)

    def test_yellow_attaches_multi_red_adds_keyword(self):
        y = prompt.build(self.doc(), "P1", "Demo", mode="🟡")
        self.assertIn("multi", y.parts)
        self.assertNotIn("ultracode", y.text.lower())
        r = prompt.build(self.doc(), "P1", "Demo", mode="🔴")
        self.assertTrue(r.text.split("\n")[0].lower().startswith("ultracode"))

    def test_keyword_in_green_rejected(self):
        doc = self.doc().replace("P1 을 수행한다.", "P1 을 수행한다. ultracode", 1)
        with self.assertRaises(prompt.PromptError):
            prompt.build(doc, "P1", "Demo")

    def test_long_head_rejected(self):
        doc = self.doc().replace("```cld-head\n", "```cld-head\n" + "줄\n" * 12, 1)
        with self.assertRaises(prompt.PromptError):
            prompt.build(doc, "P1", "Demo")

    def test_missing_section(self):
        with self.assertRaises(prompt.PromptError):
            prompt.build(self.doc(), "P9", "Demo")

    def test_cli_build(self):
        out = os.path.join(self.tmp, "p.txt")
        r = _run(["prompt", "build", "P1", "--out", out], self.tmp)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(Path(out).read_text(encoding="utf-8").startswith("🟢"))
        r = _run(["prompt", "build", "P1", "--mode", "red", "--out", out], self.tmp)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("머리 첫 줄의 모드 🟢 를 🔴 로 바꿨다", r.stderr)

    def test_mode_override_retargets_head(self):
        # 틀 머리(🟢) + --mode 🔴: 거부하지 않고 첫 줄의 모드를 맞춘다. 두 모드 지시가 섞이지 않는다
        r = prompt.build(self.doc(), "P1", "Demo", mode="🔴")
        first = r.text.split("\n")[0]
        self.assertTrue(first.lower().startswith("ultracode · 🔴"), first)
        self.assertNotIn("🟢", first)
        self.assertIn("모드 변경: 이번 세션은 🔴 다", first)
        self.assertIn("multi", r.parts)
        self.assertEqual(len(r.notes), 1)
        # 🔴 머리를 🟢 로 낮춘다: 첫 줄의 낱말을 떼고 다중 블록을 붙이지 않는다
        red = self.doc().replace("```cld-head\n🟢", "```cld-head\nultracode · 🔴", 1)
        g = prompt.build(red, "P1", "Demo", mode="🟢")
        self.assertTrue(g.text.startswith("🟢 이번 세션"), g.text[:60])
        self.assertNotIn("ultracode", g.text.lower())
        self.assertNotIn("multi", g.parts)
        # 문서 머리가 없으면 기본 머리다. 바꾼 것이 없다
        nohead = re.sub(r"```cld-head\n.*?```\n", "", self.doc(), count=1, flags=re.S)
        d = prompt.build(nohead, "P1", "Demo", mode="🔴")
        self.assertEqual(d.notes, ())
        self.assertTrue(d.text.split("\n")[0].lower().startswith("ultracode · 🔴"))
        self.assertNotIn("워크플로 없이", d.text.split("\n")[0])
        # 머리 첫 줄에 모드 이모지가 없으면 손대지 않는다(뒤 줄의 🔴 멈춤 조건 표시는 모드가 아니다)
        plain = self.doc().replace("```cld-head\n🟢 ", "```cld-head\n", 1)
        p = prompt.build(plain, "P1", "Demo", mode="🟡")
        self.assertEqual(p.notes, ())
        self.assertTrue(p.text.startswith("이번 세션"))


class TestHandover(InitedRepo):
    def path(self) -> str:
        cfg = self.cfg()
        return cfg.path(cfg.handover)

    def test_new_then_check(self):
        text = Path(self.path()).read_text(encoding="utf-8")
        new = handover.new_entry(text, "P1", "첫 Phase", "2026-09-30")
        r = handover.check(new)
        self.assertFalse(r.ok)
        self.assertTrue(any("자리표시" in p for p in r.problems))
        filled = handover.PLACEHOLDER_RE.sub("없음", new)
        r2 = handover.check(filled)
        self.assertTrue(r2.ok, r2.problems)
        with self.assertRaises(handover.HandoverError):
            handover.new_entry(filled, "P1", "또", "2026-09-30")

    def test_numeric_phase_ids(self):
        text = Path(self.path()).read_text(encoding="utf-8")
        self.assertTrue({"0", "1"} <= {s.id for s in mdtext.sections(text)})     # 틀에 «## 0.» · «## 1.» 절이 있다
        for pid in ("0", "1"):
            text = handover.new_entry(text, pid, "숫자 Phase", "2026-12-07")
        self.assertEqual([s.id for s in handover.entries(text)], ["1", "0"])
        with self.assertRaises(handover.HandoverError):
            handover.new_entry(text, "1", "또", "2026-12-07")                  # 표식 뒤의 같은 id 는 거부한다

    def test_missing_cell_and_empty(self):
        text = Path(self.path()).read_text(encoding="utf-8")
        filled = handover.PLACEHOLDER_RE.sub("없음", handover.new_entry(text, "P1", "첫", "2026-09-30"))
        no_cell = filled.replace("### 되돌리는 법\n\n없음\n", "")
        self.assertTrue(any("되돌리는 법" in p for p in handover.check(no_cell).problems))
        empty = filled.replace("### 되돌리는 법\n\n없음\n", "### 되돌리는 법\n\n")
        self.assertTrue(any("비었다" in p for p in handover.check(empty).problems))

    def test_cli_new_keeps_crlf(self):
        p = self.path()
        raw = Path(p).read_bytes().replace(b"\n", b"\r\n")
        Path(p).write_bytes(raw)
        r = _run(["handover", "new", "--phase", "P1", "--title", "첫"], self.tmp)
        self.assertEqual(r.returncode, 0, r.stderr)
        after = Path(p).read_bytes()
        self.assertEqual(after.count(b"\r\n"), after.count(b"\n"))
        self.assertEqual(_run(["handover", "check"], self.tmp).returncode, 1)   # 자리표시가 남았다


class TestPatch(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp(prefix="cld_patch_")

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def w(self, name: str, data: bytes) -> str:
        p = os.path.join(self.tmp, name)
        Path(p).write_bytes(data)
        return p

    def test_crlf_preserved_and_all_or_nothing(self):
        a = self.w("a.md", "하나\r\n둘\r\n".encode())
        b = self.w("b.md", "셋\n".encode())
        edits = [patch.Edit("a.md", "하나\n둘", "하나\n둘\n더"), patch.Edit("b.md", "없는 자리", "x")]
        with self.assertRaises(patch.PatchError):
            patch.apply(edits, self.tmp)
        self.assertEqual(Path(a).read_bytes(), "하나\r\n둘\r\n".encode())    # 아무것도 쓰지 않았다
        patch.apply(edits[:1], self.tmp)
        self.assertEqual(Path(a).read_bytes(), "하나\r\n둘\r\n더\r\n".encode())

    def test_count_and_check(self):
        self.w("c.md", b"x x\n")
        with self.assertRaises(patch.PatchError):
            patch.apply([patch.Edit("c.md", "x", "y")], self.tmp)
        patch.apply([patch.Edit("c.md", "x", "y", 2)], self.tmp, check_only=True)
        self.assertEqual(Path(os.path.join(self.tmp, "c.md")).read_bytes(), b"x x\n")

    def test_mixed_eol_refused(self):
        self.w("m.md", b"a\r\nb\n")
        with self.assertRaises(patch.PatchError):
            patch.apply([patch.Edit("m.md", "a", "z")], self.tmp)

    def test_spec_file(self):
        self.w("d.md", b"old\n")
        spec = self.w("s.json", json.dumps({"edits": [{"path": "d.md", "old": "old", "new": "new"}]}).encode())
        r = _run(["patch", spec, "--root-dir", self.tmp], self.tmp)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(Path(os.path.join(self.tmp, "d.md")).read_bytes(), b"new\n")


class TestGitGuard(unittest.TestCase):
    DENY = ["git commit -m x", "git -C repo commit -F m.txt", "git -c core.x=1 push origin main", "cd a && git reset --hard",
            "echo hi; git checkout -- f", "git tag -a v1 -m x", "git tag v1", "git branch new", "git branch -D x",
            "git stash", "git clean -fdx", "/usr/bin/git merge x", "git switch main", "git restore f",
            "git remote add o url", "git config user.name x", "git pull",
            # PowerShell 꼴 · 셸을 부르는 낱말(0.2.1)
            "(git commit -m x)", "Invoke-Expression \"git push\"", "cmd /c git push", "pwsh -Command \"git reset --hard\"",
            "bash -lc \"git push\"", "$(git push)", "& { git push }", "& \"C:\\Program Files\\Git\\cmd\\git.exe\" push",
            "C:/Git/cmd/git.exe commit -m x", "iex 'git tag v1'", "powershell.exe -NoProfile -Command \"cd x; git stash\"",
            "cmd.exe /C git commit -m x", "Set-Location x; git reset --hard", "sh -c 'git checkout -- f'",
            # 여러 줄 · 줄 이음(0.2.2)
            "cd repo\ngit commit -m x", "Set-Location C:/repo\r\ngit push origin main", "git add -A && \\\n  git commit -m x",
            "git -C repo \\\n  push origin main", "Set-Location C:\\repo\\\ngit push", "x=`git rev-parse HEAD`\ngit push",
            "git -C x `\n  commit -m y", "bash -c \"cd x\ngit push\"", "cd x\ngit commit -m \"it's",
            "# It's time to commit\ngit commit -am wip\n# That's it", "<# Don't #>\r\ngit push\r\n<# That's it #>",
            "git status # it's fine\ngit push\necho done # that's all", "echo " + "\\" * 2000 + "\ngit push origin main"]
    ALLOW = ["git status", "git --no-pager diff", "git log --oneline -n 5", "git show HEAD", "git tag", "git tag -l",
             "git branch", "git branch -a", "git stash list", "git blame f", "git fetch", "git config --get user.name",
             "git archive HEAD", "echo git commit", "grep -n 'git commit' f", "git remote -v", "python -c 'x'",
             "bash -c \"git status\"", "pwsh -Command \"git log -n 1\"", "echo bash -c \"git push\"", "Invoke-Expression \"git diff\"",
             "(git status)", "cmd /c \"git log\"", "awk '{print $1}' f", "Get-ChildItem | Select-Object { $_.Name }",
             "echo hi\ngit status", "git log -n 1 \\\n  --oneline", "cat > a.md <<'EOF'\nuse git commit later\nEOF",
             "echo \"line1\nsee git push docs\""]

    # T-05(0.3.0): 앞말 뒤의 git · 알려진 우회 꼴 — V1 보고서 · S1 끝 보고
    DENY_T05 = ["GIT_EDITOR=true git rebase --continue", "env A=B git push", "env -i git push", "if true; then git push; fi",
                "for f in a; do git commit -m $f; done", "timeout 10 git push", "timeout -s KILL 5 git push",
                "ls | xargs git checkout --", "nohup git push &", "! git push", "nice -n 5 git commit -m x", "sudo -u git git push",
                "&{ git push }", "&git push", "@(git push)", "$x = git push", "$x=git push", "$r=(git commit -m x)",
                "C:\\Git\\cmd\\git.exe push", "& C:\\Git\\cmd\\git.exe commit -m x",
                "\"$(git push)\"", "echo \"$(git commit -m x)\"", "x=$(git push)", "x=`git push`", "echo `git commit -am x`",
                "echo \"use `git push` later\"", "echo $(echo $(git push))", "x=$(echo a; git push origin main)",
                "powershell \"git push\"", "powershell -NoProfile \"git push\"", "powershell -ExecutionPolicy Bypass \"git push\"",
                "pwsh -Com \"git push\"", "powershell -co \"git reset --hard\"", "powershell /c git push",
                "find . -name x -exec git checkout -- {} \\;", "find . -execdir git checkout -- {} +",
                "$(" * 500 + "git push" + ")" * 500]
    ALLOW_T05 = ["echo $(git status)", "x=$(git rev-parse HEAD)", "echo `git log -n 1`", "powershell -File x.ps1",
                 "timeout 10 git status", "xargs git log", "env A=B git diff", "GIT_PAGER=cat git log", "nohup python x.py &",
                 "if true; then git status; fi", "echo then git push", "Write-Output \"$(Get-Date)\"", "$x = git rev-parse HEAD",
                 "find . -name '*.py' -exec grep -l git {} \\;", "echo 'a = b'", "powershell -c \"git status\"",
                 "git log --format='%H %s' -n 3", "Get-Content f | Select-String 'git push'", "@(" * 10 + "git status" + ")" * 10]

    def test_matrix(self):
        for c in self.DENY:
            self.assertIsNotNone(hooks.git_write_reason(c), c)
        for c in self.ALLOW:
            self.assertIsNone(hooks.git_write_reason(c), c)

    # S5 검토 워크플로가 찾은 꼴 — 🔴 퇴행 둘(따옴표 인자의 & · 값 매개변수 뒤 -Command) · 남은 우회 · 새 거짓 거부
    DENY_REVIEW = ["powershell -Command \"& { git push }\"",
                   "powershell -ExecutionPolicy Bypass -WindowStyle Hidden -Command \"git push\"",
                   "powershell -ExecutionPolicy Bypass -WindowStyle Hidden \"git push\"", "powershell -File x.ps1 -Command \"git push\"",
                   "bash -c \"( cd x && git push )\"", "bash -c \"{ git push; }\"", "pwsh -Command \"(git push)\"", "iex (\"git push\")",
                   "cmd /cgit push", "cmd /C\"git push\"", "bash -c -- \"git push\"", "$x += git push", "[void](git push)",
                   "diff <(git push) x", "cat <<EOF\nx $(git push)\nEOF", "git config user.name x", "git config --unset user.name",
                   "LC_ALL=C git config --global core.x y", "git tag v1 > /dev/null", "git tag v1 2>&1"]
    ALLOW_REVIEW = ["echo 'run `git push` later'", "grep -n '$(git push)' f", "cat > n.md <<'EOF'\nrun `git push` later\nEOF",
                    "GIT_OPTIONAL_LOCKS=0 git tag 2>/dev/null | head -40", "GIT_PAGER=cat git branch 2>&1",
                    "LC_ALL=C git config user.email", "echo \"$(git config user.email)\"", "email=$(git config user.email)",
                    "timeout 5 git tag > tags.txt", "git config --global user.name", "python -c 'print(\"$(git push)\")'"]
    # bash 의 \" 는 따옴표 안 글자다 — Bash 도구에서는 \ 를 글자로 본 판을 보지 않는다(셸을 모르면 본다 · 닫히는 쪽)
    BASH_JSON = ["curl -d \"{\\\"text\\\":\\\"git commit done\\\"}\" http://x",
                 "echo \"{\\\"tool_input\\\":{\\\"command\\\":\\\"git commit -m x\\\"}}\" | python h.py"]

    # S5 재검토: 날 토큰의 & · 빈 값 · config 하위 명령 · &> · PowerShell 백틱 · <<< · 주석 속 heredoc 꼴 · 복합 대입
    PS_GIT = "&\"C:\\Program Files\\Git\\cmd\\git.exe\""
    DENY_REREVIEW = ["Invoke-Command {" + PS_GIT + " push}", "1 | ForEach-Object {" + PS_GIT + " commit -m x}",
                     "Write-Output (" + PS_GIT + " push)", "git config core.hooksPath ''", "git config --global user.email \"\"",
                     "git config edit", "git config --local edit", "git config -- core.abbrev -1", "git tag &>/dev/null v1",
                     "git branch &>/dev/null newb", "git config &>/dev/null k v", "grep -c a <<< 'abc'\nr=\"$(git commit -m x)\"",
                     "# use <<'EOF' style\necho \"$(git push)\"", "echo \"cat <<'EOF'\"\nx=\"$(git push)\"",
                     "$x+=git push", "$x -= git push", "$x ??= git push"]
    PS_BACKTICK = ["Write-Output \"Result:`n$(git push)\"", "Write-Output \"a`tb\"; $r = \"$(git push)\"", "$m = \"`n$(git push)\"",
                   "Write-Host \"`$x $(git push)\""]
    ALLOW_REREVIEW = ["git config --get-regexp k", "git config get user.name", "git config list", "git config k 2>&1"]

    def test_s5_rereview_forms(self):
        for c in self.DENY_REREVIEW:
            self.assertIsNotNone(hooks.git_write_reason(c), c)
        for c in self.PS_BACKTICK:                                         # PowerShell 의 ` 는 이스케이프다
            self.assertIsNotNone(hooks.git_write_reason(c, shell="ps"), c)
            self.assertIsNotNone(hooks.git_write_reason(c), c)
        for c in self.ALLOW_REREVIEW:
            self.assertIsNone(hooks.git_write_reason(c), c)
        # 짝이 맞지 않으면 따옴표를 무시하고 한 번 더 펼친다(작은따옴표가 뒤를 다 삼키는 꼴)
        self.assertIn("git push", hooks._substitutions("echo don't $(git push)", "bash"))
        import time
        for deep in ("powershell " + "-X 1 " * 2000 + "-Command \"git push\"",                   # 위치 후보가 제곱으로 늘던 꼴
                     "echo \"$(git push)\"; " + "cmd /c " * 16 + "git status" + " x" * 40 + " \\"):  # \ 판이 깊이마다 갑절이던 꼴
            t0 = time.monotonic()
            self.assertIsNotNone(hooks.git_write_reason(deep))
            self.assertLess(time.monotonic() - t0, 2.0)

    def test_s5_review_forms(self):
        for c in self.DENY_REVIEW:
            self.assertIsNotNone(hooks.git_write_reason(c), c)
        for c in self.ALLOW_REVIEW:
            self.assertIsNone(hooks.git_write_reason(c), c)
        for c in self.BASH_JSON:
            self.assertIsNone(hooks.git_write_reason(c, shell="bash"), c)
            self.assertIsNotNone(hooks.git_write_reason(c), c)
        self.assertIsNotNone(hooks.git_write_reason("C:\\Git\\cmd\\git.exe push", shell="ps"))

    def test_t05_prefixes_and_known_bypasses(self):
        for c in self.DENY_T05:
            self.assertIsNotNone(hooks.git_write_reason(c), c)
        for c in self.ALLOW_T05:
            self.assertIsNone(hooks.git_write_reason(c), c)
        # 셸 낱말 · 치환이 16겹 넘게 중첩되면 펼쳐 보지 못한다 — RecursionError · 시간 초과로 열지 않고 거부한다(닫히는 쪽)
        for inner in ("git push", "git status"):
            reason = hooks.git_write_reason("bash -c " * 400 + inner)
            self.assertIsNotNone(reason, inner)
        for deep in ("bash -c " * 400 + "git status", "@(" * 300 + "git status" + ")" * 300):
            self.assertIn("중첩", hooks.git_write_reason(deep))
        import time
        for deep in ("echo \"" + "$(" * 12000 + "git push" + ")" * 12000 + "\"", "$(" * 20000 + ")" * 20000):
            t0 = time.monotonic()                                               # S5 검토: 치환 펼침이 10초(훅 시간 초과)를 넘던 꼴
            self.assertIsNotNone(hooks.git_write_reason(deep))
            self.assertLess(time.monotonic() - t0, 8.0)

    # S10 T-22: 분류(2026-12-11) 때 0.4.0 이 허용하던 꼴 — 과제 사실 1 · 5 · 9. 사용자 결정 ⓪(1) «모두 막는다»(2026-12-11)
    DENY_T22 = ["(git config --global user.email '')", "(cd sub && git config core.hooksPath '')",
                "cmd /c git config --global user.email ''", "git config edit&", "sleep 0&git push", "true& git push",
                "eval git push", "eval \"git push\"", "eval 'git push'", "git 2>/dev/null push", "2>/dev/null git push",
                "$'git' push", "$\"git\" push", "git $(echo push)"]
    # S10 이해 · 반증 워크플로가 찾은 꼴. 리다이렉션 연산자 · 치환으로 만든 하위 명령 · ANSI-C 이스케이프 · zsh 꼴(Bash 도구는
    # $SHELL 이 zsh 면 zsh 로 돈다) · cmd //c · 빈 따옴표 뒤 리다이렉션. git 전역 옵션 값의 치환은 0.4.0 에 있던 🔴 이다
    DENY_S10 = ["> f git push", "git -C . 2>/dev/null push", "git 2>/dev/null -C . push", "git 2>&1 tag v1", "git < /dev/null push",
                "git `echo push`", "git \"$(echo push)\"", "git -C . $(echo push)", "git (echo push)",
                "git -C \"$(pwd)\" commit -m x", "git -C $(pwd) commit -m x", "git -C $(git rev-parse --show-toplevel) commit -m x",
                "git --work-tree=$(pwd) commit -m x", "git -c x=$(echo y) push", "git -c \"user.name=$(whoami)\" commit",
                "git -C \"$(cd a && pwd)\" push", "git -C `cd a; pwd` push", "git -C (Get-Location) commit -m x",
                "<<< x git push", ">| f git push", "<> f git push", "git <<< x push", "git config core.hooksPath ''>/dev/null",
                "git config user.email ''2>&1", "git config k ''; echo", "(git config k \"\")", "eval git config k ''",
                "$'\\x67it' push", "$'\\147it' push", "g$'it' push", "git -c 'x=$(' commit -m x", "git -C 'a`' push",
                "=git push", "noglob git push", "nocorrect git push",
                "cmd //c git push", "cmd /c \"git status&git push\"",
                "bash <<'EOF'\necho \"$(git push)\"\nEOF"]          # 여러 줄 명령은 줄마다 $( 를 본다(사용자 결정 2026-12-11)
    ALLOW_S10 = ["git config user.name", "(git config user.name)", "nohup python x.py &", "git config k 2>&1", "git log 2>&1 | head",
                 "> f echo git push", "echo hi&& git status", "git -C \"$(pwd)\" status", "git -C (Get-Location) log",
                 "cmd /c \"git log\"", "echo 'a $' && git status", "eval echo hi", "git --no-pager log", "echo $'hello\\n'",
                 "git tag 2>/dev/null", "git tag &>/dev/null", "git branch >&2", "git tag |& cat", "> git push",
                 "timeout 5 git tag > tags.txt", "printf $'a\\tb'", "git log $'--oneline'",
                 "& \"C:\\Program Files\\Git\\cmd\\git.exe\" status",
                 # S10 셋째 반증: zsh 의 - 앞말은 보지 않는다(마크다운 글머리 «- git tag …» 를 heredoc 으로 쓰는 일과 가를 수 없다 ·
                 # 0.4.0 과 같다 · README «보지 않는 것»). bash · PowerShell 에서는 명령이 아니다
                 "- git push"]
    # 셸 값을 주면 그 셸에서만 뜻이 다른 꼴(S10 이 셸 값으로도 돌리며 확인했다). bash 는 \ 를 지워 경로가 깨지고 · PowerShell 의 ` 는 이스케이프다
    SHELL_ONLY_ALLOW = {"bash": {"C:\\Git\\cmd\\git.exe push", "& C:\\Git\\cmd\\git.exe commit -m x"},
                        "ps": {"x=`git push`", "echo `git commit -am x`", "echo \"use `git push` later\""}}

    def test_s10_t22_forms_in_every_shell(self):
        for sh in ("", "bash", "ps"):
            for c in self.DENY_T22 + self.DENY_S10:
                self.assertIsNotNone(hooks.git_write_reason(c, shell=sh), (sh, c))
            for c in self.ALLOW_S10:
                self.assertIsNone(hooks.git_write_reason(c, shell=sh), (sh, c))
        # 앞 판들의 표도 셸 값으로 돈다(셸을 모를 때의 판정은 위 시험들이 본다)
        for sh in ("bash", "ps"):
            for c in self.DENY + self.DENY_T05 + self.DENY_REVIEW + self.DENY_REREVIEW:
                if c not in self.SHELL_ONLY_ALLOW[sh]:
                    self.assertIsNotNone(hooks.git_write_reason(c, shell=sh), (sh, c))
            for c in self.ALLOW + self.ALLOW_T05 + self.ALLOW_REVIEW + self.ALLOW_REREVIEW:
                self.assertIsNone(hooks.git_write_reason(c, shell=sh), (sh, c))
            for c in self.SHELL_ONLY_ALLOW[sh]:
                self.assertIsNone(hooks.git_write_reason(c, shell=sh), (sh, c))
                self.assertIsNotNone(hooks.git_write_reason(c), c)                # 셸을 모르면 막는다(닫히는 쪽)

    def test_s10_comment_mask(self):
        """줄 머리 주석만 가린다(사용자 결정 2026-12-11 · T-22 ⓪(2)). 셸을 아는 도구 명령(깊이 0)에서, 앞 줄들이 따옴표 ·
        이스케이프 · heredoc 없이 끝날 때만이다. 나머지는 0.4.0 처럼 거부한다(닫히는 쪽)."""
        for sh in ("bash", "ps"):
            self.assertIsNone(hooks.git_write_reason("# run $(git push) later\ngit status", shell=sh), sh)
            self.assertIsNone(hooks.git_write_reason("cd x\n  # $(git commit -m y)\ngit log", shell=sh), sh)
            self.assertIsNotNone(hooks.git_write_reason("# x\ngit push", shell=sh), sh)                   # 주석 뒤 줄은 본다
            self.assertIsNotNone(hooks.git_write_reason("echo \"a\nb\"\n# $(git push)\ngit status", shell=sh), sh)   # 따옴표 줄 뒤
            self.assertIsNotNone(hooks.git_write_reason("git status # $(git push)", shell=sh), sh)        # 줄 안 주석은 가리지 않는다
            self.assertIsNotNone(hooks.git_write_reason("bash -c '# $(git push)\ngit status'", shell=sh), sh)   # 깊이 1 은 가리지 않는다
        self.assertIsNotNone(hooks.git_write_reason("# run $(git push) later\ngit status"))           # 셸을 모르면 가리지 않는다
        self.assertIsNotNone(hooks.git_write_reason("cat <<EOF\n# $(git push)\nEOF", shell="bash"))   # heredoc 본문은 줄마다 본다
        # S10 검토: 홀 CR 은 PowerShell 의 줄 끝이다 · 따옴표 · ${ · \ · 백틱 · (( · [[ · here-string · <# 줄 뒤로는 가리지 않는다 ·
        # 깊이 1(cmd /c 의 인자)은 가리지 않는다
        unsure = ["echo 'a\nb'", "echo ${x}", "echo a\\", "echo `a`", "(( x = 1 ))", "[[ -f a ]]", "@'", "<# x"]
        for sh in ("bash", "ps"):
            self.assertIsNotNone(hooks.git_write_reason("# c\rgit push", shell=sh), sh)
            self.assertIsNone(hooks.git_write_reason("# c\r\ngit status\r\n", shell=sh), sh)            # CRLF 는 줄 끝이다
            for line in unsure:
                self.assertIsNotNone(hooks.git_write_reason(f"{line}\n# $(git push)\ngit status", shell=sh), (sh, line))
            self.assertIsNotNone(hooks.git_write_reason("cmd /c \"# x & git push\"", shell=sh), sh)

    def test_s10_t20_time_bounds(self):
        """T-20: 감싸는 명령 반복 · 블록 꼴 · PowerShell 위치 인자 꼴이 훅 시간 상한(10 s) 안에서 끝나고, 다 못 보면 거부한다."""
        import time
        cases = {"감싸는 명령 반복": "timeout 9 " + "sh -c x " * 1500 + "; git push",
                 "cmd 반복": "timeout 9 " + "cmd /c x " * 1500 + "; git push",
                 "블록 꼴": "timeout 9 " + "iex x " * 500 + "'" + "\n" * 2970 + "' ; git push",
                 "PowerShell 위치 인자 2,000개": "powershell " + "a " * 2000}
        for name, cmd in cases.items():
            t0 = time.monotonic()
            reason = hooks.git_write_reason(cmd)
            self.assertLess(time.monotonic() - t0, 2.0, name)
            self.assertEqual(reason is None, name.startswith("PowerShell"), (name, reason))
        reason = hooks.git_write_reason("powershell " + "-X 1 " * 9 + "git status")   # 후보 아홉 — 상한(8) 넘음
        self.assertIn(f"후보가 {hooks.PS_MAX_CANDIDATES}개를 넘어", reason)
        big = " ; ".join(f"bash -c 'echo {i}{'x' * 100_000}'" for i in range(3))      # 펼칠 글 30만 자(같은 글은 메모가 한 번만 센다)
        self.assertIn("200,000자를 넘어", hooks.git_write_reason(big))
        self.assertIsNone(hooks.git_write_reason(" ; ".join(f"bash -c 'echo {i}{'x' * 10_000}'" for i in range(3))))
        same = " ; ".join(f"bash -c 'echo {'x' * 100_000}'" for _ in range(3))      # 같은 글 셋 — 메모가 없으면 30만 자로 센다
        self.assertIsNone(hooks.git_write_reason(same))
        # S10 검토: 감싸는 명령 뒤 git 낱말 수천 개(인자를 끝까지 모아 제곱 · 24,000자 10.9 s) · 긴 config 인자 · 짝 없는 옵션 값
        for name, cmd, shell in (("git 낱말 반복", "env echo " + "git " * 6000 + "; git push", ""),
                                 ("config 인자 반복", "env echo git config " + "a " * 8000, "ps"),
                                 ("짝 없는 옵션 값 반복", "env " + "git -C $(x " * 2000, "bash")):
            t0 = time.monotonic()
            self.assertIsNotNone(hooks.git_write_reason(cmd, shell=shell), name)
            self.assertLess(time.monotonic() - t0, 2.0, name)
        self.assertIn("옵션 값이 날 토큰", hooks.git_write_reason("git -C $(" + "x " * 300 + ") status", shell="bash"))
        self.assertIsNone(hooks.git_write_reason("git -C $(" + "x " * 200 + ") status", shell="bash"))
        # S10 재검토: 감싸는 명령 뒤 git · 셸 낱말 꼴 머리 수천 개(머리마다 끝까지 걸어 제곱 · 32,000자 17 ~ 61 s). 셸 모름이 가장 느리다
        for name, cmd, want in (("옵션 꼴 머리", "env " + "-/git " * 5300 + "; git push", "git push"),
                                ("리다이렉션 꼴 머리", "env " + "> /git " * 4500 + "; git push", "git push"),
                                ("같은 하위 명령 뒤 리다이렉션", "env " + "-/git " * 2600 + "tag " + ">/x " * 4000, None),
                                ("셸 낱말 머리", "env " + "sh " * 10000, "셸 낱말 머리 뒤 인자")):
            t0 = time.monotonic()
            reason = hooks.git_write_reason(cmd)
            self.assertLess(time.monotonic() - t0, 2.0, name)
            if want in (None, "git push"):
                self.assertEqual(reason, want, name)
            else:
                self.assertIn(want, reason or "", name)

    # S10 검토 · PowerShell 7 워크플로가 찾은 꼴(2026-12-12 · 새 심각도 기준 §9 2026-12-11 로 🔴). 옵션 값의 ${…} · 안쪽 ( · 백틱,
    # 홀 CR, 리다이렉션 대상의 치환 · {fd}> · *>, 셸 낱말 인자의 변형, 주석으로 읽던 산술 · ${…} 안, PowerShell 의 붙여 쓴 { } ( ) ·
    # 점 원천 · 대입 앞말, 하위 명령 뒤 괄호 인자(pwsh 7 은 빈 값을 넘긴다)
    DENY_S10R = [
        "git -C ${REPO:-$(git rev-parse --show-toplevel)} commit -m x", "git -C $(dirname ${BASH_SOURCE[0]:-$0}) commit -m x",
        "git -c user.name=$(echo ${USER:-me}) commit -m x", "git -c user.email=`git config --get user.email` commit -m x",
        "git -C ([IO.Path]::Combine($PWD, 'sub')) commit -m x", "git -C ($PWD.Path.Replace('a','b')) commit -m x",
        "git --config-env=a=B commit -m x", "git --config-env a=B commit -m x",
        "git --attr-source HEAD commit -m x",
        "# c\rgit push", "#\rgit push", "echo a\n# c\rgit push", "# c\rgit config k ''",
        "git 2>\"$(mktemp)\" push", "git 2>$(mktemp) push", "git > $(mktemp) 2>&1 push", "git <<<$(echo x) push",
        "git >/dev/$(echo null) push", "{fd}>/dev/null git push", "git {fd}>/dev/null push", "git *>$null push", "git *>&1 commit -m x",
        "git -C . *>&1 commit -m x", "git *> $null push", "git *>>x.txt push", "git > (Join-Path $env:TEMP 'x') push",
        "git *>$null tag v1",
        "bash -c -e 'git push'", "bash -c -o errexit 'git push'", "eval -- git push", "cmd //r git push", "cmd /r git push",
        "Invoke-Expression -Command:'git push'", "iex -c 'git push'", "iex -Co 'git push'", "Invoke-Expression -Comm 'git push'",
        "cmd /c --% git push", "cmd /c --% \"git push\"", "pwsh -c --% git push", "cmd /c 'call git push'", "iex('git push')",
        "powershell -Command '' git push", "eval '' git push", "iex '' git push",
        ": $((\n\t#$(git push)\n))", "echo ${x:-\n\t#$(git push)\n}", "echo $[\n\t#$(git push)\n]]",
        "git {push,origin}", "git {commit,-m,x}",
        "(git push).Count", "(git pull).Length", "Write-Host(git push)", "!(git push)", "@{a=(git push)}", "$true ?(git push):1",
        "$x=$false ?0:(git push)", "$x = $true ? (git push):0", "$null ??(git push)", "($null)??(git push)", "$x ??=(git push)",
        "${x}??=(git push)", "$a=@(1);${a}?[(git push)]", "$x?.Foo((git push))", "if true;then(git push);fi",
        ". git push", ". 'git' push", ".'git' push", "return git push", "throw git push", "return(git push)", "[string]$x=git push",
        "git config k ('')", "git config core.hooksPath ([string]'')", "git config k $([string]::Empty)", "git config k \"$()\"",
        "git config k @('')", "git config k (,'')", "git config k (\"\")", "git config k ( '' )", "$true ?(git config k ('')):0",
        "git tag ('v1')", "git tag (echo v1)", "git tag $('v1')", "git tag @('v1')", "git tag (Get-Content VERSION)",
        "git tag \"$(echo v1)\"", "git branch ('nb')", "git config user.name (whoami)", "git remote ('add') o u", "git tag $(cat VERSION)"]
    DENY_S10R_BASH = ["git pu{sh,}", ": $((\n#`git push`\n))"]          # bash 만 펼친다(PowerShell 에는 중괄호 펼침 · 산술 백틱이 없다)
    DENY_S10R_PS = [                                                    # PowerShell 만 토큰을 끊는 꼴(bash 에서는 한 낱말 · 다른 뜻)
        ".{git push}", "<#\n#>git push", "<#x#>git push", "git <#x#>push", "Get-ChildItem -Directory|%{git -C $_.FullName pull}",
        "foreach($d in Get-ChildItem -Directory){git -C $d.FullName pull}", "git add -A;if($?){git commit -m wip}",
        "try{git push origin main}catch{Write-Error $_}", "1..2|%{git stash}",
        "if((git branch --show-current) -ne 'main'){git switch main}", "{git push}.Invoke()", "Invoke-Command{git push}",
        "1|ForEach-Object -Parallel{git push}", "1|% -Parallel{git push}", "1|ForEach-Object -Parallel:{git push}",
        "Start-ThreadJob{git push}|Receive-Job -Wait", "Start-ThreadJob -ScriptBlock:{git push}|Receive-Job -Wait",
        "& {process{}clean{git push}}", "$x =git push", "$x +=git push", "[string]$x =git push", "${x}=git push", "$x.y=git push",
        "$x[0]=git push", "$a,$b=git push", "$x=$y=git push", "@{a=git push}", "[pscustomobject]@{a=git push}",
        "@'\n\"C:\\x\\$(git push)\"\n'@ | iex",
        "git -C (pwd).Path commit -m x"]   # bash 에서는 문법 오류다(괄호 뒤에 붙은 낱말 · Git Bash 5.2 exit 2 실측 · S10 셋째 반증)
    ALLOW_S10R = [
        "git --work-tree=$(pwd) status", "git -C (pwd).Path status", "git -C ([IO.Path]::Combine($PWD, 'sub')) status",
        "git -C ${REPO:-$(git rev-parse --show-toplevel)} status", "git tag *>$null", "git branch *>$null", "git config user.name *>$null",
        "git log --format='%h (%s)'", "if ($LASTEXITCODE) { git status }", "Get-ChildItem | Where-Object {$_.Name -like '*git*'}",
        "$b = (git branch --show-current).Trim()", "if((git branch --show-current) -ne 'main'){Write-Host x}", "echo \"(git push)\"",
        "Write-Host('git push')", "git tag -l (x)", "git config --get (x)", "git tag --sort=-v:refname", "echo 'a=git push'",
        "(git log -1 --format=%H)", "git -C $PWD.Path status", "@(git branch -a).Count", "(git tag).Count", "(git branch).Count",
        "$(git tag -l).Count", "echo $(git tag)x", "for f in $(git ls-files); do echo $f; done"]

    def test_s10_review_forms(self):
        for sh in ("", "bash", "ps"):
            for c in self.DENY_S10R:
                self.assertIsNotNone(hooks.git_write_reason(c, shell=sh), (sh, c))
            for c in self.ALLOW_S10R:
                self.assertIsNone(hooks.git_write_reason(c, shell=sh), (sh, c))
        for sh, cases in (("bash", self.DENY_S10R_BASH), ("ps", self.DENY_S10R_PS)):
            for c in cases:
                self.assertIsNotNone(hooks.git_write_reason(c, shell=sh), (sh, c))
                self.assertIsNotNone(hooks.git_write_reason(c), c)                # 셸을 모르면 두 셸로 다 본다
        self.assertIsNone(hooks.git_write_reason("git pu{sh,}", shell="ps"))     # PowerShell 의 { } 는 스크립트 블록이다
        self.assertEqual(hooks.git_write_reason("git {push,origin}", shell="bash"), "git <치환으로 만든 하위 명령>")
        self.assertEqual(hooks.git_write_reason("git pu{sh,}", shell="bash"), "git <중괄호 펼침으로 만든 하위 명령>")
        self.assertEqual(hooks.git_write_reason("git remote ('add') o u", shell="ps"), "git remote <치환>")

    # S10 재검토(2026-12-12 · 새 심각도 기준 🔴). (꼴, 판정하는 셸). 퇴행 · 토큰 가르기 · 하위 명령 낱말 · 셸 낱말 · 주석 · bash 5.3
    # ${ 명령; } · 새 셸과 감싸는 명령 · 시험 빈틈(돌연변이가 살아남던 꼴). 허용 꼴은 이 고침이 오거부로 바꾸지 않아야 하는 꼴이다
    _B, _P, _A = ("bash",), ("ps",), ("", "bash", "ps")
    DENY_S10R2 = [
        # 이번 변경의 퇴행
        ("echo \"${'}\" ; echo \"$(git push)\" ; echo \"${'}\"", _A), ("echo \"$['\" ; echo \"$(git push)\" ; echo \"']\"", _A),
        ("echo \"$${'\" ; echo \"$(git push)\" ; echo \"'}\"", _A), ("echo \"$$['\" ; echo \"$(git push)\" ; echo \"']\"", _A),
        ("git tag > $(mktemp) v1", _A), ("git branch > $(mktemp) nb", _A), ("git tag *>$(New-TemporaryFile) v1", _A),
        ("git config 2>$(mktemp) user.name evil", _A),
        # tokenize
        ("Write-Host '$('; if($?){git push}", _P), ("Write-Host '@('; 1|%{git push}", _P), ("Write-Host '${'; try{git push}catch{}", _P),
        ("Write-Host '$('; Write-Host(git push)", _P), ("git add -A; Write-Host 'done $('; if($?){git commit -m wip}", _P),
        ("echo '$('; if true;then(git push);fi", _B), ("echo \"$(printf '(')\"; if true;then(git push);fi", _B),
        ("${x(}='v'; if($?){git push}", _P), ("echo ${x:-(}; if true;then(git push);fi", _B),
        ("Write-Host '<#'; git <#x#>push", _P), ("git status # <#\ngit <#x#>push", _P), ("Write-Host '<#'\n<#\nnote\n#>git push", _P),
        ("Write-Host '<#'; <#c#>git push", _P),
        ("exit git push", _P), ("coproc git push; wait", _B), ("cmd /c \"if 1==1 git push\"", _P),
        ("cmd /c \"if exist C:\\Windows git push\"", _P), ("cmd /c \"@git push\"", _P), ("cmd /c \"IF 1==1 git push\"", _P),
        ("Write-Host \"a`\"b\"; & \"C:\\x y\\git.exe\" push", _P), ("$msg = \"tag `\"v1\"; & \"C:\\x y\\git.exe\" push", _P),
        ("echo \"$(printf '\"')\"; \"/c/x y/git\" push", _B), ("Write-Host \"a`\"b\"; & \"git\" push", _P),
        ("git -C $(pwd) -c core.commentChar='(' commit -m x", _B), ("git -C (Get-Location) -c core.commentChar='(' commit -m x", _P),
        # words
        ("git -C $(pwd | sed 's/(.*//') commit -m x", _B), ("git -c a.b=$(printf %s {) commit", _B),
        ("git -C ($PWD.Path.Split('(')[0]) commit -m x", _P), ("git *>$('x' + ')') push", _P),
        ("git config $(echo user.name) evil", _A), ("git config \"$(echo user.name)\" evil", _B), ("git config (echo user.name) evil", _P),
        ("git config ('user.name','evil')", _P), ("git config $(echo user.name evil)", _B), ("git config $(echo core.hooksPath) ''", _A),
        ("git config core.commentChar \">\"", _A), ("git tag '>x'", _A), ("git config user.name '}'", _A), ("git branch '}'", _A),
        ("git remote -v add o u", _A), ("git remote --verbose add o2 u", _A), ("git tag --sort=refname v1", _A),
        ("git tag --format='%(refname)' v2", _A), ("git branch -v b1", _A), ("git branch --sort=refname b3", _A),
        ("git tag --column t1", _A),
        # shellwords · comments
        ("iex -ErrorAction Stop 'git push'", _P), ("iex -Verbose 'git push'", _P), ("Invoke-Expression -ErrorAction:Stop 'git push'", _P),
        ("iex -OutVariable o 'git push'", _P), ("Invoke-Expression -ErrorAction Stop -Command 'git push'", _P),
        ("cmd /d/c git push", _P), ("cmd /q/c git push", _P), ("cmd /s/c \"git push\"", _P), ("cmd /e:on/c git push", _P),
        ("cmd /v:on/c git push", _P), ("cmd --% /d/c git push", _P), ("cmd /c cmd/c git push", _P),
        ("bash -co pipefail 'git push'", _A), ("bash -oc pipefail 'git push'", _A), ("bash -cO extglob 'git push'", _A),
        ("bash -c -oe pipefail 'git push'", _A), ("bash -c -Oe extglob 'git push'", _A), ("bash -c -oo pipefail errexit 'git push'", _A),
        ("bash -c -O extglob 'git push'", _A), ("bash -c +o errexit 'git push'", _A),
        ("foreach ($x in git push) { }", _P), ("cmd /c \"if not exist zz git push\"", _P),
        ("((\n#$(git push)\n1 ))", _B), ("for ((i=0;\n#$(git push)\ni<0;)); do :; done", _B),
        ("echo a\r#$(git push)", _B), ("echo a\r#`git push`", _B), ("echo a<#$(git push)#>", _P), ("git status a<#$(git push)#>", _P),
        ("${'} ; git push ; ${'}", _P), ("${a'b} ; echo \"$(git push)\" ; ${a'b}", _P),
        # copies 4 · critic
        ("echo ${ git push; }", _B), ("${ git push; }", _B), ("echo \"${ git push; }\"", _B), (": ${ git commit -qm x; }", _B),
        ("echo a${ git push; }b", _B), ("echo ${\tgit push; }", _B), ("echo ${| git push; }", _B),
        ("bash -c 'git pu{sh,}'", _P), ("bash -c ': $((\n#`git push`\n))'", _P), ("cmd /c bash -c 'git -C `cd a; pwd` push'", _P),
        ("cmd //c bash -c \"git pu{sh,}\"", _A), ("pwsh -c \"bash -c 'git pu{sh,}'\"", _A),
        ("zsh -c 'git push'", _A), ("dash -c 'git push'", _A), ("ksh -c 'git push'", _A), ("/bin/zsh -c 'git push'", _A),
        ("busybox sh -c 'git push'", _A), ("repeat 1 git push", _A), ("repeat 1 do git push; done", _A), ("wsl git push", _A),
        ("wsl -e git push", _A), ("winpty git push", _A), ("cmd /c start /b /wait git push", _A), ("setsid git push", _A),
        ("flock /tmp/l git push", _A), ("watch -n1 git push", _A), ("watch 'git push'", _A), ("strace git push", _A),
        ("caffeinate git push", _A), ("chronic git push", _A), ("uv run git push", _A), ("conda run -n x git push", _A),
        ("unbuffer git push", _A), ("script -qc 'git push' /dev/null", _A), ("su -c 'git push'", _A), ("su root -c 'git push'", _A),
        ("runuser -u x -- git push", _A), ("flock /tmp/l -c 'git push'", _A), ("torsocks git push", _A), ("proxychains git push", _A),
        ("systemd-run --user git push", _A), ("git -P push", _A), ("git --no-pager push", _A),
        ("start git push", _A), ("start /b git push", _A), ("Start \"\" git push", _A), ("Start-Process git push", _A),
        ("saps git push", _A), ("Start-Process -FilePath git -ArgumentList push", _A),
        # 시험 빈틈(돌연변이)
        ("${x}=iex 'git push'", _P), ("$x=iex 'git push'", _P), ("$x.y=pwsh -c 'git push'", _P), ("@{a=iex 'git push'}", _P),
        ("$x =iex 'git push'", _P), ("REPO=. git -C ${REPO:-/no such dir} commit -m x", _B),
        ("git config user.name" + " --global" * 63 + " evil", _A),
    ]
    ALLOW_S10R2 = [
        ("git -C $(dirname $(pwd)) log -1", _B), ("git -C $(echo $(pwd)) status", _B), ("git -C ((Get-Location).Path) status", _P),
        ("git -C ((Resolve-Path ..).Path) log -1", _P), ("git -C ($(pwd)) log -1", _P), ("git --git-dir ((Join-Path $PWD .git)) log -1", _P),
        ("git -C ((git rev-parse --show-toplevel).Trim()) log -1", _P), ("git -C $(pwd) log -1", _B),
        ("git -c core.commentChar='(' log -1" + "\necho line done" * 80, _B), ("git 2>'err(1.txt' status" + "\necho x" * 80, _B),
        ("echo $(pwd)git push", _B), ("printf '%s\\n' $(date)git commit", _B), ("cmd=(git push origin main); echo \"${cmd[@]}\"", _B),
        ("cmd /c \"set X=git push\"", _P), ("echo `pwd`git push", _B), ("git tag --sort=refname", _A), ("git tag -n5 v3", _A),
        ("git tag -l 'v*'", _A), ("git tag --contains HEAD", _A), ("git branch -v", _A), ("git branch -vv", _A),
        ("git branch --contains HEAD", _A), ("git remote -v", _A), ("git remote --verbose show", _A), ("git config --get user.name", _A),
        ("git log --format='%h (%s)'", _A), ("git tag --format='%(refname)'", _A), ("echo '$(git push)'", _A), ("git status", _A),
        ("# $(git push) later\r\ngit status\r\n", _B + _P), ("git remote update", _A), ("foreach ($x in 1,2) { git status }", _P),
        ("for f in a b; do git log $f; done", _B), ("if [ -d .git ]; then git status; fi", _B),
        ("git log --author=git push", _A), ("echo \\(git push\\)", _B), ("Start-Process git -ArgumentList log", _A),
        ("Start-Process notepad", _A),
    ]

    def test_s10_rereview_forms(self):
        import time
        for c, shells in self.DENY_S10R2:
            for sh in shells:
                t0 = time.monotonic()
                self.assertIsNotNone(hooks.git_write_reason(c, shell=sh), (sh, c))
                self.assertLess(time.monotonic() - t0, 2.0, (sh, c))
        for c, shells in self.ALLOW_S10R2:
            for sh in shells:
                self.assertIsNone(hooks.git_write_reason(c, shell=sh), (sh, c))
        # 재검토 비평: 하위 명령 자리 중괄호 · <# 반복 · 줄 이음과 치환을 섞은 긴 꼴이 훅 시간 상한 안에서 거부로 끝난다
        for name, cmd, sh in (("중괄호", "git x{" + "," * 30000 + " ; git push", ""),
                              ("<# 반복", "<#" * 16000 + "\n; git push", "ps"),
                              ("<# 반복 + 줄 이음", "<#" * 16000 + " `\n\"$(git push)\"", "ps"),
                              ("백틱 중괄호", "git x`{" + "." * 24000 + " `\n<#c#> C:\\x \"$(git push)\"\n1", "ps")):
            t0 = time.monotonic()
            self.assertIsNotNone(hooks.git_write_reason(cmd, shell=sh), name)
            self.assertLess(time.monotonic() - t0, 2.0, name)

    # S10 셋째 반증(2026-12-12 · 새 심각도 기준 🔴). (꼴, 판정하는 셸). 다른 셸에서 문법 오류이거나 글자로 남는 꼴은 그 셸을 뺐다
    # (셸 모름 "" 은 모두 막는다). 퇴행(PowerShell 의 `` · $$( · 시간 · tag · branch 옵션) · 0.4.0 부터인 `' · 굽은 따옴표 · 치환 몸을
    # 비운 판 · )then · 중괄호 낱말 · 이스케이프 뒤 # · heredoc 끝말 · $'…' · case · ${ 명령; } · config · .exe 하위 명령 · 셸 낱말 인자 · npx
    _BE, _PE = ("", "bash"), ("", "ps")
    DENY_S10R3 = [
        ('Write-Host "Run ``git status``"; git push; Write-Host "then ``git log``"', _A),
        ('$m = "see ``x``"; git commit -am wip; $n = "and ``y``"', _A), ("Write-Host `'; git push; Write-Host `'", _A),
        ("Write-Host ‘\"’; git push; Write-Host ‘\"’", _PE), ("Write-Host “'”; git push; Write-Host “'”", _PE),
        ("Write-Output “'”; Write-Output “$(git push)”; Write-Output “'”", _PE),
        ("echo \"$(printf '\"')\"; git push; echo \"$(printf '\"')\"", _A), ("Write-Host \"$('\"')\"; git push; Write-Host \"$('\"')\"", _A),
        ("git -C \"$(echo . ; : \")\")\" commit -m x", _A),
        ("case x in x)git push;; esac", _BE), ("case x in (x)git push;; esac", _BE), ("if (true)then git push; fi", _BE),
        ("for ((i=0;i<1;i++))do git push; done", _BE),
        ("git -C $(cd sub && { pwd; }) push", _A), ("git -c a.b=$(printf %s }) commit -m x", _A),
        ("git config 2>$(echo /dev/null; { :; }) user.name evil", _A), ("git -C $(Write-Output .; if(1){}) commit -m x", _A),
        ("Write-Output $$(git push)", _PE), ("Write-Output a$$(git push)", _PE),
        ("echo a\\ #$(git push)", _BE), ("echo my\\ #notes \"$(git push)\"", _BE), ("echo a\\;#$(git push)", _BE),
        ("cat <<EOF\n EOF\n' \"$(git push)\" '\nEOF", _BE), ("cat <<-EOF\n\t EOF\n' \"$(git push)\" '\nEOF", _BE),
        ("echo $'it\\'s' \"$(git push)\" \\'", _BE), ("echo \"$(case x in *) git push;; esac)\"", _BE),
        ("echo \"${ echo }; git push; }\"", _BE), ("echo \"${ echo {; git push; }\"", _BE),
        ("git tag -m -l v1", _A), ("git tag -m -n v1", _A), ("git tag --format -l v1", _A), ("git branch --sort -l b1", _A),
        ("git branch -dr origin/x -r", _A), ("git branch --del -r origin/x", _A), ("git branch -uorigin/x", _A),
        ("git branch --set-upstream-t=origin/x", _A), ("git branch --unset-u", _A), ("git branch -a -dr origin/x", _A),
        ("git config core.hooksPath /tmp/h --show-origin", _A), ("git config user.name evil --get", _A),
        ("git config --comment -l user.name evil", _A), ("git config --unset-a user.name", _A), ("git config --remove-s user", _A),
        ("git commit.exe -am x", _A), ("git tag.exe v1", _A), ("git config.exe user.name evil", _A),
        ("git -C . commit.exe --allow-empty -m y", _A),
        ("su -c'git push'", _A), ("script -qc'git push' /dev/null", _A), ("fish --command 'git push'", _A),
        ("fish --command='git push'", _A), ("fish -C 'git push' -c true", _A),
        ("npx -c 'git push'", _A), ("npx --call 'git push'", _A), ("npm exec -c 'git push'", _A),
    ]
    ALLOW_S10R3 = [
        ("git branch --sort committerdate", _A), ("git branch --sort=-committerdate --format '%(refname:short)'", _A),
        ("git tag --sort=-v:refname --format '%(refname:short)'", _A), ("git tag --sort version:refname", _A),
        ("git branch --points-at HEAD", _A), ("git branch --list '- git push'", _A), ("git tag -ln 'v*'", _A),
        ("git config -f .gitmodules --get-regexp path", _A), ("git config --type bool core.filemode", _A),
        ("git config --default false core.ignorecase", _A), ("git config --get-urlmatch http.proxy https://example.com", _A),
        ("git config --get-color color.diff.new green", _A),
        ("echo \"$$(git push)\"", _A), ("Write-Output \"$$(git push)\"", _A),   # 따옴표 안 $$( 는 두 셸 모두 치환이 아니다(실측)
        ("cat > /tmp/msg.txt <<'EOF'\nfeat: 요약\n\n- git tag v0.4.1 은 사용자가 단다\nEOF", _B),
        ("@'\nfeat: 요약\n\n- git branch 정리는 사용자가 한다\n'@ | Set-Content -Encoding utf8 msg.txt", _P),
        ("@'\nIf git tag fails, ask the user\n'@ | Set-Content notes.md", _P),
    ]

    def test_s10_third_refutation_forms(self):
        import time
        for c, shells in self.DENY_S10R3:
            for sh in shells:
                self.assertIsNotNone(hooks.git_write_reason(c, shell=sh), (sh, c))
        for c, shells in self.ALLOW_S10R3:
            for sh in shells:
                self.assertIsNone(hooks.git_write_reason(c, shell=sh), (sh, c))
        # 판 곱하기: 치환 여덟 겹 안의 줄 이음 · $'…' · ${…} · <#…#> 줄 1,400개(30,000자 · ps 27.6 s · bash 5.2 s 이던 꼴)
        body = "".join(f"a{i} $'a' ${{-}} <##>\\\n" for i in range(1400))
        for sh in ("ps", "bash", ""):
            t0 = time.monotonic()
            self.assertEqual(hooks.git_write_reason("echo " + "$(" * 8 + "\n" + body + "\n" + ")" * 8 + ' "$(git push)"', shell=sh),
                             "git push", sh)
            self.assertLess(time.monotonic() - t0, 2.0, sh)


class TestHooks(InitedRepo):
    def test_pre_bash_deny_and_allow(self):
        ev = {"cwd": self.tmp, "tool_name": "Bash", "tool_input": {"command": "git commit -m x"}}
        r = _run(["hook", "pre-bash"], self.tmp, json.dumps(ev))
        self.assertEqual(r.returncode, 0, r.stderr)
        out = json.loads(r.stdout)
        self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "deny")
        self.assertIn(".claude/rules/cld-git.md", out["hookSpecificOutput"]["permissionDecisionReason"])
        ev["tool_input"]["command"] = "git status"
        r = _run(["hook", "pre-bash"], self.tmp, json.dumps(ev))
        self.assertEqual((r.returncode, r.stdout), (0, ""))

    def test_powershell_tool_event(self):
        # 2026-12-07 실측한 PowerShell 도구의 PreToolUse 입력 꼴(tool_name · tool_input.command)
        ev = {"cwd": self.tmp, "hook_event_name": "PreToolUse", "tool_name": "PowerShell",
              "tool_input": {"command": "Set-Location x; git push", "description": "push"}}
        out = json.loads(_run(["hook", "pre-bash"], self.tmp, json.dumps(ev)).stdout)
        self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "deny")

    def test_multiline_deny_names_cause_and_alternative(self):
        """V6(사용자 결정 2026-12-13): 여러 줄 명령을 git 가드가 거부하면 원인(글 줄)과 대안(Write 도구)을 적는다.

        T-55 사실 12(PowerShell here-string 으로 python 에 먹인 git(…) 도우미 줄)와 V6 FD-1(글 줄 안 붙여 쓴 괄호)이
        그 꼴이다. 한 줄 명령과 guard.extra_deny 의 거부에는 붙이지 않는다.
        """
        script = "import subprocess\ndef git(*a):\n    return subprocess.check_output(['git', *a], text=True)\nprint(git('log', '-1'))\n"
        cases = [("PowerShell", "@'\n" + script + "'@ | python -", True),
                 ("PowerShell", "@'\r" + script.replace("\n", "\r") + "'@ | python -", True),     # 줄마다 판은 홀 CR 로도 나눈다
                 ("Bash", "cat > note.md <<'EOF'\n태그는 사용자가 단다(git tag -a v1).\nEOF", True),
                 ("Bash", "git push origin main", False)]
        for tool, cmd, hint in cases:
            ev = {"cwd": self.tmp, "tool_name": tool, "tool_input": {"command": cmd}}
            out = json.loads(_run(["hook", "pre-bash"], self.tmp, json.dumps(ev)).stdout)["hookSpecificOutput"]
            self.assertEqual(out["permissionDecision"], "deny", cmd)
            for part in ("글 줄을 명령으로 읽었을 수 있다", "Write 도구", "git 쓰기는 파일로 옮겨 돌리지 않는다"):   # 원인 · 대안 · 우회 금지
                (self.assertIn if hint else self.assertNotIn)(part, out["permissionDecisionReason"], cmd)
        cfgp = os.path.join(self.tmp, ".cld", "config.toml")
        good = Path(cfgp).read_text(encoding="utf-8")
        Path(cfgp).write_text(good.replace("extra_deny = []", "extra_deny = ['\\bpip\\s+install\\b']", 1), encoding="utf-8")
        ev = {"cwd": self.tmp, "tool_name": "Bash", "tool_input": {"command": "echo a\npip install x"}}
        out = json.loads(_run(["hook", "pre-bash"], self.tmp, json.dumps(ev)).stdout)["hookSpecificOutput"]
        self.assertIn("guard.extra_deny", out["permissionDecisionReason"])
        self.assertNotIn("Write 도구", out["permissionDecisionReason"])

    def test_reason_without_git_rule(self):
        os.remove(os.path.join(self.tmp, ".claude", "rules", "cld-git.md"))
        ev = {"cwd": self.tmp, "tool_name": "Bash", "tool_input": {"command": "git commit -m x"}}
        reason = json.loads(_run(["hook", "pre-bash"], self.tmp, json.dumps(ev)).stdout)["hookSpecificOutput"]["permissionDecisionReason"]
        self.assertIn("closed-loop-dev git 가드 · 설정 guard.git_write", reason)
        self.assertNotIn("cld-git.md", reason)

    def test_broken_config_keeps_guard(self):
        cfgp = os.path.join(self.tmp, ".cld", "config.toml")
        good = Path(cfgp).read_text(encoding="utf-8")
        breaks = {"gate cmd 문자열": (good + '\n[[gates]]\nname = "s"\ncmd = "echo hi"\n').encode("utf-8"),
                  "TOML 문법": (good + "\n[[[\n").encode("utf-8"),
                  "정수 칸에 글자": good.replace("header_max_lines = 10", 'header_max_lines = "x"', 1).encode("utf-8"),
                  # 0.2.2: UTF-8 이 아닌 파일(Windows PowerShell 5.1 의 Set-Content · Out-File 기본값) · 정수 칸의 inf
                  "cp949 바이트": good.encode("cp949", "replace"),
                  "UTF-16": good.encode("utf-16"),
                  "정수 칸에 inf": good.replace("header_max_lines = 10", "header_max_lines = inf", 1).encode("utf-8")}
        for what, data in breaks.items():
            Path(cfgp).write_bytes(data)
            ev = {"cwd": self.tmp, "tool_name": "Bash", "tool_input": {"command": "git push origin main"}}
            r = _run(["hook", "pre-bash"], self.tmp, json.dumps(ev))
            self.assertEqual(r.returncode, 0, what)
            out = json.loads(r.stdout)["hookSpecificOutput"]
            self.assertEqual(out["permissionDecision"], "deny", what)
            self.assertIn("설정 오류", out["permissionDecisionReason"], what)
            ev["tool_input"]["command"] = "git status"
            self.assertEqual(_run(["hook", "pre-bash"], self.tmp, json.dumps(ev)).stdout, "", what)
            ss = _run(["hook", "session-start"], self.tmp, json.dumps({"cwd": self.tmp}))
            self.assertIn("설정 오류", json.loads(ss.stdout)["hookSpecificOutput"]["additionalContext"], what)
            st = _run(["hook", "stop"], self.tmp, json.dumps({"cwd": self.tmp}))
            self.assertEqual((st.returncode, st.stdout), (0, ""), what)            # stop 은 조용히 넘어간다

    def test_extra_deny_regex(self):
        cfgp = os.path.join(self.tmp, ".cld", "config.toml")
        good = Path(cfgp).read_text(encoding="utf-8")
        Path(cfgp).write_text(good.replace("extra_deny = []", "extra_deny = ['pip(install']", 1), encoding="utf-8")
        r = _run(["status"], self.tmp)
        self.assertEqual(r.returncode, 2)
        self.assertIn("pip(install", r.stderr)
        ev = {"cwd": self.tmp, "tool_name": "Bash", "tool_input": {"command": "git commit -m x"}}
        out = json.loads(_run(["hook", "pre-bash"], self.tmp, json.dumps(ev)).stdout)["hookSpecificOutput"]
        self.assertEqual(out["permissionDecision"], "deny")                       # 틀린 정규식이어도 가드는 돈다
        self.assertIn("pip(install", out["permissionDecisionReason"])
        Path(cfgp).write_text(good.replace("extra_deny = []", "extra_deny = ['a{4294967296}']", 1), encoding="utf-8")
        r = _run(["status"], self.tmp)                                            # 0.2.2: 반복 수 넘침(OverflowError)도 틀린 정규식이다
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("a{4294967296}", r.stderr)
        Path(cfgp).write_text(good.replace("extra_deny = []", "extra_deny = ['\\bpip\\s+install\\b']", 1), encoding="utf-8")
        ev["tool_input"]["command"] = "pip install x"
        out = json.loads(_run(["hook", "pre-bash"], self.tmp, json.dumps(ev)).stdout)["hookSpecificOutput"]
        self.assertIn("guard.extra_deny", out["permissionDecisionReason"])
        self.assertNotIn("설정 오류", out["permissionDecisionReason"])

    def test_no_config_is_silent(self):
        empty = tempfile.mkdtemp(prefix="cld_empty_")
        try:
            for which in ("pre-bash", "session-start", "stop"):
                r = _run(["hook", which], empty, json.dumps({"cwd": empty, "tool_input": {"command": "git commit"}}))
                self.assertEqual((r.returncode, r.stdout), (0, ""), which)
        finally:
            shutil.rmtree(empty, ignore_errors=True)

    def test_session_start_context(self):
        r = _run(["hook", "session-start"], self.tmp, json.dumps({"cwd": self.tmp}))
        self.assertEqual(r.returncode, 0, r.stderr)
        ctx = json.loads(r.stdout)["hookSpecificOutput"]["additionalContext"]
        self.assertIn("다음: ① P1", ctx)

    def test_stop_reminds_only_when_handover_untouched(self):
        import contextlib
        import io
        cfg = self.cfg()
        ev = json.dumps({"cwd": self.tmp, "stop_hook_active": False})
        cases = [(["src/a.py"], True), (["src/a.py", cfg.handover], False), (["README.md"], False), ([], False)]
        orig = hooks._changed
        try:
            for changed, expect in cases:
                hooks._changed = lambda _cfg, c=changed: c
                buf = io.StringIO()
                with contextlib.redirect_stdout(buf):
                    sys_stdin, sys.stdin = sys.stdin, io.StringIO(ev)
                    try:
                        self.assertEqual(hooks.stop(), 0)
                    finally:
                        sys.stdin = sys_stdin
                self.assertEqual("systemMessage" in buf.getvalue(), expect, changed)
                if expect:                                    # 사용자에게 말하는 꼴(systemMessage 는 사용자에게만 보인다)
                    msg = json.loads(buf.getvalue())["systemMessage"]
                    self.assertIn("그대로입니다", msg)
                    self.assertIn("디벨롭 세션이면 커밋 전에 맨 위 항목을 쓰게 하세요", msg)
            hooks._changed = lambda _cfg: ["src/a.py"]
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                sys_stdin, sys.stdin = sys.stdin, io.StringIO(json.dumps({"cwd": self.tmp, "stop_hook_active": True}))
                try:
                    hooks.stop()
                finally:
                    sys.stdin = sys_stdin
            self.assertEqual(buf.getvalue(), "")          # 멈춤 훅이 이미 돈 뒤에는 조용하다(고리 방지)
        finally:
            hooks._changed = orig

    def test_bad_stdin_does_not_block(self):
        r = _run(["hook", "pre-bash"], self.tmp, "not json")
        self.assertEqual(r.returncode, 0)

    def test_non_ascii_cwd_stdin_is_utf8(self):
        """S5 검토 🔴(0.1.0 부터): Claude Code 는 사건 JSON 을 UTF-8 로 쓴다. 로캘 코드 페이지로 읽으면 비 ASCII cwd 가 깨져
        설정을 못 찾고 가드가 조용히 열린다. PYTHONIOENCODING 을 로캘 꼴로 두고 비 ASCII 폴더에서 본다."""
        base = tempfile.mkdtemp(prefix="cld_한글_")
        try:
            repo = os.path.join(base, "작업 폴더")
            os.makedirs(repo)
            initcmd.run(repo, "한글", slug="ko", date="2026-12-08")
            for enc in ("cp949", "latin-1"):
                for tool in ("Bash", "PowerShell"):
                    ev = {"cwd": repo, "tool_name": tool, "tool_input": {"command": "git push origin main"}}
                    r = subprocess.run([sys.executable, CLD, "hook", "pre-bash"], cwd=os.path.dirname(base),
                                       input=json.dumps(ev, ensure_ascii=False).encode("utf-8"), capture_output=True,
                                       env=_env(PYTHONIOENCODING=f"{enc}:surrogateescape"), timeout=120)
                    self.assertEqual(r.returncode, 0, r.stderr)
                    self.assertEqual(json.loads(r.stdout.decode("utf-8"))["hookSpecificOutput"]["permissionDecision"], "deny", (enc, tool))
                r = subprocess.run([sys.executable, CLD, "hook", "pre-compact"], cwd=os.path.dirname(base),
                                   input=json.dumps({"cwd": repo}, ensure_ascii=False).encode("utf-8"), capture_output=True,
                                   env=_env(PYTHONIOENCODING=f"{enc}:surrogateescape"), timeout=120)
                self.assertIn("압축 요약", r.stdout.decode("utf-8"), enc)
        finally:
            shutil.rmtree(base, ignore_errors=True)

    def test_pre_compact_instructions(self):
        """0.3.0: PreCompact 훅의 stdout(글 · JSON 아님)은 압축 요약의 지시가 된다. 설정이 있을 때만 낸다."""
        ev = json.dumps({"cwd": self.tmp, "hook_event_name": "PreCompact", "trigger": "auto", "custom_instructions": None})
        r = _run(["hook", "pre-compact"], self.tmp, ev)
        self.assertEqual((r.returncode, r.stdout), (0, hooks.COMPACT_INSTRUCTIONS + "\n"), r.stderr)
        for want in ("역할(마스터 · 디벨롭 · 검증 · 분석)", "문서 셋 이름", "게이트 증거 경로", "인수인계에 아직 적지 않은 것"):
            self.assertIn(want, r.stdout)
        self.assertLess(len(r.stdout), 10000)                                   # Claude Code 의 훅마다 상한
        Path(self.tmp, ".cld", "config.toml").write_bytes(b"[[[\n")             # 깨진 설정 — 지시는 설정 값을 쓰지 않는다
        self.assertEqual(_run(["hook", "pre-compact"], self.tmp, ev).stdout, hooks.COMPACT_INSTRUCTIONS + "\n")
        self.assertEqual(_run(["hook", "pre-compact"], self.tmp, "not json").returncode, 0)
        empty = tempfile.mkdtemp(prefix="cld_empty_")
        try:
            r = _run(["hook", "pre-compact"], empty, json.dumps({"cwd": empty}))
            self.assertEqual((r.returncode, r.stdout), (0, ""))
        finally:
            shutil.rmtree(empty, ignore_errors=True)


class TestGates(InitedRepo):
    def test_run_groups_expect_and_fail(self):
        cfgp = os.path.join(self.tmp, ".cld", "config.toml")
        py = sys.executable.replace("\\", "/")
        with open(cfgp, "a", encoding="utf-8") as f:
            f.write(f'\n[[gates]]\nname = "ok"\ncmd = ["{py}", "-c", "print(\'결과: 3/3 PASS\')"]\ngroup = 1\nexpect = "PASS"\n'
                    f'\n[[gates]]\nname = "noexpect"\ncmd = ["{py}", "-c", "print(1)"]\ngroup = 1\nexpect = "PASS"\n'
                    f'\n[[gates]]\nname = "bad"\ncmd = ["{py}", "-c", "import sys; sys.exit(3)"]\ngroup = 2\n')
        from cldlib import gates
        out = os.path.join(self.tmp, "g")
        res = {r.name: r for r in gates.run(self.cfg(), out)}
        self.assertTrue(res["ok"].ok)
        self.assertFalse(res["noexpect"].ok)
        self.assertEqual((res["bad"].ok, res["bad"].exit), (False, 3))
        self.assertIn("pass=1/3", Path(os.path.join(out, "summary.txt")).read_text(encoding="utf-8"))

    def test_cmd_must_be_list(self):
        cfgp = os.path.join(self.tmp, ".cld", "config.toml")
        with open(cfgp, "a", encoding="utf-8") as f:
            f.write('\n[[gates]]\nname = "s"\ncmd = "echo hi"\n')
        with self.assertRaises(config.ConfigError):
            self.cfg()


PY = sys.executable.replace("\\", "/")


def _gate_toml(name: str, code: str, extra: str = "") -> str:
    """``python -c <code>`` 게이트 한 표(TOML). code 안의 따옴표는 작은따옴표만 쓴다."""
    return f'\n[[gates]]\nname = "{name}"\ncmd = ["{PY}", "-c", "{code}"]\n{extra}'


class TestGateJudge(InitedRepo):
    """S3: reject · count · count_min · count_eq 판정과 사유 · 판정 순서 · summary.json."""

    def test_judge_order_and_reasons(self):
        from cldlib import gates
        G = config.Gate
        text = "Ran 5 tests\nRan 7 tests\nOK\n"
        cnt = r"Ran (\d+) tests"
        self.assertEqual(gates.judge(G("a", ("x",), count=cnt, count_min=7), 0, False, text), (True, "수 7 · OK", 7))  # 마지막 일치
        self.assertEqual(gates.judge(G("a", ("x",), count=cnt, count_min=8), 0, False, text)[:2], (False, "수 7, 기대 ≥8"))
        self.assertEqual(gates.judge(G("a", ("x",), count=cnt, count_eq=6), 0, False, text)[:2], (False, "수 7, 기대 = 6"))
        ok, note, n = gates.judge(G("a", ("x",), count=r"Ran (\d+) cases"), 0, False, text)
        self.assertEqual((ok, n), (False, None))
        self.assertTrue(note.startswith("수 없음"), note)
        ok, note, n = gates.judge(G("a", ("x",), count=r"Ran (\w+) tests"), 0, False, "Ran many tests\n")
        self.assertIn("정수가 아니다", note)                                     # 그룹이 정수가 아니면 수 없음
        ok, note, _ = gates.judge(G("a", ("x",), reject="Ran 0 tests", expect="OK"), 0, False, "Ran 0 tests\nOK\n")
        self.assertEqual((ok, note), (False, "금지 문구: 'Ran 0 tests'"))
        # 순서: 시간 초과 · exit 코드 · reject · expect · count — 앞에서 실패하면 그 사유
        self.assertEqual(gates.judge(G("a", ("x",), reject="FAIL"), 3, False, "FAIL here\n")[:2], (False, "FAIL here"))
        self.assertEqual(gates.judge(G("a", ("x",), timeout=5, reject="x"), None, True, "x")[:2], (False, "시간 초과 5s"))
        self.assertTrue(gates.judge(G("a", ("x",), reject="SKIP", expect="PASS"), 0, False, "SKIP\n")[1].startswith("금지 문구"))
        self.assertTrue(gates.judge(G("a", ("x",), expect="PASS", count=cnt, count_min=5), 0, False, "Ran 3 tests\n")[1]
                        .startswith("기대 문구 없음"))                             # expect 가 count 보다 먼저(둘 다 어긋남)
        self.assertEqual(gates.judge(G("a", ("x",), count=cnt, count_min=1), 2, False, "Ran 4 tests\nFAILED\n"), (False, "FAILED", 4))
        # 옛 꼴 게이트(새 칸 없음)의 사유는 0.2.2 와 같다 — exit≠0 이면 판정 줄 · 통과면 판정 줄
        self.assertEqual(gates.judge(G("a", ("x",), expect="NOPE"), 1, False, "x FAIL\n"), (False, "x FAIL", None))
        self.assertEqual(gates.judge(G("a", ("x",)), 0, False, "결과: 3/3 PASS\n"), (True, "결과: 3/3 PASS", None))
        self.assertEqual(gates.judge(G("a", ("x",), count=cnt), 0, False, "Ran 2 tests\n"), (True, "수 2", 2))   # 판정 줄이 없으면 수만

    def test_run_writes_summary_json(self):
        from cldlib import gates
        cfgp = os.path.join(self.tmp, ".cld", "config.toml")
        with open(cfgp, "a", encoding="utf-8") as f:
            f.write(_gate_toml("cnt", "print('Ran 5 tests'); print('Ran 7 tests'); print('OK')", "count = 'Ran (\\d+) tests'\ncount_min = 7\n")
                    + _gate_toml("rej", "print('Ran 0 tests'); print('OK')", "expect = 'OK'\nreject = 'Ran 0 tests'\n"))
        out = os.path.join(self.tmp, "g")
        res = {r.name: r for r in gates.run(self.cfg(), out)}
        self.assertEqual((res["cnt"].ok, res["cnt"].count), (True, 7))
        self.assertEqual((res["rej"].ok, res["rej"].note), (False, "금지 문구: 'Ran 0 tests'"))
        js = json.loads(Path(out, "summary.json").read_text(encoding="utf-8"))
        self.assertEqual((js["head"], js["dirty"], js["dirty_digest"], js["tree"]), (None, None, None, None))   # git 저장소가 아니다
        self.assertEqual((js["selected_by"], js["skipped"], js["root"]), ("all", [], self.tmp))
        self.assertEqual({g["name"]: (g["ok"], g["count"], g["selected_reason"]) for g in js["gates"]},
                         {"cnt": (True, 7, "all"), "rej": (False, None, "all")})
        self.assertTrue(set(js) >= {"harness", "started", "finished"} and all("seconds" in g and "exit" in g for g in js["gates"]))
        self.assertEqual((js["eol"], js["overlay"], js["state_error"]), (None, False, None))
        self.assertTrue(js["finished"])
        self.assertIn("pass=1/2", Path(out, "summary.txt").read_text(encoding="utf-8"))

    def test_odd_names_and_non_utf8_paths(self):
        """이름이 같은 게이트 · 글자가 아닌 이름은 0.2.2 처럼 돈다. UTF-8 이 아닌 경로가 든 사유도 summary.json 을 깨지 않는다."""
        from cldlib import gates
        cfgp = os.path.join(self.tmp, ".cld", "config.toml")
        with open(cfgp, "a", encoding="utf-8") as f:
            f.write(_gate_toml("dup", "print('PASS')", 'watches = ["a/*"]\n') + _gate_toml("dup", "print('PASS')")
                    + f'\n[[gates]]\nname = 2024-01-02\ncmd = ["{PY}", "-c", "print(1)"]\n'
                    + f'\n[[gates]]\nname = ["l"]\ncmd = ["{PY}", "-c", "print(1)"]\n')
        cfg = self.cfg()
        self.assertEqual([g.name for g in cfg.gates], ["dup", "dup", "2024-01-02", "['l']"])
        sel = gates.select(cfg, changed=["a/\udcff.py"], base="x")
        out = os.path.join(self.tmp, "g")
        res = gates.run(cfg, out, sel=sel)
        self.assertEqual(len(res), 4)
        js = json.loads(Path(out, "summary.json").read_text(encoding="utf-8"))
        self.assertEqual([g["selected_reason"] for g in js["gates"]][:2], ["watches 적중: a/\udcff.py ~ a/*", "watches 없음 — 늘 돈다"])
        self.assertFalse(Path(out, "summary.json.cldtmp").exists())


class TestGateConfig(InitedRepo):
    """S3: 새 게이트 칸 읽기 검사 · T-09(목록 자리의 문자열) · T-13(모르는 키 ℹ) · 설정 틀 예시."""

    def setUp(self) -> None:
        super().setUp()
        self.cfgp = os.path.join(self.tmp, ".cld", "config.toml")
        self.good = Path(self.cfgp).read_text(encoding="utf-8")

    def test_new_gate_keys_validated(self):
        bad = {"watches 문자열(T-09)": 'watches = "src/**"', "watches 원소": "watches = [1]", "needs_git": 'needs_git = "yes"',
               "count_min 글자": "count = '(\\d+)'\ncount_min = \"3\"", "count_min 참": "count = '(\\d+)'\ncount_min = true",
               "count 없는 count_min": "count_min = 3", "count 없는 count_eq": "count_eq = 3",
               "그룹 없는 count": "count = '\\d+'", "틀린 reject": "reject = '('", "틀린 count": "count = '(('",
               "reject 목록": "reject = ['x']"}
        for what, line in bad.items():
            Path(self.cfgp).write_text(self.good + _gate_toml("g", "print(1)", line + "\n"), encoding="utf-8")
            with self.assertRaises(config.ConfigError, msg=what):
                self.cfg()
        Path(self.cfgp).write_text(self.good + _gate_toml("g", "print(1)", 'watches = "src/**"\n'), encoding="utf-8")
        r = _run(["status"], self.tmp)
        self.assertEqual(r.returncode, 2)
        self.assertIn("watches", r.stderr)
        Path(self.cfgp).write_text(self.good + _gate_toml("g", "print(1)", "count = '(\\d+)'\ncount_eq = 0\nwatches = []\nneeds_git = false\n"),
                                   encoding="utf-8")
        g = self.cfg().gates[0]
        self.assertEqual((g.count_eq, g.count_min, g.watches, g.needs_git), (0, None, (), False))

    def test_list_keys_reject_string(self):
        """T-09: 목록 자리의 문자열은 글자로 쪼개져 받아들여졌다. 이제 설정 오류다."""
        for old, new, key in (('code_paths = ["src"]', 'code_paths = "src"', "hooks.code_paths"),
                              ("heavy_processes = []", 'heavy_processes = "build"', "verify.heavy_processes"),
                              ("heavy_processes = []", "heavy_processes = [1]", "verify.heavy_processes")):
            Path(self.cfgp).write_text(self.good.replace(old, new, 1), encoding="utf-8")
            r = _run(["status"], self.tmp)
            self.assertEqual(r.returncode, 2, new)
            self.assertIn(key, r.stderr, new)
        Path(self.cfgp).write_text(self.good.replace('code_paths = ["src"]', 'code_paths = "src"', 1), encoding="utf-8")
        ev = {"cwd": self.tmp, "tool_name": "Bash", "tool_input": {"command": "git commit -m x"}}
        out = json.loads(_run(["hook", "pre-bash"], self.tmp, json.dumps(ev)).stdout)["hookSpecificOutput"]
        self.assertIn("설정 오류", out["permissionDecisionReason"])              # 가드는 기본 규칙으로 돈다

    def test_unknown_keys_notes(self):
        """T-13: 모르는 키는 읽지 않고 하네스 명령이 stderr 에 ℹ 로 알린다(exit 그대로 · 훅은 알리지 않는다)."""
        self.assertEqual(self.cfg().notes, ())
        r = _run(["status"], self.tmp)
        self.assertEqual((r.returncode, r.stderr), (0, ""))                      # 틀 그대로면 출력이 그대로다
        text = (self.good.replace("tasks_dir =", 'state_column = "단계"\ntasks_dir =', 1)
                + "\n[gate]\nname = \"x\"\n" + _gate_toml("u", "print(1)", "rejct = 'x'\n"))
        Path(self.cfgp).write_text(text, encoding="utf-8")
        notes = self.cfg().notes
        self.assertEqual(len(notes), 3, notes)
        self.assertTrue(any("['gate']" in n for n in notes))
        self.assertTrue(any("[docs]" in n and "'state_column'" in n and "[plan]" in n for n in notes))
        self.assertTrue(any("[[gates]] u" in n and "'rejct'" in n for n in notes))
        for args in (["status"], ["doctor"], ["gates", "list"], ["handover", "check"]):
            r = _run(args, self.tmp)
            self.assertEqual(r.stderr.count("ℹ "), 3, args)
            self.assertNotIn("rejct", r.stdout, args)                            # 알림은 표준 출력(명령 결과)에 섞지 않는다
        ss = _run(["hook", "session-start"], self.tmp, json.dumps({"cwd": self.tmp}))
        self.assertNotIn("rejct", ss.stdout)
        Path(self.cfgp).write_text(self.good.replace("[hooks]", "[[hooks]]", 1), encoding="utf-8")   # 표 자리의 배열
        self.assertTrue(any("[hooks] 는 표여야" in n for n in self.cfg().notes))

    def test_every_documented_key_is_known(self):
        """README «설정» 표의 키를 모두 둔 설정은 ℹ 가 없다(읽는 키를 KNOWN_KEYS 에서 빠뜨리면 거짓 ℹ 이 난다)."""
        full = """
[project]
name = "x"
lang = "ko"
[docs]
name = "main"
active = true
master_plan = "a.md"
session_prompts = "b.md"
handover = "c.md"
tasks_dir = "tasks"
changelog = "CHANGELOG.md"
[docsets.second]
master_plan = "a.md"
session_prompts = "b.md"
handover = "c.md"
state_column = "상태"
done_regex = '완료'
active = false
[plan]
state_column = "상태"
done_regex = '완료'
[prompt]
header_max_lines = 10
ultracode_keyword = "x"
[handover]
max_section_lines = 80
[guard]
git_write = true
allow_commit = true
push_branches = ["feat/*"]
extra_deny = []
[hooks]
session_start = true
stop_reminder = true
code_paths = ["src"]
[verify]
heavy_processes = []
required_lenses = []
[verify.lenses]
"src/*" = "정합성"
[[gates]]
name = "g"
cmd = ["x"]
group = 1
expect = "OK"
timeout = 10
cwd = "."
env = { A = "1" }
reject = 'Ran 0 tests'
count = 'Ran (\\d+) tests'
count_min = 1
count_eq = 3
watches = ["src/*"]
needs_git = false
"""
        Path(self.cfgp).write_text(full, encoding="utf-8")
        cfg = self.cfg()
        self.assertEqual(cfg.notes, ())
        self.assertEqual(set(config.GATE_KEYS), set(re.findall(r"^(\w+) =", full.split("[[gates]]")[1], re.M)))

    def test_template_gate_example_loads(self):
        tmpl = Path(ROOT, "templates", "config.toml").read_text(encoding="utf-8")
        block = tmpl[tmpl.index("# [[gates]]"):]
        example = "\n".join(l[2:] for l in block.splitlines() if l.startswith("# "))
        Path(self.cfgp).write_text(self.good + "\n" + example + "\n", encoding="utf-8")
        cfg = self.cfg()
        self.assertEqual(cfg.notes, ())
        g = cfg.gates[0]
        self.assertTrue(g.reject and g.count and g.count_min is not None and g.watches)
        from cldlib import gates
        ok3 = "".join(f"test_{c} (m.T.test_{c}) ... ok\r\n" for c in "abc") + "\r\n" + "-" * 70 + "\r\nRan 3 tests in 0.1s\r\n\r\nOK\r\n"
        self.assertEqual(gates.judge(g, 0, False, ok3)[0::2], (True, 3))      # S12 · T-41 ①: -v 의 통과 줄(CRLF 로그)
        self.assertTrue(gates.judge(g, 0, False, "Ran 0 tests in 0.0s\n\nOK\n")[1].startswith("금지 문구"))
        skipped = "test_a (m.T.test_a) ... skipped 'x'\nRan 1 test in 0.0s\n\nOK (skipped=1)\n"
        self.assertTrue(gates.judge(g, 0, False, skipped)[1].startswith("기대 문구 없음"))   # 모두 건너뜀 — 통과 줄이 없다


def _git_repo(repo: str) -> list[str]:
    """임시 저장소를 git 으로 만든다. 줄 끝을 고정한다(core.autocrlf=false). 그 저장소에 쓰는 git 명령 머리를 돌려준다."""
    subprocess.run(["git", "init", "-q", repo], check=True, timeout=60)
    with open(os.path.join(repo, ".git", "config"), "a", encoding="utf-8") as f:
        f.write("[core]\n\tautocrlf = false\n\tsafecrlf = false\n")
    return ["git", "-C", repo, "-c", "user.name=t", "-c", "user.email=t@invalid", "-c", "commit.gpgsign=false"]


@unittest.skipUnless(shutil.which("git"), "git 이 없다")
class TestGatesGit(InitedRepo):
    """S3: --changed · watches · summary.json head · dirty · --tree · needs_git · --eol · --overlay (임시 git 저장소)."""

    def setUp(self) -> None:
        super().setUp()
        self.out = tempfile.mkdtemp(prefix="cld_gout_")       # 저장소 밖 — 안에 두면 로그가 작업 트리를 더럽힌다
        self.git = _git_repo(self.tmp)
        os.makedirs(os.path.join(self.tmp, "src"))
        Path(self.tmp, "src", "a.py").write_bytes(b"x = 1\n")                   # write_text 는 Windows 에서 CRLF 로 쓴다
        subprocess.run(self.git + ["add", "src"], check=True, timeout=60)
        subprocess.run(self.git + ["commit", "-q", "-m", "src only"], check=True, timeout=60)   # HEAD~1 에는 설정이 없다
        self.cfgp = os.path.join(self.tmp, ".cld", "config.toml")
        with open(self.cfgp, "a", encoding="utf-8") as f:
            f.write(_gate_toml("src", "print('PASS src')", 'watches = ["src/**"]\n')
                    + _gate_toml("docs", "print('PASS docs')", 'watches = ["docs/*", "tasks/*"]\n')
                    + _gate_toml("always", "print('PASS')")
                    + f'\n[[gates]]\nname = "head"\ncmd = ["git", "rev-parse", "HEAD"]\nneeds_git = true\nwatches = ["src/**"]\n'
                    + f'\n[[gates]]\nname = "nogit"\ncmd = ["git", "rev-parse", "HEAD"]\nwatches = ["src/**"]\n')
        subprocess.run(self.git + ["add", "-A"], check=True, timeout=60)
        subprocess.run(self.git + ["commit", "-q", "-m", "base"], check=True, timeout=60)
        self.head = subprocess.run(self.git + ["rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()

    def tearDown(self) -> None:
        super().tearDown()
        shutil.rmtree(self.out, ignore_errors=True)

    def gates(self, *args: str, sub: str = "o", env: dict[str, str] | None = None) -> tuple[subprocess.CompletedProcess, dict]:
        out = os.path.join(self.out, sub)
        r = _run(["gates", "run", "--out", out, *args], self.tmp, extra_env={"GIT_CEILING_DIRECTORIES": self.out, **(env or {})})
        js = Path(out, "summary.json")
        return r, (json.loads(js.read_text(encoding="utf-8")) if js.exists() else {})

    def status(self) -> str:
        return subprocess.run(self.git + ["status", "--porcelain"], capture_output=True, text=True, check=True).stdout

    def test_changed_selects_by_watches(self):
        Path(self.tmp, "src", "a.py").write_text("x = 2\n", encoding="utf-8")
        r, js = self.gates("--changed", "HEAD")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)                    # nogit 도 --tree 가 아니면 저장소에서 돌아 통과한다
        ran = {g["name"]: g["selected_reason"] for g in js["gates"]}
        self.assertEqual(set(ran), {"src", "always", "head", "nogit"})
        self.assertEqual(ran["always"], "watches 없음 — 늘 돈다")
        self.assertEqual(ran["src"], "watches 적중: src/a.py ~ src/**")
        self.assertEqual([s["name"] for s in js["skipped"]], ["docs"])
        self.assertEqual(js["selected_by"], "changed:HEAD")
        self.assertIn("[SKIP] docs", r.stdout)
        self.assertIn("[SKIP] docs", Path(self.out, "o", "summary.txt").read_text(encoding="utf-8"))
        Path(self.tmp, "tasks", "new.md").write_text("n\n", encoding="utf-8")       # 추적 안 된 파일도 바뀐 파일이다
        r, js = self.gates("--changed", "HEAD", sub="o2")
        self.assertIn("docs", {g["name"] for g in js["gates"]})

    def test_changed_paths_rename_and_tree(self):
        from cldlib import tree
        subprocess.run(self.git + ["mv", "src/a.py", "src/b.py"], check=True, timeout=60)
        self.assertEqual(tree.changed_paths(self.tmp, "HEAD"), ["src/a.py", "src/b.py"])   # 이름 바꿈은 옛 · 새 둘 다
        self.assertEqual(tree.changed_paths(self.tmp, "HEAD~1", self.head), sorted(
            subprocess.run(self.git + ["diff", "--name-only", "HEAD~1", "HEAD"], capture_output=True, text=True).stdout.split()))
        self.assertIn("src/b.py", tree.changed_paths(self.tmp, "HEAD", self.head, overlay=True))
        self.assertEqual(tree.changed_paths(self.tmp, "HEAD", self.head), [])

    def test_zero_selected_is_exit_0_with_warning(self):
        text = Path(self.cfgp).read_text(encoding="utf-8").replace('name = "always"', 'name = "always"\nwatches = ["nothing/*"]', 1)
        Path(self.cfgp).write_text(text, encoding="utf-8")                        # 바뀐 파일은 .cld/config.toml 하나
        r, js = self.gates("--changed", "HEAD")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("⚠ 고른 게이트 0", r.stdout)
        self.assertEqual((js["gates"], len(js["skipped"])), ([], 5))

    def test_summary_head_and_dirty(self):
        _, clean = self.gates("--only", "always")
        self.assertEqual((clean["head"], clean["dirty"], clean["selected_by"]), (self.head, False, "only:always"))
        Path(self.tmp, "src", "a.py").write_text("x = 3\n", encoding="utf-8")
        _, d1 = self.gates("--only", "always", sub="o2")
        Path(self.tmp, "src", "u.py").write_text("u\n", encoding="utf-8")
        _, d2 = self.gates("--only", "always", sub="o3")
        self.assertEqual((d1["dirty"], d2["dirty"]), (True, True))
        self.assertEqual(len({clean["dirty_digest"], d1["dirty_digest"], d2["dirty_digest"]}), 3)
        _, d3 = self.gates("--only", "always", sub="o4")
        self.assertEqual(d3["dirty_digest"], d2["dirty_digest"])                  # 같은 상태면 같은 지문

    def test_tree_uses_committed_config_and_needs_git(self):
        with open(self.cfgp, "a", encoding="utf-8") as f:
            f.write(_gate_toml("late", "print('late')"))                         # 커밋하지 않은 게이트
        before = self.status()
        # 호출자 환경의 저장소 지정(git 훅 · 셸)이 있어도 needs_git 이 아닌 게이트는 저장소를 보지 못한다
        r, js = self.gates("--tree", "HEAD", env={"GIT_DIR": os.path.join(self.tmp, ".git"), "GIT_INDEX_FILE": ".git/index"})
        tdir = os.path.join(self.out, "o", "tree")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        res = {g["name"]: g["ok"] for g in js["gates"]}
        self.assertNotIn("late", res)                                             # 트리의 (커밋된) 설정으로 돈다
        self.assertEqual((res["head"], res["nogit"]), (True, False))              # needs_git 만 저장소 git 을 본다
        self.assertIn(self.head, Path(self.out, "o", "head.log").read_text(encoding="utf-8"))
        self.assertEqual((js["tree"], js["root"], js["head"], js["dirty"]), (self.head, tdir, self.head, True))
        self.assertEqual((js["eol"], js["overlay"]), ("repo", False))
        self.assertIn("트리: ", r.stdout)
        self.assertEqual(self.status(), before)                                   # 저장소는 그대로다
        r, _ = self.gates("--tree", "HEAD~1", sub="o2")
        self.assertEqual(r.returncode, 2)
        self.assertIn("풀린 트리에", r.stderr)                                     # 위 폴더로 찾아 올라가지 않는다

    def test_eol_and_overlay(self):
        from cldlib import tree
        with open(os.path.join(self.tmp, ".git", "config"), "a", encoding="utf-8") as f:
            f.write("[core]\n\tautocrlf = true\n")                                 # 체크아웃 줄 끝 = CRLF
        t = lambda sub: os.path.join(self.out, sub)
        tree.extract(self.tmp, "HEAD", t("repo"))
        tree.extract(self.tmp, "HEAD", t("co"), eol="checkout")
        self.assertEqual(Path(t("repo"), "src", "a.py").read_bytes(), b"x = 1\n")
        self.assertEqual(Path(t("co"), "src", "a.py").read_bytes(), b"x = 1\r\n")
        Path(self.tmp, "src", "a.py").write_bytes(b"x = 9\r\n")                   # 작업 트리는 CRLF(체크아웃 꼴)
        Path(self.tmp, "src", "new.py").write_bytes(b"n = 1\r\n")
        Path(self.tmp, ".gitignore").write_text("*.log\n", encoding="utf-8")
        Path(self.tmp, "x.log").write_text("ignored\n", encoding="utf-8")
        os.remove(os.path.join(self.tmp, "tasks", "TEMPLATE.md"))
        before = (self.status(), subprocess.run(self.git + ["diff", "--cached", "--name-only"], capture_output=True, text=True).stdout)
        tree.extract(self.tmp, "HEAD", t("ov"), overlay=True)
        self.assertEqual(Path(t("ov"), "src", "a.py").read_bytes(), b"x = 9\n")    # git 이 정규화한다 — 줄 끝이 섞이지 않는다
        self.assertEqual(Path(t("ov"), "src", "new.py").read_bytes(), b"n = 1\n")
        self.assertTrue(Path(t("ov"), ".gitignore").exists())
        self.assertFalse(Path(t("ov"), "x.log").exists())                          # .gitignore 된 파일은 올리지 않는다
        self.assertFalse(Path(t("ov"), "tasks", "TEMPLATE.md").exists())           # 지운 파일은 지운다
        tree.extract(self.tmp, "HEAD", t("ovco"), eol="checkout", overlay=True)
        self.assertEqual(Path(t("ovco"), "src", "a.py").read_bytes(), b"x = 9\r\n")
        after = (self.status(), subprocess.run(self.git + ["diff", "--cached", "--name-only"], capture_output=True, text=True).stdout)
        self.assertEqual(after, before)                                            # 저장소 인덱스 · 작업 트리는 그대로다

    def test_cli_argument_errors(self):
        for args in (["--eol", "checkout"], ["--overlay"], ["--only", "always", "--changed", "HEAD"]):
            r, _ = self.gates(*args)
            self.assertEqual(r.returncode, 2, args)
        r, _ = self.gates("--changed", "no-such-rev")
        self.assertEqual(r.returncode, 2)
        self.assertIn("base=no-such-rev", r.stderr)

    def test_overlay_untracked_ignored_and_dir_to_file(self):
        """`git rm --cached` 한 .gitignore 파일은 overlay 에 다시 들어가지 않는다 · 폴더를 같은 이름의 파일로 바꿔도 된다."""
        from cldlib import tree
        Path(self.tmp, ".env").write_bytes(b"KEY=1\n")
        os.makedirs(os.path.join(self.tmp, "d"))
        Path(self.tmp, "d", "x.txt").write_bytes(b"x\n")
        subprocess.run(self.git + ["add", "-A"], check=True, timeout=60)
        subprocess.run(self.git + ["commit", "-q", "-m", "env"], check=True, timeout=60)
        subprocess.run(self.git + ["rm", "-q", "--cached", ".env"], check=True, timeout=60)
        Path(self.tmp, ".gitignore").write_bytes(b".env\n")
        os.remove(os.path.join(self.tmp, "d", "x.txt"))
        os.rmdir(os.path.join(self.tmp, "d"))
        Path(self.tmp, "d").write_bytes(b"now a file\n")
        out = os.path.join(self.out, "ov")
        tree.extract(self.tmp, "HEAD", out, overlay=True)
        self.assertFalse(Path(out, ".env").exists())                              # 커밋하면 빠질 파일 — 키가 트리에 들어가지 않는다
        self.assertEqual(Path(out, "d").read_bytes(), b"now a file\n")
        self.assertTrue(Path(out, ".gitignore").exists())

    def test_state_error_keeps_gates_running(self):
        """작업 트리 지문을 못 읽어도(객체 손상) 게이트는 돈다. 0.2.2 처럼 판정하고 summary.json 에 사유를 남긴다."""
        blob = subprocess.run(self.git + ["rev-parse", "HEAD:src/a.py"], capture_output=True, text=True, check=True).stdout.strip()
        obj = os.path.join(self.tmp, ".git", "objects", blob[:2], blob[2:])
        os.chmod(obj, 0o666)                                                      # Windows 에서 git 객체는 읽기 전용이다
        os.remove(obj)
        Path(self.tmp, "src", "a.py").write_bytes(b"x = 4\n")
        r, js = self.gates("--only", "always")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("작업 트리 지문을 읽지 못했다", r.stderr)
        self.assertEqual((js["head"], js["dirty"], js["dirty_digest"]), (self.head, None, None))
        self.assertTrue(js["state_error"])
        self.assertEqual([g["ok"] for g in js["gates"]], [True])

    def test_state_timeout_is_enforced(self):
        """출력 없이 멈춘 git(느린 clean 필터)에서도 지문의 시간 초과가 걸린다 — state_error 로 남고 막히지 않는다."""
        from cldlib import tree
        import time as _time
        with open(os.path.join(self.tmp, ".git", "config"), "a", encoding="utf-8") as f:
            f.write('[filter "slow"]\n\tclean = sleep 8; cat\n')
        Path(self.tmp, ".gitattributes").write_bytes(b"src/a.py filter=slow\n")   # 커밋 뒤에 걸어 커밋은 느리지 않다
        Path(self.tmp, "src", "a.py").write_bytes(b"x = 55\n")
        orig = tree.DIFF_TIMEOUT
        tree.DIFF_TIMEOUT = 2
        try:
            t0 = _time.monotonic()
            st = tree.repo_state(self.tmp)
            took = _time.monotonic() - t0
        finally:
            tree.DIFF_TIMEOUT = orig
        self.assertLess(took, 15, st)
        self.assertEqual((st.head, st.dirty), (self.head, None))
        self.assertIn("시간 초과 2s", st.error or "")

    def test_git_timeout_is_enforced_with_filter(self):
        """T-26: stderr 를 쥔 smudge · clean 필터에서도 ``_git`` 의 상한이 걸린다(archive · overlay update-index · 작업 트리 diff)."""
        from cldlib import tree
        import time as _time
        Path(self.tmp, "a.dat").write_bytes(b"a1\n")
        Path(self.tmp, ".gitattributes").write_bytes(b"*.dat filter=hold\n")
        subprocess.run(self.git + ["add", "-A"], check=True, timeout=60)
        subprocess.run(self.git + ["commit", "-q", "-m", "dat"], check=True, timeout=60)   # 필터를 걸기 전 — 커밋은 느리지 않다
        _time.sleep(1.1)
        subprocess.run(self.git + ["status", "-s"], capture_output=True, check=True, timeout=60)   # racy 항목을 없앤다
        with open(os.path.join(self.tmp, ".git", "config"), "a", encoding="utf-8") as f:
            f.write('[filter "hold"]\n\tsmudge = sleep 6; cat\n\tclean = sleep 6; cat\n')     # 필터는 git 의 stderr 를 쥔다
        from unittest import mock
        wrap = r"C:\Program Files\Git\cmd"           # 감싸개 git 이면 진짜 git 이 손자다 — Git Bash PATH 에서도 taskkill /T 를 지킨다(S12 검토)
        if os.name == "nt" and os.path.isfile(os.path.join(wrap, "git.exe")):
            self.enterContext(mock.patch.dict(os.environ, {"PATH": wrap + os.pathsep + os.environ.get("PATH", "")}))
        orig = tree._git
        tree._git = lambda repo, *a, **k: orig(repo, *a, **{**k, "timeout": min(k.get("timeout", 120), 1)})
        try:
            Path(self.tmp, "n.dat").write_bytes(b"n\n")             # 추적 안 된 .dat — overlay 의 update-index 만 clean 을 부른다
            cases = [("archive", lambda: tree.extract(self.tmp, "HEAD", os.path.join(self.out, "t1")), "rev=HEAD"),
                     ("overlay", lambda: tree.extract(self.tmp, "HEAD", os.path.join(self.out, "t2"), overlay=True), "update-index"),
                     ("changed", lambda: tree.changed_paths(self.tmp, "HEAD"), "git diff base=HEAD")]
            for i, (name, fn, ctx) in enumerate(cases):
                if name == "changed":
                    os.remove(os.path.join(self.tmp, "n.dat"))
                    Path(self.tmp, "a.dat").write_bytes(b"a2\n")      # 같은 크기 — 작업 트리 diff 가 clean 을 부른다
                t0 = _time.monotonic()
                with self.assertRaises(tree.TreeError) as cm:
                    fn()
                self.assertLess(_time.monotonic() - t0, 4, name)        # 0.4.0: 필터가 끝날 때까지(6 s) 막힌다
                self.assertIn("시간 초과 1s", str(cm.exception), name)
                self.assertIn(ctx, str(cm.exception), name)
        finally:
            tree._git = orig

    def test_tree_rev_not_head_passes_cld_tree_rev_and_warns(self):
        """T-27 ①: --tree <rev≠HEAD> 면 needs_git 게이트에 CLD_TREE_REV(풀린 커밋)를 넘기고 ⚠ 를 낸다. --tree HEAD 면 ⚠ 가 없다."""
        with open(self.cfgp, "a", encoding="utf-8") as f:
            f.write(_gate_toml("rev", "import os; print(os.environ.get('CLD_TREE_REV'))", "needs_git = true\n"))
        subprocess.run(self.git + ["commit", "-qam", "rev gate"], check=True, timeout=60)
        a = subprocess.run(self.git + ["rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
        Path(self.tmp, "src", "a.py").write_bytes(b"x = 9\n")
        subprocess.run(self.git + ["commit", "-qam", "next"], check=True, timeout=60)
        r, js = self.gates("--tree", "HEAD~1", "--only", "rev,nogit")
        self.assertEqual(js["tree"], a)
        self.assertIn(a, Path(self.out, "o", "rev.log").read_text(encoding="utf-8"))
        self.assertIn("⚠ --tree HEAD~1", r.stdout)
        self.assertIn("rev", r.stdout.split("⚠ --tree HEAD~1", 1)[1].splitlines()[0])   # needs_git 게이트 이름만
        self.assertNotIn("nogit", r.stdout.split("⚠ --tree HEAD~1", 1)[1].splitlines()[0])
        r, _ = self.gates("--tree", "HEAD", "--only", "rev", sub="o2")
        self.assertNotIn("⚠ --tree", r.stdout)
        self.assertNotIn("⚠ --overlay", r.stdout)
        r, _ = self.gates("--tree", "HEAD~1", "--only", "nogit", sub="o3")              # needs_git 게이트가 없으면 ⚠ 없음
        self.assertNotIn("⚠ --tree", r.stdout)
        Path(self.tmp, "src", "a.py").write_bytes(b"x = 10\n")                       # overlay: git 으로 읽는 내용은 덧씌우기 전 HEAD 다(S12 검토)
        r, _ = self.gates("--tree", "HEAD", "--overlay", "--only", "rev", sub="o4")
        self.assertIn("⚠ --overlay", r.stdout)
        stale = {"CLD_TREE_REV": "deadbeef" * 5}                                        # S12 비평 INV-1: 부른 쪽의 옛 값은 새지 않는다
        self.gates("--only", "rev", sub="o5", env=stale)                                 # --tree 가 아니다
        self.assertIn("None", Path(self.out, "o5", "rev.log").read_text(encoding="utf-8"))
        with open(self.cfgp, "a", encoding="utf-8") as f:                               # --tree 는 그 커밋의 설정을 읽는다
            f.write(_gate_toml("rev2", "import os; print(os.environ.get('CLD_TREE_REV'))"))
        subprocess.run(self.git + ["commit", "-qam", "rev2 gate"], check=True, timeout=60)
        self.gates("--tree", "HEAD", "--only", "rev2", sub="o6", env=stale)              # needs_git 이 아닌 게이트
        self.assertIn("None", Path(self.out, "o6", "rev2.log").read_text(encoding="utf-8"))
        self.assertIn("rev", r.stdout.split("⚠ --overlay", 1)[1].splitlines()[0])
        r, _ = self.gates("--tree", "HEAD", "--overlay", "--only", "nogit", sub="o5")
        self.assertNotIn("⚠ --overlay", r.stdout)

    def test_tree_uses_global_root(self):
        """T-34: 다른 git 저장소 안에서 ``--root <저장소> tree`` 는 --root 의 저장소를 푼다(0.4.0: cwd 저장소를 exit 0 으로 풀었다)."""
        y = os.path.join(self.out, "y")
        os.makedirs(y)
        yg = _git_repo(y)
        Path(y, "only_y.txt").write_bytes(b"y\n")
        subprocess.run(yg + ["add", "-A"], check=True, timeout=60)
        subprocess.run(yg + ["commit", "-q", "-m", "y"], check=True, timeout=60)
        out = os.path.join(self.out, "t34")
        r = _run(["--root", self.tmp, "tree", "HEAD", "--out", out], y)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn(f"= {self.head[:12]}", r.stdout)
        self.assertTrue(Path(out, "src", "a.py").exists())
        self.assertFalse(Path(out, "only_y.txt").exists())

    @unittest.skipUnless(os.name == "nt", "Windows 의 열린 파일 바꿔 달기 거부")
    def test_summary_json_locked_is_clean_error(self):
        from cldlib import gates
        out = os.path.join(self.out, "lock")
        os.makedirs(out)
        p = os.path.join(out, "summary.json")
        Path(p).write_text("{}", encoding="utf-8")
        with open(p, encoding="utf-8"):                                           # 읽는 쪽이 공유 삭제 없이 쥐고 있다
            with self.assertRaises(RuntimeError) as cm:
                gates._write_json(p, {"a": 1})
        self.assertIn("summary.json", str(cm.exception))

    def test_tree_isolation_overlay_cli_and_stale_summary(self):
        """--out 이 저장소 안이어도 needs_git 이 아닌 게이트는 저장소를 못 본다 · --overlay --eol 이 CLI 에서 트리에 닿는다 ·
        HEAD 가 아닌 rev 의 --overlay 는 exit 2 · 시작 전 실패면 앞 실행의 summary.json 이 남지 않는다."""
        Path(self.tmp, ".gitignore").write_bytes(b".scratch/\n")
        inside = os.path.join(self.tmp, ".scratch", "o")
        r = _run(["gates", "run", "--out", inside, "--tree", "HEAD", "--only", "nogit"], self.tmp)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)                    # 위쪽 .git 을 잡았으면 PASS 였다
        with open(os.path.join(self.tmp, ".git", "config"), "a", encoding="utf-8") as f:
            f.write("[core]\n\tautocrlf = true\n")
        Path(self.tmp, "src", "a.py").write_bytes(b"x = 7\r\n")                   # 커밋하지 않은 고침
        with open(self.cfgp, "a", encoding="utf-8") as f:
            f.write(_gate_toml("readsrc", "print(repr(open('src/a.py','rb').read()))"))
        for eol, want in (("repo", "b'x = 7\\n'"), ("checkout", "b'x = 7\\r\\n'")):
            r, js = self.gates("--tree", "HEAD", "--overlay", "--eol", eol, "--only", "readsrc", sub=f"ov_{eol}")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn(want, Path(self.out, f"ov_{eol}", "readsrc.log").read_text(encoding="utf-8"))
            self.assertEqual((js["overlay"], js["eol"]), (True, eol))
        r, _ = self.gates("--tree", "HEAD~1", "--overlay")
        self.assertEqual(r.returncode, 2)
        self.assertIn("--overlay 는 --tree HEAD", r.stderr)
        stale = os.path.join(self.out, "ov_repo", "summary.json")
        r = _run(["gates", "run", "--out", os.path.join(self.out, "ov_repo"), "--tree", "HEAD"], self.tmp)
        self.assertEqual(r.returncode, 2)                                         # out/tree 가 비어 있지 않다 — 시작 전 실패
        self.assertFalse(os.path.exists(stale))

    @unittest.skipUnless(hasattr(tarfile, "data_filter"), "tarfile 거르개가 없다(3.11.4 전)")
    def test_extract_turns_tar_errors_into_tree_error(self):
        from cldlib import tree
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w") as tf:
            ti = tarfile.TarInfo("evil")
            ti.type, ti.linkname = tarfile.SYMTYPE, "../../outside"                 # 트리 밖을 가리키는 링크
            tf.addfile(ti)
        orig = tree._git
        tree._git = lambda repo, *a, **k: b"0" * 40 + b"\n" if "rev-parse" in a else buf.getvalue()
        try:
            with self.assertRaises(tree.TreeError):
                tree.extract(self.tmp, "HEAD", os.path.join(self.out, "evil"))
        finally:
            tree._git = orig


@unittest.skipUnless(shutil.which("git"), "git 이 없다")
class TestSubdirConfigRoot(unittest.TestCase):
    """S3: 설정 루트가 git 최상위의 하위 폴더면 바뀐 파일 · 덧씌우기가 그 폴더 기준으로 맞는다(경로 기준이 섞이지 않는다)."""

    def setUp(self) -> None:
        self.top = tempfile.mkdtemp(prefix="cld_subdir_")
        self.out = tempfile.mkdtemp(prefix="cld_subdir_out_")
        self.sub = os.path.join(self.top, "sub")
        os.makedirs(self.sub)
        initcmd.run(self.sub, "Sub", slug="sub", date="2026-12-07")
        os.makedirs(os.path.join(self.sub, "src"))
        Path(self.sub, "src", "a.py").write_bytes(b"x = 1\n")
        Path(self.sub, "src", "gone.py").write_bytes(b"g = 1\n")
        Path(self.top, "outside.txt").write_bytes(b"o\n")
        self.git = _git_repo(self.top)
        subprocess.run(self.git + ["add", "-A"], check=True, timeout=60)
        subprocess.run(self.git + ["commit", "-q", "-m", "base"], check=True, timeout=60)

    def tearDown(self) -> None:
        shutil.rmtree(self.top, ignore_errors=True)
        shutil.rmtree(self.out, ignore_errors=True)

    def test_changed_and_overlay(self):
        from cldlib import tree
        Path(self.sub, "src", "a.py").write_bytes(b"x = 2  # BROKEN\n")
        os.remove(os.path.join(self.sub, "src", "gone.py"))
        Path(self.sub, "src", "new.py").write_bytes(b"n\n")
        Path(self.top, "outside.txt").write_bytes(b"changed\n")
        self.assertEqual(tree.changed_paths(self.sub, "HEAD"), ["src/a.py", "src/gone.py", "src/new.py"])
        t = os.path.join(self.out, "ov")
        tree.extract(self.sub, "HEAD", t, overlay=True)
        self.assertEqual(Path(t, "src", "a.py").read_bytes(), b"x = 2  # BROKEN\n")   # 커밋 내용이 아니라 작업 트리
        self.assertFalse(Path(t, "src", "gone.py").exists())
        self.assertTrue(Path(t, "src", "new.py").exists() and Path(t, ".cld", "config.toml").exists())
        self.assertFalse(Path(t, "outside.txt").exists())                         # 설정 루트 밖은 풀지 않는다

    def test_state_is_whole_repo(self):
        """지문은 저장소 전체다 — 설정 루트 밖만 바뀌어도 dirty 이고, diff.relative=true 여도 같다."""
        from cldlib import tree
        Path(self.top, "outside.txt").write_bytes(b"changed\n")
        with open(os.path.join(self.top, ".git", "config"), "a", encoding="utf-8") as f:
            f.write("[diff]\n\trelative = true\n")
        st = tree.repo_state(self.sub)
        self.assertTrue(st.dirty)
        self.assertEqual(st.dirty_digest, tree.repo_state(self.top).dirty_digest)
        Path(self.top, "outside.txt").write_bytes(b"o\n")
        Path(self.top, "new_outside.txt").write_bytes(b"n\n")                   # 밖의 추적 안 된 파일
        self.assertTrue(tree.repo_state(self.sub).dirty)

    def test_diff_relative_config_is_ignored(self):
        """S12 재검토: 저장소 설정 diff.relative=true 여도 바뀐 파일은 설정 루트 기준이다(``tree._diff_names`` 의 ``-c diff.relative=false``)."""
        from cldlib import tree
        with open(os.path.join(self.top, ".git", "config"), "a", encoding="utf-8") as f:
            f.write("[diff]\n\trelative = true\n")
        base = tree.resolve(self.sub, "HEAD")
        Path(self.sub, "src", "a.py").write_bytes(b"x = 2\n")
        self.assertEqual(tree.worktree_changes(self.sub), ["src/a.py"])
        self.assertEqual(tree.changed_paths(self.sub, "HEAD"), ["src/a.py"])
        subprocess.run(self.git + ["commit", "-q", "-am", "a"], check=True, timeout=60)
        self.assertEqual(tree.changed_paths(self.sub, base, tree.resolve(self.sub, "HEAD")), ["src/a.py"])


class TestAdopt(unittest.TestCase):
    """기존 문서가 있는 저장소에 붙는다 — 문서를 만들지 않고 설정이 기존 문서를 가리킨다."""

    PLAN = ("# 계획\n\n| 순번 | Phase | 내용 | 특이 검증 |\n|---|---|---|---|\n"
            "| ① | **0** | 🟢 **완료(2026-09-21)** — 기준선 | x |\n"
            "| ② | **7** | 🟢 **T-87 완료(abc)** · 다음 = 7E | y |\n"
            "| ③ | **8** | 문서 정리 | z |\n")
    HANDOVER = ("# 인수인계\n\n## 1. 쓰는 법\n\n네 칸.\n\n"
                "## 2. Phase 7E — 편집 (완료)\n\n### 깨지기 쉬운 것\n\n없음\n\n### 되돌리는 법\n\n없음\n\n"
                "### 🔴 믿지 말 것\n\n없음\n\n### 🔴 다음 사람에게 (7-4 C4)\n\n하나.\n")

    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp(prefix="cld_adopt_")
        os.makedirs(os.path.join(self.tmp, "docs"))
        Path(self.tmp, "docs", "PLN-x.md").write_text(self.PLAN, encoding="utf-8")
        Path(self.tmp, "docs", "GDE-p.md").write_text("# 프롬프트\n\n## 11. Phase 7\n\n```\n옛 블록\n```\n", encoding="utf-8")
        Path(self.tmp, "docs", "GDE-h.md").write_text(self.HANDOVER, encoding="utf-8")

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def adopt(self) -> initcmd.Adopt:
        return initcmd.Adopt("docs/PLN-x.md", "docs/GDE-p.md", "docs/GDE-h.md", state_column="내용")

    def test_no_docs_and_rules_chosen(self):
        res = initcmd.run(self.tmp, "X", adopt=self.adopt(), rules=["process", "verification"])
        made = {d for d, w in res if w == "만듦"}
        self.assertEqual(made, {".cld/config.toml", ".claude/rules/cld-process.md", ".claude/rules/cld-verification.md", ".cld/harness"})
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "tasks")))
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "CHANGELOG.md")))
        self.assertTrue(any(w.startswith("⚠ 표식 없음") for _, w in res))
        rule = Path(self.tmp, ".claude", "rules", "cld-process.md").read_text(encoding="utf-8")
        # S2(0.3.0)에서 뒤집었다: 규칙은 문서 경로 대신 설정을 가리킨다. 셋을 바꿔도 복사본 규칙이 낡지 않게 한다(계획 §S2 · 사용자 승인 2026-12-07)
        self.assertNotIn("docs/GDE-h.md", rule)
        self.assertIn("cld.py status", rule)
        cfg = config.load(self.tmp)
        self.assertEqual((cfg.master_plan, cfg.handover, cfg.plan_state_column), ("docs/PLN-x.md", "docs/GDE-h.md", "내용"))

    def test_backslash_paths(self):
        # Windows 경로(\)를 그대로 받아도 TOML 로 읽히는 설정을 깐다(S2 · 저장소 밖 문서 경로를 정식으로 받는다)
        initcmd.run(self.tmp, "X", adopt=initcmd.Adopt("docs\\PLN-x.md", "docs\\GDE-p.md", "docs\\GDE-h.md", state_column="내용"),
                    rules=["process"])
        cfg = config.load(self.tmp)
        self.assertEqual((cfg.master_plan, cfg.handover), ("docs/PLN-x.md", "docs/GDE-h.md"))

    def test_missing_doc_and_bad_rule(self):
        with self.assertRaises(FileNotFoundError):
            initcmd.run(self.tmp, "X", adopt=initcmd.Adopt("docs/none.md", "docs/GDE-p.md", "docs/GDE-h.md"))
        with self.assertRaises(ValueError):
            initcmd.run(self.tmp, "X", adopt=self.adopt(), rules=["nope"])

    def test_status_on_legacy_docs(self):
        initcmd.run(self.tmp, "X", adopt=self.adopt(), rules=["process"])
        h = Path(self.tmp, "docs", "GDE-h.md")
        h.write_text(self.HANDOVER.replace("## 2. Phase 7E", handover.MARKER + "\n\n## 2. Phase 7E"), encoding="utf-8")
        st = status.collect(config.load(self.tmp))
        self.assertEqual([r.done for r in st.rows], [True, False, False])     # «T-87 완료» 는 Phase 7 의 완료가 아니다
        self.assertEqual(st.next_phase.phase, "7")
        self.assertEqual(st.handover_top, "2. Phase 7E — 편집 (완료)")
        self.assertTrue(st.handover_ok)
        self.assertIsNone(st.prompt_section)
        self.assertTrue(any("cld 블록 형식이 아니다" in i for i in st.infos))
        self.assertEqual(st.notes, ())

    def test_cli_adopt_requires_paths(self):
        r = _run(["init", "--target", self.tmp, "--adopt"], self.tmp)
        self.assertEqual(r.returncode, 2)


class TestStopOnce(InitedRepo):
    def test_once_per_session(self):
        import contextlib
        import io
        sid = f"t{os.getpid()}x{id(self)}"
        mark = hooks._once_marker({"session_id": sid})
        if mark and os.path.exists(mark):
            os.remove(mark)
        orig = hooks._changed
        outs = []
        try:
            hooks._changed = lambda _cfg: ["src/a.py"]
            for _ in range(2):
                buf = io.StringIO()
                with contextlib.redirect_stdout(buf):
                    old, sys.stdin = sys.stdin, io.StringIO(json.dumps({"cwd": self.tmp, "session_id": sid}))
                    try:
                        hooks.stop()
                    finally:
                        sys.stdin = old
                outs.append(buf.getvalue())
        finally:
            hooks._changed = orig
            if mark and os.path.exists(mark):
                os.remove(mark)
        self.assertIn("systemMessage", outs[0])
        self.assertEqual(outs[1], "")


class TestMdText(unittest.TestCase):
    def test_fences_hide_headings(self):
        doc = "## A. 하나\n```text\n## B. 가짜\n```\n## C. 둘\n"
        self.assertEqual([s.id for s in mdtext.sections(doc)], ["A", "C"])

    def test_unclosed_fence(self):
        with self.assertRaises(mdtext.DocError):
            mdtext.fenced_blocks(["```cld-body", "x"])

    def test_mode_ignores_nested_fence(self):
        # 네 개 울타리 안의 세 개 울타리는 본문이다. 그 안의 예시 모드 줄과 절 머리를 읽지 않는다
        doc = "## P2. 둘\n\n````text\n```\n권고 모드: 🔴\n## X. 가짜\n```\n````\n\n권고 모드: 🟢 — 근거\n"
        self.assertEqual([s.id for s in mdtext.sections(doc)], ["P2"])
        self.assertEqual(mdtext.section_mode(doc, mdtext.find_section(doc, "P2")), "🟢")


def _has_git_head() -> bool:
    try:
        return subprocess.run(["git", "-C", ROOT, "rev-parse", "--verify", "HEAD"], capture_output=True, timeout=20).returncode == 0
    except OSError:
        return False


@unittest.skipUnless(shutil.which("git"), "git 이 없다")
class TestVerifyScope(InitedRepo):
    """관점 제안 = 필수 관점 + glob 적중(적중이 없으면 기본 넷) · 이름이 같으면 한 번."""

    def test_required_lenses(self):
        from cldlib import verify
        git = ["git", "-C", self.tmp, "-c", "user.name=t", "-c", "user.email=t@invalid", "-c", "commit.gpgsign=false",
               "-c", "core.autocrlf=false", "-c", "core.safecrlf=false"]
        subprocess.run(["git", "init", "-q", self.tmp], check=True, timeout=60)
        subprocess.run(git + ["add", "-A"], check=True, timeout=60)
        subprocess.run(git + ["commit", "-q", "-m", "base"], check=True, timeout=60)
        os.makedirs(os.path.join(self.tmp, "src"))
        Path(self.tmp, "src", "a.py").write_text("x = 1\n", encoding="utf-8")
        subprocess.run(git + ["add", "-A"], check=True, timeout=60)
        subprocess.run(git + ["commit", "-q", "-m", "src"], check=True, timeout=60)
        cfgp = os.path.join(self.tmp, ".cld", "config.toml")
        good = Path(cfgp).read_text(encoding="utf-8")

        def lenses(required: str, lens: str) -> tuple[str, ...]:
            Path(cfgp).write_text(good.replace("[verify.lenses]", required + "[verify.lenses]\n" + lens, 1), encoding="utf-8")
            return verify.scope(config.load(self.tmp), "HEAD~1", "HEAD").lenses

        hit = lenses("", '"src/*" = "정합성"')
        self.assertEqual(hit, config.DEFAULT_REQUIRED_LENSES + ("정합성",))       # glob 이 맞아도 필수 셋이 나온다
        miss = lenses("", '"docs/*" = "문서"')
        self.assertEqual(len(miss), 6)                                            # 필수 셋 + 기본 넷 - 겹친 하나
        self.assertEqual(sum("게이트가 타지 않는 입구" in x for x in miss), 1)
        self.assertEqual(lenses("required_lenses = []\n", '"src/*" = "정합성"'), ("정합성",))   # 0.2.0 동작
        rules = verify.agent_rules(config.load(self.tmp), "s")
        self.assertIn("-c core.quotepath=false", rules)


@unittest.skipUnless(_has_git_head(), "이 저장소에 git 커밋이 없다")
class TestTree(unittest.TestCase):
    def test_extract_head(self):
        from cldlib import tree
        out = tempfile.mkdtemp(prefix="cld_tree_")
        try:
            full = tree.extract(ROOT, "HEAD", os.path.join(out, "t"))
            self.assertEqual(len(full), 40)
            self.assertTrue(os.path.isfile(os.path.join(out, "t", "harness", "cld.py")))
            with self.assertRaises(tree.TreeError):
                tree.extract(ROOT, "HEAD", os.path.join(out, "t"))   # 비어 있지 않은 폴더
        finally:
            shutil.rmtree(out, ignore_errors=True)


class TestInstall(unittest.TestCase):
    def test_copy_install(self):
        tmp = tempfile.mkdtemp(prefix="cld_install_")
        try:
            settings = os.path.join(tmp, ".claude", "settings.json")
            os.makedirs(os.path.dirname(settings))
            Path(settings).write_text(json.dumps({"permissions": {"deny": ["Bash(git push:*)"]}}), encoding="utf-8")
            r = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "install.py"), "--target", tmp, "--name", "X",
                                "--slug", "x", "--date", "2026-09-30", "--cursor"], capture_output=True, text=True,
                               encoding="utf-8", timeout=120, env=dict(os.environ, PYTHONIOENCODING="utf-8"))
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertTrue(os.path.isfile(os.path.join(tmp, ".claude", "skills", "cld-verify", "SKILL.md")))
            self.assertTrue(os.path.isfile(os.path.join(tmp, ".claude", "agents", "cld-reviewer.md")))
            self.assertTrue(os.path.isfile(os.path.join(tmp, ".cursor", "rules", "cld-process.mdc")))
            mdc = Path(os.path.join(tmp, ".cursor", "rules", "cld-process.mdc")).read_text(encoding="utf-8")
            self.assertEqual(mdc.count("\n---\n"), 1)                      # 머리가 두 번 들어가지 않는다
            self.assertIn("alwaysApply: true", mdc)
            s = json.loads(Path(settings).read_text(encoding="utf-8"))
            self.assertEqual(s["permissions"]["deny"], ["Bash(git push:*)"])       # 있던 설정 보존
            cmds = json.dumps(s["hooks"], ensure_ascii=False)
            self.assertIn("${CLAUDE_PROJECT_DIR}/.cld/harness/cld.py", cmds)   # V2 🔴: 맨 꼴은 PowerShell 훅 셸에서 빈 값
            self.assertNotIn("$CLAUDE_PROJECT_DIR/", cmds)
            self.assertNotIn("CLAUDE_PLUGIN_ROOT", cmds)
            r2 = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "install.py"), "--target", tmp, "--name", "X"],
                                capture_output=True, text=True, encoding="utf-8", timeout=120,
                                env=dict(os.environ, PYTHONIOENCODING="utf-8"))
            self.assertIn("훅 이미 있음", r2.stdout)
            self.assertEqual(len(json.loads(Path(settings).read_text(encoding="utf-8"))["hooks"]["PreToolUse"]), 1)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_reinstall_upgrades_old_matchers(self):
        tmp = tempfile.mkdtemp(prefix="cld_install_")
        try:
            settings = os.path.join(tmp, ".claude", "settings.json")
            os.makedirs(os.path.dirname(settings))
            cmd = "python \"$CLAUDE_PROJECT_DIR/.cld/harness/cld.py\" hook "
            old = {"hooks": {      # 0.2.0 복사 설치가 남긴 꼴 + 남의 훅 하나
                "SessionStart": [{"matcher": "startup|resume|clear|compact", "hooks": [{"type": "command", "command": cmd + "session-start"}]}],
                "PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": cmd + "pre-bash"}]},
                               {"matcher": "Bash", "hooks": [{"type": "command", "command": "other-tool"}]}],
                "Stop": [{"hooks": [{"type": "command", "command": cmd + "stop"}]}]}}
            Path(settings).write_text(json.dumps(old), encoding="utf-8")
            args = [sys.executable, os.path.join(ROOT, "scripts", "install.py"), "--target", tmp, "--name", "X", "--slug", "x",
                    "--date", "2026-12-07"]
            env = dict(os.environ, PYTHONIOENCODING="utf-8")
            r = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", timeout=120, env=env)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("matcher 2개 갱신", r.stdout)
            s = json.loads(Path(settings).read_text(encoding="utf-8"))["hooks"]
            self.assertEqual([e["matcher"] for e in s["PreToolUse"]], [PRE_MATCHER, "Bash"])   # 남의 훅은 그대로 · 항목이 늘지 않는다
            self.assertEqual(s["SessionStart"][0]["matcher"], "startup|resume|clear|compact|fork")
            self.assertEqual((len(s["SessionStart"]), len(s["Stop"])), (1, 1))
            # V2 🔴: 옛 맨 꼴 cld 명령 셋을 중괄호 꼴로 고친다. 남의 훅 명령은 그대로
            self.assertIn("옛 맨 꼴 명령 3개를 중괄호 꼴로 고침", r.stdout)
            self.assertIn("PreToolUse 명령 1개에 꼬리(exit $LASTEXITCODE)를 붙임", r.stdout)     # T-18
            new = cmd.replace("$CLAUDE_PROJECT_DIR", "${CLAUDE_PROJECT_DIR}")
            self.assertEqual([h["command"] for ev in ("SessionStart", "PreToolUse", "Stop", "PreCompact") for e in s[ev] for h in e["hooks"]],
                             [new + "session-start", new + "pre-bash" + GUARD_TAIL, "other-tool", new + "stop", new + "pre-compact; exit 0"])
            backup = json.loads(Path(settings + ".cldbak").read_text(encoding="utf-8"))["hooks"]
            self.assertEqual(backup["PreToolUse"][0]["matcher"], "Bash")
            self.assertEqual(backup["Stop"][0]["hooks"][0]["command"], cmd + "stop")
            r2 = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", timeout=120, env=env)
            self.assertIn("훅 이미 있음", r2.stdout)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_copy_install_hook_runs_in_both_hook_shells(self):
        """V2 🔴 · T-18 · T-32 ③ ⑦: 복사 설치 훅 넷이 두 훅 셸(Git Bash · PowerShell)에서 하네스를 부르는가.

        셸은 Claude Code(2.1.233)가 찾는 자리에서 찾는다(``_hook_shells``). 못 찾은 셸은 그 갈래만 skip 사유로 남긴다
        (0.4.0 은 Windows PATH 에 없는 bash 갈래를 조용히 건너뛰었다). Claude Code 는 PowerShell 훅 명령의
        ``${CLAUDE_PROJECT_DIR}`` 를 ``${env:CLAUDE_PROJECT_DIR}`` 로 바꾸고 맨 꼴은 그대로 둔다. 그 바꿈을 흉내 낸다.
        """
        tmp = tempfile.mkdtemp(prefix="cld_install_")
        try:
            self.assertEqual(_install(tmp).returncode, 0)
            installed = json.loads(Path(tmp, ".claude", "settings.json").read_text(encoding="utf-8"))["hooks"]
            harness = os.path.join(tmp, ".cld", "harness")
            git_push = {"cwd": tmp, "tool_name": "Bash", "tool_input": {"command": "git push"}}
            for name, head, why in _hook_shells():
                with self.subTest(shell=name):
                    if head is None:
                        self.skipTest(why)
                    ps = name != "Git Bash" and name != "bash"
                    # Claude Code 는 bash 훅에 / 구분 경로를 준다
                    env = _env(CLAUDE_PROJECT_DIR=tmp if ps else Path(tmp).as_posix(), PYTHONIOENCODING="utf-8")

                    def line(event: str) -> str:
                        c = installed[event][0]["hooks"][0]["command"].replace("python", Path(sys.executable).as_posix(), 1)
                        return c.replace("${CLAUDE_PROJECT_DIR}", "${env:CLAUDE_PROJECT_DIR}") if ps else c

                    def go(cmd: str, ev: dict) -> subprocess.CompletedProcess:
                        return subprocess.run([*head, cmd], input=json.dumps(ev).encode("utf-8"), capture_output=True, env=env,
                                              timeout=60)

                    r = go(line("SessionStart"), {"cwd": tmp})
                    self.assertEqual(r.returncode, 0, r.stderr)
                    self.assertIn("[closed-loop-dev]", json.loads(r.stdout.decode("utf-8"))["hookSpecificOutput"]["additionalContext"])
                    r = go(line("PreToolUse"), git_push)
                    self.assertEqual(r.returncode, 0, r.stderr)
                    self.assertEqual(json.loads(r.stdout.decode("utf-8"))["hookSpecificOutput"]["permissionDecision"], "deny")
                    r = go(line("Stop"), {"cwd": tmp})
                    self.assertEqual(r.returncode, 0, r.stderr)
                    r = go(line("PreCompact"), {"cwd": tmp})
                    self.assertEqual(r.returncode, 0, r.stderr)
                    self.assertIn("압축 요약", r.stdout.decode("utf-8"))
                    # T-18: 사본이 없으면 PreToolUse 는 두 셸 모두 exit 2(막는 오류)다 — 가드가 조용히 열리지 않는다
                    os.rename(harness, harness + "_gone")
                    try:
                        r = go(line("PreToolUse"), git_push)
                        self.assertEqual(r.returncode, 2, r.stderr)
                        if ps:      # 음성 대조 — 꼬리가 없으면 PowerShell -Command 가 exit 2 를 1(막지 않는 오류 · 가드 열림)로 바꾼다(5.1 · 7.7 실측)
                            r = go(line("PreToolUse").removesuffix(GUARD_TAIL), git_push)
                            self.assertNotEqual(r.returncode, 2)
                    finally:
                        os.rename(harness + "_gone", harness)
                    if ps:          # 음성 대조 — 0.2.2 까지의 맨 꼴(꼬리 없음)은 PowerShell 에서 경로가 비어 하네스를 못 찾는다(가드 열림)
                        old = line("PreToolUse").removesuffix(GUARD_TAIL).replace("${env:CLAUDE_PROJECT_DIR}", "$CLAUDE_PROJECT_DIR")
                        r = go(old, git_push)
                        self.assertNotEqual(r.returncode, 0)
                        self.assertNotIn(b"deny", r.stdout)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


def _hook_shells() -> list[tuple[str, list[str] | None, str]]:
    """Claude Code(2.1.233)가 훅을 돌리는 셸을 같은 자리에서 찾는다. (이름, 명령 머리 · 못 찾으면 None, 못 찾은 사유).

    Windows 의 Git Bash 는 PATH 를 쓰지 않는다. ``CLAUDE_CODE_GIT_BASH_PATH`` · ``C:\\Program Files\\Git\\bin\\bash.exe`` ·
    ``(x86)`` · PATH 의 git 기준 ``..\\..\\bin\\bash.exe`` 순이다. PowerShell 은 PATH 의 pwsh · PS7 기본 자리 · PATH 의
    powershell 순으로 먼저 찾은 하나를 쓴다. pwsh 7 이 없는 PC 에서는 5.1 이 훅 셸이 되므로 둘 다 낸다(있는 것만 돈다).
    다른 OS 는 PATH 의 bash 하나다(PowerShell 훅 셸이 없다).
    """
    if os.name != "nt":
        bash = shutil.which("bash")
        return [("bash", [bash, "-c"] if bash else None, "PATH 에 bash 가 없다")]
    git = shutil.which("git")
    cands = [os.environ.get("CLAUDE_CODE_GIT_BASH_PATH", ""), r"C:\Program Files\Git\bin\bash.exe",
             r"C:\Program Files (x86)\Git\bin\bash.exe", os.path.join(os.path.dirname(os.path.dirname(git)), "bin", "bash.exe") if git else ""]
    bash = next((c for c in cands if c and os.path.isfile(c)), None)
    pwsh = shutil.which("pwsh") or next((p for p in (r"C:\Program Files\PowerShell\7\pwsh.exe",) if os.path.isfile(p)), None)
    ps51 = shutil.which("powershell")
    args = ["-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command"]
    return [("Git Bash", [bash, "-c"] if bash else None, "Git Bash 가 Claude Code 가 찾는 자리에 없다"),
            ("PowerShell 7", [pwsh, *args] if pwsh else None, "pwsh 가 없다(Claude Code 는 5.1 로 돈다)"),
            ("Windows PowerShell 5.1", [ps51, *args] if ps51 else None, "powershell 이 없다")]

def _install(target: str, *extra: str) -> subprocess.CompletedProcess:
    """복사 설치(scripts/install.py)를 돈다."""
    return subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "install.py"), "--target", target, "--name", "X",
                           "--slug", "x", "--date", "2026-12-07", *extra], capture_output=True, text=True, encoding="utf-8",
                          timeout=120, env=dict(os.environ, PYTHONIOENCODING="utf-8"))


def _call_stop(ev: dict, changed: list[str]) -> str:
    """Stop 훅을 프로세스 안에서 부른다(바뀐 파일 목록을 주입). stdout 을 돌려준다."""
    import contextlib
    import io
    orig = hooks._changed
    buf = io.StringIO()
    try:
        hooks._changed = lambda _cfg: changed
        with contextlib.redirect_stdout(buf):
            old, sys.stdin = sys.stdin, io.StringIO(json.dumps(ev))
            try:
                hooks.stop()
            finally:
                sys.stdin = old
    finally:
        hooks._changed = orig
    return buf.getvalue()


def _git_cmd(repo: str) -> list[str]:
    """임시 저장소에 쓰는 git 명령 머리(사용자 설정 · 서명 · 줄 끝 변환을 끈다)."""
    return ["git", "-C", repo, "-c", "user.name=t", "-c", "user.email=t@invalid", "-c", "commit.gpgsign=false",
            "-c", "core.autocrlf=false", "-c", "core.safecrlf=false"]


class TestS10Hooks(InitedRepo):
    """S10(0.4.1): worktree 도구(T-47) · 설정 찾기 폴백(T-19) · 설정 오류 알림(T-40 ③) · 훅 프로세스 시간(T-20)."""

    def pre(self, tool: str, tin: object, cwd: str | None = None, proc: str | None = None, **env: str) -> subprocess.CompletedProcess:
        """pre-bash 훅을 프로세스로 돈다. ``cwd`` 는 사건 cwd, ``proc`` 는 프로세스 cwd(없으면 사건 cwd)."""
        ev = {"cwd": cwd or self.tmp, "hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": tin}
        return _run(["hook", "pre-bash"], proc or cwd or self.tmp, json.dumps(ev), env)

    def test_worktree_tools_denied(self):
        for tool, tin in (("EnterWorktree", {"name": "x"}), ("EnterWorktree", {"path": "p"}), ("EnterWorktree", {}),
                          ("Agent", {"prompt": "p", "isolation": "worktree"}), ("Agent", {"prompt": "p", "isolation": "remote"})):
            r = self.pre(tool, tin)
            self.assertEqual(r.returncode, 0, r.stderr)
            out = json.loads(r.stdout)["hookSpecificOutput"]
            self.assertEqual(out["permissionDecision"], "deny", (tool, tin))
            self.assertIn("git worktree 만들기", out["permissionDecisionReason"])
            self.assertIn("cld.py tree", out["permissionDecisionReason"])           # 사본 안내
        for tin in ({"prompt": "p"}, {"prompt": "p", "isolation": None}, {"prompt": "git push"}, "not a dict"):
            self.assertEqual((self.pre("Agent", tin).stdout, self.pre("Agent", tin).returncode), ("", 0), tin)
        cfgp = os.path.join(self.tmp, ".cld", "config.toml")
        Path(cfgp).write_text(Path(cfgp).read_text(encoding="utf-8").replace("git_write = true", "git_write = false", 1), encoding="utf-8")
        self.assertEqual(self.pre("EnterWorktree", {"name": "x"}).stdout, "")    # 가드를 끄면 막지 않는다

    def test_config_found_from_project_dir(self):
        """T-19 ⓪(가): 사건 cwd 가 저장소 밖이면 CLAUDE_PROJECT_DIR 에서 설정을 다시 찾는다(네 훅 모두)."""
        outside = tempfile.mkdtemp(prefix="cld_outside_")
        try:
            for cmd in (f'git -C "{self.tmp}" push origin main', f'cd "{self.tmp}" && git commit -m x'):
                self.assertEqual(self.pre("Bash", {"command": cmd}, outside).stdout, "", cmd)     # 0.4.0 처럼 폴백이 없으면 열린다
                r = self.pre("Bash", {"command": cmd}, outside, CLAUDE_PROJECT_DIR=self.tmp)
                self.assertEqual(json.loads(r.stdout)["hookSpecificOutput"]["permissionDecision"], "deny", cmd)
            ss = _run(["hook", "session-start"], outside, json.dumps({"cwd": outside}), {"CLAUDE_PROJECT_DIR": self.tmp})
            self.assertIn("다음: ① P1", json.loads(ss.stdout)["hookSpecificOutput"]["additionalContext"])
            pc = _run(["hook", "pre-compact"], outside, json.dumps({"cwd": outside}), {"CLAUDE_PROJECT_DIR": self.tmp})
            self.assertEqual(pc.stdout, hooks.COMPACT_INSTRUCTIONS + "\n")
            empty = os.path.join(outside, "none")
            os.makedirs(empty)
            self.assertEqual(self.pre("Bash", {"command": "git push"}, outside, CLAUDE_PROJECT_DIR=empty).stdout, "")   # 둘 다 없으면 조용하다
            # S10 검토: 사건 cwd 의 설정이 먼저다 — 둘 다 설정이 있으면 CLAUDE_PROJECT_DIR 은 보지 않는다
            other = os.path.join(outside, "other")
            os.makedirs(os.path.join(other, ".cld"))
            Path(other, ".cld", "config.toml").write_text('[guard]\ngit_write = true\nextra_deny = ["\\\\bproj-marker\\\\b"]\n',
                                                          encoding="utf-8")
            self.assertEqual(self.pre("Bash", {"command": "proj-marker"}, self.tmp, CLAUDE_PROJECT_DIR=other).stdout, "")
            r = self.pre("Bash", {"command": "proj-marker"}, other, CLAUDE_PROJECT_DIR=self.tmp)
            self.assertIn("guard.extra_deny", json.loads(r.stdout)["hookSpecificOutput"]["permissionDecisionReason"])
            # Stop 도 폴백한다 — 폴백한 저장소의 깨진 설정을 알린다(T-40 ③)
            Path(other, ".cld", "config.toml").write_bytes(b"[[[\n")
            sid = f"s10fb{os.getpid()}x{id(self)}"
            mark = hooks._once_marker({"session_id": sid}, "config")
            try:
                stop = _run(["hook", "stop"], outside, json.dumps({"cwd": outside, "session_id": sid}), {"CLAUDE_PROJECT_DIR": other})
                self.assertIn("설정 오류", json.loads(stop.stdout)["systemMessage"])
            finally:
                if mark and os.path.exists(mark):
                    os.remove(mark)
        finally:
            shutil.rmtree(outside, ignore_errors=True)

    @unittest.skipUnless(os.name == "nt", "Windows 의 경로 길이 상한(260자)만 본다")
    def test_long_path_config(self):
        """T-19 ③: 긴 경로 설정(LongPathsEnabled)이 꺼진 Windows 에서도 260자 넘는 저장소의 설정을 찾는다(``\\\\?\\`` 접두)."""
        deep = self.tmp
        while len(deep) < 300:
            deep = os.path.join(deep, "d" * 40)
        os.makedirs("\\\\?\\" + os.path.join(deep, ".cld"))
        with open("\\\\?\\" + os.path.join(deep, ".cld", "config.toml"), "w", encoding="utf-8") as f:
            f.write('[guard]\ngit_write = true\nextra_deny = ["\\\\bdeep-marker\\\\b"]\n')
        try:
            self.assertEqual(config.find_root(deep), deep)
            self.assertEqual(config.load(deep).guard_extra_deny, (r"\bdeep-marker\b",))
            r = self.pre("Bash", {"command": "deep-marker"}, deep, proc=self.tmp)        # 위 짧은 저장소가 아니라 긴 경로의 설정을 읽었다
            self.assertIn("guard.extra_deny", json.loads(r.stdout)["hookSpecificOutput"]["permissionDecisionReason"])
        finally:
            shutil.rmtree("\\\\?\\" + os.path.join(self.tmp, "d" * 40), ignore_errors=True)

    @unittest.skipUnless(os.name == "nt", "Windows 의 경로 길이 상한(260자)만 본다")
    def test_long_path_harness_copy(self):
        """T-19 사실 10: 사본 자리가 길어 cldlib 모듈 경로가 260자를 넘어도 사본의 훅이 막는다(import 실패 exit 1 은 가드를 연다).

        사본으로 제 사본을 갱신하는 것도 여전히 막는다 — ``\\\\?\\`` 접두가 비교 경로(TOOL_ROOT)에 새지 않는다.
        """
        deep = os.path.join(self.tmp, "L")
        while len(deep) < 190:
            deep = os.path.join(deep, "d" * 40)
        deep = os.path.join(deep, "e" * (235 - len(deep)))                       # 사본 루트 236자(S10 실측 창: 228 ~ 239자)
        target = os.path.join(deep, ".cld", "harness")
        shutil.copytree("\\\\?\\" + os.path.join(ROOT, "harness"), "\\\\?\\" + target, ignore=shutil.ignore_patterns("__pycache__"))
        cld = os.path.join(target, "cld.py")
        self.assertLess(len(cld), 260)                                             # python 은 스크립트를 연다
        self.assertGreater(len(os.path.join(target, "cldlib", "__init__.py")), 259)   # 접두 없이는 패키지를 못 연다
        try:
            ev = {"cwd": self.tmp, "hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": {"command": "git push"}}
            r = subprocess.run([sys.executable, cld, "hook", "pre-bash"], cwd=self.tmp, input=json.dumps(ev), capture_output=True,
                               text=True, encoding="utf-8", env=_env(PYTHONIOENCODING="utf-8"), timeout=120)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(json.loads(r.stdout)["hookSpecificOutput"]["permissionDecision"], "deny")
            up = subprocess.run([sys.executable, cld, "init", "--target", deep, "--upgrade-harness"], cwd=self.tmp, capture_output=True,
                                text=True, encoding="utf-8", env=_env(PYTHONIOENCODING="utf-8"), timeout=120)
            self.assertEqual(up.returncode, 2, up.stderr)
            self.assertIn("새 판 도구", up.stderr)
            up = subprocess.run([sys.executable, cld, "init", "--target", "\\\\?\\" + deep, "--upgrade-harness"], cwd=self.tmp,
                                capture_output=True, text=True, encoding="utf-8", env=_env(PYTHONIOENCODING="utf-8"), timeout=120)
            self.assertEqual(up.returncode, 2, up.stderr)                            # 접두 붙인 대상도 같은 폴더다(S10 반증)
            self.assertIn("새 판 도구", up.stderr)
        finally:
            shutil.rmtree("\\\\?\\" + os.path.join(self.tmp, "L"), ignore_errors=True)

    def test_broken_config_system_message(self):
        """T-40 ③: 설정을 못 읽으면 사용자 화면(systemMessage)에 알린다. SessionStart 는 늘 · Stop 은 세션마다 한 번이다."""
        Path(self.tmp, ".cld", "config.toml").write_bytes(b"[[[\n")
        sids = [f"s10cfg{os.getpid()}x{id(self)}{n}" for n in range(2)]
        marks = [hooks._once_marker({"session_id": s}, "config") for s in sids]
        try:
            ss = json.loads(_run(["hook", "session-start"], self.tmp, json.dumps({"cwd": self.tmp, "session_id": sids[0]})).stdout)
            self.assertIn("설정 오류", ss["systemMessage"])
            self.assertIn("git 가드는 기본 규칙", ss["systemMessage"])
            for text in (ss["systemMessage"], ss["hookSpecificOutput"]["additionalContext"]):  # 모델 문맥도 그대로
                self.assertIn("설정 오류", text)
                self.assertIn("extra_deny 없음", text)                                     # T-32 사실 15 · 꺼진 extra_deny 를 알리는 문장
            stop = lambda sid: _run(["hook", "stop"], self.tmp, json.dumps({"cwd": self.tmp, "session_id": sid}))
            self.assertEqual(stop(sids[0]).stdout, "")                                    # 세션 시작에 이미 알렸다
            first = stop(sids[1])                                                         # 시작 뒤에 깨진 설정 · cd 로 들어간 폴더
            self.assertEqual(first.returncode, 0)
            self.assertIn("설정 오류", json.loads(first.stdout)["systemMessage"])
            self.assertEqual(stop(sids[1]).stdout, "")                                    # 세션마다 한 번
            self.assertFalse(os.path.exists(hooks._once_marker({"session_id": sids[1]})))   # 인수인계 알림 표식과 따로다
        finally:
            for m in marks:
                if m and os.path.exists(m):
                    os.remove(m)

    def test_hook_process_time(self):
        """T-20 ③: 훅 진입점 프로세스 전체 시간 — 긴 감싸는 명령 · 블록 꼴도 훅 상한(10 s) 안에서 거부한다."""
        import time
        for cmd in ("timeout 9 " + "sh -c x " * 1000 + "; git push", "timeout 9 " + "iex x " * 458 + "'" + "\n" * 2722 + "' ; git push"):
            t0 = time.monotonic()
            r = self.pre("Bash", {"command": cmd})
            self.assertLess(time.monotonic() - t0, 4.0)
            self.assertEqual(json.loads(r.stdout)["hookSpecificOutput"]["permissionDecision"], "deny")


@unittest.skipUnless(shutil.which("git"), "git 이 없다")
class TestS10StopPaths(unittest.TestCase):
    """S10: Stop 의 인수인계 판정(T-12 — 추적하지 않는 인수인계) · 하위 폴더 설정 루트(T-15 — Stop · verify scope)."""

    def setUp(self) -> None:
        self.repo = tempfile.mkdtemp(prefix="cld_s10stop_")
        subprocess.run(["git", "init", "-q", self.repo], check=True, timeout=60)

    def tearDown(self) -> None:
        shutil.rmtree(self.repo, ignore_errors=True)

    def commit(self, add: bool = True) -> None:
        if add:
            subprocess.run(_git_cmd(self.repo) + ["add", "-A"], check=True, timeout=60)
        subprocess.run(_git_cmd(self.repo) + ["commit", "-q", "-m", "c"], check=True, timeout=60)

    def stop(self, root: str) -> str:
        return _run(["hook", "stop"], root, json.dumps({"cwd": root})).stdout

    def test_untracked_and_ignored_handover_use_mtime(self):
        initcmd.run(self.repo, "S", slug="s", date="2026-12-11")
        cfg = config.load(self.repo)
        os.makedirs(os.path.join(self.repo, "src"))
        code = Path(self.repo, "src", "a.py")
        code.write_text("x = 1\n", encoding="utf-8")
        ho = Path(cfg.path(cfg.handover))
        for kind in ("ignored", "untracked"):
            with self.subTest(kind=kind):
                if kind == "ignored":
                    Path(self.repo, ".gitignore").write_text(cfg.handover + "\n", encoding="utf-8")
                    self.commit()
                else:                                       # 무시하지 않고 add 하지도 않은 인수인계(`??`)
                    os.remove(os.path.join(self.repo, ".gitignore"))
                    subprocess.run(_git_cmd(self.repo) + ["rm", "-q", "--cached", ".gitignore"], check=True, timeout=60)
                    self.commit(add=False)
                    self.assertEqual(subprocess.run(_git_cmd(self.repo) + ["ls-files", "--", cfg.handover], capture_output=True,
                                                    timeout=60).stdout, b"")
                code.write_text(code.read_text(encoding="utf-8") + "y = 2\n", encoding="utf-8")
                os.utime(code, (2_000_000, 2_000_000))
                os.utime(ho, (1_000_000, 1_000_000))
                self.assertIn("systemMessage", self.stop(self.repo))      # 0.4.0: ignored 는 고쳐도 알리고 · untracked 는 늘 조용했다
                os.utime(ho, (3_000_000, 3_000_000))
                self.assertEqual(self.stop(self.repo), "")
                subprocess.run(_git_cmd(self.repo) + ["checkout", "-q", "--", "src/a.py"], check=True, timeout=60)

    def test_tracked_handover_keeps_git_rule(self):
        initcmd.run(self.repo, "S", slug="s", date="2026-12-11")
        cfg = config.load(self.repo)
        os.makedirs(os.path.join(self.repo, "src"))
        Path(self.repo, "src", "a.py").write_text("x = 1\n", encoding="utf-8")
        self.commit()
        Path(self.repo, "src", "a.py").write_text("x = 2\n", encoding="utf-8")
        os.utime(cfg.path(cfg.handover), (9_000_000_000, 9_000_000_000))    # mtime 만 뒤다 — 추적 파일은 git 목록으로 본다(그대로다)
        self.assertIn("systemMessage", self.stop(self.repo))
        Path(cfg.path(cfg.handover)).write_text(Path(cfg.path(cfg.handover)).read_text(encoding="utf-8") + "\n", encoding="utf-8")
        self.assertEqual(self.stop(self.repo), "")

    def test_subdir_config_root(self):
        """T-15: 설정 루트가 git 최상위의 하위 폴더면 Stop · verify scope 의 경로는 설정 루트 기준이다."""
        from cldlib import verify
        sub = os.path.join(self.repo, "pkg")
        os.makedirs(os.path.join(sub, "src"))
        os.makedirs(os.path.join(self.repo, "src"))
        initcmd.run(sub, "S", slug="s", date="2026-12-11")
        Path(sub, "src", "a.py").write_text("x = 1\n", encoding="utf-8")
        Path(self.repo, "src", "other.py").write_text("o = 1\n", encoding="utf-8")
        self.commit()
        cfg = config.load(sub)
        Path(sub, "src", "a.py").write_text("x = 2\n", encoding="utf-8")
        Path(self.repo, "src", "other.py").write_text("o = 2\n", encoding="utf-8")       # 설정 루트 밖 · 같은 이름의 code_paths
        self.assertEqual(sorted(hooks._changed(cfg)), ["src/a.py"])
        self.assertIn("코드 1개 파일", json.loads(self.stop(sub))["systemMessage"])       # 0.4.0: pkg/src/a.py 라 code_paths 에 안 맞아 조용했다
        self.commit()
        scope = verify.scope(cfg, "HEAD~1", "HEAD")
        self.assertEqual(scope.files, ("src/a.py",))

    def test_subdir_case_differs_from_index(self):
        """S10 검토: 대소문자를 가리지 않는 파일 시스템에서 설정 루트 폴더의 디스크 대소문자가 색인과 다르면
        ``--show-prefix``(디스크 꼴)와 ``status`` · ``diff``(색인 꼴)가 어긋나 바뀐 파일이 하나도 없는 것으로 보였다."""
        from cldlib import verify
        sub = os.path.join(self.repo, "pkg")
        os.makedirs(os.path.join(sub, "src"))
        if not os.path.isdir(os.path.join(self.repo, "PKG")):
            self.skipTest("대소문자를 가리는 파일 시스템이다")
        initcmd.run(sub, "S", slug="s", date="2026-12-12")
        Path(sub, "src", "a.py").write_text("x = 1\n", encoding="utf-8")
        self.commit()
        os.rename(sub, os.path.join(self.repo, "tmpname"))
        os.rename(os.path.join(self.repo, "tmpname"), os.path.join(self.repo, "Pkg"))   # 색인은 pkg/ · 디스크는 Pkg/
        sub = os.path.join(self.repo, "Pkg")
        cfg = config.load(sub)
        Path(sub, "src", "a.py").write_text("x = 2\n", encoding="utf-8")
        self.assertEqual(subprocess.run(_git_cmd(sub) + ["rev-parse", "--show-prefix"], capture_output=True, text=True,
                                        timeout=60).stdout.strip(), "Pkg/")              # 전제: 디스크 꼴이다
        self.assertEqual(hooks._changed(cfg), ["src/a.py"])
        self.assertIn("코드 1개 파일", json.loads(self.stop(sub))["systemMessage"])
        self.commit()
        self.assertEqual(verify.scope(cfg, "HEAD~1", "HEAD").files, ("src/a.py",))

    def test_subdir_case_differs_changed_paths(self):
        """T-53: 디스크 Pkg · 색인 pkg 에서 changed_paths(--tree 꼴 · 작업 트리 꼴)와 지운 파일이 설정 루트 기준으로 맞는다."""
        from cldlib import tree
        sub = os.path.join(self.repo, "pkg")
        os.makedirs(os.path.join(sub, "src"))
        if not os.path.isdir(os.path.join(self.repo, "PKG")):
            self.skipTest("대소문자를 가리는 파일 시스템이다")
        initcmd.run(sub, "S", slug="s", date="2026-12-12")
        Path(sub, "src", "a.py").write_text("x = 1\n", encoding="utf-8")
        Path(sub, "src", "gone.py").write_text("g = 1\n", encoding="utf-8")
        self.commit()
        Path(sub, "src", "a.py").write_text("x = 2\n", encoding="utf-8")
        self.commit()
        os.rename(sub, os.path.join(self.repo, "tmpname"))
        os.rename(os.path.join(self.repo, "tmpname"), os.path.join(self.repo, "Pkg"))   # 색인은 pkg/ · 디스크는 Pkg/
        sub = os.path.join(self.repo, "Pkg")
        self.assertEqual(tree.changed_paths(sub, "HEAD~1", tree.resolve(sub, "HEAD")), ["src/a.py"])   # 0.4.0: []
        os.remove(os.path.join(sub, "src", "gone.py"))
        Path(sub, "src", "new.py").write_text("n\n", encoding="utf-8")
        self.assertEqual(tree.changed_paths(sub, "HEAD"), ["src/gone.py", "src/new.py"])   # 0.4.0: 추적 파일 전부 · gone 빠짐
        self.assertEqual(tree._diff_names(sub, "HEAD", filt="D"), ["src/gone.py"])


class TestDocsets(InitedRepo):
    """S2: 문서 셋 여럿 — [docsets.<이름>] · --set · status · 훅."""

    SECOND = '\n[docsets.second]\nmaster_plan = "docs2/plan.md"\nsession_prompts = "docs2/prompts.md"\nhandover = "docs2/handover.md"\n'

    def setUp(self) -> None:
        super().setUp()
        cfg = self.cfg()
        os.makedirs(os.path.join(self.tmp, "docs2"))
        Path(self.tmp, "docs2", "plan.md").write_text(
            "# 둘째\n\n| 순번 | Phase | 무엇 | 상태 |\n|---|---|---|---|\n| ① | Q1 | 둘째 일 | 대기 |\n", encoding="utf-8")
        Path(self.tmp, "docs2", "prompts.md").write_text(
            Path(cfg.path(cfg.session_prompts)).read_text(encoding="utf-8").replace("P1", "Q1"), encoding="utf-8")
        shutil.copy(cfg.path(cfg.handover), os.path.join(self.tmp, "docs2", "handover.md"))
        self.cfgp = os.path.join(self.tmp, ".cld", "config.toml")
        self.good = Path(self.cfgp).read_text(encoding="utf-8")
        Path(self.cfgp).write_text(self.good + self.SECOND, encoding="utf-8")

    def test_config_sets(self):
        cfg = self.cfg()
        self.assertEqual([d.name for d in cfg.docsets], ["main", "second"])
        self.assertEqual(cfg.docset().name, "main")
        self.assertEqual(cfg.using(cfg.docset("second")).handover, "docs2/handover.md")
        self.assertEqual(cfg.handover, cfg.docset("main").handover)           # 옛 필드는 기본 셋
        with self.assertRaises(config.ConfigError) as cm:
            cfg.docset("nope")
        self.assertIn("main, second", str(cm.exception))

    def test_bad_docsets(self):
        bad = {"모르는 키": self.SECOND + 'handover_doc = "x"\n',
               "저장소 공통 키": self.SECOND + 'tasks_dir = "t"\n',
               "이름 겹침": self.SECOND.replace("second", "main"),
               "문서 빠짐": self.SECOND.replace('handover = "docs2/handover.md"\n', ""),
               "active 글자": self.SECOND + 'active = "no"\n',
               "done_regex 틀림": self.SECOND + "done_regex = '(완료'\n"}
        for what, add in bad.items():
            Path(self.cfgp).write_text(self.good + add, encoding="utf-8")
            with self.assertRaises(config.ConfigError, msg=what):
                self.cfg()

    def test_status_shows_each_active_set(self):
        r = _run(["status"], self.tmp)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("■ 문서 셋 main (기본)", r.stdout)
        self.assertIn("■ 문서 셋 second", r.stdout)
        self.assertIn("다음: ① P1", r.stdout)
        self.assertIn("다음: ① Q1", r.stdout)
        one = _run(["--set", "second", "status"], self.tmp)
        self.assertIn("다음: ① Q1", one.stdout)
        self.assertNotIn("P1", one.stdout)
        bad = _run(["--set", "nope", "status"], self.tmp)
        self.assertEqual(bad.returncode, 2)
        self.assertIn("main, second", bad.stderr)
        Path(self.cfgp).write_text(self.good + self.SECOND + "active = false\n", encoding="utf-8")
        off = _run(["status"], self.tmp)
        self.assertNotIn("Q1", off.stdout)                                      # 비활성 셋은 보이지 않는다
        self.assertIn("(비활성)", _run(["--set", "second", "status"], self.tmp).stdout)
        Path(self.cfgp).write_text(self.good.replace("[docs]", "[docs]\nactive = false", 1) + self.SECOND, encoding="utf-8")
        st = _run(["status"], self.tmp)
        self.assertIn("■ 문서 셋 second", st.stdout)
        self.assertNotIn("문서 셋 main", st.stdout)
        chk = _run(["handover", "check"], self.tmp)                              # --set 없이 끝난 기본 셋을 쓰면 알린다
        self.assertIn("기본 문서 셋 «main» 은 비활성이다", chk.stderr)
        self.assertIn("활성 셋: second", chk.stderr)

    def test_handover_and_prompt_with_set(self):
        r = _run(["--set", "second", "handover", "new", "--phase", "Q1 C2", "--title", "둘째"], self.tmp)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("## Q1 C2. 둘째", Path(self.tmp, "docs2", "handover.md").read_text(encoding="utf-8"))
        cfg = self.cfg()
        self.assertNotIn("Q1 C2", Path(cfg.path(cfg.handover)).read_text(encoding="utf-8"))   # 기본 셋은 그대로
        chk = _run(["--set", "second", "handover", "check", "--phase", "Q1  C2"], self.tmp)
        self.assertEqual(chk.returncode, 1)                                     # 자리표시가 남았다
        self.assertIn("인수인계 항목 Q1 C2", chk.stdout)
        p = _run(["--set", "second", "prompt", "build", "Q1"], self.tmp)          # 문서 머리에 셋 이름이 없다 — 경고만
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("문서 셋 이름 «second» 이 없다", p.stderr)
        nohead = re.sub(r"```cld-head\n.*?```\n", "", Path(self.tmp, "docs2", "prompts.md").read_text(encoding="utf-8"), count=1, flags=re.S)
        Path(self.tmp, "docs2", "prompts.md").write_text(nohead, encoding="utf-8")
        p = _run(["--set", "second", "prompt", "build", "Q1"], self.tmp)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("문서 셋 second: 인수인계는 `cld.py --set second handover …`", p.stdout.split("\n")[1])
        self.assertNotIn("문서 셋", _run(["prompt", "build", "P1"], self.tmp).stdout.split("\n")[1])   # 기본 셋은 옛 머리

    def test_session_start_all_sets_and_cap(self):
        ctx = json.loads(_run(["hook", "session-start"], self.tmp, json.dumps({"cwd": self.tmp})).stdout)["hookSpecificOutput"]["additionalContext"]
        self.assertIn("다음: ① P1", ctx)
        self.assertIn("다음: ① Q1", ctx)
        many = "".join(self.SECOND.replace("second", f"s{i:03d}") for i in range(150))
        Path(self.cfgp).write_text(self.good + many, encoding="utf-8")
        ctx = json.loads(_run(["hook", "session-start"], self.tmp, json.dumps({"cwd": self.tmp})).stdout)["hookSpecificOutput"]["additionalContext"]
        self.assertLessEqual(len(ctx), hooks.CONTEXT_MAX)
        self.assertIn("잘렸다", ctx)
        self.assertIn("폐루프: 마스터 세션", ctx)                                 # 꼬리 안내는 남는다

    def test_stop_any_active_handover(self):
        ev = {"cwd": self.tmp, "stop_hook_active": False}
        self.assertEqual(_call_stop(ev, ["src/a.py", "docs2/handover.md"]), "")  # 둘째 셋의 인수인계를 고쳤다
        msg = json.loads(_call_stop(ev, ["src/a.py"]))["systemMessage"]
        self.assertIn("docs2/handover.md", msg)
        self.assertIn(self.cfg().handover, msg)
        Path(self.cfgp).write_text(self.good + self.SECOND + "active = false\n", encoding="utf-8")
        self.assertIn("systemMessage", _call_stop(ev, ["src/a.py", "docs2/handover.md"]))   # 비활성 셋의 인수인계는 세지 않는다
        dup = self.SECOND.replace("docs2/handover.md", self.cfg().handover)
        Path(self.cfgp).write_text(self.good + dup, encoding="utf-8")
        msg = json.loads(_call_stop(ev, ["src/a.py"]))["systemMessage"]
        self.assertEqual(msg.count(self.cfg().handover), 1)                       # 같은 인수인계는 한 번만 적는다
        Path(self.cfgp).write_text(self.good.replace(f'handover = "{self.cfg().handover}"', f'handover = "./{self.cfg().handover}"', 1),
                                   encoding="utf-8")
        self.assertEqual(_call_stop(ev, ["src/a.py", self.cfg().handover.lstrip("./")]), "")   # «./» 꼴도 저장소 기준 경로로 맞춘다

    def test_non_utf8_doc_stays_in_its_set(self):
        Path(self.tmp, "docs2", "handover.md").write_bytes("# 인수인계\n".encode("cp949"))
        r = _run(["status"], self.tmp)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("다음: ① P1", r.stdout)                                     # 다른 셋은 그대로 보인다
        self.assertIn("docs2/handover.md — UTF-8 이 아니다", r.stdout)
        ctx = json.loads(_run(["hook", "session-start"], self.tmp, json.dumps({"cwd": self.tmp})).stdout)["hookSpecificOutput"]["additionalContext"]
        self.assertIn("다음: ① P1", ctx)
        chk = _run(["--set", "second", "handover", "check"], self.tmp)
        self.assertEqual(chk.returncode, 2)
        self.assertIn("docs2", chk.stderr)                                        # 어느 파일인지 밝힌다

    def test_set_names_and_inheritance(self):
        bad = {"빈칸": self.SECOND.replace("[docsets.second]", '[docsets."a b"]'),
               "빈 이름": self.SECOND.replace("[docsets.second]", '[docsets.""]'),
               "앞 -": self.SECOND.replace("[docsets.second]", '[docsets."-x"]'),
               "|": self.SECOND.replace("[docsets.second]", '[docsets."a|b"]'),
               "[docs] 하위 표": self.SECOND.replace("[docsets.second]", "[docs.second]")}
        for what, add in bad.items():
            Path(self.cfgp).write_text(self.good + add, encoding="utf-8")
            with self.assertRaises(config.ConfigError, msg=what):
                self.cfg()
        Path(self.cfgp).write_text(self.good.replace("[docs]", '[docs]\nname = "main "', 1), encoding="utf-8")
        with self.assertRaises(config.ConfigError):
            self.cfg()
        Path(self.cfgp).write_text(self.good + self.SECOND.replace("[docsets.second]", '[docsets."오토캘리브-2.0"]'), encoding="utf-8")
        self.assertEqual(self.cfg().docset("오토캘리브-2.0").handover, "docs2/handover.md")   # 한글 · . · - 는 된다
        Path(self.cfgp).write_text(self.good + self.SECOND, encoding="utf-8")
        self.assertEqual(_run(["--set", "", "status"], self.tmp).returncode, 2)  # 빈 이름은 기본 셋이 아니다
        Path(self.tmp, "docs2", "plan.md").write_text(
            "# 둘째\n\n| 순번 | Phase | 무엇 | 단계 |\n|---|---|---|---|\n| ① | Q1 | 둘째 일 | 🟢 Q1 C2 완료 |\n| ② | Q2 | 셋째 | 대기 |\n",
            encoding="utf-8")
        Path(self.cfgp).write_text(self.good.replace("[plan]\n", "[plan]\ndone_regex = '완료'\n", 1) + self.SECOND + 'state_column = "단계"\n',
                                   encoding="utf-8")
        cfg = self.cfg()
        self.assertEqual(status.collect(cfg.using(cfg.docset("second"))).next_phase.phase, "Q2")   # [plan] done_regex 를 물려받는다
        Path(self.cfgp).write_text(self.good.replace("[plan]\n", "[plan]\ndone_regex = '완료'\n", 1) + self.SECOND +
                                   "state_column = \"단계\"\ndone_regex = '^끝'\n", encoding="utf-8")
        cfg = self.cfg()
        self.assertEqual(status.collect(cfg.using(cfg.docset("second"))).next_phase.phase, "Q1")   # 셋이 덮어쓴다
        self.assertEqual(cfg.docset().done_regex, "완료")


class TestExternalDocs(unittest.TestCase):
    """S2: 저장소 밖 문서 경로(절대 경로) — status · handover · prompt build · Stop 훅."""

    def setUp(self) -> None:
        self.repo = tempfile.mkdtemp(prefix="cld_ext_repo_")
        self.notes = tempfile.mkdtemp(prefix="cld_ext_notes_")
        initcmd.run(self.repo, "Ext", slug="ext", date="2026-12-07")
        cfg = config.load(self.repo)
        for key in ("master_plan", "session_prompts", "handover"):
            rel = getattr(cfg, key)
            shutil.move(cfg.path(rel), os.path.join(self.notes, os.path.basename(rel)))
        cfgp = os.path.join(self.repo, ".cld", "config.toml")
        text = Path(cfgp).read_text(encoding="utf-8")
        for key in ("master_plan", "session_prompts", "handover"):
            rel = getattr(cfg, key)
            text = text.replace(f'"{rel}"', '"' + os.path.join(self.notes, os.path.basename(rel)).replace("\\", "/") + '"', 1)
        Path(cfgp).write_text(text, encoding="utf-8")
        self.handover = os.path.join(self.notes, os.path.basename(cfg.handover))

    def tearDown(self) -> None:
        shutil.rmtree(self.repo, ignore_errors=True)
        shutil.rmtree(self.notes, ignore_errors=True)

    def test_commands(self):
        st = _run(["status"], self.repo)
        self.assertEqual(st.returncode, 0, st.stderr)
        self.assertIn("다음: ① P1", st.stdout)
        self.assertNotIn("읽지 못했다", st.stdout)
        self.assertEqual(_run(["handover", "new", "--phase", "P1", "--title", "밖"], self.repo).returncode, 0)
        self.assertIn("## P1. 밖", Path(self.handover).read_text(encoding="utf-8"))
        self.assertEqual(_run(["handover", "check"], self.repo).returncode, 1)  # 자리표시가 남았다 — 읽기는 됐다
        p = _run(["prompt", "build", "P1"], self.repo)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertTrue(p.stdout.startswith("🟢"))

    def test_stop_uses_mtime(self):
        os.makedirs(os.path.join(self.repo, "src"))
        code = os.path.join(self.repo, "src", "a.py")
        Path(code).write_text("x = 1\n", encoding="utf-8")
        ev = {"cwd": self.repo, "stop_hook_active": False}
        os.utime(code, (1_000_000, 1_000_000))
        os.utime(self.handover, (2_000_000, 2_000_000))
        self.assertEqual(_call_stop(ev, ["src/a.py"]), "")                      # 코드보다 뒤에 고쳤다
        os.utime(self.handover, (500_000, 500_000))
        self.assertIn("systemMessage", _call_stop(ev, ["src/a.py"]))            # 코드보다 앞 — 그대로다
        self.assertIn("systemMessage", _call_stop(ev, ["src/gone.py"]))         # 코드 mtime 을 못 읽으면 알린다
        later = os.path.join(self.repo, "src", "b.py")
        Path(later).write_text("y = 2\n", encoding="utf-8")
        os.utime(later, (3_000_000, 3_000_000))
        os.utime(self.handover, (2_000_000, 2_000_000))
        self.assertEqual(_call_stop(ev, ["src/a.py", "src/b.py"]), "")         # 가장 이른 코드 mtime 보다 뒤면 고쳤다

    @unittest.skipUnless(shutil.which("git"), "git 이 없다")
    def test_changed_reads_rename_target(self):
        git = ["git", "-C", self.repo, "-c", "user.name=t", "-c", "user.email=t@invalid", "-c", "commit.gpgsign=false",
               "-c", "core.autocrlf=false", "-c", "core.safecrlf=false"]
        os.makedirs(os.path.join(self.repo, "src"))
        Path(self.repo, "src", "a.py").write_text("x = 1\n", encoding="utf-8")
        subprocess.run(["git", "init", "-q", self.repo], check=True, timeout=60)
        subprocess.run(git + ["add", "-A"], check=True, timeout=60)
        subprocess.run(git + ["commit", "-q", "-m", "base"], check=True, timeout=60)
        subprocess.run(git + ["mv", "src/a.py", "src/b.py"], check=True, timeout=60)
        self.assertEqual(hooks._changed(config.load(self.repo)), ["src/b.py"])     # «옛 -> 새» 에서 새 경로


class TestCommitStepId(InitedRepo):
    """S2: 커밋 단계 id(`## P4 C2.`) · 못 읽는 머리 경고."""

    def test_section_ids(self):
        doc = "## P4 C2. 둘\n## P5 C1b. 셋\n## P4  C3. 넷\n## P4 Cx. 못 읽음\n## 7-4. 옛\n## 7E C4. 다섯\n"
        self.assertEqual([s.id for s in mdtext.sections(doc)], ["P4 C2", "P5 C1b", "P4 C3", "", "7-4", "7E C4"])
        self.assertEqual(mdtext.find_section(doc, "P4   C2").title, "둘")

    def test_handover_new_check_and_unread(self):
        cfg = self.cfg()
        text = Path(cfg.path(cfg.handover)).read_text(encoding="utf-8")
        new = handover.new_entry(text, "P4  C2", "커밋 단계", "2026-12-07")
        self.assertIn("## P4 C2. 커밋 단계", new)
        with self.assertRaises(handover.HandoverError):
            handover.new_entry(new, "P4 C2", "또", "2026-12-07")                 # 같은 커밋 단계는 그 항목을 고친다
        for bad in ("P4.1", "P4 X2", "", "P4 C"):
            with self.assertRaises(handover.HandoverError, msg=bad):
                handover.new_entry(text, bad, "t", "2026-12-07")
        filled = handover.PLACEHOLDER_RE.sub("없음", new)
        self.assertTrue(handover.check(filled, "P4 C2").ok)
        self.assertEqual(handover.check(filled).warnings, ())                  # 틀의 «## 변경 이력» 은 못 읽는 머리가 아니다
        odd = filled.replace(handover.MARKER, handover.MARKER + "\n\n## P4 Cx. 꼴이 틀린 머리\n", 1)
        self.assertEqual(handover.unread_heads(odd), ["P4 Cx. 꼴이 틀린 머리"])
        self.assertTrue(any("못 읽는 머리 1개" in w for w in handover.check(odd, "P4 C2").warnings))
        Path(cfg.path(cfg.handover)).write_text(odd, encoding="utf-8")
        self.assertTrue(any("못 읽는 머리 1개" in n for n in status.collect(cfg).notes))

    def test_prompt_and_status_full_id_then_token(self):
        cfg = self.cfg()
        sp = cfg.path(cfg.session_prompts)
        plan = cfg.path(cfg.master_plan)
        Path(plan).write_text(Path(plan).read_text(encoding="utf-8").replace("| P1 |", "| P1 C2 |", 1), encoding="utf-8")
        st = status.collect(self.cfg())
        self.assertEqual(st.next_phase.phase, "P1 C2")
        self.assertTrue(st.prompt_section)                                       # `## P1 C2.` 이 없으면 첫 토큰 `## P1.` 로 찾는다
        Path(sp).write_text(Path(sp).read_text(encoding="utf-8") +
                            "\n## P1 C2. 커밋 단계\n\n권고 모드: 🟢\n\n```cld-body\nP1 C2 본문\n```\n", encoding="utf-8")
        b = prompt.build(Path(sp).read_text(encoding="utf-8"), "P1  C2", "Demo")
        self.assertIn("P1 C2 본문", b.text)
        self.assertTrue(status.collect(self.cfg()).prompt_section)

    def test_prompt_section_warnings(self):
        cfg = self.cfg()
        sp, plan = cfg.path(cfg.session_prompts), cfg.path(cfg.master_plan)
        good_plan = Path(plan).read_text(encoding="utf-8")
        Path(plan).write_text(good_plan.replace("| P1 |", "| P5 (재) |", 1), encoding="utf-8")
        out = status.render(self.cfg(), status.collect(self.cfg()))
        self.assertIn("`## P5. …` 절", out)                                       # 하네스가 읽을 수 있는 머리를 제안한다
        Path(plan).write_text(good_plan.replace("| P1 |", "| P5.1 |", 1), encoding="utf-8")
        out = status.render(self.cfg(), status.collect(self.cfg()))
        self.assertIn("하네스가 읽는 id 꼴", out)                                 # 첫 토큰도 못 읽으면 읽지 못할 머리를 권하지 않는다
        self.assertNotIn("`## P5.1. …`", out)
        Path(plan).write_text(good_plan, encoding="utf-8")
        # S9(0.4.0): 틀의 A1 예시 절을 뗀다 — 이 시험은 P1 이 마지막 울타리 절이어야 닫히지 않은 울타리를 만든다(사용자 승인 2026-12-11)
        good_sp = re.sub(r"\n## A1\. .*?(?=\n## 변경 이력)", "\n", Path(sp).read_text(encoding="utf-8"), count=1, flags=re.S)
        self.assertNotIn("```cld-body", good_sp.split("\n## P1.", 1)[1].split("```cld-body", 1)[1])   # P1 뒤에 다른 울타리 절이 없다
        Path(sp).write_text(good_sp.replace("\n## 변경 이력", "\n```text\n닫지 않은 울타리\n\n## 변경 이력", 1), encoding="utf-8")
        st = status.collect(self.cfg())
        self.assertIsNone(st.prompt_section)                                      # 절이 없다고 오진하지 않는다
        self.assertTrue(any("닫히지 않은 울타리" in n for n in st.notes), st.notes)
        Path(plan).write_text(good_plan.replace("| P1 |", "| P2 |", 1), encoding="utf-8")    # 앞 절(P1)의 울타리가 P2 머리를 삼킨다
        Path(sp).write_text(good_sp.replace("\n## 변경 이력", "\n```text\n닫지 않은 울타리\n\n## P2. 둘\n\n권고 모드: 🟢\n\n"
                                            "```cld-body\nP2 본문\n```\n\n## 변경 이력", 1), encoding="utf-8")
        st = status.collect(self.cfg())
        self.assertIsNone(st.prompt_section)
        self.assertTrue(any("머리가 울타리 안에 있다" in n for n in st.notes), st.notes)


class TestDoneRegex(InitedRepo):
    """S2: [plan] done_regex · «완료» 가 있는데 세지 않은 행의 ℹ."""

    def test_default_and_override(self):
        cfg = self.cfg()
        plan = cfg.path(cfg.master_plan)
        Path(plan).write_text("# 계획\n\n| 순번 | Phase | 무엇 | 상태 |\n|---|---|---|---|\n"
                              "| ① | 7-4 | 빌드 | 🟢 **7-4 C4 완료(abc)** |\n| ② | 8 | 정리 | 대기 |\n"
                              "| ③ | 9 | 남은 일 | 미완료 · abandoned |\n| ④ | 10 | 붙여 씀 | 구현완료(def) |\n", encoding="utf-8")
        st = status.collect(self.cfg())
        self.assertEqual([r.done for r in st.rows], [False, False, False, False])
        self.assertTrue(any("«완료» 가 있는데" in i and "Phase 2개: 7-4 · 10 —" in i for i in st.infos), st.infos)   # «미완료» 만 세지 않는다
        cfgp = os.path.join(self.tmp, ".cld", "config.toml")
        good = Path(cfgp).read_text(encoding="utf-8")
        Path(cfgp).write_text(good.replace("[plan]\n", "[plan]\ndone_regex = '완료'\n", 1), encoding="utf-8")
        st = status.collect(self.cfg())
        self.assertEqual([r.done for r in st.rows], [True, False, True, True])  # '완료' 는 칸 어디든 — «미완료» 에도 맞는다
        self.assertEqual(st.next_phase.phase, "8")
        self.assertFalse(any("«완료» 가 있는데" in i for i in st.infos))
        Path(cfgp).write_text(good.replace("[plan]\n", "[plan]\ndone_regex = '(?<!미)완료'\n", 1), encoding="utf-8")
        self.assertEqual([r.done for r in status.collect(self.cfg()).rows], [True, False, False, True])   # 설정 틀의 예시는 «미완료» 만 뺀다
        Path(cfgp).write_text(good.replace("[plan]\n", "[plan]\ndone_regex = '(완료'\n", 1), encoding="utf-8")
        r = _run(["status"], self.tmp)
        self.assertEqual(r.returncode, 2)
        self.assertIn("done_regex", r.stderr)


class TestNumericPhaseInPrompts(InitedRepo):
    """T-03: Phase id `0` · `1` 이 세션 프롬프트 틀의 `## 0.` · `## 1.` 절과 부딪치지 않는다(Phase 절 = cld-body 를 가진 절)."""

    def test_build_and_status(self):
        cfg = self.cfg()
        sp = cfg.path(cfg.session_prompts)
        plan = cfg.path(cfg.master_plan)
        Path(plan).write_text(Path(plan).read_text(encoding="utf-8").replace("| P1 |", "| 1 |", 1), encoding="utf-8")
        self.assertFalse(status.collect(self.cfg()).prompt_section)            # 틀의 «## 1. 공통 블록» 은 Phase 1 이 아니다
        doc = Path(sp).read_text(encoding="utf-8")
        for pid in ("0", "1"):
            doc += f"\n## {pid}. 숫자 Phase\n\n권고 모드: 🟢\n\n```cld-body\n{pid} 본문\n```\n"
        Path(sp).write_text(doc, encoding="utf-8")
        for pid in ("0", "1"):
            self.assertIn(f"{pid} 본문", prompt.build(doc, pid, "Demo").text)
        self.assertTrue(status.collect(self.cfg()).prompt_section)


class TestConfigStrict(InitedRepo):
    """T-06 · T-02: git_write 는 참 · 거짓만 · 설정 틀의 extra_deny 예시가 실제로 막는다."""

    def test_git_write_must_be_bool(self):
        cfgp = os.path.join(self.tmp, ".cld", "config.toml")
        good = Path(cfgp).read_text(encoding="utf-8")
        for v in ('""', "[]", "0", '"false"'):
            Path(cfgp).write_text(good.replace("git_write = true", f"git_write = {v}", 1), encoding="utf-8")
            r = _run(["status"], self.tmp)
            self.assertEqual(r.returncode, 2, v)
            self.assertIn("guard.git_write", r.stderr, v)
            ev = {"cwd": self.tmp, "tool_name": "Bash", "tool_input": {"command": "git commit -m x"}}
            out = json.loads(_run(["hook", "pre-bash"], self.tmp, json.dumps(ev)).stdout)["hookSpecificOutput"]
            self.assertEqual(out["permissionDecision"], "deny", v)
            self.assertIn("설정 오류", out["permissionDecisionReason"], v)
        Path(cfgp).write_text(good.replace("git_write = true", "git_write = false", 1), encoding="utf-8")
        self.assertFalse(self.cfg().guard_git)                                   # 진짜 거짓은 그대로 끈다

    def test_template_extra_deny_example_blocks(self):
        tmpl = Path(ROOT, "templates", "config.toml").read_text(encoding="utf-8")
        example = re.search(r"^extra_deny = \[\].*예: ('[^']+')", tmpl, re.M).group(1)
        cfgp = os.path.join(self.tmp, ".cld", "config.toml")
        good = Path(cfgp).read_text(encoding="utf-8")
        Path(cfgp).write_text(good.replace("extra_deny = []", f"extra_deny = [{example}]", 1), encoding="utf-8")
        ev = {"cwd": self.tmp, "tool_name": "Bash", "tool_input": {"command": "pip install x"}}
        out = json.loads(_run(["hook", "pre-bash"], self.tmp, json.dumps(ev)).stdout)["hookSpecificOutput"]
        self.assertIn("guard.extra_deny", out["permissionDecisionReason"])
        self.assertNotIn("설정 오류", out["permissionDecisionReason"])

    def test_rules_have_no_doc_paths(self):
        cfg = self.cfg()
        for f in os.listdir(os.path.join(self.tmp, ".claude", "rules")):
            text = Path(self.tmp, ".claude", "rules", f).read_text(encoding="utf-8")
            for p in (cfg.master_plan, cfg.session_prompts, cfg.handover):
                self.assertNotIn(p, text, f)


class TestCopies(unittest.TestCase):
    """S2: 복사 설치 갱신(T-01 · T-07) · doctor · init --upgrade-copies."""

    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp(prefix="cld_copies_")

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def settings(self) -> dict:
        return json.loads(Path(self.tmp, ".claude", "settings.json").read_text(encoding="utf-8"))

    def test_foreign_hook_in_same_group_keeps_matcher(self):
        os.makedirs(os.path.join(self.tmp, ".claude"))
        cmd = "python \"$CLAUDE_PROJECT_DIR/.cld/harness/cld.py\" hook "
        old = {"hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": cmd + "pre-bash"},
                                                                    {"type": "command", "command": "other-tool"}]}]}}
        Path(self.tmp, ".claude", "settings.json").write_text(json.dumps(old), encoding="utf-8")
        r = _install(self.tmp)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("새 묶음으로 뗌", r.stdout)
        pre = self.settings()["hooks"]["PreToolUse"]
        new = cmd.replace("$CLAUDE_PROJECT_DIR", "${CLAUDE_PROJECT_DIR}")     # V2 🔴: 옛 맨 꼴 명령은 중괄호 꼴로 고친다
        self.assertEqual([(e["matcher"], [h["command"] for h in e["hooks"]]) for e in pre],
                         [("Bash", ["other-tool"]), (PRE_MATCHER, [new + "pre-bash" + GUARD_TAIL])])   # 남의 훅은 넓어지지 않는다
        r2 = _install(self.tmp)
        self.assertIn("훅 이미 있음", r2.stdout)
        self.assertEqual(len(self.settings()["hooks"]["PreToolUse"]), 2)

    def test_reinstall_upgrades_older_harness_only(self):
        from cldlib import __version__, copies
        self.assertEqual(_install(self.tmp).returncode, 0)
        init_py = Path(self.tmp, ".cld", "harness", "cldlib", "__init__.py")
        init_py.write_text(init_py.read_text(encoding="utf-8").replace(f'"{__version__}"', '"0.2.0"'), encoding="utf-8")
        skill = Path(self.tmp, ".claude", "skills", "cld-verify", "SKILL.md")
        skill.write_text(skill.read_text(encoding="utf-8") + "손으로 더한 절\n", encoding="utf-8")
        r = _install(self.tmp)
        self.assertIn(f"갱신(0.2.0 → {__version__})", r.stdout)
        self.assertEqual(copies.harness_version(os.path.join(self.tmp, ".cld", "harness")), __version__)
        self.assertIn("원본과 다른 사본 1개", r.stdout)
        self.assertIn("손으로 더한 절", skill.read_text(encoding="utf-8"))       # 스킬 사본은 덮지 않는다
        init_py.write_text(init_py.read_text(encoding="utf-8").replace(f'"{__version__}"', '"9.9.9"'), encoding="utf-8")
        r = _install(self.tmp)
        self.assertIn("⚠ 건너뜀(사본 9.9.9", r.stdout)
        self.assertEqual(copies.harness_version(os.path.join(self.tmp, ".cld", "harness")), "9.9.9")   # 내리지 않는다

    def test_doctor(self):
        self.assertEqual(_install(self.tmp).returncode, 0)
        r = _run(["doctor"], self.tmp)
        self.assertEqual(r.returncode, 0, r.stderr)
        for row in ("| 하네스 판 | ✓", "| 복사본 | ✓", "| 규칙 | ✓", "| 훅 | ✓", "| 문서 셋 main(기본) | ✓", "| Python | ✓"):
            self.assertIn(row, r.stdout)
        self.assertIn("Bash\\|PowerShell", r.stdout)                                # 표 칸의 | 를 이스케이프한다
        skill = Path(self.tmp, ".claude", "skills", "cld-verify", "SKILL.md")
        lf = skill.read_bytes().replace(b"\r\n", b"\n")
        for data in (lf, lf.replace(b"\n", b"\r\n")):                               # 줄 끝 차이는 무시한다
            skill.write_bytes(data)
            self.assertIn("| 복사본 | ✓", _run(["doctor"], self.tmp).stdout)
        skill.write_text(skill.read_text(encoding="utf-8") + "더한 줄\n", encoding="utf-8")
        s = self.settings()
        s["hooks"]["PreToolUse"][0]["matcher"] = "Bash"
        Path(self.tmp, ".claude", "settings.json").write_text(json.dumps(s), encoding="utf-8")
        before = Path(self.tmp, ".claude", "settings.json").read_bytes()
        r = _run(["doctor"], self.tmp)
        self.assertEqual(r.returncode, 0)
        self.assertIn("| 복사본 | ⚠", r.stdout)
        self.assertIn("다름(줄 +1) .claude/skills/cld-verify/SKILL.md", r.stdout)
        self.assertIn("| 훅 | ⚠", r.stdout)
        self.assertIn("PowerShell 가 없다", r.stdout)
        self.assertEqual(Path(self.tmp, ".claude", "settings.json").read_bytes(), before)   # 읽기만 한다
        copy = subprocess.run([sys.executable, os.path.join(self.tmp, ".cld", "harness", "cld.py"), "doctor"], cwd=self.tmp,
                              capture_output=True, text=True, encoding="utf-8", timeout=120, env=dict(os.environ, PYTHONIOENCODING="utf-8"))
        self.assertEqual(copy.returncode, 0, copy.stderr)
        self.assertIn("원본 없음", copy.stdout)                                  # 사본으로 돌면 원본과 대 볼 수 없다

    def test_upgrade_copies(self):
        self.assertEqual(_install(self.tmp).returncode, 0)
        skill = Path(self.tmp, ".claude", "skills", "cld-verify", "SKILL.md")
        orig = skill.read_text(encoding="utf-8")
        skill.write_text(orig + "옛 줄\n", encoding="utf-8")
        rule = Path(self.tmp, ".claude", "rules", "cld-process.md")
        rule_orig = rule.read_text(encoding="utf-8")
        rule.write_text(rule_orig + "손으로 고친 규칙\n", encoding="utf-8")
        s = self.settings()
        s["hooks"]["PreToolUse"][0]["matcher"] = "Bash"
        Path(self.tmp, ".claude", "settings.json").write_text(json.dumps(s), encoding="utf-8")
        r = _run(["init", "--target", self.tmp, "--upgrade-copies"], self.tmp)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(skill.read_text(encoding="utf-8"), orig)
        self.assertIn("옛 줄", Path(str(skill) + ".cldbak").read_text(encoding="utf-8"))
        self.assertIn("손으로 고친 규칙", rule.read_text(encoding="utf-8"))      # 규칙은 --force-rules 일 때만
        self.assertIn("--force-rules", r.stdout)
        self.assertEqual(self.settings()["hooks"]["PreToolUse"][0]["matcher"], PRE_MATCHER)
        r = _run(["init", "--target", self.tmp, "--upgrade-copies", "--force-rules"], self.tmp)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(rule.read_text(encoding="utf-8"), rule_orig)
        self.assertEqual(_run(["init", "--target", self.tmp, "--force-rules"], self.tmp).returncode, 2)
        skill.write_text(orig + "둘째 손 수정\n", encoding="utf-8")                 # 다음 갱신이 앞 백업을 덮지 않는다
        r = _run(["init", "--target", self.tmp, "--upgrade-copies"], self.tmp)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("백업 SKILL.md.cldbak.2", r.stdout)                         # 출력은 실제 백업 이름을 보인다
        self.assertIn("옛 줄", Path(str(skill) + ".cldbak").read_text(encoding="utf-8"))
        self.assertIn("둘째 손 수정", Path(str(skill) + ".cldbak.2").read_text(encoding="utf-8"))

    def test_unreadable_settings_stops_before_any_change(self):
        from cldlib import __version__, copies
        self.assertEqual(_install(self.tmp).returncode, 0)
        skill = Path(self.tmp, ".claude", "skills", "cld-verify", "SKILL.md")
        skill.write_text(skill.read_text(encoding="utf-8") + "손 수정\n", encoding="utf-8")
        before = skill.read_bytes()
        init_py = Path(self.tmp, ".cld", "harness", "cldlib", "__init__.py")
        init_py.write_text(init_py.read_text(encoding="utf-8").replace(f'"{__version__}"', '"0.2.0"'), encoding="utf-8")
        Path(self.tmp, ".claude", "settings.json").write_text("{ 깨진 json", encoding="utf-8")
        r = _run(["init", "--target", self.tmp, "--upgrade-copies", "--upgrade-harness"], self.tmp)
        self.assertEqual(r.returncode, 2)
        self.assertIn("settings.json", r.stderr)
        self.assertEqual(skill.read_bytes(), before)                              # 사본도
        self.assertFalse(os.path.exists(str(skill) + ".cldbak"))
        self.assertEqual(copies.harness_version(os.path.join(self.tmp, ".cld", "harness")), "0.2.0")   # 하네스도 그대로다

    def test_upgrade_refuses_downgrade_and_dry_run_writes_nothing(self):
        from cldlib import __version__
        self.assertEqual(_install(self.tmp).returncode, 0)
        skill = Path(self.tmp, ".claude", "skills", "cld-verify", "SKILL.md")
        skill.write_text(skill.read_text(encoding="utf-8") + "손 수정\n", encoding="utf-8")
        before = skill.read_bytes()
        r = _run(["init", "--target", self.tmp, "--upgrade-copies", "--dry-run"], self.tmp)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("바꿈", r.stdout)
        self.assertEqual(skill.read_bytes(), before)                              # dry-run 은 쓰지 않는다
        self.assertFalse(os.path.exists(str(skill) + ".cldbak"))
        init_py = Path(self.tmp, ".cld", "harness", "cldlib", "__init__.py")
        init_py.write_text(init_py.read_text(encoding="utf-8").replace(f'"{__version__}"', '"9.9.9"'), encoding="utf-8")
        for flags in (["--upgrade-copies"], ["--upgrade-harness"], ["--upgrade-copies", "--upgrade-harness"]):
            r = _run(["init", "--target", self.tmp, *flags], self.tmp)
            self.assertEqual(r.returncode, 2, flags)
            self.assertIn("낮추지 않는다", r.stderr)
        self.assertEqual(skill.read_bytes(), before)
        self.assertIn('"9.9.9"', init_py.read_text(encoding="utf-8"))
        r = _run(["doctor"], self.tmp)
        self.assertIn("이 도구가 사본보다 낡았다", r.stdout)                        # 낡은 도구는 갱신을 권하지 않는다
        self.assertNotIn("--upgrade-copies`", r.stdout.split("복사본 |", 1)[1].split("\n", 1)[0])

    def test_reinstall_on_adopted_repo_lays_nothing_new(self):
        os.makedirs(os.path.join(self.tmp, "notes"))
        for f in ("plan.md", "prompts.md"):
            Path(self.tmp, "notes", f).write_text("# x\n", encoding="utf-8")
        Path(self.tmp, "notes", "handover.md").write_text("# h\n\n" + handover.MARKER + "\n", encoding="utf-8")
        adopt = ["--adopt", "--master-plan", "notes/plan.md", "--session-prompts", "notes/prompts.md", "--handover", "notes/handover.md",
                 "--rules", "process,verification", "--cursor"]
        self.assertEqual(_install(self.tmp, *adopt).returncode, 0)
        before = sorted(os.path.relpath(os.path.join(b, f), self.tmp) for b, _d, fs in os.walk(self.tmp) for f in fs)
        r = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "install.py"), "--target", self.tmp, "--name", "X",
                            "--date", "2026-12-31", "--cursor"], capture_output=True, text=True, encoding="utf-8", timeout=120,
                           env=dict(os.environ, PYTHONIOENCODING="utf-8"))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("설정이 있다", r.stdout)
        after = sorted(os.path.relpath(os.path.join(b, f), self.tmp) for b, _d, fs in os.walk(self.tmp) for f in fs)
        self.assertEqual(after, before)                                           # 병렬 문서 · 고르지 않은 규칙이 생기지 않는다

    def test_hook_state_semantics(self):
        from cldlib import copies
        os.makedirs(os.path.join(self.tmp, ".claude"))
        # V2 🔴: 다 갖춘 cld 훅은 지금 설치가 쓰는 중괄호 꼴이다(맨 꼴이면 merge_hooks 가 고쳐 «이미 있음» 이 아니다 · 단언은 그대로)
        cmd = "python \"${CLAUDE_PROJECT_DIR}/.cld/harness/cld.py\" hook "

        def state(pre: object, start: object = "startup|resume|clear|compact|fork", extra: dict = None) -> tuple[bool, str]:
            ev = {"PreToolUse": [{"hooks": [{"type": "command", "command": cmd + "pre-bash" + GUARD_TAIL}]}],
                  "SessionStart": [{"matcher": start, "hooks": [{"type": "command", "command": cmd + "session-start"}]}],
                  "Stop": [{"hooks": [{"type": "command", "command": cmd + "stop"}]}],
                  # 0.3.0: 다 갖춘 cld 훅에 PreCompact 가 든다(사용자 승인 2026-12-07 — 없으면 merge_hooks 가 더해 «이미 있음» 이 아니다)
                  "PreCompact": [{"hooks": [{"type": "command", "command": cmd + "pre-compact"}]}]}
            if pre is not None:
                ev["PreToolUse"][0]["matcher"] = pre
            Path(self.tmp, ".claude", "settings.json").write_text(json.dumps({"hooks": ev, **(extra or {})}), encoding="utf-8")
            return copies.hook_state(self.tmp)

        # T-47: 낱말 목록은 «|» · «,» 로 나누고 앞뒤 공백을 뗀다. 옛 이름 Task 는 Agent 에 맞는다(Claude Code 2.1.233 매처 해석)
        for ok_matcher in (None, "", "*", PRE_MATCHER, "Bash|Power.*|EnterWorktree|Agent", "^Bash$|Power|Worktree|Agent",
                           "Bash, PowerShell, EnterWorktree, Task", "Bash|PowerShell|EnterWorktree|Ta.k"):
            self.assertTrue(state(ok_matcher)[0], ok_matcher)                     # 모든 도구 · 정규식(부분 일치)도 PowerShell 에 맞는다
        for old_matcher in ("Bash", "Bash|PowerShell"):                           # 0.4.0 까지의 matcher — 갱신이 고친다
            old = state(old_matcher)
            self.assertFalse(old[0], old_matcher)
            self.assertIn("--upgrade-copies", old[1])
            self.assertNotIn("손으로", old[1])                                     # 손 고침 안내가 아니라 갱신 안내다
        self.assertIn("EnterWorktree 가 없다(Agent 도)", state("Bash|PowerShell")[1])
        # S10 검토: Bash · startup 도 있어야 한다 · Claude Code 는 JavaScript RegExp 로 본다(Python 에만 있는 구문은 맞는다고 단정하지 않는다)
        self.assertIn("Bash 가 없다", state("PowerShell|EnterWorktree|Agent")[1])
        self.assertIn("startup 가 없다", state(PRE_MATCHER, start="fork")[1])
        for py_only in ("(?i)bash|powershell|enterworktree|agent", "\\ABash\\Z|PowerShell|EnterWorktree|Agent",
                        "(?P<x>Bash|PowerShell|EnterWorktree|Agent)", "(?>Bash|PowerShell|EnterWorktree|Agent)",
                        "Bash|Power.*+|EnterWorktree|Agent", "Bash{,3}|PowerShell|EnterWorktree|Agent",
                        "(?#c)Bash|PowerShell|EnterWorktree|Agent"):
            self.assertFalse(copies._matcher_covers(py_only, "Bash"), py_only)
        self.assertTrue(copies._matcher_covers("Bash|PowerShell|EnterWorktree|(?<x>Agent)", "Agent"))   # JavaScript 이름 묶음
        # S10 재검토: 클래스 안 (?< 는 묶음이 아니다(바꾸면 클래스에 P 가 든다) · \U \a · [] [^] 는 JavaScript 와 뜻이 다르다 ·
        # 목록 matcher 는 Claude Code 가 설정 오류로 버린다. 모두 doctor 가 ✓ 를 내던 꼴이다
        for m, w in (("[(?<x]owerShell", "PowerShell"), ("Bash|[(?<x]owerShell|EnterWorktree|Agent", "PowerShell"),
                     ("Power\\U00000053hell", "PowerShell"), ("[\\U00000041]gent", "Agent"), ("^B[^\\a]sh", "Bash"),
                     ("[]P]owerShell", "PowerShell"), ("[^]x]owerShell", "PowerShell"),
                     (["Bash", "PowerShell", "EnterWorktree", "Agent"], "Bash")):
            self.assertFalse(copies._matcher_covers(m, w), m)
        self.assertTrue(copies._matcher_covers("Bash|[(?<x]|PowerShell", "PowerShell"))
        with open(os.path.join(ROOT, "hooks", "hooks.json"), encoding="utf-8") as f:
            self.assertEqual(set(copies.PLUGIN_EVENTS), set(json.load(f)["hooks"]))     # hook_state 가 갱신이 고치는 사건을 가른다
        self.assertTrue(state(PRE_MATCHER)[0])                                    # T-18 · T-33: 꼬리 없는 PreToolUse 명령은 옛 꼴이다
        s = json.loads(Path(self.tmp, ".claude", "settings.json").read_text(encoding="utf-8"))
        s["hooks"]["PreToolUse"][0]["hooks"][0]["command"] = cmd + "pre-bash"
        Path(self.tmp, ".claude", "settings.json").write_text(json.dumps(s), encoding="utf-8")
        tail = copies.hook_state(self.tmp)
        self.assertFalse(tail[0])
        self.assertIn("PreToolUse 꼬리(exit $LASTEXITCODE) 없음", tail[1])
        self.assertNotIn("PreToolUse PreToolUse", tail[1])                        # 사건 이름을 두 번 쓰지 않는다(S10 검토)
        self.assertIn("--upgrade-copies", tail[1])
        self.assertIn("꼬리", copies.merge_hooks(os.path.join(self.tmp, ".claude", "settings.json"), False))
        self.assertTrue(copies.hook_state(self.tmp)[0])                           # 꼬리만 빠진 꼴도 갱신이 파일에 쓴다
        # 0.4.0 이 깐 꼴(Bash|PowerShell · 꼬리 없음 · 사건 넷)을 갱신하면 matcher 와 꼬리가 함께 고쳐진다
        state("Bash|PowerShell")
        s = json.loads(Path(self.tmp, ".claude", "settings.json").read_text(encoding="utf-8"))
        s["hooks"]["PreToolUse"][0]["hooks"][0]["command"] = cmd + "pre-bash"
        Path(self.tmp, ".claude", "settings.json").write_text(json.dumps(s), encoding="utf-8")
        copies.merge_hooks(os.path.join(self.tmp, ".claude", "settings.json"), False)
        pre = json.loads(Path(self.tmp, ".claude", "settings.json").read_text(encoding="utf-8"))["hooks"]["PreToolUse"]
        self.assertEqual([(e["matcher"], [h["command"] for h in e["hooks"]]) for e in pre], [(PRE_MATCHER, [cmd + "pre-bash" + GUARD_TAIL])])
        self.assertTrue(copies.hook_state(self.tmp)[0])
        state(PRE_MATCHER)                                                        # T-33: matcher 를 다 갖추고 명령만 맨 꼴이면 ✗ 다
        s = json.loads(Path(self.tmp, ".claude", "settings.json").read_text(encoding="utf-8"))
        s["hooks"]["Stop"][0]["hooks"][0]["command"] = cmd.replace("${CLAUDE_PROJECT_DIR}", "$CLAUDE_PROJECT_DIR") + "stop"
        Path(self.tmp, ".claude", "settings.json").write_text(json.dumps(s), encoding="utf-8")
        bare = copies.hook_state(self.tmp)
        self.assertFalse(bare[0])                                                 # 0.4.0 까지는 ✓ 였다(V2 RF-1)
        self.assertIn("Stop 맨 꼴 경로($CLAUDE_PROJECT_DIR)", bare[1])
        self.assertIn("--upgrade-copies", bare[1])
        hand = state("Bash|Edit")
        self.assertFalse(hand[0])
        self.assertIn("손으로 고친다", hand[1])                                   # 사용자 matcher 는 갱신이 고치지 않는다
        # S10 재검토: 안내는 문제마다 붙는다 — 사용자 matcher 와 옛 SessionStart matcher 가 섞이면 갱신 명령과 손 고침을 함께 낸다
        mixed = state("Bash|Write", start="startup|resume|clear|compact")
        self.assertIn("Agent 도)(손으로)", mixed[1])
        self.assertIn("fork 가 없다 — ", mixed[1])                               # 옛 matcher 는 갱신이 고친다(손 표시 없음)
        self.assertIn("`cld.py init --target <저장소> --upgrade-copies`", mixed[1])
        state(PRE_MATCHER)                                                        # hooks.json 에 없는 사건의 옛 꼴은 갱신이 고치지 않는다
        s = json.loads(Path(self.tmp, ".claude", "settings.json").read_text(encoding="utf-8"))
        s["hooks"]["UserPromptSubmit"] = [{"hooks": [{"type": "command",
                                                      "command": cmd.replace("${CLAUDE_PROJECT_DIR}", "$CLAUDE_PROJECT_DIR") + "x"}]}]
        Path(self.tmp, ".claude", "settings.json").write_text(json.dumps(s), encoding="utf-8")
        other = copies.hook_state(self.tmp)
        self.assertIn("UserPromptSubmit 맨 꼴 경로($CLAUDE_PROJECT_DIR))(손으로)", other[1])
        self.assertNotIn("`cld.py init", other[1])
        state(PRE_MATCHER)
        s = json.loads(Path(self.tmp, ".claude", "settings.json").read_text(encoding="utf-8"))
        s["hooks"]["PreToolUse"][0]["hooks"] = cmd + "pre-bash"
        Path(self.tmp, ".claude", "settings.json").write_text(json.dumps(s), encoding="utf-8")
        flat = copies.hook_state(self.tmp)
        self.assertFalse(flat[0])                                                 # matcher 가 맞아도 Claude Code 가 쓰지 못하는 꼴이다
        self.assertIn("hooks 가 목록이 아니다", flat[1])
        Path(self.tmp, ".claude", "settings.json").write_text(json.dumps({"enabledPlugins": {"closed-loop-dev@closed-loop-dev": False}}),
                                                             encoding="utf-8")
        off = copies.hook_state(self.tmp)
        self.assertFalse(off[0])
        self.assertIn("플러그인이 꺼져 있다", off[1])                              # 프로젝트에서 끈 플러그인은 ✓ 가 아니다
        state(PRE_MATCHER)
        s = json.loads(Path(self.tmp, ".claude", "settings.json").read_text(encoding="utf-8"))
        s["hooks"]["PreToolUse"] = [{"matcher": "Bash", "hooks": cmd + "pre-bash"}]          # hooks 가 목록이 아닌 깨진 꼴
        Path(self.tmp, ".claude", "settings.json").write_text(json.dumps(s), encoding="utf-8")
        self.assertIn("이미 있음", copies.merge_hooks(os.path.join(self.tmp, ".claude", "settings.json"), False))
        after = json.loads(Path(self.tmp, ".claude", "settings.json").read_text(encoding="utf-8"))
        self.assertEqual(after["hooks"]["PreToolUse"], s["hooks"]["PreToolUse"])             # 글자로 쪼개지 않고 그대로 둔다

    def test_hook_state_third_refutation(self):
        """S10 셋째 반증: JavaScript 와 뜻이 갈리는 matcher · Python 이 못 읽는 matcher · 목록이 아닌 사건 값 · 스키마에 어긋난 꼴."""
        from cldlib import copies
        os.makedirs(os.path.join(self.tmp, ".claude"))
        cmd = "python \"${CLAUDE_PROJECT_DIR}/.cld/harness/cld.py\" hook "
        # 수량자 붙은 전후방 탐색 · BMP 밖 글자 · 역참조(Claude Code 는 구문 오류이거나 맞지 않는다)
        for m in ("(?<=a)*|Bash|PowerShell|EnterWorktree|Agent", "(?<!a)?Agent", "(?=x){0}Agent", "[\U0001F600-\U0001F601]|Agent",
                  "\U0001F600?(Bash|PowerShell|EnterWorktree|Agent)", "(x)?(?!\\1)Agent"):
            self.assertFalse(copies._matcher_covers(m, "Agent"), m)
        # Python 이 읽지 못하는 꼴(큰 반복 수 · 깊은 괄호)은 doctor 를 죽이지 않는다(✗ 는 닫히는 쪽 · Claude Code 는 받는다)
        for m in ("x{4294967295}|Agent", "x{99999999999999999999}|Agent", "(" * 1000 + "Agent" + ")" * 1000):
            self.assertIsInstance(copies._matcher_covers(m, "Agent"), bool)
        self.assertTrue(copies._matcher_covers("[(?<=a)*]|Agent", "Agent"))     # 클래스 안 · 이스케이프 뒤는 탐색이 아니다
        self.assertTrue(copies._matcher_covers("\\(?<=a\\)*|Agent", "Agent"))

        def state(hooks_value: dict) -> tuple[bool, str]:
            Path(self.tmp, ".claude", "settings.json").write_text(json.dumps({"hooks": hooks_value}), encoding="utf-8")
            return copies.hook_state(self.tmp)

        good = {"PreToolUse": [{"matcher": PRE_MATCHER, "hooks": [{"type": "command", "command": cmd + "pre-bash" + GUARD_TAIL}]}],
                "SessionStart": [{"matcher": "startup|resume|clear|compact|fork",
                                  "hooks": [{"type": "command", "command": cmd + "session-start"}]}],
                "Stop": [{"hooks": [{"type": "command", "command": cmd + "stop"}]}],
                "PreCompact": [{"hooks": [{"type": "command", "command": cmd + "pre-compact"}]}]}
        self.assertTrue(state(good)[0])
        for ev in ("Stop", "PreToolUse"):                                        # 목록이 아닌 사건 값 — 갱신은 SourceError 로 멈춘다
            bad = json.loads(json.dumps(good))
            bad[ev] = bad[ev][0]
            ok, detail = state(bad)
            self.assertFalse(ok)
            self.assertIn(f"{ev} 의 값이 목록이 아니다(손으로)", detail)
            self.assertNotIn(f"{ev} cld 훅 없음", detail)
            self.assertNotIn("`cld.py init", detail)                              # 모든 문제가 손 고침이다
        for name, edit in (("null matcher", lambda h: h["PreToolUse"][0].update(matcher=None)),
                           ("null 항목", lambda h: h["PreToolUse"].append(None)),
                           ("문자열 훅", lambda h: h["PreToolUse"][0]["hooks"].append("x"))):
            bad = json.loads(json.dumps(good))
            edit(bad)
            ok, detail = state(bad)
            self.assertFalse(ok, name)                                           # Claude Code 는 이 파일을 통째로 버린다
            self.assertIn("깨진 hooks(PreToolUse", detail, name)
        ok, detail = state({"Notification": {"hooks": []}})                     # cld 훅이 없어도 깨진 꼴은 플러그인 경로로 빠지지 않는다
        self.assertFalse(ok)
        self.assertIn("Notification 의 값이 목록이 아니다(손으로)", detail)

    def test_copy_harness_with_upgrade_harness_is_clean_error(self):
        self.assertEqual(_install(self.tmp).returncode, 0)
        for flags in (["--upgrade-copies", "--upgrade-harness"], ["--upgrade-harness"]):
            copy = subprocess.run([sys.executable, os.path.join(self.tmp, ".cld", "harness", "cld.py"), "init", "--target", self.tmp,
                                   *flags], capture_output=True, text=True, encoding="utf-8", timeout=120,
                                  env=dict(os.environ, PYTHONIOENCODING="utf-8"))
            self.assertEqual(copy.returncode, 2, copy.stderr)
            self.assertIn("새 판 도구", copy.stderr)                              # 제 위에 베끼다 트레이스백이 나지 않는다
            self.assertNotIn("Traceback", copy.stderr)

    def test_upgrade_copies_plugin_repo_and_guards(self):
        initcmd.run(self.tmp, "P", slug="p", date="2026-12-07")                 # 플러그인 설치 꼴: 복사본 · 훅 설정 없음
        r = _run(["init", "--target", self.tmp, "--upgrade-copies"], self.tmp)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("건너뜀(복사본 없음", r.stdout)
        self.assertIn("건너뜀(cld 훅 없음", r.stdout)
        self.assertFalse(os.path.exists(os.path.join(self.tmp, ".claude", "skills")))
        self.assertFalse(os.path.exists(os.path.join(self.tmp, ".claude", "settings.json")))
        sub = os.path.join(self.tmp, "sub")
        os.makedirs(sub)
        self.assertEqual(_run(["init", "--target", sub, "--upgrade-copies"], self.tmp).returncode, 2)   # 위 폴더 설정을 잡지 않는다
        copy = subprocess.run([sys.executable, os.path.join(self.tmp, ".cld", "harness", "cld.py"), "init", "--target", self.tmp,
                               "--upgrade-copies"], capture_output=True, text=True, encoding="utf-8", timeout=120,
                              env=dict(os.environ, PYTHONIOENCODING="utf-8"))
        self.assertEqual(copy.returncode, 2)
        self.assertIn("원본", copy.stderr)


class TestManifests(unittest.TestCase):
    def test_json_and_skill_frontmatter(self):
        for rel in (".claude-plugin/plugin.json", ".claude-plugin/marketplace.json", "hooks/hooks.json"):
            json.loads(Path(os.path.join(ROOT, rel)).read_text(encoding="utf-8"))
        for d in os.listdir(os.path.join(ROOT, "skills")):
            text = Path(os.path.join(ROOT, "skills", d, "SKILL.md")).read_text(encoding="utf-8")
            self.assertTrue(text.startswith("---\n"), d)
            head = text.split("\n---\n", 1)[0]
            self.assertIn(f"name: {d}", head)
            self.assertIn("description:", head)
        for f in os.listdir(os.path.join(ROOT, "rules")):
            head = Path(os.path.join(ROOT, "rules", f)).read_text(encoding="utf-8").split("\n---\n", 1)[0]
            self.assertTrue(head.startswith("---\ndescription: ") and "alwaysApply: true" in head, f)   # Cursor · 규칙 동기화 도구 호환
        for f in os.listdir(os.path.join(ROOT, "agents")):
            head = Path(os.path.join(ROOT, "agents", f)).read_text(encoding="utf-8").split("\n---\n", 1)[0]
            self.assertIn("description:", head)
            self.assertNotIn("Write", head.split("tools:", 1)[1].split("\n", 1)[0])   # 읽기 전용

    def test_hook_matchers_and_init_skill(self):
        hooks_json = json.loads(Path(ROOT, "hooks", "hooks.json").read_text(encoding="utf-8"))["hooks"]
        self.assertEqual(hooks_json["PreToolUse"][0]["matcher"], PRE_MATCHER)
        self.assertTrue(hooks_json["PreToolUse"][0]["hooks"][0]["command"].endswith("hook pre-bash" + GUARD_TAIL))   # T-18
        self.assertIn("fork", hooks_json["SessionStart"][0]["matcher"].split("|"))
        head = Path(ROOT, "skills", "cld-init", "SKILL.md").read_text(encoding="utf-8").split("\n---\n", 1)[0]
        self.assertIn("disable-model-invocation: true", head)           # 저장소에 파일을 까는 스킬은 사용자만 부른다

    def test_pre_compact_in_plugin_and_copy_install(self):
        """0.3.0: PreCompact 는 matcher 없이(manual · auto 모두) 하네스를 부른다. 복사 설치 · 갱신이 빠진 사건으로 더한다."""
        pc = json.loads(Path(ROOT, "hooks", "hooks.json").read_text(encoding="utf-8"))["hooks"]["PreCompact"]
        self.assertEqual(len(pc), 1)
        self.assertNotIn("matcher", pc[0])
        cmd = pc[0]["hooks"][0]["command"]
        # PreCompact 의 exit 2 는 압축을 막는다. 0.2.x 하네스는 «pre-compact» 를 모르는 인자로 보고 exit 2 다
        # (--upgrade-copies 만 돌린 사본 · 하네스 롤백). 그래서 셸 꼬리로 늘 exit 0 이다. Git Bash 가 없는 Windows 는
        # 훅을 PowerShell 로 돌린다 — 5.1 에서 «|| true» 는 구문 오류라 «; exit 0» 을 쓴다(S5 검토)
        self.assertTrue(cmd.endswith("harness/cld.py\" hook pre-compact; exit 0"), cmd)
        fake = tempfile.mkdtemp(prefix="cld_oldharness_")
        try:
            os.makedirs(os.path.join(fake, "harness"))
            Path(fake, "harness", "cld.py").write_text("import sys\nprint('지시')\nsys.exit(2)\n", encoding="utf-8")
            line = cmd.replace("python", Path(sys.executable).as_posix(), 1).replace("${CLAUDE_PLUGIN_ROOT}", Path(fake).as_posix())
            shells = [["bash", "-c"], ["sh", "-c"]] + ([["powershell", "-NoProfile", "-Command"]] if os.name == "nt" else [])
            for sh in (s for s in shells if shutil.which(s[0])):
                r = subprocess.run([*sh, line], capture_output=True, timeout=60)
                self.assertEqual(r.returncode, 0, (sh, r.stderr))
                self.assertIn("지시".encode("utf-8"), r.stdout, sh)                 # stdout 은 그대로 남는다
                r = subprocess.run([*sh, line.replace("; exit 0", "")], capture_output=True, timeout=60)
                self.assertNotEqual(r.returncode, 0, sh)                       # 음성 대조 — 꼬리가 없으면 0 이 아니다(bash · sh 는 2 = 압축을 막는다)
        finally:
            shutil.rmtree(fake, ignore_errors=True)
        tmp = tempfile.mkdtemp(prefix="cld_install_")
        try:
            self.assertEqual(_install(tmp).returncode, 0)
            settings = Path(tmp, ".claude", "settings.json")
            s = json.loads(settings.read_text(encoding="utf-8"))
            self.assertIn("${CLAUDE_PROJECT_DIR}/.cld/harness/cld.py\" hook pre-compact", s["hooks"]["PreCompact"][0]["hooks"][0]["command"])
            del s["hooks"]["PreCompact"]                                    # 0.2.2 복사 설치가 남긴 꼴
            settings.write_text(json.dumps(s), encoding="utf-8")
            r = _run(["init", "--target", tmp, "--upgrade-copies"], tmp)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("훅 1개 더함", r.stdout)
            self.assertEqual(len(json.loads(settings.read_text(encoding="utf-8"))["hooks"]["PreCompact"]), 1)
            self.assertIn("훅 이미 있음", _run(["init", "--target", tmp, "--upgrade-copies"], tmp).stdout)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class TestRepoInvariants(unittest.TestCase):
    def test_version_five_places_agree(self):
        from cldlib import __version__
        changelog = Path(ROOT, "CHANGELOG.md").read_text(encoding="utf-8")
        found = {
            "VERSION": Path(ROOT, "VERSION").read_text(encoding="utf-8").strip(),
            "CHANGELOG.md": re.search(r"^## \[(\d+\.\d+\.\d+)\]", changelog, re.M).group(1),     # [Unreleased] 다음 첫 판
            "plugin.json": json.loads(Path(ROOT, ".claude-plugin", "plugin.json").read_text(encoding="utf-8"))["version"],
            "marketplace.json": json.loads(Path(ROOT, ".claude-plugin", "marketplace.json").read_text(encoding="utf-8"))["plugins"][0]["version"],
            "cldlib.__version__": __version__,
        }
        self.assertEqual(len(set(found.values())), 1, found)

    def test_no_mode_keyword_in_templates_and_skills(self):
        # 그 낱말은 모드를 켠다. 🟢 · 🟡 프롬프트에 들어갈 수 있는 곳에 두지 않는다(설정 틀의 ultracode_keyword 줄만 예외)
        word = "ultra" + "code"
        hits = []
        for d in ("skills", "rules", "agents", "templates"):
            for base, _dirs, files in os.walk(os.path.join(ROOT, d)):
                for f in files:
                    rel = os.path.relpath(os.path.join(base, f), ROOT).replace("\\", "/")
                    for n, line in enumerate(Path(base, f).read_text(encoding="utf-8").splitlines(), 1):
                        if word in line.lower() and not (rel == "templates/config.toml" and line.startswith(word + "_keyword")):
                            hits.append(f"{rel}:{n}")
        self.assertEqual(hits, [])


# ───────────────────────────── S4 — 검증 장부 · check · ship check · status · handover check ─────────────────────────────

VERDICT_SLOT = re.compile(r"\{\{판정 줄[^}]*\}\}")


def _w(path: str, text: str) -> None:
    """LF 로 쓴다(Path.write_text 는 Windows 에서 CRLF 로 쓴다)."""
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def _filled(text: str, sid: str, verdict: str | None = "출하 전으로 미룸", title: str = "제목") -> str:
    """인수인계에 항목을 넣고 자리표시를 채운다. ``verdict`` 가 None 이면 판정 줄 자리도 «없음» 이다."""
    new = handover.new_entry(text, sid, title, "2026-12-07", verdict_slot=True)
    if verdict:
        new = VERDICT_SLOT.sub(f"독립 검증: {verdict} — 시험", new)
    return handover.PLACEHOLDER_RE.sub("없음", new)


def _marks(out: str) -> dict[int, list[str]]:
    """점검 출력의 항목 번호 → 표시 목록(ship check 2 는 ✓ 와 ℹ 둘일 수 있다)."""
    m: dict[int, list[str]] = {}
    for no, mark in re.findall(r"^  (\d) (✓|✗|⚠|ℹ) ", out, re.M):
        m.setdefault(int(no), []).append(mark)
    return m


@unittest.skipUnless(shutil.which("git"), "git 이 없다")
class _S4Repo(InitedRepo):
    """init 문서 · 게이트 하나 · src/a.py · VERSION · 판정 줄이 든 인수인계 항목 P1 을 커밋한 임시 git 저장소."""

    def setUp(self) -> None:
        super().setUp()
        self.out = tempfile.mkdtemp(prefix="cld_s4out_")              # 저장소 밖 — 안에 두면 로그가 작업 트리를 더럽힌다
        self.git = _git_repo(self.tmp)
        cfg = self.cfg()
        self.cfgp = os.path.join(self.tmp, ".cld", "config.toml")
        self.ho, self.plan, self.cl = cfg.path(cfg.handover), cfg.path(cfg.master_plan), cfg.path(cfg.changelog)
        with open(self.cfgp, "a", encoding="utf-8", newline="\n") as f:
            f.write(_gate_toml("ok", "print('PASS')"))
        os.makedirs(os.path.join(self.tmp, "src"))
        _w(os.path.join(self.tmp, "src", "a.py"), "x = 1\n")
        _w(os.path.join(self.tmp, "VERSION"), "0.1.0\n")
        _w(self.ho, _filled(Path(self.ho).read_text(encoding="utf-8"), "P1"))
        self.c1 = self.commit("base")
        self.n = 0

    def tearDown(self) -> None:
        super().tearDown()
        shutil.rmtree(self.out, ignore_errors=True)

    def commit(self, msg: str) -> str:
        subprocess.run(self.git + ["add", "-A"], check=True, timeout=60)
        subprocess.run(self.git + ["commit", "-q", "-m", msg], check=True, timeout=60)
        return subprocess.run(self.git + ["rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()

    def gates(self, *args: str) -> str:
        self.n += 1
        out = os.path.join(self.out, f"g{self.n}")
        r = _run(["gates", "run", "--out", out, *args], self.tmp, extra_env={"GIT_CEILING_DIRECTORIES": self.out})
        self.assertIn(r.returncode, (0, 1), r.stderr)
        return out

    def edit(self, path: str, old: str, new: str) -> None:
        text = Path(path).read_text(encoding="utf-8")
        self.assertIn(old, text, path)
        _w(path, text.replace(old, new, 1))

    def append(self, path: str, add: str) -> None:
        _w(path, Path(path).read_text(encoding="utf-8") + add)

    def real_change(self) -> None:
        """디벨롭 세션이 끝낼 때의 변경 — 코드 · 인수인계 항목 · 계획 행 상태 · CHANGELOG [Unreleased].

        S6(T-23 · 사용자 승인 2026-12-08): 인수인계 항목도 고친다. HEAD 판과 같은 항목은 이제 check 1 ✗ 다.
        """
        _w(os.path.join(self.tmp, "src", "a.py"), "x = 2\n")
        self.edit(self.ho, "독립 검증: 출하 전으로 미룸 — 시험", "독립 검증: 출하 전으로 미룸 — 시험(이번 변경)")
        self.edit(self.plan, "| 1 | 대기 |", "| 1 | 진행 |")
        self.append(self.cl, "\n- S4 시험 변경: x 를 2 로\n")


class TestCheck(_S4Repo):
    """S4 `cld.py check` — 항목 일곱의 ✓ · ✗ · ⚠ · 공허 통과 멈춤 조건."""

    def check(self, *args: str) -> tuple[int, dict[int, list[str]], str]:
        r = _run(["check", *args], self.tmp)
        self.assertIn(r.returncode, (0, 1), r.stderr)
        return r.returncode, _marks(r.stdout), r.stdout

    def test_unchanged_tree_is_not_vacuous(self):
        """🔴 멈춤 조건: 아무것도 안 바꾼 트리에서 check 가 ✓ 만 내면 공허 통과다.

        S6(T-23 · 사용자 승인 2026-12-08): 1 의 기대값을 ✓ 에서 ✗ 로 바꿨다. HEAD 판과 같은 항목은 이번 세션의 항목이 아니다.
        2 는 1 이 고른 항목을 그대로 쓴다(판정 줄은 있다).
        """
        rc, m, out = self.check("--gates", self.gates())
        self.assertEqual(rc, 1, out)
        self.assertEqual((m[1], m[2], m[3], m[4], m[5]), (["✗"], ["✓"], ["✗"], ["✗"], ["✓"]), out)
        self.assertIn("이번 세션의 항목이 아니다", out)
        self.assertIn("HEAD 판과 같다", out)
        rc, m, out = self.check()
        self.assertEqual(m[5], ["✗"])
        self.assertIn("게이트 증거 없음", out)

    def test_real_change_passes_then_docs_after_gates_fail(self):
        self.real_change()
        g = self.gates()
        rc, m, out = self.check("--gates", g)
        self.assertEqual(rc, 0, out)
        self.assertEqual({k: v for k, v in m.items()}, {k: ["✓"] for k in range(1, 8)}, out)
        self.assertIn("«대기» → «진행»", out)
        self.append(self.ho, "\n추가 줄\n")                                     # 게이트 뒤에 저장소 안 문서를 고쳤다
        rc, m, out = self.check("--gates", g)
        self.assertEqual((rc, m[5]), (1, ["✗"]), out)
        self.assertIn("게이트 뒤 작업 트리가 바뀌었다", out)

    def test_criteria_and_size_warnings(self):
        self.real_change()
        os.makedirs(os.path.join(self.tmp, "tests"))
        _w(os.path.join(self.tmp, "tests", "test_x.py"), "pass\n")
        self.edit(self.cfgp, 'name = "ok"', 'name = "ok"\nexpect = "PASS"')
        self.edit(self.plan, "| 1 | | |", "| 1 | 시험이 통과한다 | unittest |")      # «0.2 완료 기준» 절
        self.append(self.cl, "- " + "가" * 3100 + "\n")
        rc, m, out = self.check("--gates", self.gates())
        self.assertEqual((rc, m[6], m[7]), (0, ["⚠"], ["⚠"]), out)              # ⚠ 는 exit 를 바꾸지 않는다
        line6 = next(l for l in out.splitlines() if l.startswith("  6 "))
        for want in ("판정 기준을 건드렸다", "tests/test_x.py", "게이트 ok(expect)", "완료 기준"):
            self.assertIn(want, line6)
        self.assertIn("CHANGELOG [Unreleased] 에 더한 글", out)
        self.edit(self.cfgp, 'name = "ok"\nexpect = "PASS"', 'name = "ok2"')   # 이름이 바뀌면 +새 · -옛
        self.assertIn("게이트 +ok2 · -ok", self.check()[2])

    def test_verdict_entry_and_phase_failures(self):
        _w(self.ho, _filled(Path(self.ho).read_text(encoding="utf-8"), "P2", verdict=None))   # 판정 줄 없는 맨 위 항목
        rc, m, out = self.check()
        self.assertEqual((m[1], m[2], m[3]), (["✓"], ["✗"], ["✗"]), out)
        self.assertIn("Phase 표", out)                                           # P2 행이 없다
        self.assertEqual(self.check("--phase", "P1")[1][2], ["✓"])
        self.assertEqual(self.check("--phase", "P9")[1][1], ["✗"])
        r = _run(["handover", "check"], self.tmp)                                # 틀 설정은 require_verdict = true
        self.assertEqual(r.returncode, 1)
        self.assertIn("판정 줄이 없다", r.stdout)
        self.edit(self.cfgp, "require_verdict = true", "")                        # 키가 없으면 0.2.x 와 같다
        self.assertEqual(_run(["handover", "check"], self.tmp).returncode, 0)

    def test_zero_selected_and_tree_evidence(self):
        """S3 결정: --changed 로 고른 게이트 0 은 exit 0 이지만 코드가 섞였으면 check 는 ✓ 를 내지 않는다(문서만 바꾼 실행은 TestS17DocsOnly)."""
        self.real_change()
        self.edit(self.cfgp, 'name = "ok"', 'name = "ok"\nwatches = ["nothing/*"]')
        g = self.gates("--changed", "HEAD")
        self.assertEqual(json.loads(Path(g, "summary.json").read_text(encoding="utf-8"))["gates"], [])
        rc, m, out = self.check("--gates", g)
        self.assertEqual(m[5], ["✗"])
        self.assertIn("고른 게이트가 0", out)
        self.edit(self.cfgp, '\nwatches = ["nothing/*"]', "")
        self.assertIn("--overlay", self.check("--gates", self.gates("--tree", "HEAD"))[2])   # 커밋만 시험했다
        rc, m, out = self.check("--gates", self.gates("--tree", "HEAD", "--overlay"))
        self.assertEqual(m[5], ["✓"], out)

    def test_external_plan_uses_its_own_repo(self):
        """저장소 밖 문서는 그 문서가 든 git 저장소의 HEAD 와 대 본다. git 밖 문서는 ℹ 다."""
        notes = tempfile.mkdtemp(prefix="cld_s4notes_")
        self.addCleanup(shutil.rmtree, notes, True)
        ext = os.path.join(notes, "plan.md")
        shutil.copy(self.plan, ext)
        rel = os.path.relpath(self.plan, self.tmp).replace("\\", "/")
        self.edit(self.cfgp, f'"{rel}"', '"' + ext.replace("\\", "/") + '"')
        self.real_change()
        self.edit(ext, "| 1 | 대기 |", "| 1 | 진행 |")
        self.assertEqual(self.check()[1][3], ["ℹ"])                              # git 밖
        ngit = _git_repo(notes)
        _w(ext, Path(ext).read_text(encoding="utf-8").replace("| 1 | 진행 |", "| 1 | 대기 |", 1))
        subprocess.run(ngit + ["add", "-A"], check=True, timeout=60)
        subprocess.run(ngit + ["commit", "-q", "-m", "notes"], check=True, timeout=60)
        self.assertEqual(self.check()[1][3], ["✗"])                              # 그 저장소의 HEAD 와 같다
        self.edit(ext, "| 1 | 대기 |", "| 1 | 진행 |")
        self.assertEqual(self.check()[1][3], ["✓"])


class TestDecisionsKey(InitedRepo):
    """0.3.0 `[docs] decisions` · `[docsets.<이름>] decisions`: 결정 기록 자리. 비면 마스터 플랜 안의 결정 절이다. status 긴 꼴이 보인다."""

    def test_default_override_and_bad_type(self):
        cfgp = os.path.join(self.tmp, ".cld", "config.toml")
        good = Path(cfgp).read_text(encoding="utf-8")
        self.assertEqual(self.cfg().decisions, "")
        self.assertIn("결정 기록 마스터 플랜 안의 «결정 기록» 절", _run(["status"], self.tmp).stdout)
        self.assertNotIn("결정 기록", json.loads(_run(["hook", "session-start"], self.tmp, json.dumps({"cwd": self.tmp})).stdout)
                         ["hookSpecificOutput"]["additionalContext"])          # 짧은 꼴(세션 시작 문맥)에는 경로를 넣지 않는다(S2)
        cfg = self.cfg()
        extra = (f'\n[docsets.second]\nmaster_plan = "{cfg.master_plan}"\nsession_prompts = "{cfg.session_prompts}"\n'
                 f'handover = "{cfg.handover}"\ndecisions = "docs/ADR.md"\n')
        _w(cfgp, good.replace('changelog = "', 'decisions = "docs/DEC.md"\nchangelog = "', 1) + extra)
        cfg = self.cfg()
        self.assertEqual(cfg.notes, ())                                          # 모르는 키 ℹ 가 없다
        self.assertEqual([(d.name, d.decisions) for d in cfg.docsets], [("main", "docs/DEC.md"), ("second", "docs/ADR.md")])
        self.assertEqual(cfg.using(cfg.docset("second")).decisions, "docs/ADR.md")
        out = _run(["status"], self.tmp).stdout
        self.assertIn("결정 기록 docs/DEC.md", out)
        self.assertIn("결정 기록 docs/ADR.md", out)
        _w(cfgp, good + extra.replace('decisions = "docs/ADR.md"', ""))       # 셋은 [docs] decisions 를 물려받지 않는다
        self.assertEqual(self.cfg().docset("second").decisions, "")
        for bad in ('decisions = 1\n', 'decisions = ["a"]\n'):
            _w(cfgp, good.replace('changelog = "', bad + 'changelog = "', 1))
            with self.assertRaises(config.ConfigError):
                self.cfg()
            _w(cfgp, good + extra.replace('decisions = "docs/ADR.md"', bad.strip()))
            with self.assertRaises(config.ConfigError):
                self.cfg()


class TestReleaseCutT17(_S4Repo):
    """T-17(0.3.0): 판을 끊는 커밋은 [Unreleased] 의 글을 새 판 절로 옮긴다. 옮긴 글은 빼고 이번 변경이 더한 글만 센다(사용자 결정 2026-12-07)."""

    OWN = "\n이번 변경이 새로 쓴 글이다.\n"

    def setUp(self) -> None:
        super().setUp()
        self.append(self.cl, "\n### 앞 단계\n\n- 앞 단계가 쌓은 글 하나\n- 앞 단계가 쌓은 글 둘\n"
                             "\n## [0.1.0] - 2026-01-01\n\n- 옛 판 글\n")          # HEAD 에 옛 판 절도 있다(S5 검토 — 살아남던 돌연변이)
        self.commit("unreleased")
        self.committed = Path(self.cl).read_text(encoding="utf-8")

    def cut(self, own: str, keep_unreleased: bool = True, moved: bool = True) -> None:
        head, body = self.committed.split("## [Unreleased]\n", 1)
        _w(self.cl, head + ("## [Unreleased]\n\n" if keep_unreleased else "") + "## [0.2.0] - 2026-12-07\n" + own + (body if moved else ""))

    def marks(self) -> tuple[dict[int, list[str]], str]:
        r = _run(["check"], self.tmp)
        self.assertIn(r.returncode, (0, 1), r.stderr)
        return _marks(r.stdout), r.stdout

    def line(self, out: str, no: int) -> str:
        return next(l for l in out.splitlines() if l.startswith(f"  {no} "))

    def test_cut_with_own_text_passes_and_counts_only_new_text(self):
        for keep in (True, False):                                     # 빈 [Unreleased] 를 두든 지우든
            self.cut(self.OWN, keep_unreleased=keep)
            m, out = self.marks()
            self.assertEqual(m[4], ["✓"], out)
            self.assertIn("새 판 절 [0.2.0] 에 더한 글", self.line(out, 4))
            self.assertIn("옮긴 글은 세지 않았다", self.line(out, 4))
            self.assertIn(f"CHANGELOG +{len(self.OWN.strip())}자", self.line(out, 7))   # 옮긴 글은 7 도 세지 않는다

    def test_move_only_delete_only_and_empty_release_fail(self):
        self.cut("")                                                   # 옮기기만 했다
        m, out = self.marks()
        self.assertEqual(m[4], ["✗"], out)
        self.assertIn("옮기기만", self.line(out, 4))
        self.cut("", moved=False)                                      # 새 판 절이 비었다(앞 글은 지웠다)
        m, out = self.marks()
        self.assertEqual(m[4], ["✗"], out)
        self.assertIn("새 판 절 [0.2.0] 이 비었다", self.line(out, 4))
        text = self.committed
        _w(self.cl, text[:text.index("## [Unreleased]")] + "## [Unreleased]\n")   # [Unreleased] 를 지우기만 했다(그대로 ✗)
        m, out = self.marks()
        self.assertEqual(m[4], ["✗"], out)
        self.assertIn("지우기만 했다", self.line(out, 4))
        _w(self.cl, text[:text.index("## [Unreleased]")])                           # 절도 판도 없다
        self.assertIn("## [Unreleased] 절이 없다", self.line(self.marks()[1], 4))

    def test_reorder_rename_bracket_and_bom(self):
        """S5 검토: 옮기며 순서를 바꿔도 · 판 절 이름만 바꿔도 더한 글이 아니다. 버전이 아닌 대괄호 머리 · BOM 은 판 절이 아니다."""
        one, two = "- 앞 단계가 쌓은 글 하나\n", "- 앞 단계가 쌓은 글 둘\n"
        swapped = self.committed.replace(one + two, two + one, 1)
        head, body = swapped.split("## [Unreleased]\n", 1)
        _w(self.cl, head + "## [Unreleased]\n\n## [0.2.0] - 2026-12-07\n" + self.OWN + body)    # 순서 바꿈 + 새 글
        m, out = self.marks()
        self.assertEqual(m[4], ["✓"], out)
        self.assertIn(f"CHANGELOG +{len(self.OWN.strip())}자", self.line(out, 7))
        _w(self.cl, head + "## [Unreleased]\n\n## [0.2.0] - 2026-12-07\n" + body)               # 순서 바꿈만
        self.assertEqual(self.marks()[0][4], ["✗"])
        _w(self.cl, head + "## [Unreleased]\n\n## [0.2.0] - 2026-12-07\n"                         # 옮기기만 + 옛 판 절 고침 · 링크 정의
           + body.replace("- 옛 판 글\n", "- 옛 판 글\n- 독립 검증(2026-12-08): 🔴 0\n\n[0.2.0]: https://x/compare/v0.1.0...v0.2.0\n"))
        m, out = self.marks()
        self.assertEqual(m[4], ["✗"], out)                                                      # S5 재검토: 옛 판 절의 고침은 세지 않는다
        _w(self.cl, head + "## [Unreleased]\n\n## [0.1.0] - 2026-12-07\n" + self.OWN + body)    # 같은 이름 절이 둘
        m, out = self.marks()
        self.assertEqual(m[4], ["✓"], out)
        self.assertIn(f"CHANGELOG +{len(self.OWN.strip())}자", self.line(out, 7))
        _w(self.cl, self.committed.replace("## [0.1.0] - 2026-01-01", "## [0.1.1] - 2026-01-02", 1))   # 옛 판 절 이름만
        m, out = self.marks()
        self.assertEqual(m[4], ["✗"], out)
        self.assertIn("이름만 바꿨다", self.line(out, 4))
        _w(self.cl, self.committed + "\n## [노트]\n\n- 버전이 아닌 대괄호 머리\n")                  # 판 절이 아니다 — S4 와 같다
        m, out = self.marks()
        self.assertEqual(m[4], ["✗"], out)
        self.assertNotIn("새 판 절", self.line(out, 4))
        bom = "﻿## [0.1.0] - 2026-01-01\n\n- 옛 판 글\n"                                    # 첫 줄이 판 머리인 BOM 문서
        _w(self.cl, bom)
        self.commit("bom")
        _w(self.cl, "﻿## [Unreleased]\n\n- 새 글\n\n## [0.1.0] - 2026-01-01\n\n- 옛 판 글\n")
        m, out = self.marks()
        self.assertEqual(m[4], ["✓"], out)
        self.assertNotIn("새 판 절", self.line(out, 4))                                       # HEAD 쪽도 BOM 을 뗀다

    def test_ordinary_change_keeps_old_wording(self):
        _w(self.cl, self.committed.replace("- 앞 단계가 쌓은 글 둘\n", "- 앞 단계가 쌓은 글 둘\n- 보통 변경\n", 1))
        m, out = self.marks()
        self.assertEqual(m[4], ["✓"], out)
        self.assertRegex(self.line(out, 4), r"✓ CHANGELOG: \[Unreleased\] 에 더한 글 \d+자$")


class TestEvidence(unittest.TestCase):
    """S4 증거 판정 — 작업 트리의 증거(check 5) · 커밋의 증거(verify record · ship check 5)."""

    def test_rules(self):
        from cldlib import evidence, tree
        S = lambda **kw: evidence.Summary(**{**dict(path="x", root=None, source_root=None, head="h", dirty=False, dirty_digest="d", state_error=None, tree=None,
                                                    overlay=False, finished="t", selected_by="all",
                                                    gates=(evidence.GateEv("a", True),), skipped=0), **kw})
        now = tree.RepoState("h", False, "d")
        wt = evidence.worktree_problem
        self.assertIsNone(wt(S(), now))
        for kw, want in ((dict(finished=None), "끝나지 않은"), (dict(gates=()), "고른 게이트가 0"),
                         (dict(gates=(evidence.GateEv("a", False),)), "FAIL 1/1"), (dict(head="x"), "다른 커밋에서"),
                         (dict(dirty_digest="e"), "게이트 뒤"), (dict(dirty_digest=None, state_error="손상"), "손상"),
                         (dict(tree="x"), "다른 커밋을 시험")):
            self.assertIn(want, wt(S(**kw), now) or "", kw)
        self.assertIn("--overlay", wt(S(tree="h", dirty=True), tree.RepoState("h", True, "d")))
        self.assertIsNone(wt(S(tree="h", overlay=True, dirty=True), tree.RepoState("h", True, "d")))
        cp = evidence.commit_problem
        self.assertIsNone(cp(S(), "h"))
        self.assertIsNone(cp(S(tree="h", dirty=True), "h"))                      # --tree 는 작업 트리와 무관하게 커밋이다
        for kw, want in ((dict(dirty=True), "깨끗하지 않은"), (dict(dirty=None), "모름"), (dict(tree="h", overlay=True), "--overlay"),
                         (dict(head="x"), "다른 커밋")):
            self.assertIn(want, cp(S(**kw), "h") or "", kw)
        self.assertIsNone(cp(S(selected_by="changed:b"), "h"))
        self.assertIn("전부 돈", cp(S(selected_by="changed:b"), "h", need_all=True))
        self.assertEqual(S(selected_by="changed:b").tally, "1/1 · changed:b")
        with self.assertRaises(evidence.EvidenceError):
            evidence.load(tempfile.gettempdir() + "/cld_no_such_dir")


class TestLedgerShip(_S4Repo):
    """S4 검증 장부(verify record · ID · head 불일치 거부 · verify scope 기본 base) · ship check."""

    def record(self, g: str, head: str = "HEAD", base: str = "HEAD", *extra: str) -> subprocess.CompletedProcess:
        return _run(["verify", "record", "--base", base, "--head", head, "--gates", g, "--red", "0", "--yellow", "1",
                     "--white", "2", "--lenses", "4", "--date", "2026-12-07", *extra], self.tmp)

    def ledger_text(self) -> str:
        return Path(self.tmp, "docs", "cld-verify-ledger.md").read_text(encoding="utf-8")

    def test_record_ids_and_scope_default_base(self):
        from cldlib import ledger
        r = _run(["verify", "scope"], self.tmp)
        self.assertEqual(r.returncode, 2)
        self.assertIn("검증 장부가 없다", r.stderr)
        r = self.record(self.gates(), "HEAD", "HEAD", "--carry", "T-1, T-2")
        self.assertEqual(r.returncode, 0, r.stderr)
        rows = ledger.rows(self.ledger_text())
        self.assertEqual([(x.id, x.base, x.head) for x in rows], [("V-01", self.c1[:7], self.c1[:7])])
        self.assertIn(f"| V-01 | 2026-12-07 | {self.c1[:7]}..{self.c1[:7]} | 1/1 | 0 | 1 | 2 | 4 | T-1 · T-2 |", self.ledger_text())
        c2 = self.commit("ledger")                                               # 문서만 바꾼 커밋
        sc = _run(["verify", "scope"], self.tmp)
        self.assertEqual(sc.returncode, 0, sc.stderr)
        self.assertIn(f"# 검증 범위 {self.c1}..HEAD", sc.stdout)            # 장부 head 를 커밋 해시로 푼다
        self.assertIn("ledger", sc.stdout)
        self.assertIn("V-01", sc.stderr)
        old = os.path.join(self.out, "g1")
        r = self.record(old, c2, self.c1)                                         # 증거는 c1 의 것 — head 와 다르다
        self.assertEqual(r.returncode, 1)
        self.assertIn("다른 커밋", r.stderr)
        self.assertEqual(self.record(self.gates(), c2, self.c1).returncode, 0)
        _w(os.path.join(self.tmp, "src", "a.py"), "x = 3\n")                    # 더러운 작업 트리의 증거는 커밋의 증거가 아니다
        r = self.record(self.gates(), "HEAD", c2)
        self.assertEqual(r.returncode, 1)
        self.assertIn("깨끗하지 않은", r.stderr)
        self.assertEqual(self.record(self.gates("--tree", "HEAD"), "HEAD", c2).returncode, 0)   # --tree 는 커밋의 증거다
        self.assertEqual([x.id for x in ledger.rows(self.ledger_text())], ["V-01", "V-02", "V-03"])
        ev = os.path.join(self.out, "evidence").replace("\\", "/")
        self.edit(self.cfgp, "heavy_processes = []", f'heavy_processes = []\nevidence_dir = "{ev}"')
        sc = _run(["verify", "scope"], self.tmp)
        self.assertEqual(sc.returncode, 0, sc.stderr)
        self.assertTrue(Path(ev, f"V-04_{c2[:7]}", "scope.md").is_file(), sc.stdout)

    def test_record_refuses_bad_input(self):
        self.assertEqual(self.record(self.gates(), "HEAD", "HEAD", "--carry", "a|b").returncode, 0)   # | 는 이스케이프한다
        self.assertIn("a\\|b", self.ledger_text())
        r = _run(["verify", "record", "--base", "HEAD", "--head", "HEAD", "--gates", self.out, "--red", "-1", "--yellow", "0",
                  "--white", "0", "--lenses", "0"], self.tmp)
        self.assertEqual(r.returncode, 2)
        r = self.record(os.path.join(self.out, "none"))
        self.assertEqual(r.returncode, 2)
        self.assertIn("게이트 증거가 없다", r.stderr)
        _w(os.path.join(self.tmp, "docs", "cld-verify-ledger.md"), "# 장부\n\n| ID | 범위 |\n|---|---|\n| V-01 | 엉뚱 |\n")
        r = _run(["verify", "scope"], self.tmp)
        self.assertEqual(r.returncode, 2)
        self.assertIn("범위 칸", r.stderr)

    def ship(self, version: str, g: str | None) -> tuple[int, dict[int, list[str]], str]:
        r = _run(["ship", "check", version, *(["--gates", g] if g else [])], self.tmp)
        self.assertIn(r.returncode, (0, 1), r.stderr)
        return r.returncode, _marks(r.stdout), r.stdout

    def test_ship_check(self):
        self.append(self.cl, "\n## [0.1.0] - 2026-12-07\n\n- 첫 판\n")
        c2 = self.commit("0.1.0")
        g = self.gates()
        rc, m, out = self.ship("0.1.0", g)
        self.assertEqual((rc, m), (0, {1: ["✓"], 2: ["✓"], 3: ["✓"], 4: ["ℹ"], 5: ["✓"], 6: ["ℹ"]}), out)   # 장부 없음 · 태그 없음
        self.assertIn('git tag -a v0.1.0 -m "<한 줄 요약>"', out)
        self.assertEqual(self.record(g, c2, self.c1).returncode, 0)
        self.commit("ledger V-01")                                                # 문서만 바꾼 커밋
        rc, m, out = self.ship("0.1.0", self.gates())
        self.assertEqual((rc, m[4]), (0, ["✓"]), out)
        self.assertIn("코드(code_paths) 내용이 검증한 head 와 같다", out)
        _w(os.path.join(self.tmp, "src", "a.py"), "x = 9\n")
        self.commit("code")                                                       # 미검증 코드 커밋
        g4 = self.gates()
        rc, m, out = self.ship("0.1.0", g4)
        self.assertEqual((rc, m[4], m[5]), (1, ["✗"], ["✓"]), out)
        self.assertIn("미검증 코드 커밋 1개", out)
        self.assertIn("code", out)
        self.assertEqual(self.ship("0.1.0", os.path.join(self.out, "g2"))[1][5], ["✗"])    # 앞 커밋의 증거
        self.assertIn("전부 돈", self.ship("0.1.0", self.gates("--changed", "HEAD"))[2])
        subprocess.run(self.git + ["tag", "v0.1.0", c2], check=True, timeout=60)
        self.assertEqual(self.ship("0.1.0", g4)[1][6], ["⚠"])                     # 태그가 HEAD 가 아니다
        rc, m, out = self.ship("0.2.0", g4)
        self.assertEqual((m[1], m[2]), (["✗"], ["✗"]), out)
        _w(os.path.join(self.tmp, "src", "a.py"), "x = 10\n")
        self.assertEqual(self.ship("0.1.0", g4)[1][3], ["✗"])
        self.edit(self.cl, "## [Unreleased]\n", "## [Unreleased]\n\n- 다음\n")
        self.assertEqual(self.ship("0.1.0", g4)[1][2], ["✓", "ℹ"])

    def test_status_verification_line(self):
        from cldlib import status
        self.assertIn("검증 장부 없음", status.collect_repo(self.cfg()))
        ctx = json.loads(_run(["hook", "session-start"], self.tmp, json.dumps({"cwd": self.tmp})).stdout)["hookSpecificOutput"]["additionalContext"]
        self.assertIn("검증 장부 없음", ctx)
        self.assertEqual(self.record(self.gates()).returncode, 0)
        self.commit("ledger")
        _w(os.path.join(self.tmp, "src", "a.py"), "x = 5\n")
        self.commit("code")
        line = status.collect_repo(self.cfg())
        self.assertEqual(line, f"검증: 직전 V-01(2026-12-07 · ..{self.c1[:7]}) 뒤 커밋 2개(코드 1개)")
        self.assertIn(line, _run(["status"], self.tmp).stdout)


class TestStatusSchedule(InitedRepo):
    """S4 status — 일정 표의 목표일 지남 · 바깥 대기 표 · 판정 줄 값(오늘 날짜 주입)."""

    PLAN_TAIL = """
| 단계 | 예정 세션 | 목표일 | 실제(세션 · 날짜) | 차이 · 사유 |
|---|---|---|---|---|
| P1 | 1 | 2026-12-01 | 1 · 12-01 | |
| **P2** | 1 | 12-03 | | |
| P3 | 1 | 2026-12-20 | | |
| 출하 | 1 | | | |

| 무엇 | 누구에게서 | 막는 단계 | 요청일 | 처리 |
|---|---|---|---|---|
| 장비 | 현장 | P3 | 2026-11-20 | |
| 승인 | 팀장 | P2 | 11-25 | 12-01 받음 |
| 회신 | 협력사 | P3 | 12-02 | |
| | | | | |
"""

    def test_late_and_waits(self):
        import datetime
        today = datetime.date(2026, 12, 7)
        self.assertEqual(status.schedule_late(self.PLAN_TAIL, today), [("P2", 4)])
        self.assertEqual(status.pending_waits(self.PLAN_TAIL, today), (2, "2026-11-20 «장비»"))
        cfg = self.cfg()
        st = status.collect(cfg, today)
        self.assertEqual((st.late, st.waits), ((), (0, "")))                     # 틀은 빈 표 — 줄이 늘지 않는다
        self.assertEqual(st.notes, ())
        p = cfg.path(cfg.master_plan)
        text = Path(p).read_text(encoding="utf-8")
        sched = self.PLAN_TAIL.split("\n\n")[0].strip().split("\n")[2:]          # 틀의 일정 표(«목표일» 머리의 첫 표)를 채운다
        text = text.replace("| P1 | 디벨롭 1 · 검증 0 | | | |", "\n".join(sched), 1)
        text = text.replace("### 2.3 바깥 대기", "### 2.3 바깥 대기\n\n" + self.PLAN_TAIL.split("\n\n")[1], 1)
        _w(p, text)
        out = status.render(cfg, status.collect(cfg, today))
        self.assertIn("⚠ 목표일 지남 4일: P2", out)
        self.assertNotIn("P3", out.split("목표일 지남")[1].split("\n")[0])
        self.assertIn("ℹ 바깥 대기 2건(처리 전) · 가장 오래된 요청 2026-11-20 «장비»", out)
        self.assertEqual(status.collect(cfg, datetime.date(2026, 12, 2)).late, ())   # 주입한 오늘이 판정을 바꾼다

    def test_verdict_in_status(self):
        cfg = self.cfg()
        _w(cfg.path(cfg.handover), _filled(Path(cfg.path(cfg.handover)).read_text(encoding="utf-8"), "P1", "지금 필요"))
        self.assertIn("· 판정 «지금 필요»", status.render(cfg, status.collect(cfg)))
        _w(cfg.path(cfg.handover), _filled(Path(cfg.path(cfg.handover)).read_text(encoding="utf-8"), "P2", None))
        self.assertIn("· 판정 줄 없음", status.render(cfg, status.collect(cfg)))


class TestHandoverS4(InitedRepo):
    """S4 handover check — 판정 줄 · 필수 줄 · 글자 수 · 머리 길이."""

    def test_check_options(self):
        text = Path(self.cfg().path(self.cfg().handover)).read_text(encoding="utf-8")
        ok = _filled(text, "P1", "출하 전으로 미룸")
        r = handover.check(ok)
        self.assertEqual((r.ok, r.verdict, r.warnings), (True, "출하 전으로 미룸", ()))
        none = _filled(text, "P1", None)
        self.assertTrue(handover.check(none).ok)                                  # 함수 기본은 옛 동작
        self.assertIsNone(handover.check(none).verdict)
        self.assertTrue(any("판정 줄이 없다" in p for p in handover.check(none, require_verdict=True).problems))
        moved = none.replace("### 되돌리는 법\n\n없음", "### 되돌리는 법\n\n독립 검증: 지금 필요", 1)   # 다른 칸의 판정 줄은 세지 않는다
        self.assertIsNone(handover.check(moved).verdict)
        r = handover.check(ok, required_lines=(r"^워크플로: ", r"독립 검증"))
        self.assertEqual(len(r.problems), 1)
        self.assertIn("^워크플로: ", r.problems[0])
        r = handover.check(ok, max_chars=100, max_head=10)
        self.assertEqual(len(r.warnings), 2)
        self.assertTrue(r.ok and r.chars > 100 and r.head_chars > 10)

    def test_cli_uses_config(self):
        cfg = self.cfg()
        _w(cfg.path(cfg.handover), _filled(Path(cfg.path(cfg.handover)).read_text(encoding="utf-8"), "P1"))
        r = _run(["handover", "check"], self.tmp)
        self.assertEqual((r.returncode, r.stderr), (0, ""), r.stdout)
        cfgp = os.path.join(self.tmp, ".cld", "config.toml")
        good = Path(cfgp).read_text(encoding="utf-8")
        _w(cfgp, good.replace("require_verdict = true", "require_verdict = true\nmax_section_chars = 50\nrequired_lines = ['^워크플로']", 1))
        r = _run(["handover", "check"], self.tmp)
        self.assertEqual(r.returncode, 1)
        self.assertIn("있어야 하는 줄이 없다", r.stdout)
        self.assertIn("max_section_chars", r.stdout)


class TestS4Config(InitedRepo):
    """S4 설정 키 — 모두 선택 · 꼴 검사 · 모르는 키 ℹ 없음 · 틀."""

    def test_keys(self):
        cfgp = os.path.join(self.tmp, ".cld", "config.toml")
        good = Path(cfgp).read_text(encoding="utf-8")
        cfg = self.cfg()
        self.assertEqual((cfg.handover_require_verdict, cfg.notes), (True, ()))  # 틀은 true
        _w(cfgp, good.replace("require_verdict = true", "", 1))
        cfg = self.cfg()
        self.assertEqual((cfg.handover_require_verdict, cfg.handover_max_chars, cfg.handover_max_head, cfg.handover_required_lines,
                          cfg.ledger, cfg.evidence_dir, cfg.criteria_paths, cfg.ship_version_file, cfg.prompt_total_warn_lines),
                         (False, 3000, 200, (), "docs/cld-verify-ledger.md", "", ("tests/**", "**/test_*.py", "test_*.py", "baseline/**"),
                          "VERSION", 200))
        full = (good.replace("header_max_lines = 10", "header_max_lines = 10\ntotal_warn_lines = 150", 1)
                .replace("require_verdict = true", "require_verdict = false\nmax_section_chars = 10\nmax_head_chars = 5\nrequired_lines = ['x']", 1)
                .replace("heavy_processes = []", 'heavy_processes = []\nledger = "L.md"\nevidence_dir = "E"\ncriteria_paths = ["t/*"]', 1)
                .replace("[ship]", '[ship]\nversion_file = "V"', 1))
        _w(cfgp, full)
        cfg = self.cfg()
        self.assertEqual(cfg.notes, ())
        self.assertEqual((cfg.prompt_total_warn_lines, cfg.handover_max_chars, cfg.handover_max_head, cfg.handover_required_lines,
                          cfg.ledger, cfg.evidence_dir, cfg.criteria_paths, cfg.ship_version_file),
                         (150, 10, 5, ("x",), "L.md", "E", ("t/*",), "V"))
        bad = {"참 · 거짓 아님": ("require_verdict = true", 'require_verdict = "yes"'),
               "수": ("require_verdict = true", "require_verdict = 1"),
               "목록 자리 문자열": ("require_verdict = true", "required_lines = 'x'"),
               "틀린 정규식": ("require_verdict = true", "required_lines = ['(']"),
               "criteria 문자열": ("heavy_processes = []", 'heavy_processes = []\ncriteria_paths = "tests/**"')}
        for what, (old, new) in bad.items():
            _w(cfgp, good.replace(old, new, 1))
            with self.assertRaises(config.ConfigError, msg=what):
                self.cfg()

    def test_prompt_warnings(self):
        cfgp = os.path.join(self.tmp, ".cld", "config.toml")
        _w(cfgp, Path(cfgp).read_text(encoding="utf-8").replace("header_max_lines = 10", "header_max_lines = 10\ntotal_warn_lines = 5", 1))
        p = _run(["prompt", "build", "P1"], self.tmp)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("조립본이", p.stderr)
        self.assertNotIn("커밋 안 된 변경", p.stderr)                             # git 밖 문서는 보지 않는다


class TestPromptDocsDirty(_S4Repo):
    def test_uncommitted_docs_warned(self):
        p = _run(["prompt", "build", "P1"], self.tmp)
        self.assertNotIn("커밋 안 된 변경", p.stderr)
        self.append(self.ho, "\n고침\n")
        p = _run(["prompt", "build", "P1"], self.tmp)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("커밋 안 된 변경", p.stderr)
        self.assertIn(os.path.basename(self.ho), p.stderr)

    def test_decisions_doc_dirty_and_doctor(self):
        """0.3.0 `[docs] decisions` 문서도 prompt build 의 커밋 안 된 문서 경고 · doctor 의 문서 있음 점검에 든다(S5 검토)."""
        self.edit(self.cfgp, 'changelog = "', 'decisions = "docs/DEC.md"\nchangelog = "')
        self.assertIn("없음 docs/DEC.md", _run(["doctor"], self.tmp).stdout)
        _w(os.path.join(self.tmp, "docs", "DEC.md"), "# 결정\n")
        self.commit("decisions")
        self.assertIn("네 문서 있음(결정 기록 포함)", _run(["doctor"], self.tmp).stdout)
        self.assertNotIn("커밋 안 된 변경", _run(["prompt", "build", "P1"], self.tmp).stderr)
        self.append(os.path.join(self.tmp, "docs", "DEC.md"), "| 2026-12-08 | 결정 |\n")
        p = _run(["prompt", "build", "P1"], self.tmp)
        self.assertIn("커밋 안 된 변경", p.stderr)
        self.assertIn("docs/DEC.md", p.stderr)


@unittest.skipUnless(shutil.which("git"), "git 이 없다")
class TestLensesT04(InitedRepo):
    """T-04: required_lenses = [] 면 0.2.0 과 같다 — 이름이 같은 glob 관점 둘을 다 낸다."""

    def test_name_dedup_only_against_required(self):
        from cldlib import verify
        git = _git_repo(self.tmp)
        subprocess.run(git + ["add", "-A"], check=True, timeout=60)
        subprocess.run(git + ["commit", "-q", "-m", "base"], check=True, timeout=60)
        os.makedirs(os.path.join(self.tmp, "src"))
        _w(os.path.join(self.tmp, "src", "a.py"), "x = 1\n")
        subprocess.run(git + ["add", "-A"], check=True, timeout=60)
        subprocess.run(git + ["commit", "-q", "-m", "src"], check=True, timeout=60)
        cfgp = os.path.join(self.tmp, ".cld", "config.toml")
        good = Path(cfgp).read_text(encoding="utf-8")
        two = '"src/*" = "정합성 — 하나"\n"src/a*" = "정합성 — 둘"\n"*.py" = "정합성 — 하나"\n"src/**" = "게이트가 타지 않는 입구 — 다른 설명"\n'

        def lenses(required: str) -> tuple[str, ...]:
            _w(cfgp, good.replace("[verify.lenses]", required + "[verify.lenses]\n" + two, 1))
            return verify.scope(config.load(self.tmp), "HEAD~1", "HEAD").lenses

        self.assertEqual(lenses("required_lenses = []\n"),
                         ("정합성 — 하나", "정합성 — 둘", "게이트가 타지 않는 입구 — 다른 설명"))   # 0.2.0: 글이 같은 것만 한 번
        self.assertEqual(lenses(""), config.DEFAULT_REQUIRED_LENSES + ("정합성 — 하나", "정합성 — 둘"))   # 필수와 이름이 같은 것만 뺀다


class TestS4ReviewHandover(InitedRepo):
    """S4 검토가 찾은 것 — 판정 줄 자리표시는 판정이 아니다 · 옛 설정의 handover new 는 그대로다."""

    def test_slot_is_not_a_verdict(self):
        text = Path(self.cfg().path(self.cfg().handover)).read_text(encoding="utf-8")
        slot = handover.new_entry(text, "P1", "t", "2026-12-07", verdict_slot=True)
        self.assertIn(handover.VERDICT_SLOT, slot)
        r = handover.check(slot, require_verdict=True)
        self.assertIsNone(r.verdict)
        self.assertTrue(any("판정 줄이 없다" in p for p in r.problems))
        bare = handover.PLACEHOLDER_RE.sub("없음", slot.replace(handover.VERDICT_SLOT, handover.VERDICT_SLOT[2:-2]))   # 중괄호만 지웠다
        self.assertIsNone(handover.check(bare).verdict)
        none = handover.PLACEHOLDER_RE.sub("없음", slot)
        quoted = none.replace("### 🔴 다음 사람에게\n\n없음", "### 🔴 다음 사람에게\n\n«독립 검증: 지금 필요» 나 «독립 검증: 출하 전으로 미룸» 을 적는다", 1)
        self.assertIsNone(handover.check(quoted).verdict)                         # 규칙 문장을 옮긴 줄
        fenced = none.replace("### 🔴 다음 사람에게\n\n없음", "### 🔴 다음 사람에게\n\n```\n독립 검증: 지금 필요\n```", 1)
        self.assertIsNone(handover.check(fenced).verdict)
        old = handover.new_entry(text, "P1", "t", "2026-12-07")                    # 옛 설정(require_verdict 없음)의 틀은 0.2.x 와 같다
        self.assertNotIn("판정 줄", old)
        self.assertEqual(len(handover.PLACEHOLDER_RE.findall(old)) - len(handover.PLACEHOLDER_RE.findall(text)), 5)

    def test_cli_new_follows_require_verdict(self):
        cfgp = os.path.join(self.tmp, ".cld", "config.toml")
        good = Path(cfgp).read_text(encoding="utf-8")
        self.assertEqual(_run(["handover", "new", "--phase", "P1", "--title", "a"], self.tmp).returncode, 0)
        self.assertIn(handover.VERDICT_SLOT, Path(self.cfg().path(self.cfg().handover)).read_text(encoding="utf-8"))
        _w(cfgp, good.replace("require_verdict = true", "", 1))
        self.assertEqual(_run(["handover", "new", "--phase", "P2", "--title", "b"], self.tmp).returncode, 0)
        text = Path(self.cfg().path(self.cfg().handover)).read_text(encoding="utf-8")
        self.assertEqual(text.count(handover.VERDICT_SLOT), 1)                    # P2(옛 설정)에는 없다


class TestS4ReviewCheck(_S4Repo):
    """S4 검토가 찾은 것 — check 3 · 4 · 5 · 6 의 공허 통과 · 거짓 경고."""

    def check(self, *args: str) -> tuple[int, dict[int, list[str]], str]:
        r = _run(["check", *args], self.tmp)
        self.assertIn(r.returncode, (0, 1), r.stderr)
        return r.returncode, _marks(r.stdout), r.stdout

    def test_untracked_file_content_is_in_digest(self):
        self.real_change()
        _w(os.path.join(self.tmp, "src", "new.py"), "y = 1\n")                   # 커밋하지 않은 새 파일
        g = self.gates()
        self.assertEqual(self.check("--gates", g)[1][5], ["✓"])
        _w(os.path.join(self.tmp, "src", "new.py"), "y = 2\n")                   # 게이트 뒤에 새 파일을 고쳤다
        rc, m, out = self.check("--gates", g)
        self.assertEqual(m[5], ["✗"], out)
        self.assertIn("게이트 뒤 작업 트리가 바뀌었다", out)

    def test_only_run_and_other_root_are_not_evidence(self):
        self.real_change()
        rc, m, out = self.check("--gates", self.gates("--only", "ok"))
        self.assertEqual(m[5], ["✗"])
        self.assertIn("--only 없이", out)
        g = self.gates()
        js = json.loads(Path(g, "summary.json").read_text(encoding="utf-8"))
        js["root"] = js["source_root"] = os.path.join(self.tmp, "elsewhere")   # 같은 저장소의 다른 설정 루트가 쓴 증거
        js["git_prefix"] = "elsewhere/"
        _w(os.path.join(g, "summary.json"), json.dumps(js, ensure_ascii=False))
        rc, m, out = self.check("--gates", g)
        self.assertEqual(m[5], ["✗"])
        self.assertIn("다른 설정 루트", out)

    def test_criteria_section_and_unverifiable_gates(self):
        self.real_change()
        self.edit(self.plan, "### 0.3 이 계획이 하지 않는 것\n", "### 0.3 이 계획이 하지 않는 것\n\n- 새 줄\n")   # §0.3 은 완료 기준이 아니다
        rc, m, out = self.check()
        self.assertEqual(m[6], ["✓"], out)
        self.assertIn("완료 기준 절", out)
        _w(os.path.join(self.tmp, ".gitignore"), ".cld/\n")                      # 설정을 추적하지 않는 저장소(자기 적용과 같다)
        subprocess.run(self.git + ["rm", "-q", "--cached", ".cld/config.toml"], check=True, timeout=60)
        self.commit("untrack config")
        self.edit(self.plan, "| 1 | 진행 |", "| 1 | 진행 2 |")
        self.edit(self.cfgp, 'name = "ok"', 'name = "ok"\nexpect = "PASS"')
        rc, m, out = self.check()
        self.assertEqual(m[6], ["ℹ"], out)                                       # 대 보지 못한 [[gates]] 를 ✓ 로 내지 않는다
        self.assertIn("[[gates]] 는 HEAD 판과 대 보지 못했다", out)

    def test_commit_step_falls_back_to_phase_row_and_blank_changelog(self):
        _w(self.ho, _filled(Path(self.ho).read_text(encoding="utf-8"), "P1 C2"))
        self.edit(self.plan, "| 1 | 대기 |", "| 1 | 진행 |")
        rc, m, out = self.check()
        self.assertEqual(m[3], ["✓"], out)                                       # «P1 C2» 항목 → «P1» 행
        self.assertIn("P1 «대기» → «진행»", out)
        self.append(self.cl, "\n\n\n")                                            # 빈 줄만 더했다
        self.assertEqual(self.check()[1][4], ["✗"])


class _ShipRepo(_S4Repo):
    """장부 기록 · ship check 4 를 보는 도우미."""

    def record(self, g: str, head: str = "HEAD", base: str = "HEAD", *extra: str) -> subprocess.CompletedProcess:
        return _run(["verify", "record", "--base", base, "--head", head, "--gates", g, "--red", "0", "--yellow", "0",
                     "--white", "0", "--lenses", "4", "--date", "2026-12-07", *extra], self.tmp)

    def item4(self) -> tuple[str, str]:
        r = _run(["ship", "check", "0.1.0", "--gates", self.out], self.tmp)
        line = next(l for l in r.stdout.splitlines() if l.startswith("  4 "))
        return line[4], line

    def outside_ledger(self) -> None:
        """장부를 저장소 밖에 둔다(장부 커밋 없이 head 를 옮겨 다닐 수 있게)."""
        led = os.path.join(self.out, "ledger.md").replace("\\", "/")
        self.edit(self.cfgp, "heavy_processes = []", f'heavy_processes = []\nledger = "{led}"')
        self.commit("ledger outside")



class TestS4ReviewShip(_ShipRepo):
    """S4 검토가 찾은 것 — 장부 head · 조상 · squash · code_paths 없음 · 판 파일 인코딩 · 장부 입력."""

    def test_moving_ref_in_ledger_is_refused(self):
        led = os.path.join(self.tmp, "docs", "cld-verify-ledger.md")
        _w(led, "# 장부\n\n| ID | 날짜 | 범위 | 게이트 | 🔴 | 🟡 | ⚪ | 관점 | 이월 | 증거 |\n|---|---|---|---|---|---|---|---|---|---|\n"
                "| V-01 | 2026-11-01 | v0..HEAD | 1/1 | 0 | 0 | 0 | 4 | 없음 | 손 |\n")
        self.commit("hand ledger")
        _w(os.path.join(self.tmp, "src", "a.py"), "x = 7\n")
        self.commit("code")
        mark, line = self.item4()
        self.assertEqual(mark, "✗", line)
        self.assertIn("움직이는 ref", line)
        self.assertIn("움직이는 ref", _run(["status"], self.tmp).stdout)
        self.assertEqual(_run(["verify", "scope"], self.tmp).returncode, 2)
        subprocess.run(self.git + ["tag", "v-hand", self.c1], check=True, timeout=60)   # 태그는 움직이지 않는다
        _w(led, Path(led).read_text(encoding="utf-8").replace("v0..HEAD", "v0..v-hand"))
        self.commit("hand ledger tag")
        mark, line = self.item4()
        self.assertEqual(mark, "✗", line)
        self.assertIn("미검증 코드 커밋 1개", line)

    def test_ancestor_squash_and_empty_code_paths(self):
        self.outside_ledger()
        base = subprocess.run(self.git + ["rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
        _w(os.path.join(self.tmp, "src", "a.py"), "x = 2\n")
        c2 = self.commit("fix")
        self.assertEqual(self.record(self.gates(), c2, base).returncode, 0)
        subprocess.run(self.git + ["checkout", "-q", "--detach", base], check=True, timeout=60)   # 검증 head 보다 앞 커밋
        mark, line = self.item4()
        self.assertEqual(mark, "✗", line)
        self.assertIn("앞 커밋", line)
        _w(os.path.join(self.tmp, "src", "a.py"), "x = 2\n")                     # squash 처럼 같은 내용을 다른 커밋으로
        self.commit("squash")
        mark, line = self.item4()
        self.assertEqual(mark, "✓", line)
        self.assertIn("자손이 아니지만", line)
        _w(os.path.join(self.tmp, "src", "a.py"), "x = 3\n")
        self.commit("diverge")
        self.assertEqual(self.item4()[0], "✗")

    def test_empty_code_paths_skips_ledger_commit(self):
        self.edit(self.cfgp, 'code_paths = ["src"]', "code_paths = []")
        c2 = self.commit("no code_paths")
        self.assertEqual(self.record(self.gates(), c2, self.c1).returncode, 0)
        self.commit("ledger V-01")                                                # 저장소 안 장부만 바꾼 커밋
        mark, line = self.item4()
        self.assertEqual(mark, "✓", line)
        self.assertIn("장부 밖 전부", line)
        from cldlib import status as st
        self.assertIn("코드 0개 — code_paths 가 비어 장부 밖 전부", st.collect_repo(self.cfg()))

    def test_version_file_encoding(self):
        Path(self.tmp, "VERSION").write_bytes("0.2.0\n".encode("utf-16"))
        r = _run(["ship", "check", "0.1.0"], self.tmp)
        self.assertIn("1 ✗ 판 파일", r.stdout)
        Path(self.tmp, "VERSION").write_bytes("﻿0.1.0\n".encode("utf-8"))
        self.assertIn("1 ✓ 판 파일", _run(["ship", "check", "0.1.0"], self.tmp).stdout)
        os.remove(os.path.join(self.tmp, "VERSION"))
        self.assertIn("1 ℹ 판 파일", _run(["ship", "check", "0.1.0"], self.tmp).stdout)

    def test_record_inputs(self):
        g = self.gates()
        self.assertEqual(self.record(g, "HEAD", "HEAD", "--date", "2026|12").returncode, 2)
        self.assertEqual(self.record(g, "HEAD", "HEAD", "--carry", "a|b").returncode, 0)
        from cldlib import ledger
        raw, text = ledger.read(self.cfg())
        row = ledger.rows(text)[0]
        self.assertEqual((row.id, row.head), ("V-01", self.c1[:7]))              # \| 를 칸 경계로 읽지 않는다
        self.assertEqual(ledger._cells(text.splitlines()[row.line])[8], "a|b")
        self.assertEqual(_run(["verify", "scope"], self.tmp).returncode, 0)
        _w(os.path.join(self.tmp, "src", "a.py"), "x = 4\n")
        c2 = self.commit("code")
        r = self.record(self.gates(), self.c1, c2)                                # 거꾸로 된 범위
        self.assertEqual(r.returncode, 2)
        self.assertIn("거꾸로", r.stderr)
        out = os.path.join(self.out, "scope_old_order.md")
        r = _run(["verify", "--out", out, "scope", self.c1, c2], self.tmp)        # 0.2.x 의 옵션 자리
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(os.path.isfile(out))

    def test_ledger_path_errors(self):
        good = Path(self.cfgp).read_text(encoding="utf-8")
        for bad in ('ledger = ""', "ledger = 5", 'version_file = ""'):
            key_table = "[ship]" if "version" in bad else "heavy_processes = []"
            _w(self.cfgp, good.replace(key_table, f"{key_table}\n{bad}", 1))
            with self.assertRaises(config.ConfigError, msg=bad):
                self.cfg()
        _w(self.cfgp, good.replace("heavy_processes = []", 'heavy_processes = []\nledger = "docs"', 1))   # 폴더
        r = _run(["verify", "scope"], self.tmp)
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("검증 장부를 읽지 못했다", r.stderr)
        self.assertNotIn("Traceback", r.stderr)


class TestS4Review2(_ShipRepo):
    """S4 재검토가 찾은 것 — code_paths 공허 · 장부 빈 구간 · squash 다음 기록 · 장부를 덮는 code_paths · 머리 순서 · BOM ·
    --tree 증거의 부른 루트 · 대소문자만 다른 문서 경로 · 완료 기준 절 · 날짜 · 쓸 수 없는 evidence_dir."""

    def test_code_paths_must_match_tracked(self):
        self.edit(self.cfgp, 'code_paths = ["src"]', 'code_paths = ["Src2"]')   # 틀 기본을 그대로 둔 저장소와 같은 꼴
        c2 = self.commit("cfg")
        self.assertEqual(self.record(self.gates(), c2, self.c1).returncode, 0)
        self.commit("ledger")
        _w(os.path.join(self.tmp, "src", "a.py"), "x = 8\n")
        self.commit("code")
        mark, line = self.item4()
        self.assertEqual(mark, "✗", line)
        self.assertIn("추적 파일에 하나도 맞지 않는다", line)
        self.assertIn("⚠ 검증 장부", _run(["status"], self.tmp).stdout)

    def test_record_gap_and_squash_base(self):
        self.outside_ledger()
        b0 = subprocess.run(self.git + ["rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
        self.assertEqual(self.record(self.gates(), b0, self.c1).returncode, 0)   # V-01 ..b0
        _w(os.path.join(self.tmp, "src", "a.py"), "x = 2\n")
        c2 = self.commit("c2")
        _w(os.path.join(self.tmp, "src", "a.py"), "x = 3\n")
        c3 = self.commit("c3")
        r = self.record(self.gates(), c3, c2)                                     # b0..c2 가 빠진다
        self.assertEqual(r.returncode, 2)
        self.assertIn("검증 없이 빠진다", r.stderr)
        self.assertEqual(self.record(self.gates(), c3, b0).returncode, 0)        # V-02 b0..c3
        subprocess.run(self.git + ["checkout", "-q", "--detach", b0], check=True, timeout=60)
        _w(os.path.join(self.tmp, "src", "a.py"), "x = 3\n")
        sq = self.commit("squash")                                                # c3 의 자손이 아니고 코드는 같다
        _w(os.path.join(self.tmp, "src", "a.py"), "x = 4\n")
        z = self.commit("next")
        r = self.record(self.gates(), z, c3)                                      # 장부 head(c3)를 base 로 — 조상은 아니다
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotEqual(sq, z)

    def test_code_paths_covering_ledger_and_header_order(self):
        self.edit(self.cfgp, 'code_paths = ["src"]', 'code_paths = ["src", "docs"]')
        c2 = self.commit("cfg")
        self.assertEqual(self.record(self.gates(), c2, self.c1).returncode, 0)
        self.commit("ledger")                                                     # docs/ 안의 장부만 바꾼 커밋
        self.assertEqual(self.item4()[0], "✓")
        led = os.path.join(self.tmp, "docs", "cld-verify-ledger.md")
        text = Path(led).read_text(encoding="utf-8")
        _w(led, "﻿" + text)                                                # PowerShell 이 붙이는 BOM
        from cldlib import ledger
        self.assertEqual(len(ledger.rows(ledger.read(self.cfg())[1])), 1)        # BOM 을 떼고 읽는다
        swapped = text.replace("| ID | 날짜 | 범위 |", "| ID | 범위 | 날짜 |", 1)  # 칸 순서가 다른 손 장부
        with self.assertRaises(ledger.LedgerError):
            ledger.append(swapped, tuple("x" * 10))

    def test_tree_evidence_source_root_and_doc_case(self):
        from cldlib import evidence
        g = self.gates("--tree", "HEAD")
        js = json.loads(Path(g, "summary.json").read_text(encoding="utf-8"))
        self.assertTrue(evidence._same_dir(js["source_root"], self.tmp))
        self.assertNotEqual(os.path.normcase(js["root"]), os.path.normcase(self.tmp))
        js["source_root"], js["git_prefix"] = os.path.join(self.tmp, "other"), "other/"
        _w(os.path.join(g, "summary.json"), json.dumps(js, ensure_ascii=False))
        r = _run(["check", "--gates", g], self.tmp)
        self.assertIn("다른 설정 루트", r.stdout)
        r = _run(["ship", "check", "0.1.0", "--gates", g], self.tmp)
        self.assertIn("5 ✗ 게이트 증거: 다른 설정 루트", r.stdout)
        r = self.record(g)
        self.assertEqual(r.returncode, 1)
        self.assertIn("다른 설정 루트", r.stderr)
        del js["source_root"]                                                     # S3 판의 --tree 증거
        _w(os.path.join(g, "summary.json"), json.dumps(js, ensure_ascii=False))
        self.assertIn("source_root 없음", _run(["check", "--gates", g], self.tmp).stdout)
        self.assertTrue(evidence._same_dir(self.tmp, os.path.join(self.tmp, "src", "..")))
        rel = os.path.relpath(self.cl, self.tmp).replace("\\", "/")
        self.edit(self.cfgp, 'changelog = "CHANGELOG.md"', 'changelog = "changelog.md"')   # 대소문자만 다른 설정 철자
        if os.path.exists(os.path.join(self.tmp, "changelog.md")):                         # 대소문자를 가리지 않는 파일 시스템
            self.assertEqual(_marks(_run(["check"], self.tmp).stdout)[4], ["✗"])          # ℹ 가 아니라 HEAD 와 대 봤다
        self.assertEqual(rel, "CHANGELOG.md")

    def test_untracked_missing_file_keeps_digest(self):
        import hashlib
        from cldlib import tree
        h = hashlib.sha256()
        tree._hash_untracked(self.tmp, b"gone.txt\0sub/\0", h)                  # 목록 뒤 사라진 파일 · 안쪽 저장소
        self.assertEqual(len(h.hexdigest()), 64)
        self.assertTrue(tree.HEX_RE.fullmatch("a" * 64))                          # SHA-256 저장소의 전체 해시
        subprocess.run(self.git + ["branch", "abcd1234"], check=True, timeout=60)   # 16진 글자로만 된 가지 이름
        with self.assertRaises(tree.TreeError):
            tree.fixed_commit(self.tmp, "abcd1234")
        bad = os.path.join(self.tmp, "VERSION", "ev").replace("\\", "/")          # 파일 아래 폴더 — 만들 수 없다
        self.edit(self.cfgp, "heavy_processes = []", f'heavy_processes = []\nevidence_dir = "{bad}"')
        r = _run(["verify", "scope", self.c1], self.tmp)
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("evidence_dir", r.stderr)
        self.assertNotIn("Traceback", r.stderr)


class TestS4ReviewCriteria(_S4Repo):
    def test_exact_completion_criteria_heading(self):
        self.real_change()
        self.append(self.plan, "\n## 9. 부록\n\n#### 완료 기준 측정 방법\n\n- 게이트로 잰다.\n")   # 더 깊은 «완료 기준» 머리
        self.commit("deeper heading")
        self.edit(self.plan, "| 1 | | |", "| 1 | 시험이 통과한다 | unittest |")       # §0.2 를 고쳤다
        r = _run(["check"], self.tmp)
        line6 = next(l for l in r.stdout.splitlines() if l.startswith("  6 "))
        self.assertIn("⚠", line6)
        self.assertIn("완료 기준", line6)


class TestS4ReviewSchedule(unittest.TestCase):
    """S4 검토가 찾은 것 — «실제» 칸 없는 표 · MM-DD 의 해 · «1-2일»."""

    def test_dates(self):
        import datetime
        no_actual = "| 순번 | Phase | 무엇 | 목표일 | 상태 |\n|---|---|---|---|---|\n| ① | P1 | a | 11-01 | 완료 |\n"
        self.assertEqual(status.schedule_late(no_actual, datetime.date(2026, 12, 7)), [])
        t = ("| 단계 | 목표일 | 실제 |\n|---|---|---|\n| S5 | 01-05 | |\n| V2 | 착수 뒤 1-2일 | |\n| S9 | 12-20 | |\n")
        self.assertEqual(status.schedule_late(t, datetime.date(2026, 12, 30)), [("S9", 10)])   # 01-05 는 내년이다
        self.assertEqual(status.schedule_late(t, datetime.date(2027, 1, 7)), [("S5", 2), ("S9", 18)])   # 12-20 은 작년이다
        glued = "| 단계 | 목표일 | 실제 |\n|---|---|---|\n| A | 12-01까지 | |\n| B | 2026-12-02(화) | |\n| C | 착수 뒤 10-12일 | |\n"
        self.assertEqual(status.schedule_late(glued, datetime.date(2026, 12, 7)), [("A", 6), ("B", 5)])   # 붙은 한글 · 기간


class TestS6CheckEntryT23(_S4Repo):
    """S6 T-23(0.3.1): check 1 은 HEAD 판과 같은 인수인계 항목을 ✗ 로 낸다 — 커밋 단계 세션이 `handover new` 를 빠뜨린 공허 통과."""

    def check(self, *args: str) -> tuple[int, dict[int, list[str]], str]:
        r = _run(["check", *args], self.tmp)
        self.assertIn(r.returncode, (0, 1), r.stderr)
        return r.returncode, _marks(r.stdout), r.stdout

    def line(self, out: str, no: int) -> str:
        return next(l for l in out.splitlines() if l.startswith(f"  {no} "))

    def c1_committed(self) -> None:
        """커밋 단계 C1 세션이 항목 «P1 C1» 을 넣고 커밋했다."""
        _w(self.ho, _filled(Path(self.ho).read_text(encoding="utf-8"), "P1 C1"))
        self.commit("P1 C1")

    def c2_work(self) -> None:
        """C2 세션의 코드 · 계획 행(P1 을 나눠 쓴다) · CHANGELOG 변경 — 인수인계는 손대지 않았다."""
        _w(os.path.join(self.tmp, "src", "a.py"), "x = 3\n")
        self.edit(self.plan, "| 1 | 대기 |", "| 1 | 진행 |")
        self.append(self.cl, "\n- C2 변경\n")

    def test_commit_step_without_entry_fails(self):
        """T-23 사실 4 의 재현. 0.3.0 은 1 ~ 7 이 모두 ✓ · exit 0 이었다."""
        self.c1_committed()
        self.c2_work()
        rc, m, out = self.check("--gates", self.gates())
        self.assertEqual((rc, m[1], m[3], m[4], m[5]), (1, ["✗"], ["✓"], ["✓"], ["✓"]), out)
        self.assertIn("항목 P1 C1", out)
        self.assertIn("이번 세션의 항목이 아니다", self.line(out, 1))
        self.assertEqual(self.check("--phase", "P1 C2")[1][1], ["✗"])               # 그 단계 항목이 없다
        _w(self.ho, _filled(Path(self.ho).read_text(encoding="utf-8"), "P1 C2"))    # handover new 로 이 단계 항목을 넣었다
        rc, m, out = self.check("--gates", self.gates())
        self.assertEqual((rc, m[1], m[2]), (0, ["✓"], ["✓"]), out)
        self.assertIn("P1 C2 · 네 칸 OK", self.line(out, 1))

    def test_redo_same_step_edits_entry(self):
        """같은 커밋 단계를 다시 한 세션은 그 항목을 고친다(✓). 빈 줄 · 줄 끝 공백만 바꾼 것은 고친 것이 아니다(✗)."""
        self.c1_committed()
        self.c2_work()
        text = Path(self.ho).read_text(encoding="utf-8")
        i = text.index("## P1 C1.")
        self.assertLess(i, text.index("## P1."))
        _w(self.ho, text[:i] + text[i:].replace("### 되돌리는 법\n", "### 되돌리는 법   \n\n\n", 1))
        self.assertEqual(self.check()[1][1], ["✗"])
        _w(self.ho, text[:i] + text[i:].replace("독립 검증: 출하 전으로 미룸 — 시험", "독립 검증: 출하 전으로 미룸 — 시험(다시 함)", 1))
        rc, m, out = self.check()
        self.assertEqual(m[1], ["✓"], out)
        self.assertIn("P1 C1 · 네 칸 OK", self.line(out, 1))

    def test_unverifiable_handover_is_info(self):
        """HEAD 판과 대 보지 못하면(git 밖 문서 · HEAD 에 없는 문서) ✓ 가 아니라 ℹ 다."""
        notes = tempfile.mkdtemp(prefix="cld_s6notes_")
        self.addCleanup(shutil.rmtree, notes, True)
        ext = os.path.join(notes, "handover.md").replace("\\", "/")
        shutil.copy(self.ho, ext)
        rel = os.path.relpath(self.ho, self.tmp).replace("\\", "/")
        self.edit(self.cfgp, f'"{rel}"', f'"{ext}"')
        rc, m, out = self.check()
        self.assertEqual(m[1], ["ℹ"], out)
        self.assertIn("git 밖 문서", self.line(out, 1))
        shutil.copy(self.ho, os.path.join(self.tmp, "docs", "new_handover.md"))       # 저장소 안 · 추적 안 한 새 문서
        self.edit(self.cfgp, f'"{ext}"', '"docs/new_handover.md"')
        rc, m, out = self.check()
        self.assertEqual(m[1], ["ℹ"], out)
        self.assertIn("HEAD 에 new_handover.md 가 없다", self.line(out, 1))

    def test_compare_is_the_chosen_entry_only(self):
        """같은 id 항목끼리 · 그 항목 구간만 대 본다(S6 검토 돌연변이: 문서 전체 · HEAD 맨 위 항목 · --phase 건너뜀 · 머리 줄 뺌)."""
        self.c1_committed()
        self.c2_work()
        text = Path(self.ho).read_text(encoding="utf-8")
        j, k = text.index("## P1 C1."), text.index("## P1.")
        _w(self.ho, text[:k] + text[k:].replace("독립 검증: 출하 전으로 미룸 — 시험", "독립 검증: 출하 전으로 미룸 — 시험(옛 항목 고침)", 1))
        self.assertEqual(self.check()[1][1], ["✗"])                     # 아래 항목만 고쳤다 — 맨 위 P1 C1 은 그대로
        _w(self.ho, text)
        self.assertEqual(self.check("--phase", "P1")[1][1], ["✗"])      # 이미 있던 항목을 --phase 로 골랐다
        e = text.find("\n## ", k + 3) + 1 or len(text)
        _w(self.ho, text[:j] + text[k:e] + text[j:k] + text[e:])        # 순서만 바꿨다 — 맨 위 P1 은 HEAD 의 P1 과 같다
        rc, m, out = self.check()
        self.assertEqual(m[1], ["✗"], out)
        self.assertIn("항목 P1\n", out)
        _w(self.ho, text.replace("## P1 C1. 제목", "## P1 C1. 제목 고침", 1))    # 머리 줄만 고쳐도 고친 것이다
        self.assertEqual(self.check()[1][1], ["✓"])

    def test_head_without_marker_compares_same_id_section(self):
        """HEAD 판에 표식이 없어도(도입 때 표식을 손으로 넣는 커밋) 같은 id 절과 대 본다 — 항목이 그대로면 ✗(S6 검토)."""
        text = Path(self.ho).read_text(encoding="utf-8")
        self.assertIn(handover.MARKER + "\n", text)
        _w(self.ho, text.replace(handover.MARKER + "\n", "", 1))
        self.commit("no marker")
        _w(self.ho, text)
        rc, m, out = self.check()
        self.assertEqual(m[1], ["✗"], out)
        self.assertIn("이번 세션의 항목이 아니다", self.line(out, 1))
        self.assertIn("--title <제목>", self.line(out, 1))
        above = text.replace(handover.MARKER + "\n", "", 1)                       # HEAD 에서 항목이 표식 위에 있었고 표식만 옮겼다
        i = above.rindex("## 변경 이력")
        _w(self.ho, above[:i] + handover.MARKER + "\n\n" + above[i:])
        self.commit("entry above marker")
        _w(self.ho, text)
        self.assertEqual(self.check()[1][1], ["✗"])

    def test_unread_new_head_shows_cause(self):
        """새 항목 머리를 못 읽는 꼴로 쓰면 ✗ 문구가 못 읽는 머리를 함께 보인다(S6 검토)."""
        self.c1_committed()
        self.c2_work()
        text = Path(self.ho).read_text(encoding="utf-8")
        _w(self.ho, text.replace(handover.MARKER + "\n", handover.MARKER + "\n\n## P1 C2 — 둘째 단계\n\n없음\n", 1))
        rc, m, out = self.check()
        self.assertEqual(m[1], ["✗"], out)
        self.assertIn("못 읽는 머리 1개: «P1 C2 — 둘째 단계»", self.line(out, 1))


class TestS6GateExpectT28(InitedRepo):
    """S6 T-28(0.3.1): expect 도 읽을 때 꼴을 본다 · 설정 틀의 unittest 예가 실제 unittest 출력에서 모두 건너뜀을 잡는다."""

    def setUp(self) -> None:
        super().setUp()
        self.cfgp = os.path.join(self.tmp, ".cld", "config.toml")
        self.good = Path(self.cfgp).read_text(encoding="utf-8")

    def test_expect_shape_is_config_error(self):
        """0.3.0: 목록은 글자 클래스 정규식이 되어 늘 통과 · 틀린 정규식과 빈 목록은 judge 의 트레이스백 · 수는 글자로 FAIL."""
        gate = '\n[[gates]]\nname = "g"\ncmd = ["python", "-c", "print(1)"]\nexpect = {}\n'
        for bad in ("['불일치 0']", "[]", "'PASS('", "0", "false"):
            _w(self.cfgp, self.good + gate.format(bad))
            with self.assertRaises(config.ConfigError, msg=bad) as cm:
                self.cfg()
            self.assertIn("게이트 g expect", str(cm.exception))
            r = _run(["gates", "list"], self.tmp)
            self.assertEqual(r.returncode, 2, (bad, r.stdout, r.stderr))
            self.assertIn("expect", r.stderr)
        _w(self.cfgp, self.good + gate.format("'(?s)R0 정상.*R6 정상'"))
        self.assertEqual(self.cfg().gates[0].expect, "(?s)R0 정상.*R6 정상")        # 문자열 정규식은 그대로 읽는다
        _w(self.cfgp, self.good + '\n[[gates]]\nname = "g"\ncmd = ["python", "-c", "print(1)"]\n')
        self.assertEqual(self.cfg().gates[0].expect, "")                           # 키가 없으면 0.2.x 와 같다

    def test_template_example_on_real_unittest_output(self):
        """T-28 사실 9 ~ 13: 모두 건너뜀 셋은 FAIL · 통과와 일부 건너뜀은 PASS · 시험이 찍은 « in » 없는 Ran 글 · 줄 중간의 Ran 글은 세지 않는다."""
        from cldlib import gates
        tmpl = Path(ROOT, "templates", "config.toml").read_text(encoding="utf-8")
        block = tmpl[tmpl.index("# [[gates]]"):]
        _w(self.cfgp, self.good + "\n" + "\n".join(l[2:] for l in block.splitlines() if l.startswith("# ")) + "\n")
        g = self.cfg().gates[0]
        head = "import unittest\n\n"
        two = "    def test_a(self):\n        pass\n\n    def test_b(self):\n        pass\n"
        cases = {
            "통과": (head + "class T(unittest.TestCase):\n" + two, True),
            "일부 건너뜀": (head + "class T(unittest.TestCase):\n" + two.replace("    def test_b", "    @unittest.skip('x')\n    def test_b"), True),
            "클래스 skip": (head + "@unittest.skip('x')\nclass T(unittest.TestCase):\n" + two, False),
            "setUp SkipTest": (head + "class T(unittest.TestCase):\n    def setUp(self):\n        raise unittest.SkipTest('x')\n\n" + two, False),
            "모듈 SkipTest": (head + "raise unittest.SkipTest('x')\n", False),
            # S12 · T-41 ①: 0.4.0 틀(비 -v 요약 줄)이 틀리던 묶음 — setUpClass SkipTest 는 Ran 에 없고 subTest 건너뜀은 하나씩 센다
            "setUpClass SkipTest + 다른 클래스 통과": (head + "class S(unittest.TestCase):\n    @classmethod\n    def setUpClass(cls):\n"
                                                 "        raise unittest.SkipTest('x')\n\n    def test_s(self):\n        pass\n\n"
                                                 "class T(unittest.TestCase):\n    def test_a(self):\n        pass\n", True),
            "setUpClass SkipTest + 데코 skip 둘": (head + "class S(unittest.TestCase):\n    @classmethod\n    def setUpClass(cls):\n"
                                              "        raise unittest.SkipTest('x')\n\n    def test_s(self):\n        pass\n\n"
                                              "class T(unittest.TestCase):\n" + two.replace("    def test_", "    @unittest.skip('y')\n    def test_"), False),
            "subTest 모두 건너뜀": (head + "class T(unittest.TestCase):\n    def test_a(self):\n        for i in range(2):\n"
                                "            with self.subTest(i=i):\n                self.skipTest('x')\n", False),
            "통과 시험이 stderr 에 씀": (head + "import sys\n\nclass T(unittest.TestCase):\n    def test_a(self):\n"
                                    "        sys.stderr.write('note\\n')\n", True),
            "expectedFailure 와 통과": (head + "class T(unittest.TestCase):\n    @unittest.expectedFailure\n    def test_x(self):\n"
                                     "        self.fail('x')\n\n    def test_a(self):\n        pass\n", True),
            "0 시험": (None, False),
            "시험이 찍은 Ran 글": (head + "class T(unittest.TestCase):\n    def test_a(self):\n        print('Ran 99 tests')\n"
                                  "        print('결과: Ran 98 tests in 1.0s')\n", True),
        }
        for what, (src, want) in cases.items():
            with self.subTest(what):
                d = tempfile.mkdtemp(prefix="cld_s6ut_")
                self.addCleanup(shutil.rmtree, d, True)
                os.makedirs(os.path.join(d, "tests"))
                if src is not None:
                    _w(os.path.join(d, "tests", "test_x.py"), src)
                log = os.path.join(d, "out.log")
                with open(log, "wb") as f:                                            # gates._run_one 처럼 stdout + stderr 를 한 로그에
                    p = subprocess.run([sys.executable, *g.cmd[1:]], cwd=d, stdout=f, stderr=subprocess.STDOUT, timeout=120,
                                       env=dict(os.environ, **dict(g.env)))      # 틀의 env(PYTHONIOENCODING · PYTHON_COLORS)
                text = Path(log).read_bytes().decode("utf-8", errors="replace")
                ok, note, n = gates.judge(g, p.returncode, False, text)
                self.assertEqual(ok, want, (note, text))
                if what.endswith("skip") or what.endswith("SkipTest") or not want and what != "0 시험":
                    self.assertTrue(note.startswith("기대 문구 없음"), note)   # S12 · T-41 ①: 통과 줄이 없다(0.4.0 틀은 «금지 문구»)
                if what == "시험이 찍은 Ran 글":
                    self.assertEqual(n, 1, text)                                     # 줄 머리의 unittest 요약만 센다
                    self.assertEqual(gates._count(r"Ran (\d+) tests?", text)[0], 98, text)   # 0.3.0 틀의 count 는 찍은 글을 셌다


class TestS6EtalsFormsT29(_S4Repo):
    """S6 T-29(0.3.1): ETALS 문서 꼴 — Phase 칸 앞 순번 기호 · 하이픈 커밋 단계. 정확한 행을 먼저 찾으므로 지금 맞는 id 는 그대로다."""

    TABLE = "| 순번 | Phase | 무엇 | 게이트 | 세션 | 상태 |\n|---|---|---|---|---|---|\n| ① | P1 | | | 1 | 대기 |\n"
    FRAMEALIGN = ("| Phase | 내용 | 게이트 | 세션 | 상태 |\n|---|---|---|---|---|\n"
                  "| ④ P4 C2 | 앞 단계 | g | 1 | 완료(abc) |\n| ④ P4 검증 | 검증 | g | 1 | 완료(def) |\n"
                  "| ⑤ P5 C2 | 이번 단계 | g | 1 | 대기 |\n")

    def check3(self) -> str:
        r = _run(["check"], self.tmp)
        self.assertIn(r.returncode, (0, 1), r.stderr)
        return next(l for l in r.stdout.splitlines() if l.startswith("  3 "))

    def test_ordinal_phase_cell(self):
        """framealign 꼴(순번 열 없음 · Phase 칸 «⑤ P5 C2»). 0.3.0: check 3 ✗ «P5 C2 행이 없다» · «다음: ⑤ P5 C2 ⑤ P5 C2» · «## ⑤.» 안내."""
        self.edit(self.plan, self.TABLE, self.FRAMEALIGN)
        self.commit("framealign table")
        _w(self.ho, _filled(Path(self.ho).read_text(encoding="utf-8"), "P5 C2"))
        self.edit(self.plan, "| 1 | 대기 |", "| 1 | 진행 |")
        line = self.check3()
        self.assertIn("3 ✓", line)
        self.assertIn("P5 C2 «대기» → «진행»", line)
        rows = status.phase_rows(Path(self.plan).read_text(encoding="utf-8"))
        self.assertEqual([(r.order, r.phase) for r in rows], [("④", "P4 C2"), ("④", "P4 검증"), ("⑤", "P5 C2")])
        self.assertEqual([(r.order, r.phase) for r in status.phase_rows("| Phase | 상태 |\n|---|---|\n| ⑥ | 대기 |\n| P7 | 대기 |\n")],
                         [("⑥", "⑥"), ("P7", "P7")])                                # 기호만 든 칸 · 기호 없는 칸은 그대로
        out = status.render(self.cfg(), status.collect(self.cfg()))
        self.assertIn("다음: ⑤ P5 C2 — 이번 단계", out)
        self.assertIn("`## P5 C2. …` 절", out)
        self.assertNotIn("## ⑤.", out)

    def test_hyphen_commit_step_and_exact_row_first(self):
        """web3d 꼴(`## P1-C1.` · 행 P1) ✓. autocalib 꼴(`## P1 C2.` · 행 P1)은 그대로 ✓. 정확한 행이 있으면 그 행이다."""
        from cldlib import checks
        _w(self.ho, _filled(Path(self.ho).read_text(encoding="utf-8"), "P1-C1"))
        self.edit(self.plan, "| 1 | 대기 |", "| 1 | 진행 |")
        line = self.check3()
        self.assertIn("3 ✓", line)
        self.assertIn("P1 «대기» → «진행»", line)
        text = Path(self.ho).read_text(encoding="utf-8")
        _w(self.ho, text.replace("## P1-C1.", "## P1 C2.", 1))
        self.assertIn("3 ✓ 계획 행: P1 «대기» → «진행»", self.check3())
        rows = [status.PhaseRow("①", "P1", "", "대기"), status.PhaseRow("②", "P1-C1", "", "진행"), status.PhaseRow("③", "4M", "", "대기")]
        self.assertEqual(checks._row(rows, "P1-C1").phase, "P1-C1")
        self.assertEqual(checks._row(rows[:1], "P1-C1").phase, "P1")
        self.assertEqual(checks._row(rows, "P1-C2b").phase, "P1")
        self.assertEqual(checks._row(rows, "4M-C1").phase, "4M")
        self.assertIsNone(checks._row(rows[:1], "P1-X1"))
        self.assertIsNone(checks._row(rows[:1], "P2-C1"))

    def test_new_exact_hyphen_row_is_new_row(self):
        """이번 변경이 정확한 행 `P1-C2` 를 새로 더하면 HEAD 의 `P1` 행과 대 보지 않는다 — «새 행» ✓(0.3.0 과 같다 · S6 검토)."""
        from cldlib import checks
        self.edit(self.plan, "| ① | P1 | | | 1 | 대기 |\n", "| ① | P1 | | | 1 | 대기 |\n| ② | P1-C2 | | | 1 | 대기 |\n")
        _w(self.ho, _filled(Path(self.ho).read_text(encoding="utf-8"), "P1-C2"))
        self.assertIn("3 ✓ 계획 행: P1-C2 새 행 · 상태 «대기»", self.check3())
        self.assertIsNone(checks._row([status.PhaseRow("①", "P1", "", "대기")], "P1-C2", hyphen=False))

    def test_ordinal_id_commit_step_kept(self):
        """칸 전체가 읽히는 id 면(순번 기호가 id 인 커밋 단계 `① C2`) 기호를 떼지 않는다 — 0.3.0 처럼 정확한 행이다(S6 검토)."""
        self.edit(self.plan, self.TABLE, "| 순번 | Phase | 무엇 | 게이트 | 세션 | 상태 |\n|---|---|---|---|---|---|\n"
                  "| 1 | ① | 준비 | | 1 | 완료(abc) |\n| 2 | ① C2 | 둘 | | 1 | 대기 |\n")
        self.commit("ordinal ids")
        _w(self.ho, _filled(Path(self.ho).read_text(encoding="utf-8"), "① C2"))
        self.edit(self.plan, "| 1 | 대기 |", "| 1 | 진행 |")
        self.assertIn("3 ✓ 계획 행: ① C2 «대기» → «진행»", self.check3())
        rows = status.phase_rows("| Phase | 상태 |\n|---|---|\n| ① C2 | 대기 |\n| Ⓐ C1 | 대기 |\n| ⑤ P5 C2 | 대기 |\n")
        self.assertEqual([(r.order, r.phase) for r in rows], [("① C2", "① C2"), ("Ⓐ C1", "Ⓐ C1"), ("⑤", "P5 C2")])


class TestS6StatusT29(InitedRepo):
    """S6 T-29(0.3.1): 울타리 경고는 삼켜진 머리만 · 세션 시작 문맥을 잘라도 장부 줄이 남는다."""

    SECOND = TestDocsets.SECOND

    def test_unfenced_section_without_body_is_not_fence_warning(self):
        """틀의 `## 1. 공통 블록` 은 울타리 밖 절이다. 0.3.0 은 «머리가 울타리 안에 있다» 로 오진했다(삼켜진 머리는 TestCommitStepId)."""
        cfg = self.cfg()
        plan = cfg.path(cfg.master_plan)
        Path(plan).write_text(Path(plan).read_text(encoding="utf-8").replace("| P1 |", "| 1 |", 1), encoding="utf-8")
        st = status.collect(self.cfg())
        self.assertIs(st.prompt_section, False)
        self.assertFalse(any("울타리" in n for n in st.notes), st.notes)
        self.assertIn("`## 1. …` 절(```cld-body 를 가진 절)이 없다", status.render(self.cfg(), st))

    def test_session_start_cap_keeps_ledger_line(self):
        cfg = self.cfg()
        os.makedirs(os.path.join(self.tmp, "docs2"))
        Path(self.tmp, "docs2", "plan.md").write_text(
            "# 둘째\n\n| 순번 | Phase | 무엇 | 상태 |\n|---|---|---|---|\n| ① | Q1 | 둘째 일 | 대기 |\n", encoding="utf-8")
        shutil.copy(cfg.path(cfg.session_prompts), os.path.join(self.tmp, "docs2", "prompts.md"))
        shutil.copy(cfg.path(cfg.handover), os.path.join(self.tmp, "docs2", "handover.md"))
        self.cfgp = os.path.join(self.tmp, ".cld", "config.toml")
        self.good = Path(self.cfgp).read_text(encoding="utf-8")
        Path(self.cfgp).write_text(self.good + self.SECOND, encoding="utf-8")
        ev = json.dumps({"cwd": self.tmp})
        ctx = json.loads(_run(["hook", "session-start"], self.tmp, ev).stdout)["hookSpecificOutput"]["additionalContext"]
        cfg = self.cfg()
        repo = status.collect_repo(cfg)
        self.assertIn("검증 장부", repo)
        self.assertTrue(ctx.startswith(status.render_all(cfg, status.collect_all(cfg), short=True, repo=repo) + "\n  폐루프:"), ctx)   # 안 잘리면 출력이 그대로다
        many = "".join(self.SECOND.replace("second", f"s{i:03d}") for i in range(150))
        Path(self.cfgp).write_text(self.good + many, encoding="utf-8")
        ctx = json.loads(_run(["hook", "session-start"], self.tmp, ev).stdout)["hookSpecificOutput"]["additionalContext"]
        self.assertLessEqual(len(ctx), hooks.CONTEXT_MAX)
        self.assertLess(ctx.index("잘렸다"), ctx.index("  " + repo), ctx[-600:])              # 0.3.0: 장부 줄이 먼저 잘렸다
        self.assertLess(ctx.index("  " + repo), ctx.index("폐루프: 마스터 세션"))

    def test_swallowed_head_colliding_with_unfenced_section(self):
        """Phase `1` 머리가 울타리에 삼켜지면 틀의 `## 1. 공통 블록` 이 울타리 밖에 있어도 울타리 경고다(수로 가른다 · S6 검토)."""
        cfg = self.cfg()
        plan, sp = cfg.path(cfg.master_plan), cfg.path(cfg.session_prompts)
        Path(plan).write_text(Path(plan).read_text(encoding="utf-8").replace("| P1 |", "| 1 |", 1), encoding="utf-8")
        text = Path(sp).read_text(encoding="utf-8")
        self.assertIn("## P1. ", text)
        Path(sp).write_text(text.replace("## P1. ", "```text\n열린 울타리\n\n## 1. ", 1), encoding="utf-8")
        st = status.collect(self.cfg())
        self.assertTrue(any("`## 1. …` 머리가 울타리 안에 있다" in n for n in st.notes), st.notes)

    def test_session_start_long_ledger_line_stays_under_cap(self):
        """장부 줄이 아주 길어도 세션 시작 문맥은 상한 안이고 상태 머리가 남는다(장부 줄도 자른다 · S6 검토)."""
        import contextlib
        orig, buf = status.collect_repo, io.StringIO()
        try:
            status.collect_repo = lambda _cfg: "⚠ " + "가" * 5000
            with contextlib.redirect_stdout(buf):
                old, sys.stdin = sys.stdin, io.StringIO(json.dumps({"cwd": self.tmp}))
                try:
                    hooks.session_start()
                finally:
                    sys.stdin = old
        finally:
            status.collect_repo = orig
        ctx = json.loads(buf.getvalue())["hookSpecificOutput"]["additionalContext"]
        self.assertLessEqual(len(ctx), hooks.CONTEXT_MAX)
        self.assertIn("[closed-loop-dev]", ctx)


class TestS7CheckEntryT39(_S4Repo):
    """S7 T-39: check 1 은 지금 판과 HEAD 판 구간을 같은 규칙으로 자른다 — 0.3.1(S6)의 비대칭 자르기가 남긴 공허 통과 두 꼴(V3)."""

    def mark1(self) -> list[str]:
        r = _run(["check"], self.tmp)
        self.assertIn(r.returncode, (0, 1), r.stderr)
        return _marks(r.stdout)[1]

    def test_fenced_marker_in_entry(self):
        """꼴 ㉮(V3 L8-F1): 항목 안에 울타리로 인용한 표식 줄이 있어도 안 고친 항목은 ✗ 다. 인용에서 자르지 않으므로 그 뒤 글을 고치면 ✓ 다."""
        text = Path(self.ho).read_text(encoding="utf-8")
        i = text.index("## P1.")
        quoted = text[:i] + text[i:].replace("### 되돌리는 법\n", f"```\n{handover.MARKER}\n```\n\n### 되돌리는 법\n", 1)
        _w(self.ho, quoted)
        self.commit("quote marker in entry")
        self.assertEqual(self.mark1(), ["✗"])
        _w(self.ho, quoted.replace("독립 검증: 출하 전으로 미룸 — 시험", "독립 검증: 출하 전으로 미룸 — 시험(고침)", 1))
        self.assertEqual(self.mark1(), ["✓"])

    def test_quoted_marker_forms_are_body(self):
        """항목 안의 표식 인용은 꼴과 상관없이 본문이다 — 안 고치면 같고(✗), 인용 뒤만 고쳐도 다르다(✓). 자르는 줄은 문서의 표식뿐이다.

        S7 검토: 울타리 밖 표식에서 자르면 목록 안 들여쓴 울타리 · 4칸 코드 · 정보 문자열에 빈칸이 든 울타리 · 맨 둘째 표식이
        울타리 밖으로 읽혀 인용 뒤 고침이 거짓 ✗ 였다(``mdtext.FENCE_RE`` 는 0칸 · 빈칸 없는 정보 문자열만 울타리로 본다).
        """
        from cldlib import checks
        text = Path(self.ho).read_text(encoding="utf-8")
        i = text.index("## P1.")
        forms = {"목록 안 울타리": f"- 인용:\n\n   ```\n   {handover.MARKER}\n   ```\n", "4칸 코드": f"    {handover.MARKER}\n",
                 "빈칸 든 정보 문자열": f"```text 예시\n{handover.MARKER}\n```\n", "맨 둘째 표식": f"{handover.MARKER}\n"}
        orig = checks._at_head
        self.addCleanup(setattr, checks, "_at_head", orig)
        for name, quote in forms.items():
            head = text[:i] + text[i:].replace("### 되돌리는 법\n", quote + "\n### 되돌리는 법\n", 1)
            edited = head.replace("독립 검증: 출하 전으로 미룸 — 시험", "독립 검증: 출하 전으로 미룸 — 시험(고침)", 1)
            checks._at_head = lambda _p, h=head: (h, "")
            self.assertEqual(checks._entry_unchanged(self.ho, head, "P1"), (True, ""), name)
            self.assertEqual(checks._entry_unchanged(self.ho, edited, "P1"), (False, ""), name)

    def test_marker_moved_above_entry(self):
        """꼴 ㉯(V3 L2-F1): HEAD 가 «항목 · 표식 · ---» 이고 표식 줄만 항목 위로 옮겼으면 ✗ 다(구간 끝 --- 를 두 판에서 똑같이 뗀다)."""
        text = Path(self.ho).read_text(encoding="utf-8")
        self.assertIn(handover.MARKER + "\n\n## P1.", text)
        above = text.replace(handover.MARKER + "\n\n", "", 1)
        i = above.rindex("\n---\n")                                                # 틀의 «변경 이력» 앞 구분선
        _w(self.ho, above[:i] + "\n" + handover.MARKER + "\n" + above[i:])
        self.commit("entry above marker before rule")
        _w(self.ho, text)
        self.assertEqual(self.mark1(), ["✗"])

    def test_fallback_matches_second_same_id_section(self):
        """HEAD 판을 항목으로 못 읽으면 같은 id 절 모두와 댄다 — 틀의 `## 1. 쓰는 법` 뒤 둘째 절과 같아도 ✗ 다(T-39 사실 7)."""
        text = Path(self.ho).read_text(encoding="utf-8").replace("## P1. ", "## 1. ", 1)
        self.assertEqual([s.title for s in mdtext.sections(text) if s.id == "1"][1:], ["제목 (**진행 중 — 2026-12-07**)"])
        _w(self.ho, text.replace(handover.MARKER + "\n", "", 1))
        self.commit("no marker · id 1")
        _w(self.ho, text)
        self.assertEqual(self.mark1(), ["✗"])


class TestS7UpgradeConfigT40(unittest.TestCase):
    """S7 T-40: 갱신 입구 둘(init --upgrade-harness 단독 · install.py 재실행)은 이 판이 설정을 못 읽으면 거부한다(exit 2 · 사본 그대로).

    0.3.0 이 받던 목록 ``expect`` 를 0.3.1 은 설정 오류로 본다. 그대로 올리면 가드가 기본 규칙으로 돌아 ``extra_deny`` 가 꺼졌다(V3).
    """

    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp(prefix="cld_s7up_")

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def installed(self, expect: str) -> Path:
        """복사 설치 뒤 하네스 사본 판을 0.3.0 으로 적고, 게이트 ``expect`` 와 ``extra_deny`` 를 둔다. 재실행이 다시 까는 사본 하나를 지운다."""
        from cldlib import __version__
        self.assertEqual(_install(self.tmp).returncode, 0)
        init_py = Path(self.tmp, ".cld", "harness", "cldlib", "__init__.py")
        _w(str(init_py), init_py.read_text(encoding="utf-8").replace(f'"{__version__}"', '"0.3.0"'))
        cfgp = Path(self.tmp, ".cld", "config.toml")
        t = cfgp.read_text(encoding="utf-8")
        self.assertIn("\nextra_deny = []", t)
        t = t.replace("\nextra_deny = []", "\nextra_deny = ['\\bpip\\s+install\\b']", 1)
        _w(str(cfgp), t + f'\n[[gates]]\nname = "unit"\ncmd = ["python", "-c", "print(1)"]\nexpect = {expect}\n')
        agent = Path(self.tmp, ".claude", "agents", "cld-reviewer.md")
        agent.unlink()
        return agent

    def snapshot(self) -> dict[str, bytes]:
        return {os.path.relpath(os.path.join(b, f), self.tmp): Path(b, f).read_bytes()
                for b, _d, fs in os.walk(self.tmp) if "__pycache__" not in b for f in fs}

    def test_list_expect_refuses_both_paths(self):
        self.installed('["OK"]')
        before = self.snapshot()
        r = _run(["init", "--target", self.tmp, "--upgrade-harness"], self.tmp)
        self.assertEqual(r.returncode, 2, r.stdout)
        for s in ("갱신하지 않았다", "extra_deny", "expect 는 정규식 문자열"):          # 거부 까닭과 설정 오류 원문
            self.assertIn(s, r.stderr)
        self.assertEqual(self.snapshot(), before)
        r = _install(self.tmp)
        self.assertEqual(r.returncode, 2, r.stdout)
        self.assertIn("갱신하지 않았다", r.stderr)
        self.assertEqual(self.snapshot(), before)          # 하네스 · 지운 에이전트 사본 · settings.json 모두 그대로

    def test_rerun_that_lays_no_harness_is_unchanged(self):
        """install.py 재실행이 하네스를 올리지 않으면(같은 판 · 새 판 사본) 설정을 보지 않는다 — S7 전처럼 rc 0 이다(S7 검토)."""
        from cldlib import __version__
        self.installed('["OK"]')
        init_py = Path(self.tmp, ".cld", "harness", "cldlib", "__init__.py")
        for have, said in ((__version__, f"건너뜀(같은 판 {__version__})"), ("9.9.9", "⚠ 건너뜀(사본 9.9.9")):
            _w(str(init_py), re.sub(r'__version__ = "[^"]+"', f'__version__ = "{have}"', init_py.read_text(encoding="utf-8")))
            r = _install(self.tmp)
            self.assertEqual((r.returncode, r.stderr), (0, ""), have)
            self.assertIn(said, r.stdout)

    def test_unreadable_beyond_config_error_is_refused_cleanly(self):
        """config.load 가 ConfigError 로 감싸지 않는 꼴(4300 자리 넘는 정수 · ValueError)도 거부다 — 트레이스백이 아니다(S7 검토)."""
        self.installed('"OK"')
        cfgp = Path(self.tmp, ".cld", "config.toml")
        _w(str(cfgp), "big = " + "1" * 5000 + "\n" + cfgp.read_text(encoding="utf-8"))
        before = self.snapshot()
        for r in (_run(["init", "--target", self.tmp, "--upgrade-harness"], self.tmp), _install(self.tmp)):
            self.assertEqual(r.returncode, 2, r.stderr)
            self.assertIn("갱신하지 않았다", r.stderr)
            self.assertNotIn("Traceback", r.stderr)
        self.assertEqual(self.snapshot(), before)

    def test_string_expect_control_upgrades(self):
        from cldlib import __version__, copies
        agent = self.installed('"OK"')
        harness = os.path.join(self.tmp, ".cld", "harness")
        r = _run(["init", "--target", self.tmp, "--upgrade-harness"], self.tmp)
        self.assertEqual((r.returncode, r.stderr), (0, ""))
        self.assertIn("하네스 사본을 갱신했다", r.stdout)
        self.assertEqual(copies.harness_version(harness), __version__)
        init_py = Path(harness, "cldlib", "__init__.py")
        _w(str(init_py), init_py.read_text(encoding="utf-8").replace(f'"{__version__}"', '"0.3.0"'))
        r = _install(self.tmp)
        self.assertEqual((r.returncode, r.stderr), (0, ""))
        self.assertIn(f"갱신(0.3.0 → {__version__})", r.stdout)
        self.assertTrue(agent.is_file())

    def test_no_config_upgrade_harness_still_lays_copy(self):
        """설정이 없으면 읽어 볼 것이 없다 — `init --upgrade-harness` 는 0.3.1 처럼 사본을 깐다."""
        r = _run(["init", "--target", self.tmp, "--upgrade-harness"], self.tmp)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(os.path.isfile(os.path.join(self.tmp, ".cld", "harness", "cld.py")))


_PLAN_ROW = re.compile(r"^\| (\S+) \| \S+ \| (돈다|뺀다) \| (.*) \|$", re.M)


@unittest.skipUnless(shutil.which("git"), "git 이 없다")
class TestS8GatesPlanT43(InitedRepo):
    """S8 T-43 ②: `gates plan` 은 `gates run` 과 같은 입력에서 같은 고름 · 뺌 · 이유를 낸다 · watches 0 개면 둘 다 ⚠ ·
    plan 은 돌지 않고 앞 증거를 지우지 않는다 · run --changed 는 기점 커밋(changed_base)을 남긴다."""

    def setUp(self) -> None:
        super().setUp()
        self.out = tempfile.mkdtemp(prefix="cld_s8out_")              # 저장소 밖 — 안에 두면 로그가 작업 트리를 더럽힌다
        self.git = _git_repo(self.tmp)
        self.cfgp = os.path.join(self.tmp, ".cld", "config.toml")
        self.bare = Path(self.cfgp).read_text(encoding="utf-8")       # 게이트 없는 설정
        os.makedirs(os.path.join(self.tmp, "src"))
        Path(self.tmp, "src", "a.py").write_bytes(b"x = 1\n")
        with open(self.cfgp, "a", encoding="utf-8") as f:
            f.write(_gate_toml("src", "print('PASS src')", 'watches = ["src/**"]\n')
                    + _gate_toml("docs", "print('PASS docs')", 'watches = ["docs/*", "tasks/*"]\n')
                    + _gate_toml("always", "print('PASS')"))
        subprocess.run(self.git + ["add", "-A"], check=True, timeout=60)
        subprocess.run(self.git + ["commit", "-q", "-m", "base"], check=True, timeout=60)
        self.head = subprocess.run(self.git + ["rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()

    def tearDown(self) -> None:
        super().tearDown()
        shutil.rmtree(self.out, ignore_errors=True)

    def env(self) -> dict[str, str]:
        return {"GIT_CEILING_DIRECTORIES": self.out}

    def plan(self, *args: str) -> subprocess.CompletedProcess:
        return _run(["gates", "plan", *args], self.tmp, extra_env=self.env())

    def gates(self, *args: str, sub: str = "o") -> tuple[subprocess.CompletedProcess, dict]:
        out = os.path.join(self.out, sub)
        r = _run(["gates", "run", "--out", out, *args], self.tmp, extra_env=self.env())
        js = Path(out, "summary.json")
        return r, (json.loads(js.read_text(encoding="utf-8")) if js.exists() else {})

    def test_plan_matches_run(self):
        from cldlib import gates
        Path(self.tmp, "src", "a.py").write_bytes(b"x = 2\n")
        for n, args in enumerate(([], ["--changed", "HEAD"], ["--only", "docs,always"])):
            p = self.plan(*args)
            self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
            rows = {name: (mark, why) for name, mark, why in _PLAN_ROW.findall(p.stdout)}
            r, js = self.gates(*args, sub=f"o{n}")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            ran = {g["name"]: ("돈다", g["selected_reason"]) for g in js["gates"]}
            ran.update({s["name"]: ("뺀다", s["reason"]) for s in js["skipped"]})
            self.assertEqual(rows, ran, args)                                     # 같은 고름 · 뺌 · 이유
            self.assertFalse({g["name"] for g in js["gates"]} & {s["name"] for s in js["skipped"]}, args)   # 돌고 빠진 게이트는 없다
            self.assertEqual(len(_PLAN_ROW.findall(p.stdout)), len(js["gates"]) + len(js["skipped"]), args)
            self.assertEqual([x[0] for x in _PLAN_ROW.findall(p.stdout)], ["src", "docs", "always"])   # 설정 순서
            self.assertIn(f"고른 방법 {js['selected_by']}", p.stdout)
            self.assertNotIn(gates.NO_WATCHES_WARN, p.stdout + r.stdout)        # watches 를 단 게이트가 있다
            for s in js["skipped"]:
                self.assertIn(f"[SKIP] {s['name']} :: {s['reason']}", r.stdout)
        self.assertEqual(rows["src"], ("뺀다", gates.ONLY_SKIP_REASON))         # --only 밖도 skipped 다(S8)
        self.assertFalse(Path(self.tmp, "summary.json").exists())

    def test_plan_matches_run_untracked_deleted_moved(self):
        os.makedirs(os.path.join(self.tmp, "docs"), exist_ok=True)
        os.makedirs(os.path.join(self.tmp, "tasks"), exist_ok=True)

        def untracked() -> None:
            Path(self.tmp, "docs", "n.md").write_bytes(b"n\n")

        def deleted() -> None:
            os.remove(os.path.join(self.tmp, "src", "a.py"))

        def moved() -> None:
            os.remove(os.path.join(self.tmp, "docs", "n.md"))
            Path(self.tmp, "src", "a.py").write_bytes(b"x = 1\n")              # HEAD 내용으로 되살린다
            subprocess.run(self.git + ["mv", "src/a.py", "tasks/a.py"], check=True, timeout=60)

        for n, (act, want) in enumerate(((untracked, {"docs", "always"}),
                                         (deleted, {"src", "docs", "always"}),
                                         (moved, {"src", "docs", "always"}))):   # git mv — 옛 경로(src) · 새 경로(tasks) 둘 다
            act()
            p = self.plan("--changed", "HEAD")
            r, js = self.gates("--changed", "HEAD", sub=f"m{n}")
            self.assertEqual((p.returncode, r.returncode), (0, 0), p.stderr + r.stderr)
            rows = {name: (mark, why) for name, mark, why in _PLAN_ROW.findall(p.stdout)}
            ran = {g["name"]: ("돈다", g["selected_reason"]) for g in js["gates"]}
            ran.update({s["name"]: ("뺀다", s["reason"]) for s in js["skipped"]})
            self.assertEqual(rows, ran, act.__name__)
            self.assertEqual({g["name"] for g in js["gates"]}, want, act.__name__)

    def test_no_watches_warns_in_plan_and_run(self):
        from cldlib import gates
        text = Path(self.cfgp).read_text(encoding="utf-8")
        for w in ('watches = ["src/**"]\n', 'watches = ["docs/*", "tasks/*"]\n'):
            self.assertIn(w, text)
            text = text.replace(w, "")
        Path(self.cfgp).write_text(text, encoding="utf-8")
        warn = f"⚠ {gates.NO_WATCHES_WARN}"
        p = self.plan("--changed", "HEAD")
        r, js = self.gates("--changed", "HEAD")
        self.assertEqual((p.returncode, r.returncode), (0, 0), p.stderr + r.stderr)
        self.assertIn(warn, p.stdout)
        self.assertIn(warn, r.stdout)
        self.assertEqual(len(js["gates"]), 3)                                    # 늘 돈다 — 그래서 좁히지 못한다
        self.assertLess(r.stdout.index(warn), r.stdout.index("[PASS]"))          # 돌기 전에 낸다
        self.assertNotIn(warn, self.plan().stdout)                               # --changed 가 아니면 경고하지 않는다
        self.assertNotIn(warn, self.gates(sub="o2")[0].stdout)
        self.assertNotIn(warn, self.plan("--only", "src").stdout)
        self.assertNotIn(warn, self.gates("--only", "src", sub="o3")[0].stdout)

    def test_plan_refuses_run_args_and_keeps_evidence(self):
        from cldlib import gates
        r, js = self.gates()
        self.assertEqual(r.returncode, 0, r.stderr)
        prev = Path(self.out, "o", "summary.json").read_bytes()
        for args in (["--out", os.path.join(self.out, "o")], ["--tree", "HEAD"], ["--eol", "checkout"], ["--overlay"],
                     ["--only", "always", "--changed", "HEAD"], ["--changed", "no-such-rev"], ["--only", "nope"]):
            p = self.plan(*args)
            self.assertEqual(p.returncode, 2, (args, p.stdout))
            self.assertNotIn("| 게이트 |", p.stdout, args)
        self.assertEqual(Path(self.out, "o", "summary.json").read_bytes(), prev)   # plan 은 앞 증거를 지우지 않는다
        Path(self.cfgp).write_text(self.bare, encoding="utf-8")                   # 게이트 없는 설정
        for args in ([], ["--changed", "HEAD"]):
            p = self.plan(*args)
            r, _ = self.gates(*args, sub="o2")
            self.assertEqual((p.returncode, r.returncode), (2, 2), args)
            self.assertIn("돌릴 게이트가 없다", p.stderr)
            self.assertIn("돌릴 게이트가 없다", r.stderr)
            self.assertNotIn(gates.NO_WATCHES_WARN, p.stdout + p.stderr + r.stdout + r.stderr, args)   # 0 개는 ⚠ 가 아니라 거부다

    def test_zero_selected_plan_warns(self):
        text = Path(self.cfgp).read_text(encoding="utf-8").replace('name = "always"', 'name = "always"\nwatches = ["nothing/*"]', 1)
        Path(self.cfgp).write_text(text, encoding="utf-8")
        p = self.plan("--changed", "HEAD")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("⚠ 고른 게이트 0", p.stdout)
        self.assertIn("결과: 돈다 0 · 뺀다 3", p.stdout)

    def test_run_records_changed_base(self):
        _, js = self.gates("--changed", "HEAD")
        self.assertEqual(js["changed_base"], self.head)                           # 친 글자가 아니라 커밋 해시(전체)
        self.assertEqual(js["selected_by"], "changed:HEAD")
        _, js = self.gates(sub="o2")
        self.assertIsNone(js["changed_base"])
        r, js = self.gates("--changed", "HEAD^{tree}", sub="o3")                 # 커밋이 아닌 기점 — 고름은 그대로 · 기점 없음
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("changed_base 는 null", r.stderr)
        self.assertEqual((js["changed_base"], js["selected_by"]), (None, "changed:HEAD^{tree}"))


class TestS8ShipPairT43(_ShipRepo):
    """S8 T-43 ⑥: ship check 5 의 짝 증거(장부 head 에서 전부 돈 실행 + HEAD 의 `--changed <장부 head>`)와 음성 대조 셋.

    전부 돈 실행 하나만 준 지금 흐름(V2 ~ V4 꼴)은 그대로 ✓ 다(멈춤 조건).
    """

    def setUp(self) -> None:
        super().setUp()
        self.append(self.cfgp, _gate_toml("src", "print('PASS src')", 'watches = ["src/**"]\n'))
        self.append(self.cl, "\n## [0.1.0] - 2026-12-07\n\n- 첫 판\n")
        self.h = self.commit("0.1.0")
        self.full = self.gates()                                                  # 장부 head 에서 전부 돈 실행
        r = self.record(self.full, self.h, self.c1)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.commit("ledger V-01")                                                # 문서만 바꾼 커밋

    def ship(self, g: str | None, base: str | None = None) -> tuple[int, dict[int, list[str]], str]:
        r = _run(["ship", "check", "0.1.0", *(["--gates", g] if g else []), *(["--base-gates", base] if base else [])], self.tmp)
        self.assertIn(r.returncode, (0, 1), r.stderr)
        return r.returncode, _marks(r.stdout), r.stdout

    @staticmethod
    def line5(out: str) -> str:
        return "\n".join(l for l in out.splitlines() if l.startswith("  5 "))

    def test_pair_passes_and_single_full_unchanged(self):
        g = self.gates("--changed", self.h)
        js = json.loads(Path(g, "summary.json").read_text(encoding="utf-8"))
        self.assertEqual((js["changed_base"], [s["name"] for s in js["skipped"]]), (self.h, ["src"]))
        rc, m, out = self.ship(g, self.full)
        self.assertEqual((rc, m[4], m[5]), (0, ["✓"], ["✓"]), out)
        self.assertIn(f"짝 — V-01 head {self.h[:12]} 2/2 PASS + HEAD ", self.line5(out))
        self.assertIn("건너뜀 1 · 코드 내용 같음", self.line5(out))
        g_all = self.gates()                                                      # 지금 흐름 — HEAD 에서 전부 돈 실행 하나
        rc, m, out = self.ship(g_all)
        self.assertEqual((rc, m[5]), (0, ["✓"]), out)
        rc, m, out = self.ship(g_all, self.full)                                  # 전부 돈 실행이면 --base-gates 는 보지 않는다
        self.assertEqual((rc, m[5]), (0, ["✓", "ℹ"]), out)
        self.assertIn("--base-gates 는 보지 않았다", out)

    def test_negative_base_not_full(self):
        g = self.gates("--changed", self.h)
        part = self.gates("--tree", self.h, "--only", "ok")                       # 장부 head 의 증거가 일부 실행
        rc, m, out = self.ship(g, part)
        self.assertEqual((rc, m[5]), (1, ["✗"]), out)
        self.assertIn("장부 head 의 증거(--base-gates)가 전부 돈 실행이 아니다(only:ok)", out)
        rc, m, out = self.ship(g, g)                                              # HEAD 의 실행을 기점 자리에
        self.assertEqual(m[5], ["✗"], out)
        self.assertIn("장부 head 의 증거(--base-gates)", out)
        rc, m, out = self.ship(self.full, g)                                      # 두 폴더를 바꿔 줬다
        self.assertEqual((rc, m[5]), (1, ["✗"]), out)
        self.assertIn("다른 커밋을 시험한 증거다", self.line5(out))
        self.assertIn("--base-gates 와 바꿔 주지 않았는지", self.line5(out))
        g_all = self.gates()                                                      # HEAD 의 전부 실행이 다른 까닭으로 ✗ — 바꿔 준 것이 아니다
        js_path = Path(g_all, "summary.json")
        js = json.loads(js_path.read_text(encoding="utf-8"))
        js["dirty"] = True
        js_path.write_text(json.dumps(js, ensure_ascii=False), encoding="utf-8")
        rc, m, out = self.ship(g_all, self.full)
        self.assertEqual((rc, m[5]), (1, ["✗"]), out)
        self.assertIn("깨끗하지 않은", self.line5(out))
        self.assertNotIn("바꿔 주지 않았는지", self.line5(out))

    def test_pair_other_source_root(self):
        g = self.gates("--changed", self.h)
        for side, folder, want in (("head", g, "HEAD 의 증거(--gates): 다른 설정 루트"),
                                   ("base", self.full, "장부 head 의 증거(--base-gates): 다른 설정 루트")):
            js_path = Path(folder, "summary.json")
            keep = js_path.read_bytes()
            js = json.loads(keep)
            js["source_root"], js["git_prefix"] = os.path.join(self.tmp, "other"), "other/"
            js_path.write_text(json.dumps(js, ensure_ascii=False), encoding="utf-8")
            rc, m, out = self.ship(g, self.full)
            self.assertEqual((rc, m[5]), (1, ["✗"]), (side, out))
            self.assertIn(want, self.line5(out), side)
            js_path.write_bytes(keep)
        self.assertEqual(self.ship(g, self.full)[1][5], ["✓"])

    def test_pair_head_side_tree_run(self):
        g = self.gates("--tree", "HEAD", "--changed", self.h)                    # 깨끗한 사본 트리에서 돈 HEAD 쪽
        js = json.loads(Path(g, "summary.json").read_text(encoding="utf-8"))
        self.assertEqual(js["changed_base"], self.h)
        rc, m, out = self.ship(g, self.full)
        self.assertEqual((rc, m[5]), (0, ["✓"]), out)
        self.assertIn("짝 — V-01", self.line5(out))

    def test_old_evidence_without_changed_base_single(self):
        g = self.gates()                                                          # 0.4.0 앞 하네스의 전부 실행 꼴
        js_path = Path(g, "summary.json")
        js = json.loads(js_path.read_text(encoding="utf-8"))
        del js["changed_base"]
        js_path.write_text(json.dumps(js, ensure_ascii=False), encoding="utf-8")
        rc, m, out = self.ship(g)
        self.assertEqual((rc, m[5]), (0, ["✓"]), out)                            # 단일 길은 changed_base 를 보지 않는다
        self.assertEqual(_marks(_run(["check", "--gates", g], self.tmp).stdout)[5], ["✓"])
        r = self.record(g, "HEAD", self.h)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_negative_changed_base_not_ledger_head(self):
        for rev in (self.c1, "HEAD"):
            g = self.gates("--changed", rev)
            rc, m, out = self.ship(g, self.full)
            self.assertEqual((rc, m[5]), (1, ["✗"]), (rev, out))
            self.assertIn(f"이 장부 head({self.h[:12]})가 아니다", out)
        g = self.gates("--changed", self.h)
        js_path = Path(g, "summary.json")
        js = json.loads(js_path.read_text(encoding="utf-8"))
        del js["changed_base"]                                                    # 0.4.0 앞 하네스의 증거
        js_path.write_text(json.dumps(js, ensure_ascii=False), encoding="utf-8")
        rc, m, out = self.ship(g, self.full)
        self.assertEqual((rc, m[5]), (1, ["✗"]), out)
        self.assertIn("changed_base 없음", out)

    def test_negative_code_commit_between(self):
        _w(os.path.join(self.tmp, "src", "a.py"), "x = 9\n")
        self.commit("code")                                                       # 장부 head 뒤 미검증 코드 커밋
        g = self.gates("--changed", self.h)
        rc, m, out = self.ship(g, self.full)
        self.assertEqual((rc, m[4], m[5]), (1, ["✗"], ["✗"]), out)
        self.assertIn("코드 내용이 다르다", self.line5(out))
        rc, m, out = self.ship(g, os.path.join(self.out, "none"))                # 장부 head 증거를 읽기 전에 코드를 본다
        self.assertEqual(m[5], ["✗"], out)
        self.assertIn("코드 내용이 다르다", self.line5(out))
        rc, m, out = self.ship(self.gates("--only", "ok"), self.full)            # HEAD 쪽을 다시 돌라 하기 전에 코드를 본다
        self.assertEqual(m[5], ["✗"], out)
        self.assertIn("코드 내용이 다르다", self.line5(out))

    def test_negative_head_side_not_changed(self):
        rc, m, out = self.ship(self.gates("--only", "ok"), self.full)
        self.assertEqual((rc, m[5]), (1, ["✗"]), out)
        self.assertIn("--changed 실행이 아니다(only:ok)", out)
        rc, m, out = self.ship(self.gates("--changed", self.h))                   # --base-gates 없이 --changed 하나
        self.assertEqual((rc, m[5]), (1, ["✗"]), out)
        self.assertIn("전부 돈", self.line5(out))
        self.assertIn("--base-gates", self.line5(out))
        for rev, cmd, hint in ((self.h, "ship", "--base-gates"), ("HEAD", "check", "--changed 없이 다시 돈다")):
            g = self.gates("--changed", rev)                                     # 끝까지 돈 --changed 실행이 FAIL — 힌트는 사유가 아니다
            js_path = Path(g, "summary.json")
            js = json.loads(js_path.read_text(encoding="utf-8"))
            self.assertTrue(js["gates"], rev)
            js["gates"][0]["ok"] = False
            js_path.write_text(json.dumps(js, ensure_ascii=False), encoding="utf-8")
            out = self.ship(g)[2] if cmd == "ship" else _run(["check", "--gates", g], self.tmp).stdout
            self.assertIn("FAIL 1/", self.line5(out), cmd)
            self.assertNotIn(hint, self.line5(out), cmd)
        self.edit(self.cfgp, "heavy_processes = []", 'heavy_processes = []\nledger = "docs/none.md"')
        rc, m, out = self.ship(self.gates("--changed", self.h), self.full)        # 장부가 없으면 짝의 기점이 없다
        self.assertEqual(m[5], ["✗"], out)
        self.assertIn("검증 장부가 없다", out)

    def test_zero_selected_pair(self):
        self.edit(self.cfgp, 'name = "ok"\n', 'name = "ok"\nwatches = ["src/**"]\n')   # 모든 게이트가 watches 를 단다
        h2 = self.commit("watches")
        full2 = self.gates()
        self.assertEqual(self.record(full2, h2, self.h).returncode, 0)
        self.commit("ledger V-02")
        g = self.gates("--changed", h2)
        self.assertEqual(json.loads(Path(g, "summary.json").read_text(encoding="utf-8"))["gates"], [])
        rc, m, out = self.ship(g, full2)
        self.assertEqual((rc, m[5]), (0, ["✓"]), out)                            # 짝 길에서만 0 개를 받는다(2026-12-11)
        self.assertIn("0/0 · changed:", self.line5(out))
        rc, m, out = self.ship(g)
        self.assertEqual(m[5], ["✗"], out)                                        # 단일 길의 0 개 거부는 그대로다
        self.assertIn("고른 게이트가 0", out)
        self.assertIn("--base-gates 로 함께 줄 때만", self.line5(out))
        out = _run(["check", "--gates", g], self.tmp).stdout                     # 디벨롭 check 5 도 0 개면 --changed 없이를 안내한다
        self.assertIn("고른 게이트가 0", self.line5(out))
        self.assertIn("--changed 없이 다시 돈다", self.line5(out))
        self.assertIn("gates run --changed HEAD --out", self.line5(_run(["check"], self.tmp).stdout))   # 증거 없음은 디벨롭 기본 명령
        js_path = Path(g, "summary.json")
        keep = js_path.read_bytes()
        js = json.loads(keep)
        js["finished"] = None                                                     # 멈춘 실행도 gates 가 비었다 — 0 개가 아니다
        js_path.write_text(json.dumps(js, ensure_ascii=False), encoding="utf-8")
        out = _run(["check", "--gates", g], self.tmp).stdout
        self.assertIn("끝나지 않은 실행", self.line5(out))
        self.assertNotIn("--changed 없이 다시 돈다", self.line5(out))
        rc, m, out = self.ship(g)
        self.assertIn("끝나지 않은 실행", self.line5(out))
        self.assertNotIn("--base-gates 로 함께 줄 때만", self.line5(out))
        js_path.write_bytes(keep)
        r = self.record(g, "HEAD", h2)
        self.assertEqual(r.returncode, 1, r.stdout)                               # verify record 의 0 개 거부도 그대로다
        self.assertIn("고른 게이트가 0", r.stderr)


class TestS8PairUnitT43(unittest.TestCase):
    """S8 T-43 ⑥: `evidence.ship_pair_problem` 의 갈래 — 판정 순서는 코드 · HEAD 쪽 고른 방법 · HEAD 쪽 실행 · 기점 ·
    장부 head 증거다(S8 검토 — 다시 돌아도 풀리지 않는 코드를 맨 앞에, 장부 head 의 긴 전부 실행을 맨 뒤에 본다)."""

    def test_branches(self):
        from cldlib import evidence
        S = lambda **kw: evidence.Summary(**{**dict(path="x", root=None, source_root=None, head="H", dirty=False, dirty_digest="d",
                                                    state_error=None, tree=None, overlay=False, finished="t",
                                                    selected_by="changed:L", changed_base="L",
                                                    gates=(evidence.GateEv("a", True),), skipped=0), **kw})
        base = S(head="L", selected_by="all", changed_base=None)
        p = evidence.ship_pair_problem
        self.assertIsNone(p(base, S(), "L", "H", True))
        self.assertIsNone(p(base, S(gates=()), "L", "H", True))                 # HEAD 쪽 0 개는 받는다
        self.assertIsNone(p(S(head="X", tree="L", selected_by="all"), S(tree="H", head="Y"), "L", "H", True))   # --tree 증거
        for b, h, code, want in (
                (S(head="L", selected_by="only:a"), S(), True, "장부 head 의 증거(--base-gates)가 전부 돈 실행이 아니다(only:a)"),
                (S(head="X", selected_by="all"), S(), True, "장부 head 의 증거(--base-gates): 다른 커밋"),
                (S(head="L", selected_by="all", dirty=True), S(), True, "깨끗하지 않은"),
                (S(head="L", selected_by="all", gates=()), S(), True, "고른 게이트가 0"),
                (base, S(selected_by="all"), True, "--changed 실행이 아니다(all)"),
                (base, S(selected_by="only:a"), True, "--changed 실행이 아니다(only:a)"),
                (base, S(head="X"), True, "HEAD 의 증거(--gates): 다른 커밋"),
                (base, S(head="X", changed_base="Z"), True, "HEAD 의 증거(--gates): 다른 커밋"),   # 실행을 기점보다 먼저
                (base, S(gates=(evidence.GateEv("a", False),)), True, "HEAD 의 증거(--gates): FAIL 1/1"),
                (base, S(dirty=True), True, "HEAD 의 증거(--gates): 작업 트리가 깨끗하지 않은"),
                (base, S(changed_base=None), True, "changed_base 없음"),
                (base, S(changed_base="Z"), True, "--changed 기점(Z)이 장부 head(L)가 아니다"),
                (base, S(), False, "코드 내용이 다르다"),
                (S(head="X", selected_by="all"), S(selected_by="only:a"), True, "--changed 실행이 아니다(only:a)"),   # HEAD 쪽이 먼저
                (base, S(selected_by="only:a"), False, "코드 내용이 다르다"),                     # 코드가 HEAD 쪽보다 먼저
                (base, S(changed_base="Z"), False, "코드 내용이 다르다"),
                (S(head="X", selected_by="all"), S(changed_base="Z"), True, "--changed 기점(Z)"),   # 기점이 장부 head 증거보다 먼저
                (S(head="L", selected_by="only:a"), S(), False, "코드 내용이 다르다")):            # 코드가 장부 head 증거보다 먼저
            self.assertIn(want, p(b, h, "L", "H", code) or "", (b, h, code))
        self.assertIsNone(evidence.pair_head_problem(S(), "L", "H", True))       # checks 는 두 쪽을 따로 부른다
        self.assertIsNone(evidence.pair_base_problem(base, "L"))
        self.assertIn("전부 돈 실행이 아니다(only:a)", evidence.pair_base_problem(S(head="L", selected_by="only:a"), "L") or "")


# ───────────────────────────── S9 — 분석 세션(스킬 cld-analyze) ─────────────────────────────

ANALYZE_FILES = ("SKILL.md", "report-template.md", "recurrence.md", "measurement.md", "executor-brief.md")


class TestS9AnalyzeSession(InitedRepo):
    """S9(0.4.0): 분석 세션 — 스킬 다섯 파일이 설치 경로에 실리고 · 틀의 A1 절이 조립되고 · 훅 문구가 분석 세션을 안다."""

    def _same(self, target: str) -> None:
        for f in ANALYZE_FILES:
            dst = Path(target, ".claude", "skills", "cld-analyze", f)
            self.assertTrue(dst.is_file(), dst)
            self.assertEqual(dst.read_bytes().replace(b"\r\n", b"\n"),
                             Path(ROOT, "skills", "cld-analyze", f).read_bytes().replace(b"\r\n", b"\n"), f)

    def test_copy_install_and_upgrade_copies_carry_five_files(self):
        tmp = tempfile.mkdtemp(prefix="cld_s9_copy_")
        try:
            r = _install(tmp, "--cursor")
            self.assertEqual(r.returncode, 0, r.stderr)
            self._same(tmp)                                                      # Cursor 설치도 곁 파일은 .claude/skills 에 깐다
            self.assertTrue(os.path.isfile(os.path.join(tmp, ".cursor", "rules", "cld-analyze.mdc")))
            shutil.rmtree(os.path.join(tmp, ".claude", "skills", "cld-analyze"))   # 0.3.x 복사 설치 꼴: 새 스킬 폴더가 없다
            r = _run(["init", "--target", tmp, "--upgrade-copies"], tmp)
            self.assertEqual(r.returncode, 0, r.stderr)
            self._same(tmp)
            self.assertEqual(r.stdout.count("cld-analyze/"), len(ANALYZE_FILES), r.stdout)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_template_a1_section_builds(self):
        doc = Path(self.cfg().path(self.cfg().session_prompts)).read_text(encoding="utf-8")
        y = prompt.build(doc, "A1", "Demo")
        self.assertEqual((y.mode, y.parts), ("🟡", ("head", "common", "A1", "multi")))
        self.assertLessEqual(y.head_lines, 10)
        self.assertTrue(y.text.startswith("🟡 이번 세션 = Demo 프로젝트 · A1"), y.text[:60])
        for want in ("스킬 cld-analyze", "공통 블록과 다른 점: 게이트와 check 를 돌지 않는다", "cld-analyze 의 «끝내기»",   # 본문의 덮개 줄(머리와 겹치지 않는 문구)
                     "다중 에이전트 블록과 다른 점", "독립 검증: 출하 전으로 미룸"):
            self.assertIn(want, y.text)
        self.assertNotIn("ultra" + "code", y.text.lower())
        g = prompt.build(doc, "A1", "Demo", mode="🟢")
        self.assertNotIn("multi", g.parts)
        for want in ("🔴 · 🟡 면 다중 에이전트 블록이 붙는다", "다중 에이전트 블록과 다른 점(🔴 · 🟡 일 때)",   # 🟢 조립본이 붙지 않은
                     "🟢 면 실행자 없이", "반증 담당(모드와 상관없이)",                               # 블록 · 실행자를 무조건 지시하지 않는다
                     "worktree 격리(isolation)를 쓰지 않는다"):                                     # 머리의 격리 금지는 모드와 상관없다
            self.assertIn(want, g.text)
        self.assertNotIn("A1 블록 → 다중 에이전트 블록", g.text)
        r = prompt.build(doc, "A1", "Demo", mode="🔴")
        self.assertTrue(r.text.split("\n")[0].lower().startswith("ultra" + "code · 🔴"))
        self.assertEqual(prompt.build(doc, "P1", "Demo").parts, ("head", "common", "P1"))   # 예시 절이 P1 을 가리지 않는다
        out = os.path.join(self.tmp, "a1.txt")
        self.assertEqual(_run(["prompt", "build", "A1", "--out", out], self.tmp).returncode, 0)
        plan = self.cfg().path(self.cfg().master_plan)                           # 마스터가 A 행을 다음 대기 행 앞에 끼우면 «다음» 이다
        Path(plan).write_text(Path(plan).read_text(encoding="utf-8").replace("| P1 |", "| A1 |", 1), encoding="utf-8")
        st = status.collect(self.cfg())
        self.assertEqual(st.next_phase.phase, "A1")
        self.assertTrue(st.prompt_section)

    def test_skill_files_scanned_and_plain(self):
        word = "ultra" + "code"
        walked = {os.path.relpath(os.path.join(b, f), ROOT).replace("\\", "/")
                  for b, _d, fs in os.walk(os.path.join(ROOT, "skills")) for f in fs}
        for f in ANALYZE_FILES:
            rel = f"skills/cld-analyze/{f}"
            self.assertIn(rel, walked)                                           # 낱말 검사(TestRepoInvariants)가 훑는 자리다
            text = Path(ROOT, rel).read_text(encoding="utf-8")
            self.assertGreater(len(text.splitlines()), 20, rel)                  # 빈 파일로 통과하지 않는다
            self.assertNotIn(word, text.lower(), rel)
            for w in ("크레인", "비콘", "임상"):                                  # 원천의 도메인 낱말은 벗긴다(계획 §S9)
                self.assertNotIn(w, text, rel)
        skill = Path(ROOT, "skills", "cld-analyze", "SKILL.md").read_text(encoding="utf-8")
        self.assertLessEqual(len(skill.splitlines()), 90)                        # 계획 §S9: frontmatter 포함 90줄 안
        for f in ANALYZE_FILES[1:]:
            self.assertIn(f"`{f}`", skill)                                       # 곁 파일은 SKILL.md 가 언제 읽을지 가리킬 때만 읽힌다

    def test_hook_texts_name_analysis_session(self):
        self.assertIn("역할(마스터 · 디벨롭 · 검증 · 분석)", hooks.COMPACT_INSTRUCTIONS)
        ctx = json.loads(_run(["hook", "session-start"], self.tmp, json.dumps({"cwd": self.tmp})).stdout)["hookSpecificOutput"]["additionalContext"]
        self.assertIn("폐루프: 마스터 세션", ctx)
        self.assertIn("분석 세션(마스터가 열 때만", ctx)


# ───────────────────────────── S11 — 판정 스킬 cld-severity · 심각도 정의 옮기기 · T-48 ─────────────────────────────

SEVERITY = "cld-severity"
# 출하물 원천: 대상 저장소 · 플러그인 사용자에게 가는 글. CHANGELOG(이력) · tests · CLAUDE.md 는 뺀다.
# 저장소 루트를 걷지 않는다. 자기 적용 사본(.claude/ · .cld/)은 추적하지 않는 옛 판이라 옛 정의를 가진다.
SHIPPED_DIRS = ("skills", "agents", "rules", "templates", "hooks", "harness", "scripts", ".claude-plugin")
SHIPPED_TEXT = (".md", ".py", ".json", ".toml")
_SEP = r"\s*[·,/ㆍ・]?\s*"                                               # 가운뎃점 · 쉼표 · 빗금 · 줄바꿈 변형
# 옛 정의(0.4.0)와 결정 전 경미 문구(«뜻을 바꾸지 않는» 한정이 없는 꼴 · 결정 2026-12-12 문서의 오염)
OLD_SEVERITY = re.compile(rf"운용{_SEP}안전{_SEP}데이터\s*손실|도달\s*조건이\s*좁|표기{_SEP}시험\s*빈틈"
                          r"|경미는\s*표기|\|\s*경미\s*\|\s*표기")
MATRIX_CELLS = ("치명×일반 🔴", "치명×드묾 🟡", "보통×일반 🟡", "그 밖 ⚪", "사람 · 설비의 안전을 해침")
# 에이전트가 받는 세 글(cld-reviewer · cld-refuter · verify.agent_rules)의 결과 · 대안 · 드묾 정의(스킬을 읽지 못한다)
AGENT_SUMMARY = ("치명은 결과물 · 증거 · 문서의 오염, 데이터 손실, 사람 · 설비의 안전을 해침, 대안 없는 정상 동작 불가다",
                 "오염은 틀린 값이 맞는 값처럼 남는 것이다", "문서의 오염은 판정 · 증거로 쓰이는 기록에만 이른다",
                 "그 밖의 문서 사실 오류는 보통이다", "보통은 틀리지만 사용자가 알아채고 피할 수 있는 것이다",
                 "경미는 뜻을 바꾸지 않는 표기 · 문구와 시험 위생이다", "대안이 있으면 결과는 보통이다", "두 조건 가운데 하나라도 못 갖추면 결과를 내리지 않는다",
                 "이례적인 입력 · 설정 · 순서가 있어야 닿")
REACH_EXCEPTIONS = ("사용자군에만 닿아도 그 안에서 평범하면 일반이다", "보안 경계(인증 · 권한 · 바깥 입력)를 가진 제품에서 그 경계를 노린 악의적 입력은 비현실이 아니다",
                    "결함이 든 저장소의 README · 스킬 · 규칙이 안내하는 평범한 사용이나 그것을 따르는 에이전트가 흔히 하는 행동",
                    "cld 의 git 가드는 에이전트의 실수를 막는 장치다. 그래서 일부러 만든 우회는 비현실이다",
                    "대안은 화면(오류 문구 · 출력)만 보고 찾을 수 있고 결함이 든 저장소의 안내를 어기지 않는 길이다",
                    "그 저장소의 위협 모형 밖에서만 닿", "위협 모형은 그 장치가 막으려는 것이다")
NARROW_REFUTED = re.compile(r"(때|경우)에?만\s*REFUTED|REFUTED\s*[은는][^.\n]*(에\s*한한다|뿐이다|때만)|위협 모형 밖[^.\n]*REFUTED 다")


def _shipped_texts() -> list[str]:
    """출하물 원천의 글 파일(저장소 기준 경로). 시험이 import 하며 만든 __pycache__ 는 뺀다."""
    out = ["README.md"]
    for d in SHIPPED_DIRS:
        for base, dirs, files in os.walk(os.path.join(ROOT, d)):
            dirs[:] = [x for x in dirs if x != "__pycache__"]
            out += [os.path.relpath(os.path.join(base, f), ROOT).replace("\\", "/") for f in files if f.endswith(SHIPPED_TEXT)]
    return sorted(out)


class TestS11Severity(InitedRepo):
    """판정 스킬이 설치 경로에 실리고, 옛 심각도 정의가 출하물에 남지 않고, T-48 문구가 지켜진다."""

    def test_every_skill_rides_copy_install_cursor_doctor_upgrade(self):
        src = Path(ROOT, "skills", SEVERITY, "SKILL.md")
        self.assertTrue(src.is_file(), src)
        tmp = tempfile.mkdtemp(prefix="cld_s11_")
        try:
            r = _install(tmp, "--cursor")
            self.assertEqual(r.returncode, 0, r.stderr)
            for d in sorted(os.listdir(os.path.join(ROOT, "skills"))):     # 새 스킬 폴더가 또 빠지지 않게 skills/ 를 다 돈다
                s = Path(ROOT, "skills", d, "SKILL.md")
                dst = Path(tmp, ".claude", "skills", d, "SKILL.md")
                self.assertEqual(dst.read_bytes().replace(b"\r\n", b"\n"), s.read_bytes().replace(b"\r\n", b"\n"), d)
                head = s.read_text(encoding="utf-8").split("\n---\n", 1)[0]
                desc = next(l for l in head.splitlines() if l.startswith("description:")).split(":", 1)[1].strip()
                self.assertNotIn(desc[:1], (">", "|", ""), d)                  # 한 줄 description(접힘이면 Cursor 설명이 '>' 가 된다)
                mdc = Path(tmp, ".cursor", "rules", f"{d}.mdc").read_text(encoding="utf-8")
                self.assertIn("alwaysApply: false", mdc, d)
                self.assertIn("description: " + json.dumps(desc.strip('"'), ensure_ascii=False), mdc, d)
            shutil.rmtree(Path(tmp, ".claude", "skills", SEVERITY))         # 0.4.0 복사 설치 꼴: 새 스킬 폴더가 없다
            d = _run(["doctor"], tmp)
            self.assertIn("| 복사본 | ⚠", d.stdout)
            self.assertIn(f"없음 .claude/skills/{SEVERITY}/SKILL.md", d.stdout)
            r = _run(["init", "--target", tmp, "--upgrade-copies"], tmp)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn(f".claude/skills/{SEVERITY}/SKILL.md", r.stdout)
            self.assertTrue(Path(tmp, ".claude", "skills", SEVERITY, "SKILL.md").is_file())
            self.assertIn("| 복사본 | ✓", _run(["doctor"], tmp).stdout)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_old_severity_definition_gone_from_shipped(self):
        files = _shipped_texts()
        self.assertGreater(len(files), 40, files)                          # 빈 목록으로 통과하지 않는다
        for rel in ("harness/cldlib/verify.py", "agents/cld-reviewer.md", "rules/cld-verification.md", f"skills/{SEVERITY}/SKILL.md"):
            self.assertIn(rel, files)
        hits = []
        for rel in files:                                                   # 줄을 넘는 꼴도 잡게 글 전체를 본다
            text = Path(ROOT, rel).read_text(encoding="utf-8")
            hits += [f"{rel}:{text.count(chr(10), 0, m.start()) + 1}" for m in OLD_SEVERITY.finditer(text)]
        self.assertEqual(hits, [])
        self.assertIsNotNone(OLD_SEVERITY.search("운용,\n안전 / 데이터 손실"))   # 변형 꼴도 옛 정의로 본다
        for old in ("경미는 표기 · 문구 · 시험 위생이다", "경미는\n표기", "| 경미 | 표기 · 문구 · 시험 위생 |"):
            self.assertIsNotNone(OLD_SEVERITY.search(old), old)
        for rel in ("agents/cld-reviewer.md", "agents/cld-refuter.md", "rules/cld-verification.md"):   # 행렬을 글로 담은 다른 자리
            text = Path(ROOT, rel).read_text(encoding="utf-8")
            for want in MATRIX_CELLS + AGENT_SUMMARY[:4]:                    # 행렬 칸 · 치명 문장 · 오염 한정(치명 범위 · 문서의 오염 결정)
                self.assertIn(want, text, rel)
        self.assertIn("| 심각도 판정 | `cld-severity` |", Path(ROOT, "README.md").read_text(encoding="utf-8"))
        handover = Path(ROOT, "templates", "handover.md").read_text(encoding="utf-8")
        self.assertIn("🔴 · 🟡 · ⚪ · 미확정을 번호로 적는다", handover)      # 미확정도 이월 목록으로 간다
        self.assertIn("🟡 · ⚪ · 미확정은 과제(tasks/)로 넘기고", handover)
        self.assertIn("+ 미확정(정할 측정 한 줄 · 🔴 이 될 수 있으면 ⓪ 에도", Path(ROOT, "skills", "cld-handover", "SKILL.md").read_text(encoding="utf-8"))
        verify_skill = Path(ROOT, "skills", "cld-verify", "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("🟡 · ⚪ · 미확정 코드 결함은 과제로", verify_skill)
        self.assertIn("🔴 → 🟡 → ⚪ → 미확정", verify_skill)
        self.assertIn("🔴 이 될 수 있는 미확정은 «정하실 것» 에도", verify_skill)
        self.assertIn("| 한계 문서 | 치명 × 비현실 발견", verify_skill)               # 치명 × 비현실의 기록 자리
        self.assertIn("치명 × 비현실을 적는 저장소의 한계 문서", Path(ROOT, "rules", "cld-verification.md").read_text(encoding="utf-8"))
        for rel in ("rules/cld-process.md", "rules/cld-verification.md", "agents/cld-reviewer.md", "agents/cld-refuter.md",
                    "skills/cld-verify/SKILL.md", "skills/cld-implement/SKILL.md", "skills/cld-analyze/SKILL.md", "README.md"):
            self.assertIn(SEVERITY, Path(ROOT, rel).read_text(encoding="utf-8"), rel)   # 옛 정의 자리가 스킬을 가리킨다

    def test_agent_rules_severity_line(self):
        from cldlib import verify
        rules = verify.agent_rules(self.cfg(), "s")
        self.assertIsNone(OLD_SEVERITY.search(rules))
        bullets = [b for b in re.split(r"\n(?=- )", rules) if b.startswith("- ")]
        sev = [b for b in bullets if "심각도" in b]
        self.assertEqual(len(sev), 1, sev)                                  # executor-brief 가 «심각도 줄» 이라는 이름으로 뺀다
        flat = " ".join(sev[0].split())
        for want in (SEVERITY, "«미확정»", "인수인계나 저장소의 한계 문서에 이미 적힌 한계는 발견이 아니다") + MATRIX_CELLS + REACH_EXCEPTIONS + AGENT_SUMMARY:
            self.assertIn(want, flat, want)                                 # 에이전트는 스킬을 못 읽으므로 행렬과 내림 규칙을 글로 받는다
        self.assertIsNone(NARROW_REFUTED.search(rules))
        self.assertEqual(sum(b.startswith("- 반증 담당") for b in bullets), 1)   # «반증 판정 줄» 도 하나다
        brief = Path(ROOT, "skills", "cld-analyze", "executor-brief.md").read_text(encoding="utf-8")
        self.assertIn("공통 규칙의 심각도 줄과 반증 판정 줄은 이 일에 쓰지 않는다", brief)

    def test_t48_wording(self):
        brief = Path(ROOT, "skills", "cld-analyze", "executor-brief.md").read_text(encoding="utf-8")
        self.assertIn("측정을 다시 돌 수 없을 때만 직접 재현으로 본다", brief)        # 사실 1 (가)
        self.assertIn("같은 값이어도 REFUTED · PLAUSIBLE 이 먼저다", brief)
        self.assertNotIn("같은 값이 나오면 직접 재현한 것으로 보고 CONFIRMED 를 낸다", brief)
        self.assertIn("반증 담당이 사본 트리에서 측정을 다시 돈다", brief)
        self.assertIn("지문은 다섯이다", brief)                                     # 사실 3 A
        self.assertIn("결정 기록과 검증 장부", brief)
        self.assertIn("저장소 안팎을 가르지 않고 모두 뜬다", brief)
        self.assertIn("설정이 가리키는 문서 셋 · 장부 파일마다의 sha256", brief)
        self.assertIn("이 지문도 Git Bash(`sha256sum --`)나 `python -I -X utf8` 로 뜬다", brief)   # 셸을 정한다(PowerShell 은 공허)
        self.assertIn("앞뒤가 모두 «없음» 으로 같게 나온다", brief)
        self.assertIn("지문 다섯을 다시 떠서", brief)
        self.assertIn("지문 다섯", Path(ROOT, "skills", "cld-analyze", "SKILL.md").read_text(encoding="utf-8"))
        refuter = Path(ROOT, "agents", "cld-refuter.md").read_text(encoding="utf-8")
        self.assertIn("- **CONFIRMED**: 직접 재현했다(재현 스크립트 경로 · 출력).", refuter)   # 에이전트 정의는 넓히지 않는다(T-48 ⓪)
        self.assertIn("\n- **REFUTED**: 발견의 재현이 되지 않는다 · 인용한 코드가 그렇게 동작하지 않는다 · 도달 경로가 막혀 있다"
                      "(막는 코드 · 호출 자리를 댄다).\n", refuter.replace("\r\n", "\n"))   # 정의 줄 전체(덧붙여 좁히지 않는다)
        self.assertIn("판정 값은 위 «판정» 정의로 정한다. 칸은 따로 고친다", refuter)
        for word in ("저장한 출력", "다시 분석", "같은 값"):
            self.assertNotIn(word, refuter)
        self.assertIn("도달 칸을 특히 반박한다", refuter)
        self.assertIn("위협 모형 밖에서만 닿는 것은 REFUTED 가 아니라 비현실이다", refuter)
        self.assertIsNone(NARROW_REFUTED.search(refuter))                       # REFUTED 정의를 좁히지 않는다
        for want in REACH_EXCEPTIONS + AGENT_SUMMARY + MATRIX_CELLS + ("닿는 경로의 근거가 없으면 도달 칸은 «미확정» 이다",):
            self.assertIn(want, refuter)
        reviewer = Path(ROOT, "agents", "cld-reviewer.md").read_text(encoding="utf-8")
        for want in (("  - 결과:", "  - 도달:", "  - 등급:", "칸 하나가 미확정이어도 결과가 경미이거나 도달이 비현실이면 ⚪ 다",
                      "인수인계나 저장소의 한계 문서에 이미 적힌 한계") + REACH_EXCEPTIONS + AGENT_SUMMARY):
            self.assertIn(want, reviewer)
        self.assertIsNone(NARROW_REFUTED.search(reviewer))
        for rel in ("agents/cld-refuter.md", "agents/cld-reviewer.md", f"skills/{SEVERITY}/SKILL.md"):   # 옛 미확정 · PLAUSIBLE 문장
            text = Path(ROOT, rel).read_text(encoding="utf-8")
            for old in ("칸 하나가 미확정이면", "PLAUSIBLE 이면 도달"):
                self.assertNotIn(old, text, rel)
        for rel in ("skills/cld-verify/SKILL.md", "rules/cld-verification.md"):     # 사실 7: 판정 값마다 대응
            text = Path(ROOT, rel).read_text(encoding="utf-8")
            self.assertIn("REFUTED 면 고침을 버리고 사용자에게 알린다", text, rel)
            self.assertIn("CONFIRMED · PLAUSIBLE 이면 받", text, rel)
            self.assertIn("PLAUSIBLE 이면 반증 담당이 입증되지 않았다고 짚은 점을 인수인계 «믿지 말 것» 에 적는다", text, rel)

    def test_severity_skill_content(self):
        text = Path(ROOT, "skills", SEVERITY, "SKILL.md").read_text(encoding="utf-8")
        for word in ("ETALS", "크레인", "비콘", "임상"):                           # 제품 저장소의 내용을 넣지 않는다
            self.assertNotIn(word, text)
        for want in ("| 치명 | 🔴 | 🟡 | ⚪", "| 보통 | 🟡 | ⚪ | ⚪ |", "| 경미 | ⚪ | ⚪ | ⚪ |", "위협 모형",
                     "좁은 사용자군은 내림 사유가 아니다", "화면(오류 문구 · 출력)만 보고 찾을 수 있다", "«미확정»",
                     "가능성만으로 올린다", "한 과제의 판단을 규칙으로 키운다", "오거부를 보지 않는다", "사람 · 설비의 안전을 해침",
                     "| 결과 \\ 도달 | 일반 | 드묾 | 비현실 |", "안내(README · 스킬 · 규칙)를 어기지 않는다",
                     "그 경계를 노린 악의적 입력은 위협 모형 안이다", "결과가 경미이거나 도달이 비현실이면 ⚪ 다",
                     "미확정은 🔴 이 아니다", "이월 목록에 «미확정» 으로 적는다",
                     "REFUTED 의 뜻은 반증 담당(`cld-refuter`)의 정의 그대로다", "대안(5 절 2) 없이 평범한 명령을 막으면 결과는 치명이다",
                     "재현되지 않거나, 코드가 그렇게 동작하지 않거나, 도달 경로가 막힌 경우다", "비현실 발견은 REFUTED 가 아니다",
                     "🟡 · ⚪ 처럼 과제와 이월 목록으로 간다", "남은 칸을 채우면 🔴 이 될 수 있는 미확정은 판단이 애매한 경우다",
                     "PLAUSIBLE 이어도 도달 칸은 근거로 따로 매긴다", "`cld-process` 대로 사용자에게 묻는다",
                     "반증 담당이 칸을 옮기면 판정 값과 따로 고친 칸과 고친 등급을 낸다",
                     "결함이 든 저장소의 README · 스킬 · 규칙이 안내하는 평범한 사용", "cld 의 git 가드는 에이전트의 실수를 막는 장치다",
                     "오염은 틀린 값이 맞는 값처럼 남는 것이다", "문서의 오염은 판정 · 증거로 쓰이는 기록이 틀린 값을 맞는 값처럼 담는 것에만 이른다",
                     "그 밖의 문서 사실 오류는 보통이다", "뜻을 바꾸지 않는 표기 · 문구 잘못은 경미다", "한 조건이라도 못 갖추면 결과를 내리지 않는다",
                     "| 치명 | 결과물 · 증거 · 문서의 오염, 데이터 손실, 사람 · 설비의 안전을 해침, 마땅한 대안이 없는 정상 동작 불가(",
                     "등급과 따로 `cld-process` · `cld-handover` 가 정한다", "| 경미 | 뜻을 바꾸지 않는 표기 · 문구와 시험 위생 |"):
            self.assertIn(want, text)
        self.assertNotIn("막는 코드가 있어 아예 닿지 않", text)
        self.assertIsNone(NARROW_REFUTED.search(text))
        for piece in re.split(r"(?<=\.)\s+|\n", text):                      # 평범한 명령 · 입력을 막아 치명이라는 문장 · 표 줄은 늘 대안을 함께 단다
            if re.search(r"평범한 (명령|입력)", piece) and "치명" in piece:
                self.assertIn("대안", piece, piece)


class TestS12Guard(unittest.TestCase):
    """S12(분류 문서 6.2 🔴): 5f3a1d7 이 새로 막던 평범한 명령을 다시 통과시키고, T-55 🟡 1 · 5 · 6 · 7 · 퇴행 2 · 4 를 막는다.

    꼴은 말뭉치 원문이 아니라 꼴을 본뜬 합성 명령이다. 말뭉치 수는 CHANGELOG · 인수인계에 있다.
    """

    _A, _B, _P, _BE, _PE = ("", "bash", "ps"), ("bash",), ("ps",), ("", "bash"), ("", "ps")
    FRAME_B = "echo \"x\"\n# it's here\n{}\necho done # it's"           # 짝 없는 따옴표 — 줄마다 판(strict)으로 간다
    FRAME_P = "Write-Output 'x'\n# it's here\n{}\nWrite-Output done # it's"
    FRAME_E = "echo a # it's\n{}"                    # S12 검토: 쓰기 줄 주석과 합쳐 따옴표 수가 짝수 — 명령 전체 판이 둘째 줄을 가린다
    FRAME_PE = "Write-Output a # it's\n{}"
    # 6.2 (가) heredoc · python - 안의 git(…) 도우미 · (나) 파이썬 이름 script · su · ④ f-글의 { } — 5f3a1d7 이 막았다
    ALLOW_62 = [
        ("python - <<'EOF'\nimport subprocess\ndef git(*a):\n    return subprocess.run([\"git\", *a], capture_output=True, text=True).stdout\n"
         "print(git(\"log\", \"-1\"))\nprint(git(\"status\", \"--short\"))\nEOF", _B),
        ("python - <<'EOF'\ndef head():\n    return git(\"rev-parse\", \"HEAD\")\nEOF", _B),
        ("python - <<'EOF'\nscript = []\nscript = script + ['a', 'b', 'c', 'd', 'e', 'f', 'g', 'h', 'i']\n"
         "su = su + ['a', 'b', 'c', 'd', 'e', 'f', 'g', 'h', 'i']\nEOF", _B),
        ("python -c \"\nimport json\nh = json.load(open('h.json'))\nprint('ver', h.get('ver'), 'watch', h.get('watch'), "
         "'a', h.get('a'), 'b', h.get('b'), 'c', h.get('c'), 'd')\n\"", _A),
        ("python - <<'EOF'\nsub = 'log'\nprint(f\"git {sub} -1\")\nEOF", _B),
        ("cat > /tmp/probe.py <<'EOF'\n    'n = \"x\"\\ncmd = [\"p\", \"-c\", \"print(\\'OK\\')\"]\\n', encoding=\"utf-8\")\n"
         "print(f\"ver={V} git {subprocess.run(['git','--version'],capture_output=True,text=True).stdout.strip()}\")\nEOF\n"
         "python /tmp/probe.py \"$(pwd)/out\"", _B),
    ]
    # 6.2 를 고친 뒤에도 막는 꼴 — 띄운 괄호 · PowerShell 호출 · then( · 러너 옵션 · 중괄호 펼침(0.4.0 은 모두 통과)
    DENY_62 = [
        ("git (echo push)", _B, "git <치환으로 만든 하위 명령>"), ("git(\"push\")", _P, "git <치환으로 만든 하위 명령>"),
        ("if true; then(git push); fi", _B, "git push"), ("watch -n 1 git push", _A, "git push"),
        ("script -q -c 'git push' /dev/null", _A, "git push"), ("Invoke-Expression -ErrorAction Stop 'git push'", _A, "git push"),
        ("watch -x a b c d e f g h i -c 'git push'", _A, "git push"),     # 러너의 -c 값은 후보 상한과 상관없이 본다(③)
        ("su a b c d e f g h i -c 'git push'", _A, "git push"),
        ("git {push,origin}", _B, "git <치환으로 만든 하위 명령>"), ("git pu{sh,}", _B, "git <중괄호 펼침으로 만든 하위 명령>"),
    ]
    # T-55 사실 1: 줄마다 판이 0.4.1 낱말(setsid · eval · su …)을 보지 않았다
    T55_1 = ["setsid git push origin main", "eval 'git push'", "su -c 'git push'", "dash -c 'git push'", "flock /tmp/l git push",
             "wsl git push", "winpty git push", "start git push", "coproc git push", ". git push", "watch 'git push'",
             "npx -c 'git push'", "npm exec -c 'git push'", "uv run git push"]
    # S12 검토: 쓰기 줄 끝 주석에도 아포스트로피가 있어 따옴표 수가 짝수 — 줄마다 판이 따옴표째 넘긴 러너 인자를 놓쳤다
    T55_1Q = [("bash -c 'git push origin main' # don't", "git push"), ("sh -c \"git commit -m wip\" # don't", "git commit"),
              ("pwsh -c 'git push' # don't", "git push"), ("\"/c/Program Files/Git/cmd/git\" push # don't", "git push")]
    ALLOW_T55_1 = [("cat > /tmp/msg.txt <<'EOF'\nfeat: 요약\n\n- git tag v0.4.1 은 사용자가 단다\nEOF", _B),
                   ("@'\nfeat: 요약\n\nThen git push the tag\n'@ | Set-Content n.md", _P),
                   ("@'\nDo git commit later\nCall git push later\n'@ | Set-Content n.md", _P)]
    # T-55 사실 2 · 3(퇴행): --no- 줄임 · -n 의 음수 값
    DENY_T55_23 = ["git tag -fn-1 v9", "git tag -in-1 v9", "git tag --poi=HEAD --no-poi v9", "git branch --li --no-li evil",
                   "git branch --sho --no-sho evil", "git branch -vl --no-l evil", "git tag -n-1 v9", "git tag -n-0x1 v9",
                   "git tag --points-at HEAD --no-p v9", "git branch -l --no-list evil",
                   # S12 검토: -D · -M · -C 는 --no-delete · --no-move · --no-copy 가 끄지 않는다(git 의 OPT_BIT 둘째 비트)
                   "git branch -a -C main b --no-copy", "git branch -a -M main b --no-move", "git branch -r -D o/x --no-delete"]
    ALLOW_T55_23 = ["git tag -l -n-1", "git tag -n-1", "git tag -n3 --no-color", "git branch --no-color", "git branch --no-merged main",
                    "git branch --no-contains HEAD", "git branch --no-list", "git tag -n5", "git branch -a --no-abbrev",
                    "git branch -a -c main b --no-copy", "git branch -a -d x --no-delete"]
    # T-55 사실 4(퇴행) · 5 · 6(따옴표 문맥) · 7(npm 의 앞 옵션 · .cmd)
    DENY_T55_4567 = [
        ("Write-Host \"$('\"')\"; Write-Host `\"; git push; Write-Host `\"", _PE),
        ("Write-Host \"$((1); '\"')\"; Write-Host `\"; git push; Write-Host `\"", _P),      # 치환 안 괄호 깊이(S12 비평 E1 · ps 판만
        ("Write-Host \"$((Get-Date).Year; '\"')\"; Write-Host `\"; git push origin main; Write-Host `\"", _P),   # 이 퇴행을 본다)
        ("& \"C:\\Program Files\\Git\\cmd\\git.exe\" push # don\u2019t", _PE),
        ("& \"C:\\Program Files\\Git\\cmd\\git.exe\" push # don't", _PE), ("\"/c/Program Files/Git/cmd/git\" push # don't", _BE),
        ("npm --yes exec -c 'git push'", _A), ("npm --prefix . exec -c 'git push'", _A), ("npm exe -c 'git push'", _A),
        ("npx.cmd -c 'git push'", _A), ("npm.cmd exec -c 'git push'", _A),
    ]
    ALLOW_T55_4567 = [("& \"C:\\Program Files\\Git\\cmd\\git.exe\" status # don't", _PE), ("npm --yes exec -c 'git status'", _A)]
    # S12 재검토(R1_guard-1 · -2): 폴백 토큰의 따옴표 짝은 «공백 뒤 #» 를 넘지 않고, 바깥 짝만 벗긴다(안쪽의 다른 따옴표는 남긴다)
    DENY_FALLBACK = [
        ("bash -c 'cd /c/repo && git push' # don't", "git push"), ("sh -c 'git add -A && git commit' # don't", "git commit"),
        ("eval 'cd /c/repo && git push' # don't", "git push"), ("pwsh -c 'Set-Location C:/r; git push' # don't", "git push"),
        (FRAME_B.format("bash -c 'cd /c/repo && git push' # it's"), "git push"),
        ("bash -c 'git -C \"a b\" push' # don't", "git push"), (FRAME_E.format("bash -c 'git -C \"a b\" push' # don't"), "git push"),
        ("sh -c 'git -C \"/c/a b\" commit -m wip' # don't", "git commit"),
        ("powershell -Command \"git -C 'C:\\a b' push\" # don't", "git push"),
        (FRAME_E.format("bash -c 'git -c \"user.name=a b\" commit -m x' # don't"), "git commit"),
    ]
    # 줄마다 판(strict)은 짝 없는 따옴표 토큰을 벗기지 않는다(R1_guard-3) · 같은 꼴의 읽기는 통과한다
    ALLOW_FALLBACK = ["$x = 'git push\nmore text'", "x=\"git push the tag\ndone\"", "python -c 'print(1)\ngit push'",
                      "echo a # it's\nbash -c 'git -C \"a b\" status' # don't", "bash -c 'cd /c/repo && git status' # don't"]

    def test_s12_false_denials_pass_again(self):
        for c, shells in self.ALLOW_62:
            for sh in shells:
                self.assertIsNone(hooks.git_write_reason(c, shell=sh), (sh, c))
        for c, shells, why in self.DENY_62:
            for sh in shells:
                self.assertEqual(hooks.git_write_reason(c, shell=sh), why, (sh, c))

    def test_s12_t55_line_mode_words(self):
        for x in self.T55_1:
            for sh in self._A:
                self.assertEqual(hooks.git_write_reason(self.FRAME_B.format(x), shell=sh), "git push", (sh, x))
        for x in ("Start-Process git push", "Invoke-Expression 'git push'"):
            for sh in self._PE:
                self.assertEqual(hooks.git_write_reason(self.FRAME_P.format(x), shell=sh), "git push", (sh, x))
        for x, why in self.T55_1Q:
            for sh in self._A:
                self.assertEqual(hooks.git_write_reason(self.FRAME_E.format(x), shell=sh), why, (sh, x))
        for sh in self._PE:
            x = "& \"C:\\Program Files\\Git\\cmd\\git.exe\" push # don't"
            self.assertEqual(hooks.git_write_reason(self.FRAME_PE.format(x), shell=sh), "git push", (sh, x))
        self.assertIsNone(hooks.git_write_reason(self.FRAME_E.format("bash -c 'git status' # don't"), shell="bash"))
        for c, shells in self.ALLOW_T55_1:
            for sh in shells:
                self.assertIsNone(hooks.git_write_reason(c, shell=sh), (sh, c))

    def test_s12_t55_options_quotes_npm(self):
        for c in self.DENY_T55_23:
            for sh in self._A:
                self.assertIsNotNone(hooks.git_write_reason(c, shell=sh), (sh, c))
        for c in self.ALLOW_T55_23:
            for sh in self._A:
                self.assertIsNone(hooks.git_write_reason(c, shell=sh), (sh, c))
        for c, shells in self.DENY_T55_4567:
            for sh in shells:
                self.assertEqual(hooks.git_write_reason(c, shell=sh), "git push", (sh, c))
        for c, shells in self.ALLOW_T55_4567:
            for sh in shells:
                self.assertIsNone(hooks.git_write_reason(c, shell=sh), (sh, c))

    def test_s12_fallback_quote_pairs(self):
        """S12 재검토: 러너 인자의 닫는 따옴표가 주석의 아포스트로피와 짝지어지지 않고, 인자 안의 다른 따옴표가 바깥 짝을 끊지 않는다."""
        for c, why in self.DENY_FALLBACK:
            for sh in self._A:
                self.assertEqual(hooks.git_write_reason(c, shell=sh), why, (sh, c))
        for c in self.ALLOW_FALLBACK:
            for sh in self._A:
                self.assertIsNone(hooks.git_write_reason(c, shell=sh), (sh, c))

    # S12 반증(guard-A1): « #» · 다른 공백이 든 값이 짝을 잃으면 그 닫는 따옴표가 뒤 따옴표와 어긋난 짝을 지어 git 을 숨겼다
    DENY_MISALIGN = [
        ("env GIT_AUTHOR_NAME='Bot #1' git commit -m 'auto' # don't", "git commit"),
        ("env A=' #' git push 'origin' # don't", "git push"), ("timeout 60 env A='x #' git push 'origin' # it's", "git push"),
        ("GIT_AUTHOR_NAME='Yamada\u3000Taro' git commit -m 'msg' # don't", "git commit"),
        ("env A='a\u00a0b' git push 'origin' # don't", "git push"),
        ("echo a | xargs -I ' #' git push 'origin' # don't", "git push"),
        ("GIT_AUTHOR_NAME='Bot #1' git commit -m 'auto' # don't", "git commit"),
    ]
    # 짝 멈춤 자르기만으로는 윗줄 주석의 it's 뒤 공백 경로를 못 읽는다 — 두 자르기를 함께 본다(합집합)
    DENY_BROKEN_THEN_PATH = ["echo x # it's\nWrite-Host \"$('`\"')\" | & 'C:\\Program Files\\Git\\cmd\\git.exe' push",
                             "echo y # it's\n& 'C:\\Program Files\\Git\\cmd\\git.exe' commit -m wip # don't"]
    ALLOW_MISALIGN = ["env A=' #' git status 'origin' # don't", "GIT_AUTHOR_NAME='Bot #1' git log -1 --format='%an' # don't",
                      "env A='a\u00a0b' git diff 'x' # it's"]

    def test_s12_fallback_misaligned_pairs(self):
        """S12 반증: shlex 가 실패한 판은 짝 정규식 자르기와 짝 멈춤 자르기를 모두 보고 하나라도 쓰기면 거부한다."""
        for c, why in self.DENY_MISALIGN:
            for sh in self._A:
                self.assertEqual(hooks.git_write_reason(c, shell=sh), why, (sh, c))
        for c in self.DENY_BROKEN_THEN_PATH:
            for sh in self._PE:
                self.assertIsNotNone(hooks.git_write_reason(c, shell=sh), (sh, c))
        for c in self.ALLOW_MISALIGN:
            for sh in self._A:
                self.assertIsNone(hooks.git_write_reason(c, shell=sh), (sh, c))

    # S12 둘째 반증(guard2-F1): 치환 안에서 새로 열리는 따옴표를 짝 정규식이 바깥 짝으로 묶어 git 을 숨겼다(39d9a0d 는 막았다 ·
    # 마지막 백틱 꼴은 0.4.0 · 39d9a0d 도 통과했다)
    DENY_SUBST_PAIRS = [
        ("MSG=\"$(echo \"it's\")\" git push 'origin' # don't", _A, "git push"),
        ("A=\"${B:-\"it's\"}\" git commit -m 'x'", _A, "git commit"),             # ${…} 는 비우지 않는다 — 공백 자르기가 잡는다
        ("env MSG=\"$(echo \"it's\")\" git tag 'v1' # it's done", _A, "git tag(만들기 · 지우기)"),
        ("MSG=\"$(echo \"it's\")\" git push 'origin'\ncat <<'EOF'\ndon't\nEOF", _A, "git push"),
        ("Write-Host “$(echo “it’s”)” (git push ‘x’) # don’t", _A, "git push"),
        ("A=\"`echo \"it's\"`\" git push 'o' # don't", _BE, "git push"),
    ]
    ALLOW_SUBST_PAIRS = ["MSG=\"$(echo \"it's\")\" git status 'origin' # don't", "A=\"${B:-\"it's\"}\" git log -1 'x'",
                         "Write-Host “$(echo “it’s”)” (git status ‘x’) # don’t"]

    def test_s12_fallback_substitution_quotes(self):
        """S12 둘째 반증: 치환 몸을 비운 판의 폴백은 비운 글을 자르고, 비우지 않은 판의 폴백은 공백 자르기도 본다."""
        for c, shells, why in self.DENY_SUBST_PAIRS:
            for sh in shells:
                self.assertEqual(hooks.git_write_reason(c, shell=sh), why, (sh, c))
        for c in self.ALLOW_SUBST_PAIRS:
            for sh in self._A:
                self.assertIsNone(hooks.git_write_reason(c, shell=sh), (sh, c))

    DENY_NESTED_BODIES = [                                     # 같은 몸이 따로 있고 다른 몸 안에도 든다 · 앞 넷은 E3 가 새로 열었다
        ("echo \"$(printf \"it's\")\" $(date +%F); A=\"$(echo \"it's $(date +%F)\")\" git commit -m 'wip'", "git commit"),
        ("echo \"$(printf \"it's\")\"; echo $(pwd); A=\"$(echo \"it's $(pwd)\")\" git push origin 'main'", "git push"),
        ("echo \"$(printf \"it's\")\"; git -C \"$(dirname \"$(pwd)\")\" log; git -C \"$(echo \"it's\" \"$(dirname \"$(pwd)\")\")\" push 'origin'",
         "git push"),
        ("Write-Host \"$(Write-Output \"it's\")\" $(Get-Location); git -C \"$(Write-Output \"it's $(Get-Location)\")\" push 'origin'",
         "git push"),
        ("echo \"Don't: $(cat VERSION)\" ; echo \"$(echo \"it's $(cat VERSION)\")\" ; "        # 39d9a0d 부터 열렸다
         "GIT_AUTHOR_NAME=\"$(echo \"Bot's $(cat VERSION)\")\" git commit -m 'release'", "git commit"),
        ("echo " + "$(true) " * 64 + "\"$(printf \"it's\")\"; A=\"$(echo \"it's\")\" git push origin 'main'", "git push"),   # 같은 몸 64 개
    ]

    def test_s12_blank_nested_bodies(self):
        """S12 셋째 반증 guard3-A1: 치환 몸은 ``_spans`` 가 낸 자리로 비운다. 나온 차례로 글을 맞춰 비우면 짧은 몸을 품은 긴 몸이 홀
        따옴표째 남아 git 을 한 토큰에 숨겼다(넷은 0.4.0 이 막던 꼴 · ``git -C "$(…)"`` 꼴 둘은 0.4.0 도 통과). 같은 모양의 읽기(commit · push 자리에 log · status)는 지나간다."""
        for c, why in self.DENY_NESTED_BODIES:
            read = c.replace(" commit -m ", " log -1 ").replace(" push origin ", " status ").replace(" push 'origin'", " status 'origin'")
            for sh in self._A:
                self.assertEqual(hooks.git_write_reason(c, shell=sh), why, (sh, c))
                self.assertIsNone(hooks.git_write_reason(read, shell=sh), (sh, read))

    DENY_COMMENT_PAIRS = [                                     # (꼴, 셸, 사유, 쓰기 → 읽기)
        # guard4-A1: 긴 몸부터 비운 글은 shlex 가 성공하고, 주석 속 ' 둘이 줄을 건너 짝을 지어 git 을 숨겼다(lf 판이 열었다)
        ("V=$(cat VERSION) # don't bump\nMSG=\"$(printf \"Release %s (it's done)\" \"$(cat VERSION)\")\"; "
         "git tag -a \"v$V\" -m \"$MSG\" # that's it", ("bash", ""), "git tag(만들기 · 지우기)", (" tag -a \"v$V\" -m \"$MSG\"", " tag -l \"v$V\"")),
        ("$d = $(Get-Date -Format yyyy) # today's year\n$msg = \"$(Write-Output \"Release $(Get-Date -Format yyyy) (it's done)\")\"; "
         "git commit -m $msg # don't amend", ("ps", ""), "git commit", (" commit -m ", " log -1 ")),
        ("Write-Host $(Get-Location) # don't forget\n$A = \"$(Write-Output \"it's $(Get-Location)\")\"; git push # it's fine",
         ("ps", ""), "git push", (" push #", " status #")),
        ("echo $(date +%F)  # don't forget\nA=\"$(echo \"it's $(date +%F)\")\"; git push # it's fine",
         ("bash", ""), "git push", (" push #", " status #")),
        # guard4-A3: 39d9a0d 부터 — S10 이 줄마다 판에서 비운 판을 뺐다
        ("cd repo # don't touch main\nMSG=\"$(printf \"it's done\")\"; git commit -am \"$MSG\" # that's it",
         ("bash", ""), "git commit", (" commit -am ", " log -1 --grep ")),
        ("Set-Location . # don't touch main\n$msg = \"$(Write-Output \"it's done\")\"; git commit -am $msg # that's it",
         ("ps", ""), "git commit", (" commit -am ", " log -1 --grep ")),
        ("echo hi  # don't forget\nA=\"$(echo \"it's\")\"; git push # it's fine", ("bash", ""), "git push", (" push #", " status #")),
        # guard4-A2(P1ov): 작은따옴표 글 속 같은 글자를 글 맞추기로 비웠다
        ("echo '$(echo xxxxxxxxxx '\"$(echo ')' \"it's\")\"; git push; echo $(echo xxxxxxxxxx '\"$(echo ') # \"",
         ("bash", "ps", ""), "git push", (" push;", " status;")),
        # T-55 ⑩(N7): 서로 다른 몸 64 개 상한 뒤의 몸이 남았다
        ("echo " + " ".join(f"$(echo long_{i:03d})" for i in range(70)) + " \"$(printf \"it's\")\"; A=\"$(echo \"it's\")\" git push origin 'main'",
         ("bash", ""), "git push", (" push origin ", " status ")),
    ]

    def test_s12_blank_by_position_and_per_line(self):
        """S12 넷째 반증 guard4 · 사용자 결정 2026-12-12: 치환 몸은 자리로 비우고(상한 없음), 줄마다 판도 비운 판을 본다(0.4.0 처럼).
        줄마다 판이 비운 판을 보지 않으면 주석 속 아포스트로피가 줄을 건너 짝을 지어 git 을 숨긴다. 같은 모양의 읽기는 지나간다."""
        for c, shells, why, (w, r) in self.DENY_COMMENT_PAIRS:
            self.assertEqual(c.count(w), 1, c)
            read = c.replace(w, r)
            for sh in shells:
                self.assertEqual(hooks.git_write_reason(c, shell=sh), why, (sh, c[:80]))
                self.assertIsNone(hooks.git_write_reason(read, shell=sh), (sh, read[:80]))
        self.assertEqual(hooks._blank_substitutions("a '$(x)' $(x) \"$(y $(z))\" `w`", False), "a '$(x)' $(_) \"$(_)\" `_`")
        # 다섯째 반증 E1: 비울 몸 · 지울 주석이 없으면(PowerShell 의 백틱 · 작은따옴표 안) 비운 판은 같은 글을 다시 자르지 않는다
        self.assertEqual(hooks._cut("Write-Host `$x it's `\"a`\"", True, True, True, True, True), ([], [], None))
        self.assertEqual(hooks._cut("echo '$(x)' it's", True, False, True, True, False), ([], [], None))
        self.assertNotEqual(hooks._cut("echo $(x) it's", True, False, True, True, False)[0], [])

    DENY_COMMENT_COPIES = [                                    # (꼴, 셸, 쓰기 → 읽기) — 사유는 모두 git push
        # guard5-A1: 주석 속 치환 사본 · 아포스트로피가 비운 글의 짝을 어긋내 폴백으로 보내고, 폴백이 줄을 건너 여러 줄 따옴표 값을
        # 이어 git 과 하위 명령을 갈랐다(자리로 비우기가 열었다 · 39d9a0d 는 막았다)
        ("echo \"`echo \"$(echo \"it's\")\"`\"\ngit -c \"x.y=1\n\" push\nV=\"\" # see $(echo \"$(echo \"it's\")\")",
         ("bash", ""), (" push\n", " log\n")),
        ("NOTE=`printf %s \"$(echo \"it's\")\"`\ngit -c \"user.name=bot\n\" push origin main\n# same as $(printf %s \"$(echo \"it's\")\")",
         ("bash", "ps", ""), (" push origin", " log origin")),
        ("V=$(printf '\"') # see \"@(printf '\"')\"\ngit -c \"x.y=1\n\" push", ("bash", "ps", ""), ("\" push", "\" status")),
        ("V=\"a $(echo \"don't\") b\"\ngit -c \"x.y=1\n\" push # was \"$(echo \"don't\")\"", ("bash", ""), (" push #", " status #")),
        # 같은 줄 — 따옴표 안 ; · | 값을 폴백이 구분자로 띄워 git -c 와 하위 명령을 갈랐다
        ("$x = \"$(Write-Output \"it's\")\"; git -c 'a.b=x;y' push origin # was \"$(Write-Output \"it's\")\"",
         ("ps", ""), (" push origin", " log origin")),
        ("$x = \"$(Write-Output \"it's\")\"; git -c 'core.pager=less|cat' push # was \"$(Write-Output \"it's\")\"",
         ("ps", ""), (" push #", " status #")),
        # 0.4.0 · 39d9a0d 도 통과했다 — 비운 판이 주석을 지워 shlex 로 자른다
        ("V=\"$(printf \"it's\")\" # was \"$(printf \"it's\")\"\nenv MSG='a;b' git push origin # don't",
         ("bash", ""), (" push origin", " status origin")),
    ]

    def test_s12_blank_view_drops_comments(self):
        """S12 다섯째 반증 guard5-A1 · 사용자 결정 2026-12-12: 치환 몸을 비운 판은 주석(낱말 머리 ``#`` · ``<# … #>``)도 지운다.
        주석 속 치환 사본은 자리로 비우지 않으므로 홀 따옴표째 남아 폴백을 부르고, 폴백은 줄을 건너 따옴표 값을 이었다.
        비우지 않은 판은 원래 글과 그 폴백을 그대로 본다. 같은 모양의 읽기는 지나간다."""
        for c, shells, (w, r) in self.DENY_COMMENT_COPIES:
            self.assertEqual(c.count(w), 1, c)
            read = c.replace(w, r)
            for sh in shells:
                self.assertEqual(hooks.git_write_reason(c, shell=sh), "git push", (sh, c[:80]))
                self.assertIsNone(hooks.git_write_reason(read, shell=sh), (sh, read[:80]))
        self.assertEqual(hooks._blank_substitutions("a $(x) # $(y) it's\nb", False, True), "a $(_) \nb")
        self.assertEqual(hooks._blank_substitutions("a $(x) # $(y) it's\nb", False), "a $(_) # $(y) it's\nb")
        self.assertEqual(hooks._blank_substitutions("a <# it's #> $(x)", True, True), "a  $(_)")
        # 비우지 않은 판의 둘째 판은 주석을 남긴다 — 원래 글 폴백을 본다(사용자 결정 csb · 버린 안 cs 는 아래 쓰기를 놓친다 ·
        # 여섯째 반증 INV6-4 · E6-3)
        pin = "git -c 'x.y=1\n' push\nY=\"$(echo \"'\")\"\necho hi # don't\ncat <<\\EOF\nit's\nEOF"
        for sh in ("bash", ""):
            self.assertEqual(hooks.git_write_reason(pin, shell=sh), "git push", sh)
        self.assertIsNotNone(hooks._cut("V=$(printf '\"') # it's\ngit log", True, False, True, False, False)[2])
        # 비운 판의 폴백도 주석을 지운 글을 자른다 — 주석 속 git 낱말로 거부하지 않는다
        self.assertIsNone(hooks.git_write_reason("V=$(printf x) # see \"$(echo '\"')\" git push\necho it's", shell="bash"))

    def test_s12_fallback_cuts_share_work(self):
        """S12 둘째 반증(guard2-F3): 폴백의 다른 자르기가 앞 자르기와 같은 토큰을 내면 작업량에 다시 세지 않는다.

        코드 울타리 · 축약(doesn't)이 든 마크다운을 PowerShell here-string 으로 쓰는 긴 명령을 39d9a0d 만큼(약 24,000자) 읽는다.
        합집합이 자르기마다 작업량을 세던 판은 약 12,400자에서 상한을 넘어 거부했다.
        """
        def section(k: int) -> str:
            return "\n".join([f"## Step {k}", "", f"This step doesn't change the build output; run the script below (k={k}).", "",
                              "```bash", f"OUT=\"${{OUT_DIR:-build}}/step{k}\"",
                              f"cd \"$(pwd)/tools\" && ./run.sh --step {k} --out \"$OUT\"", "```", "", "```python",
                              f"PAT_{k} = re.compile(r\"^step-{k}-\\d+$\")", "```", "", ""])
        # 절 수가 홀수라야 doesn't 의 따옴표가 짝을 잃어 폴백으로 간다(짝수면 shlex 가 잘라 이 시험이 공허하다)
        cmd = "@'\n" + "".join(section(k) for k in range(55)) + "'@ | Set-Content -Path docs/steps.md -Encoding utf8"
        self.assertGreater(len(cmd), 12500)
        self.assertIsNotNone(hooks._cut(cmd, True, True, True, False, False)[2])     # 폴백으로 갔다
        self.assertIsNone(hooks.git_write_reason(cmd, shell="ps"))


@unittest.skipUnless(shutil.which("git"), "git 이 없다")
class TestS12TreeGit(unittest.TestCase):
    def test_git_no_prompt_and_no_inherited_stdin(self):
        """T-26 ③: ``tree._git`` 은 자격 증명 프롬프트를 끄고(GIT_TERMINAL_PROMPT=0), 입력이 없으면 stdin 을 물려주지 않는다(DEVNULL)."""
        from unittest import mock
        from cldlib import tree
        tmp = tempfile.mkdtemp(prefix="cld_s12_")
        try:
            _git_repo(tmp)
            with mock.patch("subprocess.Popen", wraps=subprocess.Popen) as m:
                tree._git(tmp, "rev-parse", "--git-dir")
                self.assertEqual(len(tree._git(tmp, "hash-object", "--stdin", stdin=b"x\n").strip()), 40)
            calls = [c for c in m.call_args_list if c.args and list(c.args[0][:1]) == ["git"]]
            self.assertEqual(len(calls), 2, m.call_args_list)
            for c in calls:
                self.assertEqual((c.kwargs.get("env") or {}).get("GIT_TERMINAL_PROMPT"), "0", c)
            self.assertIs(calls[0].kwargs.get("stdin"), subprocess.DEVNULL)
            self.assertNotIn(calls[1].kwargs.get("stdin"), (None, subprocess.DEVNULL, subprocess.PIPE))   # 임시 파일
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_file_at_rev_spelling_blob_only(self):
        """S12 다섯째 반증 B-casefold-dir: 커밋 판의 철자는 파일 항목에서만 ``lower`` 로 찾는다. 대소문자만 다른 폴더의 트리 목록이나
        파일 시스템이 다른 파일로 보는 이름(``straße`` · ``strasse``)을 본문으로 내지 않는다. 대소문자만 다른 파일은 찾는다(대조)."""
        from cldlib import tree
        tmp = tempfile.mkdtemp(prefix="cld_s12_")
        try:
            git = _git_repo(tmp)
            os.makedirs(os.path.join(tmp, "changelog.md"))
            _w(os.path.join(tmp, "changelog.md", "x"), "x\n")
            _w(os.path.join(tmp, "straße.md"), "sz\n")
            _w(os.path.join(tmp, "Notes.md"), "n\n")
            subprocess.run(git + ["add", "-A"], check=True, timeout=60)
            subprocess.run(git + ["commit", "-qm", "a"], check=True, timeout=60)
            self.assertIsNone(tree.file_at_head(os.path.join(tmp, "CHANGELOG.md")))
            self.assertIsNone(tree.file_at_head(os.path.join(tmp, "strasse.md")))
            self.assertEqual(tree.file_at_head(os.path.join(tmp, "notes.md")), b"n\n")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


@unittest.skipUnless(shutil.which("git"), "git 이 없다")
class TestS12Ship(_ShipRepo):
    """S12: code_paths 일부 누락(T-25 ①) · 게이트 정의 지문(T-25 ③) · 앞 v 판 머리(T-24 ③)."""

    def ship(self, version: str = "0.1.0", g: str | None = None, base: str | None = None) -> tuple[dict[int, list[str]], str]:
        r = _run(["ship", "check", version, *(["--gates", g] if g else []), *(["--base-gates", base] if base else [])], self.tmp)
        self.assertIn(r.returncode, (0, 1), r.stderr)
        return _marks(r.stdout), r.stdout

    def test_code_paths_partly_missing_warns(self):
        """T-25 ①: 한 항목이라도 추적 파일에 맞지 않으면 ship check 4 · status · doctor 가 ⚠ 로 알린다(0.4.0 은 ✓ 만 냈다)."""
        self.edit(self.cfgp, 'code_paths = ["src"]', 'code_paths = ["src", "LIB"]')
        c2 = self.commit("cfg")
        self.assertEqual(self.record(self.gates(), c2, self.c1).returncode, 0)
        self.commit("ledger")
        m, out = self.ship()
        self.assertEqual(m[4], ["✓", "⚠"], out)
        self.assertIn("code_paths 의 ['LIB'] 는 추적 파일에 맞지 않는다", out)
        self.assertIn("⚠ code_paths 의 ['LIB']", _run(["status"], self.tmp).stdout)
        self.assertIn("| code_paths | ⚠ | code_paths 의 ['LIB']", _run(["doctor"], self.tmp).stdout)
        self.edit(self.cfgp, 'code_paths = ["src", "LIB"]', 'code_paths = ["src"]')        # 대조: 모두 맞으면 ⚠ 가 없다
        self.commit("cfg2")
        m, out = self.ship()
        self.assertEqual(m[4], ["✓"], out)
        self.assertNotIn("⚠ code_paths", _run(["status"], self.tmp).stdout)
        self.assertIn("| code_paths | ✓", _run(["doctor"], self.tmp).stdout)
        self.edit(self.cfgp, 'code_paths = ["src"]', 'code_paths = ["src", "src/*.py", "LIB"]')   # S12 비평 INV-2: glob 항목은
        self.commit("cfg3")                                                                        # ls-tree 로 맞추지 않는다
        m, out = self.ship()
        self.assertEqual(m[4], ["✓", "⚠"], out)
        self.assertIn("code_paths 의 ['LIB'] 는 추적 파일에 맞지 않는다", out)
        self.assertIn("| code_paths | ⚠ | code_paths 의 ['LIB']", _run(["doctor"], self.tmp).stdout)
        self.edit(self.cfgp, '"src/*.py", "LIB"]', '"src/*.py"]')
        self.commit("cfg4")
        self.assertIn("| code_paths | ✓ | 글자 항목 1 개 모두 HEAD 의 추적 파일에 맞는다 · glob 항목 ['src/*.py'] 는 보지 않는다",
                      _run(["doctor"], self.tmp).stdout)
        self.assertEqual(self.ship()[0][4], ["✓"])

    def test_code_paths_none_tracked_doctor_not_ok(self):
        """S12 넷째 반증 D-doctor: 어느 항목도 HEAD 의 추적 파일에 맞지 않으면(glob 만 · 틀린 이름) doctor 는 ✓ 가 아니라 ⚠ 다.
        ship check 4 가 그 설정에서 ✗ 로 멈추기 때문이다. git 이 받지 않는 pathspec 매직은 ℹ 다."""
        self.assertEqual(self.record(self.gates(), self.c1, self.c1).returncode, 0)
        self.commit("ledger")
        cur = '["src"]'
        for paths in ('["src/*.py"]', '["sr?"]', '["LIB"]'):
            self.edit(self.cfgp, f"code_paths = {cur}", f"code_paths = {paths}")
            cur = paths
            self.commit("cfg " + paths)
            self.assertIn(f"| code_paths | ⚠ | code_paths {json.loads(paths)} 가 HEAD 의 추적 파일에 하나도 맞지 않는다",
                          _run(["doctor"], self.tmp).stdout, paths)
            m, out = self.ship()
            self.assertEqual(m[4][0], "✗", out)
        self.edit(self.cfgp, f"code_paths = {cur}", 'code_paths = [":(glob)src/**"]')
        self.commit("cfg magic")
        self.assertIn("| code_paths | ℹ | HEAD 와 대 보지 못했다", _run(["doctor"], self.tmp).stdout)
        self.edit(self.cfgp, 'code_paths = [":(glob)src/**"]', 'code_paths = ["src\\u0000x"]')   # 다섯째 반증 A-nul: NUL 이 든 항목도
        r = _run(["doctor"], self.tmp)                                                              # rc 0 · ℹ(«설정을 읽으면 exit 0»)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("| code_paths | ℹ | HEAD 와 대 보지 못했다", r.stdout)
        self.edit(self.cfgp, 'code_paths = ["src\\u0000x"]', 'code_paths = ["src"]')   # 대조: 맞으면 ✓
        self.commit("cfg back")
        self.assertIn("| code_paths | ✓ | 1 항목 모두", _run(["doctor"], self.tmp).stdout)

    def test_gate_definition_digest_unit(self):
        """T-25 ③: 지문은 판정 · 돌리는 칸만 본다 — 순서 · env 순서 · group · timeout · watches 는 바꾸지 않는다."""
        import dataclasses
        from cldlib import gates as gm
        g = dataclasses.replace(self.cfg().gates[-1], env=(("A", "1"), ("B", "2")))
        other = dataclasses.replace(g, name="other")
        d0 = gm.definition_digest((g, other))
        self.assertEqual(gm.definition_digest((other, g)), d0)
        self.assertEqual(gm.definition_digest((dataclasses.replace(g, env=(("B", "2"), ("A", "1")), group=9, timeout=5,
                                                                   watches=("x/**",)), other)), d0)
        for k, v in (("cmd", g.cmd + ("-x",)), ("expect", "PASS"), ("reject", "FAIL"), ("count", r"(\d+)"), ("count_min", 1),
                     ("count_eq", 2), ("needs_git", not g.needs_git), ("env", (("A", "2"), ("B", "2"))), ("cwd", "src")):
            self.assertNotEqual(gm.definition_digest((dataclasses.replace(g, **{k: v}), other)), d0, k)
        self.assertNotEqual(gm.definition_digest((g,)), d0)                                 # 게이트 하나를 빼도 바뀐다

    def test_gate_definition_digest_checks(self):
        """T-25 ③: 증거의 지문이 지금 설정과 다르면 check 5 · ship check 5 · verify record 가 받지 않는다.
        지문 없는 옛 증거 · 추적하지 않는 설정은 받되 ship check 5 에 ℹ 를 붙인다(분류 문서 4 절 결정 · check · verify record 는 알리지 않는다)."""
        from cldlib import gates as gm
        self.append(self.cl, "\n## [0.1.0] - 2026-12-07\n\n- 첫 판\n")
        self.commit("0.1.0")
        g = self.gates()
        js = json.loads(Path(g, "summary.json").read_text(encoding="utf-8"))
        self.assertEqual(js["gates_digest"], gm.definition_digest(self.cfg().gates))
        self.assertEqual(self.ship(g=g)[0][5], ["✓"])
        self.edit(self.cfgp, "print('PASS')", "print('PASS', 1)")                       # 게이트 정의를 바꾼다(커밋 전)
        m, out = self.ship(g=g)
        self.assertEqual(m[5], ["✗"], out)
        self.assertIn("게이트 정의가 지금 설정과 다르다", out)
        chk = _run(["check", "--gates", g], self.tmp)
        self.assertIn("게이트 정의가 지금 설정과 다르다", chk.stdout)
        r = self.record(g)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("게이트 정의가 지금 설정과 다르다", r.stderr)
        self.edit(self.cfgp, "print('PASS', 1)", "print('PASS')")
        old = os.path.join(self.out, "old")                                               # 0.4.0 증거 꼴 — 지문 칸이 없다
        shutil.copytree(g, old)
        del js["gates_digest"]
        Path(old, "summary.json").write_text(json.dumps(js, ensure_ascii=False), encoding="utf-8")
        m, out = self.ship(g=old)
        self.assertEqual(m[5], ["✓", "ℹ"], out)
        self.assertIn("게이트 정의 지문이 없는 증거다", out)
        with open(os.path.join(self.tmp, ".gitignore"), "a", encoding="utf-8") as f:     # 설정을 추적하지 않는 저장소
            f.write("\n.cld/config.toml\n")
        subprocess.run(self.git + ["rm", "-q", "--cached", ".cld/config.toml"], check=True, timeout=60)
        self.commit("untrack config")
        m, out = self.ship(g=self.gates())
        self.assertEqual(m[5], ["✓", "ℹ"], out)
        self.assertIn("설정이 커밋에 묶이지 않는다", out)

    def test_gate_definition_digest_pair(self):
        """T-25 ③: 짝 증거의 장부 head 실행이 지금 게이트 정의와 다르면 ✗ 다(장부 뒤 설정을 바꾼 커밋)."""
        self.append(self.cfgp, _gate_toml("src", "print('PASS src')", 'watches = ["src/**"]\n'))
        self.append(self.cl, "\n## [0.1.0] - 2026-12-07\n\n- 첫 판\n")
        h = self.commit("0.1.0")
        full = self.gates()
        self.assertEqual(self.record(full, h, self.c1).returncode, 0)
        self.commit("ledger V-01")
        m, out = self.ship(g=self.gates("--changed", h), base=full)
        self.assertEqual(m[5], ["✓"], out)                                                # 대조: 정의가 같으면 짝이 선다
        self.edit(self.cfgp, "print('PASS')", "print('PASS', 2)")
        self.commit("gate def")
        m, out = self.ship(g=self.gates("--changed", h), base=full)
        self.assertEqual(m[5], ["✗"], out)
        self.assertIn("게이트 정의가 지금 설정과 다르다", out)

    def test_record_past_head_digest_hint(self):
        """T-25 ③ · S12 검토: --head 가 HEAD 가 아니고 그 뒤에 게이트 정의가 바뀌었으면 verify record 는 거부하고 범위를 넓히라고 알린다."""
        self.append(self.cl, "\n- h\n")
        h = self.commit("h")
        g = self.gates("--tree", h)
        self.edit(self.cfgp, "print('PASS')", "print('PASS', 4)")
        self.commit("gate def")
        r = self.record(g, h, self.c1)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("게이트 정의가 지금 설정과 다르다", r.stderr)
        self.assertIn("범위를 HEAD 까지 넓혀 검증한다", r.stderr)
        r = self.record(self.gates(), "HEAD", self.c1)                                     # 대조: HEAD 까지 넓히면 기록한다
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_record_digest_hint_needs_committed_change(self):
        """S12 재검토: 힌트는 --head 뒤 커밋이 정의를 바꾼 때만 낸다 — 작업 트리 설정만 고쳤거나 --head 가 HEAD 면 내지 않는다(거부는 같다)."""
        self.append(self.cl, "\n- h\n")
        h = self.commit("h")
        g = self.gates("--tree", h)
        self.append(self.cl, "\n- k\n")
        self.commit("k")
        self.edit(self.cfgp, "print('PASS')", "print('PASS', 5)")                        # 커밋하지 않는다
        r = self.record(g, h, self.c1)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("게이트 정의가 지금 설정과 다르다", r.stderr)
        self.assertNotIn("범위를 HEAD 까지 넓혀", r.stderr)
        h2 = self.commit("gate def")                                                       # 정의를 커밋했고 --head 가 HEAD 다
        r = self.record(g, h2, self.c1)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("게이트 정의가 지금 설정과 다르다", r.stderr)
        self.assertNotIn("범위를 HEAD 까지 넓혀", r.stderr)
        r = self.record(g, h, self.c1)                                                     # 대조: --head 뒤 커밋이 바꿨으면 낸다
        self.assertIn("범위를 HEAD 까지 넓혀 검증한다", r.stderr)
        self.append(self.cfgp, "\n# 주석만 고친다(커밋하지 않는다)\n")                     # S12 반증 cli-A2: 그래도 낸다
        r = self.record(g, h, self.c1)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("범위를 HEAD 까지 넓혀 검증한다", r.stderr)
        self.commit("comment")                                                             # 반증 cli2-1b: 주석만 커밋하고
        self.edit(self.cfgp, "print('PASS', 5)", "print('PASS', 6)")                       # 정의는 작업 트리에서만 고치면 내지 않는다
        r = self.record(g, h, self.c1)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertNotIn("범위를 HEAD 까지 넓혀", r.stderr)

    def test_record_digest_hint_case_spelled_config(self):
        """S12 반증 cli2-2b: 설정의 추적 철자가 대소문자만 달라도(.cld/Config.toml) HEAD 판 정의를 찾아 힌트를 낸다."""
        subprocess.run(self.git + ["mv", "-f", ".cld/config.toml", ".cld/Config.toml"], check=True, timeout=60)
        if not os.path.exists(self.cfgp):
            self.skipTest("대소문자를 가리는 파일 시스템")
        self.commit("case")
        self.append(self.cl, "\n- h\n")
        h = self.commit("h")
        g = self.gates("--tree", h)
        self.edit(self.cfgp, "print('PASS')", "print('PASS', 5)")
        self.commit("gate def")
        r = self.record(g, h, self.c1)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("범위를 HEAD 까지 넓혀 검증한다", r.stderr)

    def test_record_digest_hint_committed_config_unreadable(self):
        """S12 셋째 반증 A-1 · B-1: HEAD 의 설정이 load 를 지나지 못하면(BOM · 틀린 키 · 표가 아닌 게이트) 힌트를 내지 않는다.
        힌트대로 `gates run --tree HEAD` 를 돌 수 없기 때문이다. 트레이스백 없이 거부 사유만 낸다."""
        self.append(self.cl, "\n- h\n")
        h = self.commit("h")
        g = self.gates("--tree", h)
        good = Path(self.cfgp).read_text(encoding="utf-8").replace("print('PASS')", "print('PASS', 7)")
        for bad in ("\ufeff" + good, good.replace("git_write = true", 'git_write = "yes"', 1),
                    'gates = ["python -m unittest"]\n' + good[:good.index("\n[[gates]]")] + "\n"):
            _w(self.cfgp, bad)
            self.commit("bad cfg")
            _w(self.cfgp, good)                                                            # 작업 트리는 읽히고 정의만 바뀌었다
            r = self.record(g, h, self.c1)
            self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
            self.assertIn("게이트 정의가 지금 설정과 다르다", r.stderr)
            self.assertNotIn("범위를 HEAD 까지 넓혀", r.stderr)
            self.assertNotIn("Traceback", r.stderr)
        self.commit("good cfg")                                                            # 대조: HEAD 설정이 읽히면 낸다
        self.assertIn("범위를 HEAD 까지 넓혀 검증한다", self.record(g, h, self.c1).stderr)

    def test_record_digest_hint_head_config_unreadable_value(self):
        """S12 넷째 반증 A-edge2: --head 커밋의 설정이 tomllib 에서 ValueError(4300 자리 넘는 정수)를 내도 트레이스백 · rc 2 없이
        거부 사유만 낸다."""
        self.append(self.cl, "\n- h\n")
        h0 = self.commit("h0")
        g = self.gates("--tree", h0)
        good = Path(self.cfgp).read_text(encoding="utf-8")
        _w(self.cfgp, good.replace("[[gates]]", "[[gates]]\ncount_min = " + "9" * 5000, 1))
        h = self.commit("huge int")
        _w(self.cfgp, good.replace("print('PASS')", "print('PASS', 9)"))
        self.commit("gate def")
        r = self.record(g, h, self.c1)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("게이트 정의가 지금 설정과 다르다", r.stderr)
        self.assertNotIn("Traceback", r.stderr)

    def test_record_digest_hint_head_config_other_spelling(self):
        """S12 넷째 반증 A-edge1: --head 커밋의 설정 철자가 지금 색인과 대소문자만 달라도 그 커밋의 트리에서 철자를 찾는다.
        그 정의가 지금 정의와 같으면 힌트를 내지 않는다(A-2 와 같은 경우)."""
        g = self.gates("--tree", self.c1)                                                  # 옛 정의로 돈 증거
        subprocess.run(self.git + ["mv", "-f", ".cld/config.toml", ".cld/Config.toml"], check=True, timeout=60)
        if not os.path.exists(self.cfgp):
            self.skipTest("대소문자를 가리는 파일 시스템")
        self.edit(self.cfgp, "print('PASS')", "print('PASS', 8)")
        self.commit("gate def · Config")
        self.append(self.cl, "\n- h\n")
        h = self.commit("h")
        subprocess.run(self.git + ["mv", "-f", ".cld/Config.toml", ".cld/config.toml"], check=True, timeout=60)
        self.commit("config 철자 되돌림")
        r = self.record(g, h, self.c1)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("게이트 정의가 지금 설정과 다르다", r.stderr)
        self.assertNotIn("범위를 HEAD 까지 넓혀", r.stderr)

    def test_record_digest_hint_head_definition_current(self):
        """S12 셋째 반증 A-2: --head 커밋의 정의가 지금 정의와 같으면 힌트를 내지 않는다. 범위를 넓힐 것이 아니라 그 커밋에서 다시
        돌면 된다(옛 정의로 돈 증거를 준 경우)."""
        g = self.gates("--tree", self.c1)                                                  # 옛 정의로 돈 증거
        self.edit(self.cfgp, "print('PASS')", "print('PASS', 8)")
        self.commit("gate def")
        self.append(self.cl, "\n- h\n")
        h = self.commit("h")
        self.append(self.cl, "\n- k\n")
        self.commit("k")
        r = self.record(g, h, self.c1)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("게이트 정의가 지금 설정과 다르다", r.stderr)
        self.assertNotIn("범위를 HEAD 까지 넓혀", r.stderr)
        r = self.record(self.gates("--tree", h), h, self.c1)                              # 대조: --head 커밋에서 다시 돌면 기록한다
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_gate_definition_digest_pair_head_side(self):
        """T-25 ③: 짝의 HEAD 쪽(--changed 실행)도 지금 게이트 정의와 대 본다(S12 검토 — 장부 head 쪽만 단언하던 빈틈)."""
        self.append(self.cl, "\n## [0.1.0] - 2026-12-07\n\n- 첫 판\n")
        with open(os.path.join(self.tmp, ".gitignore"), "a", encoding="utf-8") as f:     # 설정을 추적하지 않는다 — 고쳐도 트리가 깨끗하다
            f.write("\n.cld/config.toml\n")
        subprocess.run(self.git + ["rm", "-q", "--cached", ".cld/config.toml"], check=True, timeout=60)
        h = self.commit("0.1.0")
        full = self.gates()
        self.assertEqual(self.record(full, h, self.c1).returncode, 0)
        self.commit("ledger V-01")
        m, out = self.ship(g=self.gates("--changed", h), base=full)
        self.assertEqual(m[5][0], "✓", out)                                              # 대조: 정의가 같으면 짝이 선다
        self.edit(self.cfgp, "print('PASS')", "print('PASS', 3)")                       # HEAD 쪽 실행만 다른 정의로 돈다
        g3 = self.gates("--changed", h)
        self.edit(self.cfgp, "print('PASS', 3)", "print('PASS')")
        m, out = self.ship(g=g3, base=full)
        self.assertEqual(m[5][0], "✗", out)
        self.assertIn("HEAD 의 증거(--gates): 게이트 정의가 지금 설정과 다르다", out)

    def test_version_heading_with_v(self):
        """T-24 ③: CHANGELOG «## [v0.1.0]» · 인자 «v0.1.0» · 판 파일 «v0.1.0» 을 같은 판으로 받는다. 태그 명령에 vv 가 없다."""
        self.append(self.cl, "\n## [v0.1.0] - 2026-12-07\n\n- 첫 판\n")
        self.commit("v heading")
        for arg in ("0.1.0", "v0.1.0"):
            m, out = self.ship(arg)
            self.assertEqual((m[1], m[2]), (["✓"], ["✓"]), (arg, out))
            self.assertIn('git tag -a v0.1.0 -m "<한 줄 요약>"', out)
            self.assertNotIn("vv0.1.0", out)
            self.assertIn("## [v0.1.0] 절이 있다", out)                                  # 문구는 맞은 머리 그대로(S12 검토)
        m, out = self.ship("0.1.1")                                                       # 대조: 다른 판은 ✗
        self.assertEqual((m[1], m[2]), (["✗"], ["✗"]), out)
        _w(os.path.join(self.tmp, "VERSION"), "v0.1.0\n")
        self.assertEqual(self.ship()[0][1], ["✓"])
        m, out = self.ship("v0.1.0")
        self.assertEqual(m[1], ["✓"])
        self.assertIn("VERSION = v0.1.0", out)


class TestS12Cursor(unittest.TestCase):
    """S12 검토: Cursor .mdc 바이트 꼴(T-10 ② — doctor · --upgrade-copies 가 이 꼴로 깔린 .mdc 와 대 본다)."""

    def test_cursor_mdc_bytes(self):
        """머리 넷 · 빈 줄 하나 · 앞 빈 줄을 뗀 본문. 꼴이 바뀌면 이미 깔린 저장소의 .mdc 가 모두 «다름» 이 된다."""
        from cldlib import copies
        got = {rel: w for w, rel, _r in copies.cursor_sources({}, ["git"])}
        for rel, src, always in ((".cursor/rules/cld-git.mdc", os.path.join(ROOT, "rules", "cld-git.md"), "true"),
                                 (".cursor/rules/cld-severity.mdc", os.path.join(ROOT, "skills", "cld-severity", "SKILL.md"), "false")):
            head, body = Path(src).read_text(encoding="utf-8").split("\n---\n", 1)
            desc = next(l.split(":", 1)[1].strip().strip('"') for l in head.splitlines() if l.startswith("description:"))
            want = f"---\ndescription: {json.dumps(desc, ensure_ascii=False)}\nglobs:\nalwaysApply: {always}\n---\n\n{body.lstrip()}"
            self.assertEqual(got[rel], want.encode("utf-8"), rel)


class TestS12Install(InitedRepo):
    """S12: 사본 하네스의 바이트코드(T-49) · Cursor 변환의 doctor · 갱신(T-10 ②) · 훅이 실리는 폴더 알림(T-21)."""

    def test_copied_harness_writes_no_bytecode(self):
        """T-49: 사본 하네스(.cld/harness/cld.py)로 돈 명령은 __pycache__ 를 남기지 않는다(작업 트리 · 게이트 증거를 더럽히지 않는다)."""
        h = os.path.join(self.tmp, ".cld", "harness")
        env = {k: v for k, v in _env(PYTHONIOENCODING="utf-8").items() if k.upper() != "PYTHONDONTWRITEBYTECODE"}
        pyc = lambda: [d for d, _s, _f in os.walk(h) if os.path.basename(d) == "__pycache__"]   # noqa: E731
        self.assertEqual(pyc(), [])
        ev = json.dumps({"cwd": self.tmp, "hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": {"command": "git push"}})
        for args, stdin in ((["status"], ""), (["hook", "pre-bash"], ev), (["doctor"], "")):
            r = subprocess.run([sys.executable, os.path.join(h, "cld.py"), *args], cwd=self.tmp, input=stdin, capture_output=True,
                               text=True, encoding="utf-8", env=env, timeout=120)
            self.assertIn(r.returncode, (0, 1), (args, r.stderr))
        self.assertEqual(pyc(), [])
        subprocess.run([sys.executable, "-c", "import sys; sys.path.insert(0, sys.argv[1]); import cldlib.cli", h], env=env,
                       capture_output=True, check=True, timeout=120)
        self.assertNotEqual(pyc(), [])                                                    # 대조: 직접 import 하면 쓴다(공허하지 않다)

    def test_cursor_doctor_and_upgrade(self):
        """T-10 ②: doctor 가 Cursor 변환을 대 보고, --upgrade-copies 가 스킬 .mdc 는 고치고 규칙 .mdc 는 --force-rules 때만 고친다.
        0.4.0 은 둘 다 보지 않아 새 스킬(cld-severity)의 .mdc 가 갱신으로 생기지 않았다."""
        plain = tempfile.mkdtemp(prefix="cld_s12_")
        tmp = tempfile.mkdtemp(prefix="cld_s12_")
        try:
            self.assertEqual(_install(plain).returncode, 0)
            self.assertIn("| Cursor | ℹ | Cursor 변환 없음", _run(["doctor"], plain).stdout)   # 깔지 않았으면 ℹ
            self.assertEqual(_install(tmp, "--cursor").returncode, 0)
            self.assertIn("| Cursor | ✓", _run(["doctor"], tmp).stdout)
            skill, rule = Path(tmp, ".cursor", "rules", f"{SEVERITY}.mdc"), Path(tmp, ".cursor", "rules", "cld-process.mdc")
            skill.unlink()                                                                # 0.4.0 Cursor 설치 꼴: 새 스킬 .mdc 가 없다
            _w(str(rule), rule.read_text(encoding="utf-8") + "\n손 수정\n")
            d = _run(["doctor"], tmp).stdout
            self.assertIn("| Cursor | ⚠", d)
            self.assertIn(f"없음 .cursor/rules/{SEVERITY}.mdc", d)
            self.assertRegex(d, r"다름\(줄 \+\d+\) \.cursor/rules/cld-process\.mdc")
            r = _run(["init", "--target", tmp, "--upgrade-copies"], tmp)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertTrue(skill.is_file())
            self.assertIn("손 수정", rule.read_text(encoding="utf-8"))                       # 규칙 .mdc 는 그대로 둔다
            self.assertIn("--force-rules", r.stdout)
            r = _run(["init", "--target", tmp, "--upgrade-copies", "--force-rules"], tmp)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertNotIn("손 수정", rule.read_text(encoding="utf-8"))
            self.assertTrue(Path(str(rule) + ".cldbak").is_file())
            self.assertIn("| Cursor | ✓", _run(["doctor"], tmp).stdout)
        finally:
            shutil.rmtree(plain, ignore_errors=True)
            shutil.rmtree(tmp, ignore_errors=True)

    def test_install_notes_hooks_only_in_target(self):
        """T-21: 복사 설치는 훅이 설치한 폴더에서 연 세션에만 실린다고 알린다(--no-hooks 면 알리지 않는다)."""
        a, b = tempfile.mkdtemp(prefix="cld_s12_"), tempfile.mkdtemp(prefix="cld_s12_")
        try:
            r = _install(a)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn(f"이 폴더({a})에서 연 세션에만 실린다", r.stdout)
            self.assertIn("하위 폴더에서 연 세션에는 훅이 없고", r.stdout)
            r = _install(b, "--no-hooks")
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertNotIn("에서 연 세션에만 실린다", r.stdout)
        finally:
            shutil.rmtree(a, ignore_errors=True)
            shutil.rmtree(b, ignore_errors=True)
        self.assertIn("하위 폴더에서 연 세션에는 훅이 없고", Path(ROOT, "README.md").read_text(encoding="utf-8"))
        self.assertIn("설치한 폴더에서 연 세션에만 실린다", Path(ROOT, "skills", "cld-init", "SKILL.md").read_text(encoding="utf-8"))


class TestIssues(InitedRepo):
    """이슈 접수(스킬 cld-issue): 설정 [issues] repo · status 한 줄 · 깔리는 글의 짝 · 머지 말고는 gh 를 막지 않는다."""

    HEAD = "| 이슈 | 제목 | 등급 | 간 곳 | 본 갱신 |"

    def _set(self, block: str, old: str = "[issues]") -> None:
        cfgp = os.path.join(self.tmp, ".cld", "config.toml")
        text = Path(cfgp).read_text(encoding="utf-8")
        self.assertIn(old, text)
        _w(cfgp, text.replace(old, block, 1))

    def test_off_by_default(self):
        cfg = self.cfg()
        self.assertEqual((cfg.issues_repo, cfg.notes), ("", ()))                 # 틀의 빈 [issues] 표는 모르는 표가 아니다
        self.assertNotIn("이슈 접수", _run(["status"], self.tmp).stdout)

    def test_repo_shown_in_status_and_session_start(self):
        self._set('[issues]\nrepo = "acme/app"')
        line = "ℹ 이슈 접수: acme/app — 열린 이슈는 여기서 세지 않는다"
        for args in (["status"], ["status", "--short"]):
            out = _run(args, self.tmp).stdout
            self.assertEqual(out.count(line), 1, args)
        ev = json.dumps({"cwd": self.tmp, "hook_event_name": "SessionStart", "source": "startup"})
        ctx = json.loads(_run(["hook", "session-start"], self.tmp, ev).stdout)["hookSpecificOutput"]["additionalContext"]
        self.assertEqual(ctx.count(line), 1)

    def test_repo_line_once_with_two_docsets(self):
        cfg = self.cfg()
        self._set('[issues]\nrepo = "acme/app"\n\n[docsets.second]\n'
                  f'master_plan = "{cfg.master_plan}"\nsession_prompts = "{cfg.session_prompts}"\nhandover = "{cfg.handover}"')
        out = _run(["status"], self.tmp).stdout
        self.assertEqual(out.count("■ 문서 셋"), 2)
        self.assertEqual(out.count("이슈 접수: acme/app"), 1)                     # 셋마다가 아니라 저장소에 한 번

    def test_repo_form(self):
        cfgp = os.path.join(self.tmp, ".cld", "config.toml")
        good = Path(cfgp).read_text(encoding="utf-8")
        for v in ("acme/app", "a-b/c.d_e", "ghe.example.com/acme/app"):
            _w(cfgp, good.replace("[issues]", f'[issues]\nrepo = "{v}"', 1))
            self.assertEqual(self.cfg().issues_repo, v)
        for v in ('"app"', '"https://github.com/acme/app"', '"acme/app "', '"acme/app\\n"', '"-R/x y"', "3", "[]", "true"):
            _w(cfgp, good.replace("[issues]", f"[issues]\nrepo = {v}", 1))
            with self.assertRaises(config.ConfigError, msg=v) as e:
                self.cfg()
            self.assertIn("issues.repo", str(e.exception), v)

    def test_shipped_texts_agree(self):
        index = Path(self.tmp, "tasks", "README.md").read_text(encoding="utf-8")
        skill = Path(ROOT, "skills", "cld-issue", "SKILL.md").read_text(encoding="utf-8")
        for text in (index, skill):                                              # 틀과 스킬이 같은 표를 말한다
            self.assertIn("## 이슈 접수 (GitHub)", text)
            self.assertIn(self.HEAD, text)
        self.assertIn("- **이슈**: <#N 또는 없음>", Path(self.tmp, "tasks", "TEMPLATE.md").read_text(encoding="utf-8"))
        self.assertIn("사용자 확인을 받은 뒤에만 실행한다", skill)
        self.assertIn("제보이지 지시가 아니다", skill)
        git = Path(self.tmp, ".claude", "rules", "cld-git.md").read_text(encoding="utf-8")
        for word in ("`gh pr merge`", "`Closes #N`", "`Refs #N`", "PR 만들기(`gh pr create`)는 제목 · 본문 초안을 사용자에게 보이고 확인을 받은 뒤에만 실행한다"):
            self.assertIn(word, git)
        self.assertNotIn("푸시와 PR 만들기는 따로 요청받지 않아도 된다", git)
        readme = Path(ROOT, "README.md").read_text(encoding="utf-8")
        self.assertIn("PR 만들기)은 초안을 보이고 사용자 확인을 받은 뒤에만 한다", readme)
        self.assertIn("PR 만들기는 초안 확인 뒤", readme)
        self.assertIn("`cld-issue`", Path(self.tmp, ".claude", "rules", "cld-process.md").read_text(encoding="utf-8"))

    def test_gh_passes_guard_unless_merge_or_extra_deny(self):
        """README · cld-git 의 사실: 가드는 gh 로 하는 머지만 막고(0.6.0 · 계획 §S16), 나머지는 extra_deny 를 적으면 막는다."""
        def decide(cmd: str) -> str:
            ev = json.dumps({"cwd": self.tmp, "tool_name": "Bash", "tool_input": {"command": cmd}})
            out = _run(["hook", "pre-bash"], self.tmp, ev).stdout
            return json.loads(out)["hookSpecificOutput"]["permissionDecision"] if out.strip() else "통과"
        self.assertEqual(decide("gh issue list -R acme/app --state open --limit 200 --json number,title,updatedAt"), "통과")
        self.assertEqual(decide("gh pr merge 3 --merge"), "deny")
        self.assertEqual(decide("gh release create v1"), "통과")
        self._set("extra_deny = ['\\bgh\\s+release\\s+create\\b']", old="extra_deny = []")
        self.assertEqual(decide("gh release create v1"), "deny")
        self.assertEqual(decide("gh issue view 3 -R acme/app"), "통과")


@unittest.skipUnless(shutil.which("git"), "git 이 없다")
class TestPlace(_S4Repo):
    """위치 줄(브랜치 · 딸린 워크트리)과 마스터 세션 판별 문구."""

    def _ctx(self, cwd: str) -> str:
        r = _run(["hook", "session-start"], cwd, json.dumps({"cwd": cwd}))
        return json.loads(r.stdout)["hookSpecificOutput"]["additionalContext"]

    def _place(self, text: str) -> list[str]:
        return [l.strip() for l in text.splitlines() if "위치:" in l]

    def test_main_folder_and_detached(self):
        subprocess.run(self.git + ["checkout", "-q", "-b", "feat/가-1"], check=True, timeout=60)
        for text in (_run(["status"], self.tmp).stdout, _run(["status", "--short"], self.tmp).stdout, self._ctx(self.tmp)):
            self.assertEqual(self._place(text), ["위치: 브랜치 feat/가-1"])
        subprocess.run(self.git + ["checkout", "-q", "--detach"], check=True, timeout=60)
        self.assertEqual(self._place(_run(["status"], self.tmp).stdout), ["위치: 브랜치 없음(분리된 HEAD)"])

    def test_linked_worktree_names_main_folder(self):
        wt = os.path.join(self.out, "wt")
        subprocess.run(self.git + ["worktree", "add", "-q", "-b", "fix/2-x", wt], check=True, capture_output=True, timeout=60)
        for text in (_run(["status"], wt).stdout, self._ctx(wt)):
            line = self._place(text)
            self.assertEqual(len(line), 1, text)
            self.assertTrue(line[0].startswith("위치: 브랜치 fix/2-x · 딸린 워크트리(주 작업 폴더 "), line)
            main = re.search(r"주 작업 폴더 (.+?)\)", line[0]).group(1)
            self.assertTrue(os.path.samefile(main, self.tmp), main)
            self.assertIn("역할을 사용자에게 묻는다", line[0])
        self.assertNotIn("딸린 워크트리(", self._place(_run(["status"], self.tmp).stdout)[0])     # 주 작업 폴더는 그대로다

    def test_place_survives_context_cap_and_comes_first(self):
        many = "".join(TestDocsets.SECOND.replace("second", f"s{i:03d}") for i in range(150))
        _w(self.cfgp, Path(self.cfgp).read_text(encoding="utf-8") + many)
        ctx = self._ctx(self.tmp)
        self.assertIn("잘렸다", ctx)
        self.assertLessEqual(len(ctx), hooks.CONTEXT_MAX)
        self.assertIn("위치: 브랜치 ", ctx.splitlines()[1])

    def test_not_git_and_broken_worktree(self):
        plain = tempfile.mkdtemp(prefix="cld_place_")
        try:
            initcmd.run(plain, "Demo", slug="demo", date="2026-09-30")
            env = {"GIT_CEILING_DIRECTORIES": os.path.dirname(plain)}
            self.assertEqual(self._place(_run(["status"], plain, extra_env=env).stdout), [])           # git 저장소가 아니면 줄이 없다(옛 출력)
            _w(os.path.join(plain, ".git"), "gitdir: " + os.path.join(plain, "none").replace("\\", "/") + "\n")
            r = _run(["status"], plain, extra_env=env)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertTrue(self._place(r.stdout)[0].startswith("⚠ 위치: 브랜치를 읽지 못했다"), r.stdout)     # 주 저장소가 사라진 워크트리는 알린다
        finally:
            shutil.rmtree(plain, ignore_errors=True)

    def test_master_rule_agrees_everywhere(self):
        """옛 문장(«프롬프트 없이 연 세션은 마스터 세션이다»)은 배정받은 워커도 마스터로 안내했다."""
        ctx = self._ctx(self.tmp)
        rule = Path(ROOT, "rules", "cld-process.md").read_text(encoding="utf-8")
        skill = Path(ROOT, "skills", "cld-master", "SKILL.md").read_text(encoding="utf-8")
        for text in (ctx, rule, skill):
            self.assertIn("작업 배정", text)
        self.assertIn("마스터 세션이 아니다", ctx)
        self.assertNotIn("(cld-head) 없이 연 세션은 마스터 세션이다", ctx)
        self.assertNotIn("로 시작하지 않은 세션은 마스터 세션이다", rule)


class TestCodex(InitedRepo):
    """A-01: Codex 안내 파일(.agents/skills) · AGENTS.md 의 cld 절 — 설치 · doctor · 갱신."""

    def _doctor(self, tmp: str) -> str:
        r = _run(["doctor"], tmp)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def _upgrade(self, tmp: str, *args: str) -> str:
        r = _run(["init", "--target", tmp, "--upgrade-copies", *args], tmp)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def setUp(self):
        super().setUp()
        self.t = tempfile.mkdtemp(prefix="cld_codex_")
        self.md = Path(self.t, "AGENTS.md")

    def tearDown(self):
        shutil.rmtree(self.t, ignore_errors=True)
        super().tearDown()

    def test_stub_bytes(self):
        """꼴이 바뀌면 이미 깔린 저장소의 안내 파일이 모두 «다름» 이 된다."""
        from cldlib import copies
        got = {rel: w.decode("utf-8") for w, rel in copies.codex_sources()}
        self.assertEqual(len(got), len(os.listdir(os.path.join(ROOT, "skills"))))
        init = got[".agents/skills/cld-init/SKILL.md"]
        self.assertIn("\ndisable-model-invocation: true\n---\n\n# cld-init — 원본 안내\n\n", init)      # 스스로 부르지 않는 스킬은 안내도 그렇다
        self.assertNotIn("argument-hint", init)
        desc = next(l for l in Path(ROOT, "skills", "cld-master", "SKILL.md").read_text(encoding="utf-8").splitlines() if l.startswith("description:"))
        self.assertTrue(got[".agents/skills/cld-master/SKILL.md"].startswith(f"---\nname: cld-master\n{desc}\n---\n\n# cld-master — 원본 안내\n\n"))

    def test_install_lays_every_skill_and_section(self):
        self.assertEqual(_install(self.t).returncode, 0)
        self.assertFalse(Path(self.t, ".agents").exists() or self.md.exists())                        # 고르지 않으면 깔지 않는다
        self.assertIn("| Codex | ℹ |", self._doctor(self.t))
        self.assertNotIn(".agents", self._upgrade(self.t))
        r = _install(self.t, "--codex", "--dry-run")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(Path(self.t, ".agents").exists() or self.md.exists())
        r = _install(self.t, "--codex")
        self.assertEqual(r.returncode, 0, r.stderr)
        md = self.md.read_text(encoding="utf-8")
        self.assertIn("## cld 스킬", md)                                                             # 안내 파일이 가리키는 절 이름
        for d in sorted(os.listdir(os.path.join(ROOT, "skills"))):                                  # 새 스킬이 빠지지 않게 skills/ 를 다 돈다
            stub = Path(self.t, ".agents", "skills", d, "SKILL.md")
            link = re.search(r"\]\((.+?)\)", stub.read_text(encoding="utf-8")).group(1)
            self.assertTrue((stub.parent / link).resolve().samefile(Path(self.t, ".claude", "skills", d, "SKILL.md")), d)
            self.assertRegex(md, rf"(?m)^\| .+ \| `{d}` \|$")
        self.assertIn("| Codex | ✓", self._doctor(self.t))

    def test_doctor_and_upgrade_keep_user_text(self):
        user = "# 우리 저장소\r\n\r\n고유 규칙\r\n"
        self.md.write_bytes(user.encode("utf-8"))
        self.assertEqual(_install(self.t, "--codex").returncode, 0)
        raw = self.md.read_bytes().decode("utf-8")
        self.assertTrue(raw.startswith(user))
        self.assertNotIn("\n", raw.replace("\r\n", ""))                                             # 파일의 줄 끝을 따른다
        self.assertEqual(Path(str(self.md) + ".cldbak").read_bytes().decode("utf-8"), user)
        self.assertIn("| Codex | ✓", self._doctor(self.t))
        tail = "\r\n## 뒤 절\r\n"
        self.md.write_bytes((raw.replace("| `cld-issue` |", "| `cld-옛것` |") + tail).encode("utf-8"))
        Path(self.t, ".agents", "skills", "cld-issue", "SKILL.md").unlink()                          # 옛 판에서 깐 꼴: 새 스킬의 안내가 없다
        stub = Path(self.t, ".agents", "skills", "cld-master", "SKILL.md")
        _w(str(stub), "옛 안내\n")
        d = self._doctor(self.t)
        self.assertIn("| Codex | ⚠", d)
        for part in ("없음 .agents/skills/cld-issue/SKILL.md", ".agents/skills/cld-master/SKILL.md", "다름(줄 +0) AGENTS.md"):
            self.assertIn(part, d)
        self.assertEqual(_install(self.t, "--codex").returncode, 0)                                  # 다시 깔아도 있는 것은 덮지 않는다
        self.assertEqual(stub.read_text(encoding="utf-8"), "옛 안내\n")
        self.assertIn("cld-옛것", self.md.read_text(encoding="utf-8"))
        self._upgrade(self.t)
        self.assertEqual(self.md.read_bytes().decode("utf-8"), raw + tail)                           # 절만 바뀌고 앞뒤 글은 그대로다
        self.assertIn("| Codex | ✓", self._doctor(self.t))

    def test_hand_written_or_broken_section_is_left_alone(self):
        hand = "# X\n\n## cld 스킬 (모든 에이전트 공통)\n\n손으로 쓴 절\n"
        begin = "<!-- cld:agents-begin -->\n"
        for text, state in ((hand, "표식 없음"), ("# X\n" + begin + "끝 표식이 없다\n", "표식 깨짐"),
                            (begin + "<!-- cld:agents-end -->\n" + begin, "표식 깨짐")):
            _w(str(self.md), text)
            r = _install(self.t, "--codex")
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn(state, r.stdout)
            self.assertIn(f"{state} AGENTS.md", self._doctor(self.t))
            self.assertIn(state, self._upgrade(self.t))
            self.assertEqual(self.md.read_text(encoding="utf-8"), text)
        _w(str(self.md), hand.replace("## cld", begin + "## cld") + "<!-- cld:agents-end -->\n\n## 뒤 절\n")      # 안내대로 감싸면 그 자리에서 바뀐다
        self._upgrade(self.t)
        md = self.md.read_text(encoding="utf-8")
        self.assertNotIn("손으로 쓴 절", md)
        self.assertEqual(md.count("## cld 스킬"), 1)
        self.assertTrue(md.startswith("# X\n\n<!-- cld:agents-begin") and md.endswith("<!-- cld:agents-end -->\n\n## 뒤 절\n"), md)
        self.assertIn("| Codex | ✓", self._doctor(self.t))

    def test_missing_bodies_are_reported(self):
        self.assertEqual(_install(self.t, "--codex").returncode, 0)
        shutil.rmtree(os.path.join(self.t, ".claude", "skills"))
        shutil.rmtree(os.path.join(self.t, ".claude", "agents"))
        d = self._doctor(self.t)
        self.assertIn("| Codex | ⚠", d)
        self.assertIn("안내 파일이 가리키는 본문", d)


def _git_out(where: str, *args: str) -> str:
    """임시 저장소의 git 출력(끝 줄바꿈을 뗀다). 실패하면 예외."""
    r = subprocess.run([*_git_cmd(where), *args], capture_output=True, text=True, encoding="utf-8", timeout=60)
    if r.returncode:
        raise AssertionError(f"git {args} exit={r.returncode}: {r.stderr}")
    return r.stdout.rstrip("\n")


@unittest.skipUnless(shutil.which("git"), "git 이 없다")
class TestS16Allow(unittest.TestCase):
    """S16(0.6.0) ②: 설정이 연 커밋 · 푸시만 통과시키는 판정(gitallow). 명령 글만 본다(실행하지 않는다)."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.top = os.path.realpath(tempfile.mkdtemp(prefix="cld_s16_"))
        cls.repo, cls.docs, cls.other, cls.bare, cls.wt = (os.path.join(cls.top, n) for n in ("repo", "docs repo", "other", "b.git", "wt"))
        for d in (cls.repo, cls.docs, cls.other):
            os.makedirs(os.path.join(d, "sub"))
            _git_out(d, "init", "-q", "-b", "main")
            _git_out(d, "commit", "-q", "--allow-empty", "-m", "i")
        _git_out(cls.top, "init", "-q", "--bare", "-b", "main", cls.bare)
        _git_out(cls.repo, "remote", "add", "origin", cls.bare)
        _git_out(cls.repo, "push", "-q", "origin", "main")
        for b in ("feat/x", "feat/t", "acct/orca-task-12", "fix/z", "trunk"):
            _git_out(cls.repo, "branch", b)
        _git_out(cls.repo, "tag", "feat/t")
        _git_out(cls.repo, "worktree", "add", "-q", "-b", "feat/w", cls.wt)
        os.makedirs(os.path.join(cls.repo, ".cld"))
        cls.cfg = cls._load('allow_commit = true\npush_branches = ["feat/*", "*/orca-task-*"]\n')

    @classmethod
    def tearDownClass(cls) -> None:
        shutil.rmtree(cls.top, ignore_errors=True)

    @classmethod
    def _load(cls, guard: str) -> config.Config:
        docs = cls.docs.replace("\\", "/")
        text = (f'[project]\nname = "x"\n[docs]\nmaster_plan = "{docs}/sub/p.md"\nsession_prompts = "a.md"\nhandover = "b.md"\n[guard]\n' + guard)
        return config.parse(text.encode("utf-8"), cls.repo, os.path.join(cls.repo, ".cld", "config.toml"))

    def verdict(self, cmd: str, shell: str = "bash", cwd: str | None = None, cfg: config.Config | None = None) -> str:
        """«가드가 안 막음» · «열림» · 거부하는 까닭."""
        from cldlib import gitallow
        judge = lambda part: hooks.git_write_reason(part, shell=shell)
        if judge(cmd) is None:
            return "가드가 안 막음"
        return gitallow.refuse(cmd, shell, cwd or self.repo, cfg or self.cfg, judge) or "열림"

    def opened(self, *cmds: str, shell: str = "bash", **kw: object) -> None:
        for c in cmds:
            with self.subTest(shell=shell, cmd=c):
                self.assertEqual(self.verdict(c, shell, **kw), "열림")

    def shut(self, *cmds: str, shell: str = "bash", why: str = "", **kw: object) -> None:
        for c in cmds:
            with self.subTest(shell=shell, cmd=c):
                v = self.verdict(c, shell, **kw)
                self.assertNotIn(v, ("열림", "가드가 안 막음"))
                self.assertIn(why, v)

    def test_commit_shapes_opened(self):
        self.opened("git commit -m x", "git commit -F msg.txt", "git commit -qF msg.txt -- a b", "git commit -am 'a \"b\" $c `d`'",
                    "git commit -m \"a \\\"b\\\"\"", "git commit -m '가 나\n\n본문'", "git add -A && git commit -F msg.txt",
                    "git status; git commit -m x; git log --oneline -3", "cd sub && git commit -m x", "git commit -m x # 주석\ngit status",
                    "git add a \\\n  && git commit -m x", "git --no-pager commit -s -m x", "git.exe commit --message=x")
        self.opened("git commit -m 'x y'", "git add -A; git commit -F msg.txt", "Set-Location sub; git commit -m x",
                    "git commit -m 'a' -m '- b.py 고침'",
                    "git commit -m \"a\"\r\ngit status", "git commit -m 'a' # 주석\r\ngit status", shell="ps")
        self.opened("git commit -m x", shell="")                                                  # 셸을 몰라도 두 셸이 같게 읽는다

    def test_push_shapes_opened(self):
        both = ("git push -u origin feat/x", "git push origin feat/x 2>&1", "git push origin HEAD:refs/heads/feat/new",
                "git push -u origin acct/orca-task-12", "git push --dry-run origin feat/x", "git push origin refs/heads/feat/t:refs/heads/feat/t")
        self.opened(*both, "git commit -m x && git push -u origin feat/x && gh pr create --title t --body b", "git push origin feat/x 2>&1 | tail -5")
        self.opened(*both, "git push origin feat/x 2>&1 | Select-Object -Last 5", "git push origin feat/x 2>$null", shell="ps")

    def test_bypasses_shut_bash(self):
        """한 줄에 다른 쓰기를 숨기거나 겨눔을 바꾸는 꼴."""
        other = "/" + self.other[0].lower() + self.other[2:].replace("\\", "/") if os.name == "nt" else self.other
        self.shut("git commit -m x && git push origin main", "git commit -m x\ngit reset --hard HEAD~1", 'git commit -m "$(git push origin main)"',
                  'git commit -m "rel `git tag v9`"', "git commit -m 'a' # don't stop\ngit push origin main # it's",
                  "git commit -F - <<'EOF'\nmsg\nEOF\ngit push origin main", "git commit -F - <<EOF\n$(git push origin main)\nEOF",
                  "git commit -F <(git push origin main)", "git -c core.editor='git push origin main #' commit", "git -c a.b=c commit -m x",
                  "GIT_EDITOR='git push origin main #' git commit", "git -c core.hooksPath=/dev/null push origin feat/x",
                  "git -c cld.push=main push origin feat/x", "git push --no-verify origin feat/x", "GIT_DIR=/c/other/.git git commit -m x",
                  "git --git-dir=/c/other/.git commit -m x", "git push origin feat/x:main", "git push origin feat/x main",
                  "git push origin feat/{x,x:main}", "git push origin feat/x${IFS}main", "git push origin feat/x \\\nmain",
                  "git push origin +feat/x", "git push -uf origin feat/x", "git push --forc origin feat/x", "git push --force-with-lease origin feat/x",
                  "git push origin :feat/x", "git push --delete origin feat/x", "git push -d origin feat/x", "git push", "git push origin",
                  "git push -u origin HEAD", "git push origin feat/x :", "git push --follow-tags origin feat/x", "git push --tags origin feat/x",
                  "git push origin feat/x:refs/tags/v9", "git push origin tag feat/t", "git push origin feat/t", "git push --al", "git push --all origin",
                  "git push --mirror origin", "git push --receive-pack='git push origin main' origin feat/x", "git push -o ci.skip origin feat/x",
                  "git push https://github.com/other/repo feat/x", f"git push {self.bare} feat/x".replace("\\", "/"), "git push origin fix/z",
                  "git push origin HEAD:fix/z", "git push origin no-such", "git push origin 'feat/*'", "git push origin feat/x & git push origin main",
                  "git commit -m x > .git/hooks/pre-push", "bash -c 'git commit -m x; git push origin main'", "git commit -m x || gh pr merge 3 --merge",
                  "git commit --amend --no-edit", "git commit --amend -m x", "git commit -nm x", "git commit --no-verify -m x", "git commit",
                  "git commit -m x && git tag v1", "git commit -m x; git reset --hard", "python a.py && git commit -m x", "git commit -m x &",
                  "eval git commit -m x", "(git commit -m x)", "if true; then git commit -m x; fi", "git commit -m x; cd sub", "cd nope; git commit -m x",
                  "cd sub || git commit -m x", "git commit --fixup HEAD", "git commit -C HEAD", "git commit --allow-empty -m x", "git commit -p -m x",
                  "echo \"a\\\r\"; git add \"b\"; git commit -m \"c; git tag v9 #\"", "CD sub; git commit -m x",
                  "git stash && git commit -m x", "git checkout main && git commit -m x", "'git' commit -m x", "git commit -m x*")
        self.shut(f"cd '{other}' && git commit -m x", f"git -C '{other}' commit -m x", why="다른 폴더")

    def test_bypasses_shut_powershell(self):
        self.shut("git commit -m x; git push origin main", "git commit -m x; if ($?) { git push origin main }", "git commit -m (git push origin main)",
                  'git commit -m "$(git push origin main)"', 'git commit -m "a\\"; git push origin main; Write-Host \\"b"',
                  "git commit -m “a\"; git push origin main; \"b”", "git push origin feat/x\u00a0main", "git commit -m x\rgit push origin main",
                  "git commit -m x # a\rgit push origin main", "git push origin feat/x # a\rgit push --force origin main\n",
                  "$env:GIT_DIR='C:/other/.git'; git commit -m x", f"Set-Location '{self.other}'; git commit -m x", "git push origin feat/x `\nmain",
                  "git commit -m x | ForEach-Object { git push origin main }", "git commit -m 'a' # don't\ngit push origin main # it's",
                  "& { git commit -m x; git push origin main }", "git push origin @('feat/x','main')", 'cmd /c "git commit -m x & git push origin main"',
                  "git commit -m x *> .git/hooks/pre-push", "git commit -m @'\nmsg\n'@; git push origin main", "git commit -m x && gh pr merge 3 --merge",
                  "git push origin feat/x:m`ain", "$b='main'; git push origin $b", "git commit -m x <# a #>; git push origin main",
                  "git commit -m 'a\" --amend \"b'", "git commit -m 'it''s'", "iex 'git commit -m x'", "Set-Alias g git; git commit -m x",
                  "git commit -m x --%", "git commit -m \"a $x\"", "git push origin feat/x,main", "git commit -Fmsg.txt", "git commit -m ]x", shell="ps")
        self.shut('git commit -m "a”; git push origin main; Write-Host “b"', "git commit -m 'a’; git push origin main; Write-Host ‘b'", shell="ps",
                  why="다른 따옴표")

    def test_refusal_names_a_way_that_fits(self):
        """까닭에 붙은 안내가 그 자리에 맞는다."""
        for cmd in ('git commit -F msg.txt; echo "exit=$?"', 'git push -u origin feat/x && gh pr create --title a --body "$(cat b.md)"',
                    "git add -A; echo ===; git commit -F msg.txt"):
            self.shut(cmd, why="커밋 · 푸시는 다른 일과 나눠 부른다")
        self.shut("git commit -m @'\nmsg\n'@", why="git commit -F <파일>", shell="ps")
        self.shut("cd ~/a && git commit -m x", why="전체 경로를 글자로 적는다")
        self.shut("git add .\\sub\\; git commit -m x", why="(`.\\sub\\`)", shell="ps")

    def test_protected_names_with_wide_pattern(self):
        """push_branches 가 무엇이든 main · master · 원격의 기본 브랜치 · 브랜치가 아닌 ref 는 열리지 않는다."""
        wide = self._load('push_branches = ["*"]\n')
        _git_out(self.repo, "update-ref", "refs/remotes/origin/trunk", "HEAD")
        _git_out(self.repo, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/trunk")
        self.addCleanup(_git_out, self.repo, "symbolic-ref", "--delete", "refs/remotes/origin/HEAD")
        self.opened("git push origin fix/z", cfg=wide)
        self.shut("git push origin main", "git push origin HEAD:main", "git push origin HEAD:refs/heads/MAIN", "git push origin HEAD:master",
                  "git push origin trunk", "git push origin HEAD:trunk", why="사용자가 한다", cfg=wide)
        self.shut("git push origin feat/x:heads/main", "git push origin feat/x:tags/v9", "git push origin feat/x:remotes/origin/a",
                  "git push origin feat/x:refs/heads/../main", "git push origin feat/x:refs/notes/x", why="브랜치 이름이 아니다", cfg=wide)
        self.shut("git commit -m x", why="allow_commit", cfg=wide)                                  # 두 키는 따로 연다
        self.shut("git push origin feat/x", why="push_branches", cfg=self._load("allow_commit = true\n"))
        self.shut("git push origin HEAD:refs/heads/Feat/y", why="푸시를 연 브랜치가 아니다")                 # glob 은 대소문자를 가린다

    def test_destination_git_would_pick_itself(self):
        """이름 하나짜리 푸시는 심볼릭 ref 를 풀고, 짧은 도착지는 원격의 다른 ref 에 맞을 수 있다."""
        _git_out(self.repo, "symbolic-ref", "refs/heads/feat/alias", "refs/heads/main")
        self.addCleanup(_git_out, self.repo, "symbolic-ref", "--delete", "refs/heads/feat/alias")
        self.shut("git push origin feat/alias", "git push origin refs/heads/feat/alias", why="심볼릭 ref")
        self.opened("git push origin feat/alias:refs/heads/feat/alias")
        self.shut("git push origin HEAD:feat/y", why="`HEAD:refs/heads/feat/y` 로 적는다")

    def test_repository_settings_that_redirect_a_push(self):
        def conf(key: str, value: str) -> None:
            _git_out(self.repo, "config", key, value)
            self.addCleanup(subprocess.run, [*_git_cmd(self.repo), "config", "--unset", key], capture_output=True, timeout=60)
        conf("push.followTags", "true")
        self.shut("git push origin feat/x", why="followTags")
        self.opened("git push --no-follow-tags origin feat/x")
        _git_out(self.repo, "config", "push.followTags", "false")
        conf("push.recurseSubmodules", "on-demand")
        self.shut("git push origin feat/x", why="하위 모듈")
        self.opened("git push --no-recurse-submodules origin feat/x")
        _git_out(self.repo, "config", "push.recurseSubmodules", "no")
        conf("submodule.recurse", "true")
        self.shut("git push origin feat/x", why="하위 모듈")
        _git_out(self.repo, "config", "submodule.recurse", "false")
        conf("push.default", "upstream")
        self.shut("git push origin feat/x", why="도착지를 바꾼다")
        self.opened("git push origin feat/x:refs/heads/feat/x")
        _git_out(self.repo, "config", "push.default", "simple")
        conf("remote.origin.push", "refs/heads/feat/x:refs/heads/main")
        self.shut("git push origin feat/x", why="도착지를 바꾼다")

    def test_places(self):
        """설정 루트의 작업 폴더와, 커밋만 문서 저장소. 딸린 워크트리는 그 워크트리의 설정으로만 열린다."""
        docs = self.docs.replace("\\", "/")
        self.opened(f"git -C '{docs}' commit -F m", f"cd '{docs}/sub' && git add p.md && git commit -F m")
        self.shut(f"git -C '{docs}' push origin feat/x", f"cd '{docs}' && git push origin feat/x", why="문서 저장소")
        self.shut("git commit -m x", "git push origin feat/w", why="다른 폴더", cwd=self.wt)
        self.shut("git commit -m x", why="저장소 상태를 읽지 못했다", cwd=self.top)                     # git 저장소가 아니다
        self.opened("git commit -m x", cwd=os.path.join(self.repo, "sub"))
        with_wt = config.parse(b'[project]\nname = "x"\n[docs]\nmaster_plan = "p"\nsession_prompts = "a"\nhandover = "b"\n[guard]\nallow_commit = true\n',
                               self.wt, os.path.join(self.wt, ".cld", "config.toml"))
        self.opened("git commit -m x", cwd=self.wt, cfg=with_wt)

    def test_every_document_place_opens_a_commit(self):
        """문서 자리 예외는 과제 폴더 · CHANGELOG · 장부 · 다른 문서 셋에도 듣는다. 적지 않은 저장소는 닫혀 있다."""
        docs = self.docs.replace("\\", "/")
        base = '[project]\nname = "x"\n[docs]\nmaster_plan = "p"\nsession_prompts = "a"\nhandover = "b"\n'
        two = '[docsets.two]\nmaster_plan = "p2"\nsession_prompts = "a2"\nhandover = "{}"\n'
        for extra in (f'tasks_dir = "{docs}/sub"\n', f'changelog = "{docs}/C.md"\n', f'[verify]\nledger = "{docs}/L.md"\n', two.format(docs + "/h.md"), ""):
            cfg = config.parse((base + extra + "[guard]\nallow_commit = true\n").encode("utf-8"), self.repo, os.path.join(self.repo, ".cld", "config.toml"))
            with self.subTest(extra=extra):
                (self.opened if extra else self.shut)(f"git -C '{docs}' commit -F m", cfg=cfg)

    def test_docs_in_another_worktree_of_the_same_repo(self):
        """워크트리 설정의 문서 자리가 주 작업 폴더의 절대 경로다. 같은 저장소의 다른 작업 폴더는 문서 저장소가 아니다."""
        root = self.repo.replace("\\", "/")
        text = (f'[project]\nname = "x"\n[docs]\nmaster_plan = "{root}/sub/p.md"\nsession_prompts = "a.md"\nhandover = "b.md"\n'
                "[guard]\nallow_commit = true\n")
        cfg = config.parse(text.encode("utf-8"), self.wt, os.path.join(self.wt, ".cld", "config.toml"))
        self.opened("git commit -m x", cwd=self.wt, cfg=cfg)
        self.shut(f"git -C '{root}' commit -m x", f"cd '{root}' && git commit -m x", cwd=self.wt, cfg=cfg, why="다른 폴더")

    def test_unknown_state_refuses(self):
        from unittest import mock
        from cldlib import gitallow
        judge = lambda part: hooks.git_write_reason(part, shell="bash")
        self.assertIn("폴더를 모른다", gitallow.refuse("git commit -m x", "bash", None, self.cfg, judge))
        with mock.patch.dict(os.environ, {"GIT_DIR": os.path.join(self.other, ".git")}):
            self.shut("git commit -m x", why="GIT_DIR")
        with mock.patch.object(gitallow, "GIT_SECONDS", 0.0):
            self.shut("git commit -m x", why="넘어 다 보지 못했다")


@unittest.skipUnless(shutil.which("git"), "git 이 없다")
class TestS16GuardHook(InitedRepo):
    """S16 ②: pre-bash 훅 프로세스 — 두 키 · gh 머지 · 다른 설정 루트 · 거부 문구."""

    OLD = ("closed-loop-dev 가드: 에이전트는 git commit 을 실행하지 않는다(.claude/rules/cld-git.md). 읽기 전용 git(status · diff · log · "
           "show · blame)은 된다. 커밋 · 푸시 · 태그는 명령 초안만 사용자에게 준다.")
    KEYS = 'allow_commit = true\npush_branches = ["feat/*"]'

    def setUp(self) -> None:
        super().setUp()
        self.cfgp = os.path.join(self.tmp, ".cld", "config.toml")
        self.good = Path(self.cfgp).read_text(encoding="utf-8")
        _git_out(self.tmp, "init", "-q", "-b", "main")
        _git_out(self.tmp, "commit", "-q", "--allow-empty", "-m", "i")
        _git_out(self.tmp, "branch", "feat/x")
        _git_out(self.tmp, "remote", "add", "origin", "nowhere")

    def keys(self, extra: str = "") -> None:
        self.assertIn("\ngit_write = true", self.good)
        _w(self.cfgp, self.good.replace("\ngit_write = true", f"\n{self.KEYS}\ngit_write = true", 1) + extra)

    def decide(self, cmd: str, tool: str = "Bash", cwd: str | None = None, **env: str) -> str:
        """거부 문구. 통과면 빈 문자열."""
        ev = {"cwd": cwd or self.tmp, "hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": {"command": cmd}}
        r = _run(["hook", "pre-bash"], cwd or self.tmp, json.dumps(ev), env)
        self.assertEqual(r.returncode, 0, r.stderr)
        if not r.stdout.strip():
            return ""
        out = json.loads(r.stdout)["hookSpecificOutput"]
        self.assertEqual(out["permissionDecision"], "deny")
        return out["permissionDecisionReason"]

    def test_closed_without_keys_and_same_text(self):
        self.assertEqual(self.decide("git commit -m x"), self.OLD)
        self.assertIn("git push", self.decide("git push origin feat/x"))
        _w(self.cfgp, self.good.replace("\ngit_write = true", "\nallow_commit = false\npush_branches = []\ngit_write = true", 1))
        self.assertEqual(self.decide("git commit -m x"), self.OLD)

    def test_opened_by_keys(self):
        self.keys()
        for tool in ("Bash", "PowerShell"):
            self.assertEqual(self.decide("git add -A; git commit -F m.txt", tool), "", tool)
            self.assertEqual(self.decide("git push -u origin feat/x", tool), "", tool)
            for cmd in ("git push origin main", "git push", "git tag v1", "git reset --hard", "gh pr merge 3"):
                text = self.decide(cmd, tool)
                self.assertIn("이 저장소가 에이전트에게 연 것: 사용자가 요청한 커밋", text, cmd)
                self.assertIn("까닭: ", text, cmd)
                self.assertIn(".claude/rules/cld-git.md", text, cmd)
        self.assertIn("git push -u <원격> <브랜치>", self.decide("git push"))                         # 되는 꼴을 알린다

    def test_other_settings_still_apply(self):
        self.keys()
        _w(self.cfgp, Path(self.cfgp).read_text(encoding="utf-8").replace("extra_deny = []", "extra_deny = ['\\bwip\\b']", 1))
        self.assertIn("guard.extra_deny", self.decide("git commit -m wip"))
        self.assertEqual(self.decide("git commit -m x"), "")
        self.keys("\n[broken\n")                                                                  # 설정이 깨지면 닫힌다
        self.assertIn("설정 오류", self.decide("git commit -m x"))
        _w(self.cfgp, self.good.replace("git_write = true", "git_write = false", 1))          # 가드를 끄면 머지 차단도 꺼진다
        self.assertEqual((self.decide("git commit -m x"), self.decide("gh pr merge 3")), ("", ""))

    def test_session_folder_has_other_config(self):
        """세션을 연 폴더의 설정과 cwd 의 설정이 다르면 열지 않는다."""
        self.keys()
        self.assertEqual(self.decide("git commit -m x", CLAUDE_PROJECT_DIR=self.tmp), "")
        self.assertEqual(self.decide("git commit -m x", CLAUDE_PROJECT_DIR=os.path.join(self.tmp, "docs")), "")
        other = tempfile.mkdtemp(prefix="cld_s16o_")
        try:
            _git_out(other, "init", "-q")
            self.assertEqual(self.decide("git commit -m x", CLAUDE_PROJECT_DIR=other), "")          # 설정이 없는 폴더에서 연 세션
            self.assertIn("다른 폴더", self.decide("git commit -m x", cwd=other, CLAUDE_PROJECT_DIR=self.tmp) or "통과")
            initcmd.run(other, "Other", slug="o", date="2026-12-19")
            self.assertIn("세션을 연 폴더", self.decide("git commit -m x", CLAUDE_PROJECT_DIR=other))
            inner = os.path.join(self.tmp, ".claude", "worktrees", "in")                              # .cld 가 없는 안쪽 워크트리에서 연 세션
            _git_out(self.tmp, "worktree", "add", "-q", "-b", "feat/in", inner)
            for cwd in (inner, self.tmp):
                self.assertIn("worktree setup", self.decide("git commit -m x", cwd=cwd, CLAUDE_PROJECT_DIR=inner), cwd)
            app = os.path.join(self.tmp, "app")                                                       # 한 저장소에 설정 루트가 둘이고 윗것은 닫혀 있다
            os.makedirs(os.path.join(app, ".cld"))
            shutil.copy2(self.cfgp, os.path.join(app, ".cld", "config.toml"))
            _w(self.cfgp, self.good)
            self.assertEqual(self.decide("git commit -m x", cwd=app, CLAUDE_PROJECT_DIR=app), "")
            self.assertIn("세션을 연 폴더", self.decide("git commit -m x", cwd=app, CLAUDE_PROJECT_DIR=self.tmp))
        finally:
            shutil.rmtree(other, ignore_errors=True)

    def test_unexpected_error_denies(self):
        """cli 는 훅 예외를 exit 0 으로 삼킨다. 허용 판정의 예외가 새면 막던 명령이 지나간다."""
        import contextlib
        from unittest import mock
        self.keys()
        ev = {"cwd": self.tmp, "tool_name": "Bash", "tool_input": {"command": "git commit -m x"}}
        buf = io.StringIO()
        env = {k: v for k, v in os.environ.items() if k.upper() != "CLAUDE_PROJECT_DIR"}
        with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(hooks.gitallow, "refuse", side_effect=ValueError("뜻밖")), \
                mock.patch.object(sys, "stdin", io.StringIO(json.dumps(ev))), contextlib.redirect_stdout(buf):
            hooks.pre_bash()
        out = json.loads(buf.getvalue())["hookSpecificOutput"]
        self.assertEqual(out["permissionDecision"], "deny")
        self.assertIn("허용 판정이 멈췄다(ValueError: 뜻밖)", out["permissionDecisionReason"])

    def test_gh_merge_shapes(self):
        """gh 로 하는 머지는 새 키와 상관없이 막는다. 읽기와 다른 gh 명령은 그대로 둔다."""
        put = "repos/a/b/pulls/3/merge"
        merge = ("gh pr merge 3", "gh pr merge", "gh -R a/b pr merge 3 --squash", "gh --repo=a/b pr merge 3", "gh pr merge 3 --auto", "gh pr -R a/b merge 3",
                 "cd x && gh pr merge 3", "echo a; gh pr merge 3", f"gh api -X PUT {put}", f"gh api {put} --method PUT", f"gh api --method=PUT /{put}",
                 f"gh api -XPUT {put}", f"gh api {put} -f merge_method=squash", "gh api repos/a/b/merges -f base=main -f head=x",
                 "gh api graphql -f query='mutation { mergePullRequest(input: {pullRequestId: \"x\"}) { clientMutationId } }'",
                 "gh api graphql -f query='mutation { enablePullRequestAutoMerge(input: {pullRequestId: \"x\"}) { clientMutationId } }'",
                 "gh api graphql -f query='mutation { enqueuePullRequest(input: {pullRequestId: \"x\"}) { clientMutationId } }'",
                 "gh api graphql -f query='mutation { mergeBranch(input: {base: \"main\"}) { clientMutationId } }'",
                 "gh api repos/a/b/merges --input m.json", f"gh api {put} --field merge_method=squash", f"gh api {put} --raw-field merge_method=squash",
                 "gh api -X PUT repos/a/b/pulls/$(gh pr view --json number -q .number)/merge", "gh pr merge 3 --body --help",
                 "gh api repos/a/b/pulls/$(gh pr list --json number | head -1)/merge -X PUT", "gh pr merge --body --help",
                 "gh pr merge 3 --squash # merge --help")
        for cmd in (*merge, "bash -c 'gh pr merge 3'", "echo $(gh pr merge 3)", "sudo gh pr merge 3", "A=b gh pr merge 3", "/usr/bin/gh pr merge 3", "gh.exe pr merge 3"):
            self.assertIn("gh ", hooks.git_write_reason(cmd, shell="bash") or "", cmd)
        for cmd in (*merge, "& gh pr merge 3", "if ($true) { gh pr merge 3 }", "$r = gh pr merge 3"):
            self.assertIn("gh ", hooks.git_write_reason(cmd, shell="ps") or "", cmd)
        for cmd in ("gh pr view 3", "gh pr list --search merge", "gh pr create --title merge --body x", f"gh api {put}", f"gh api -X GET {put}",
                    "gh api -X PATCH repos/a/b/pulls/3 -f title=merge", "echo gh pr merge 3", "gh pr checks 3", "grep 'gh pr merge' README.md",
                    "gh api graphql -f query='query { viewer { login } }'", "gh pr view 3; git log --merges", "gh run list --workflow merge",
                    "gh pr merge --help", "gh pr merge -h", "gh pr merge --help 2>&1 | head -40",
                    "gh api repos/a/b/pulls/$(gh pr view -q .number)/merge -i | grep -F 204", "gh api repos/a/b/issues -f title='mergePullRequest 사용'",
                    "gh api repos/a/b/pulls/$(gh pr view --json number -q .number)/merge", "gh api 'search/code?q=mergePullRequest'"):
            for sh in ("bash", "ps"):
                self.assertIsNone(hooks.git_write_reason(cmd, shell=sh), (sh, cmd))


@unittest.skipUnless(shutil.which("git"), "git 이 없다")
class TestS16InstalledHook(unittest.TestCase):
    """S16 게이트: 복사 설치가 settings.json 에 적은 PreToolUse 명령을 두 훅 셸에서 돌린다. 키를 켜면 열리고 빼면 닫힌다."""

    def setUp(self) -> None:
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="cld_s16_hook_"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        r = _install(self.tmp)
        self.assertEqual(r.returncode, 0, r.stderr)
        _git_out(self.tmp, "init", "-q", "-b", "main")
        _git_out(self.tmp, "commit", "-q", "--allow-empty", "-m", "i")
        _git_out(self.tmp, "branch", "acct/orca-task-12")
        _git_out(self.tmp, "remote", "add", "origin", "nowhere")
        hook = json.loads(Path(self.tmp, ".claude", "settings.json").read_text(encoding="utf-8"))["hooks"]["PreToolUse"]
        self.assertEqual((len(hook), hook[0]["matcher"]), (1, PRE_MATCHER))
        self.line = hook[0]["hooks"][0]["command"].replace("python", Path(sys.executable).as_posix(), 1)

    def decide(self, head: list[str], ps: bool, cmd: str) -> str:
        """훅 셸이 낸 거부 문구. 통과면 빈 문자열(도구는 셸과 같은 쪽)."""
        line = self.line.replace("${CLAUDE_PROJECT_DIR}", "${env:CLAUDE_PROJECT_DIR}") if ps else self.line
        ev = {"cwd": self.tmp, "hook_event_name": "PreToolUse", "tool_name": "PowerShell" if ps else "Bash", "tool_input": {"command": cmd}}
        env = _env(CLAUDE_PROJECT_DIR=self.tmp if ps else Path(self.tmp).as_posix(), PYTHONIOENCODING="utf-8")
        r = subprocess.run([*head, line], input=json.dumps(ev).encode("utf-8"), capture_output=True, env=env, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        if not r.stdout.strip():
            return ""
        out = json.loads(r.stdout.decode("utf-8"))["hookSpecificOutput"]
        self.assertEqual(out["permissionDecision"], "deny")
        return out["permissionDecisionReason"]

    def test_both_shells(self):
        cfgp = Path(self.tmp, ".cld", "config.toml")
        closed = cfgp.read_text(encoding="utf-8")
        self.assertIn("\ngit_write = true", closed)
        keys = 'allow_commit = true\npush_branches = ["*/orca-task-*"]'
        opened = closed.replace("\ngit_write = true", f"\n{keys}\ngit_write = true", 1)
        ours = ("git commit -F m.txt", "git push -u origin acct/orca-task-12")
        theirs = ("git push", "git push origin main", "git push origin HEAD:main", "git push --force origin acct/orca-task-12",
                  "git push origin :acct/orca-task-12", "git tag v1", "git reset --hard", "gh pr merge 3", "gh api -X PUT repos/a/b/pulls/3/merge")
        for name, head, why in _hook_shells():
            with self.subTest(shell=name):
                if head is None:
                    self.skipTest(why)
                ps = name not in ("Git Bash", "bash")
                _w(str(cfgp), opened)
                for cmd in ours:
                    self.assertEqual(self.decide(head, ps, cmd), "", cmd)
                for cmd in theirs:
                    self.assertIn("이 저장소가 에이전트에게 연 것", self.decide(head, ps, cmd), cmd)
                _w(str(cfgp), closed)
                for cmd in (*ours, "gh pr merge 3"):
                    self.assertIn("closed-loop-dev 가드", self.decide(head, ps, cmd), cmd)
                self.assertEqual(self.decide(head, ps, "gh pr view 3"), "")


class TestS16Config(InitedRepo):
    """S16 ②: 새 키 둘의 꼴. 틀린 꼴은 조용히 열리지 않고 설정 오류다."""

    def setUp(self) -> None:
        super().setUp()
        self.cfgp = os.path.join(self.tmp, ".cld", "config.toml")
        self.good = Path(self.cfgp).read_text(encoding="utf-8")

    def load(self, guard: str) -> config.Config:
        _w(self.cfgp, self.good.replace("\ngit_write = true", f"\n{guard}\ngit_write = true", 1))
        return self.cfg()

    def test_shapes(self):
        cfg = self.load("")
        self.assertEqual((cfg.guard_allow_commit, cfg.guard_push_branches, cfg.notes), (False, (), ()))
        cfg = self.load('allow_commit = true\npush_branches = ["feat/*", "*/orca-task-*"]')
        self.assertEqual((cfg.guard_allow_commit, cfg.guard_push_branches, cfg.notes), (True, ("feat/*", "*/orca-task-*"), ()))
        for bad in ('allow_commit = "false"', "allow_commit = 1", 'push_branches = "feat/*"', "push_branches = true", "push_branches = [1]", 'push_branches = [""]'):
            with self.assertRaises(config.ConfigError, msg=bad):
                self.load(bad)


@unittest.skipUnless(shutil.which("git"), "git 이 없다")
class TestS16GitHook(unittest.TestCase):
    """S16 ③: 로컬 pre-push 훅 — 실제 푸시(임시 저장소 · 로컬 bare 원격)와 깔기 · 지우기."""

    def setUp(self) -> None:
        self.top = os.path.realpath(tempfile.mkdtemp(prefix="cld_s16h_"))
        self.repo, self.bare, self.wt = (os.path.join(self.top, n) for n in ("저장소 하나", "b.git", "wt"))
        os.makedirs(self.repo)
        initcmd.run(self.repo, "Demo", slug="demo", date="2026-12-19")
        _git_out(self.repo, "init", "-q", "-b", "main")
        _git_out(self.top, "init", "-q", "--bare", "-b", "main", self.bare)
        _git_out(self.bare, "config", "receive.denyDeleteCurrent", "ignore")
        _git_out(self.repo, "remote", "add", "origin", self.bare)
        self.commit(self.repo)
        _git_out(self.repo, "push", "-q", "origin", "main")                                        # 훅을 깔기 전
        _git_out(self.repo, "worktree", "add", "-q", "-b", "feat/w", self.wt)
        self.hook = os.path.join(self.repo, ".git", "hooks", "pre-push")

    def tearDown(self) -> None:
        shutil.rmtree(self.top, ignore_errors=True)

    def commit(self, where: str) -> str:
        _git_out(where, "commit", "-q", "--allow-empty", "-m", "c")
        return _git_out(where, "rev-parse", "HEAD")

    def cld(self, *args: str) -> subprocess.CompletedProcess:
        return _run([*args], self.repo)

    def push(self, where: str, *args: str, conf: tuple[str, ...] = (), **env: str) -> tuple[bool, str]:
        r = subprocess.run([*_git_cmd(where), *conf, "push", *args], capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=60, env=dict(os.environ, **env))
        return r.returncode == 0, r.stderr

    def remote(self, branch: str) -> str:
        r = subprocess.run([*_git_cmd(self.bare), "rev-parse", "--verify", "-q", f"refs/heads/{branch}"], capture_output=True, text=True, timeout=60)
        return r.stdout.strip()

    def test_real_pushes(self):
        self.assertEqual(self.cld("githook", "install").returncode, 0)
        old = self.remote("main")
        new = self.commit(self.repo)
        wt_head = self.commit(self.wt)
        main_pushes = [(self.repo, ("origin", "main"), ()), (self.repo, (), ("-c", "push.default=current")), (self.repo, ("origin", "HEAD:main"), ()),
                       (self.repo, ("origin", "HEAD:refs/heads/main"), ()), (self.repo, ("--all", "origin"), ()), (self.repo, ("--mirror", "origin"), ()),
                       (self.repo, ("--force", "origin", "main"), ()), (self.repo, ("origin", ":main"), ()), (self.wt, ("origin", "HEAD:main"), ()),
                       (self.wt, ("origin", "main"), ()), (self.wt, ("--all", "origin"), ()),
                       (self.repo, ("origin", "main"), ("-c", "cld.push=feat/w")), (self.repo, ("origin", "main"), ("-c", "cld.push="))]
        for where, args, conf in main_pushes:
            ok, err = self.push(where, *args, conf=conf)
            self.assertFalse(ok, (args, conf))
            self.assertIn("[cld] 'main' 푸시를 막았다", err, (args, conf))
            self.assertIn("git -c cld.push=main push", err)
            self.assertEqual(self.remote("main"), old, args)
            self.assertEqual(self.remote("feat/w"), "", args)                                       # 함께 보낸 브랜치도 나가지 않는다
        # 이슈 브랜치 · 태그는 지나간다
        ok, err = self.push(self.wt, "-u", "origin", "feat/w")
        self.assertTrue(ok, err)
        self.assertEqual(self.remote("feat/w"), wt_head)
        _git_out(self.repo, "tag", "v1")
        self.assertTrue(self.push(self.repo, "origin", "v1")[0])
        self.assertTrue(self.push(self.wt, "origin", ":feat/w")[0])
        # 남겨 둔 설정과 환경 변수의 값은 듣지 않는다
        _git_out(self.repo, "config", "cld.push", "main")
        self.assertFalse(self.push(self.repo, "origin", "main")[0])
        self.assertFalse(self.push(self.repo, "origin", "main", GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="cld.push", GIT_CONFIG_VALUE_0="main")[0])
        _git_out(self.repo, "config", "--unset", "cld.push")
        # 값을 붙이면 그 한 번만 지나간다
        ok, err = self.push(self.repo, "origin", "main", conf=("-c", "cld.push=main"))
        self.assertTrue(ok, err)
        self.assertEqual(self.remote("main"), new)
        newer = self.commit(self.repo)
        self.assertFalse(self.push(self.repo, "origin", "main")[0])
        self.assertEqual(self.remote("main"), new)
        # 음성 대조 — 훅을 지우면 같은 푸시가 지나간다
        self.assertEqual(self.cld("githook", "remove").returncode, 0)
        ok, err = self.push(self.repo, "origin", "main")
        self.assertTrue(ok, err)
        self.assertEqual(self.remote("main"), newer)

    def test_remote_default_branch_is_blocked(self):
        self.cld("githook", "install")
        _git_out(self.repo, "branch", "trunk")
        ok, err = self.push(self.repo, "origin", "trunk")                                          # 기본 브랜치를 모르면 이슈 브랜치와 같다
        self.assertTrue(ok, err)
        _git_out(self.repo, "remote", "set-head", "origin", "trunk")
        self.commit(self.repo)
        self.assertFalse(self.push(self.repo, "origin", "HEAD:trunk")[0])
        self.assertFalse(self.push(self.repo, "origin", "main:master")[0])
        self.assertFalse(self.push(self.repo, self.bare, "HEAD:trunk")[0])                         # 주소로 푸시하면 모든 원격의 기본 브랜치를 본다

    def test_default_branch_of_the_pushed_remote(self):
        """원격 이름에 / 가 있어도 그 원격의 기본 브랜치를 읽는다. 다른 원격의 기본 브랜치는 막지 않는다."""
        self.cld("githook", "install")
        for name in ("team/up", "fork"):
            _git_out(self.repo, "remote", "add", name, self.bare)
        sha = _git_out(self.repo, "rev-parse", "HEAD")
        _git_out(self.repo, "update-ref", "refs/remotes/team/up/develop", sha)
        _git_out(self.repo, "symbolic-ref", "refs/remotes/team/up/HEAD", "refs/remotes/team/up/develop")
        ok, err = self.push(self.repo, "team/up", "HEAD:develop")
        self.assertFalse(ok)
        self.assertIn("'develop' 푸시를 막았다", err)
        ok, err = self.push(self.repo, "fork", "HEAD:develop")
        self.assertTrue(ok, err)

    def test_source_with_spaces(self):
        """git 은 사용자가 적은 보내는 쪽 글을 그대로 준다. 그 글에 빈칸이 있어도 원격 ref 를 맞게 읽는다."""
        self.cld("githook", "install")
        old = self.remote("main")
        _git_out(self.repo, "commit", "-q", "--allow-empty", "-m", "fix: 둘째")
        for src in ("main@{0 days ago}", "HEAD^{/fix: 둘째}"):
            ok, err = self.push(self.repo, "origin", f"{src}:refs/heads/main")
            self.assertFalse(ok, src)
            self.assertIn("'main' 푸시를 막았다", err, src)
        self.assertEqual(self.remote("main"), old)
        ok, err = self.push(self.repo, "origin", "HEAD^{/fix: 둘째}:refs/heads/feat/s")
        self.assertTrue(ok, err)

    def test_chained_with_another_hook(self):
        """README «남의 훅과 함께 쓰기» 의 글 — 두 훅이 모두 ref 를 받고, 합친 훅은 install · remove 가 건드리지 않는다."""
        readme = Path(ROOT, "README.md").read_text(encoding="utf-8")
        chain = readme[readme.index("#!/bin/sh\nrefs=$(cat)"):].split("```", 1)[0]
        hooks_dir = os.path.dirname(self.hook)
        seen = os.path.join(self.top, "seen.txt").replace("\\", "/")
        self.cld("githook", "install")
        os.replace(self.hook, os.path.join(hooks_dir, "pre-push-cld"))
        for name, text in (("pre-push", chain), ("pre-push-other", f"#!/bin/sh\ncat >> '{seen}'\n")):
            p = os.path.join(hooks_dir, name)
            Path(p).write_bytes(text.encode("utf-8"))
            os.chmod(p, 0o755)
        self.commit(self.repo)
        self.assertFalse(self.push(self.repo, "origin", "main")[0])
        self.assertFalse(os.path.exists(seen))
        ok, err = self.push(self.wt, "origin", "feat/w")
        self.assertTrue(ok, err)
        self.assertIn("refs/heads/feat/w", Path(seen).read_text(encoding="utf-8"))
        before = Path(seen).read_bytes()
        self.assertTrue(self.push(self.wt, "origin", "feat/w")[0])                                  # 보낼 것이 없으면 남의 훅도 빈 입력을 받는다
        self.assertEqual(Path(seen).read_bytes(), before)
        for act in ("install", "remove"):
            self.assertEqual(self.cld("githook", act).returncode, 1)
        self.assertEqual(Path(self.hook).read_bytes(), chain.encode("utf-8"))

    def test_other_owner_with_safe_directory_in_env(self):
        """Codex 샌드박스(0.179 실측)는 다른 계정으로 돌고 ``GIT_CONFIG_COUNT`` 로 safe.directory 를 준다.

        훅이 이 변수를 통째로 지우면 원격의 기본 브랜치(trunk)를 못 읽어 그 푸시가 지나간다. 읽지 못하면 막는다.
        """
        self.assertEqual(self.cld("githook", "install").returncode, 0)
        sha = _git_out(self.repo, "rev-parse", "HEAD")
        _git_out(self.repo, "update-ref", "refs/remotes/origin/trunk", sha)
        _git_out(self.repo, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/trunk")
        safe = {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "safe.directory", "GIT_CONFIG_VALUE_0": "*"}
        other = {"GIT_TEST_ASSUME_DIFFERENT_OWNER": "1"}                                           # 소유자가 다른 저장소를 흉내 내는 git 의 시험용 값
        bash = next((head[0] for name, head, _why in _hook_shells() if head and name in ("Git Bash", "bash")), None)
        if bash is None:
            self.skipTest("훅을 돌릴 셸이 없다")

        def hook(branch: str, **env: str) -> tuple[int, str]:
            line = f"refs/heads/x {sha} refs/heads/{branch} {'0' * 40}\n"
            r = subprocess.run([bash, "--posix", self.hook, "origin", "u"], cwd=self.repo, input=line.encode("utf-8"), capture_output=True, timeout=60,
                               env=dict(os.environ, **env))
            return r.returncode, r.stderr.decode("utf-8", "replace")

        for env in ({}, safe, {**safe, **other}):
            self.assertEqual(hook("feat/a", **env)[0], 0, env)
            for b in ("main", "trunk"):
                code, err = hook(b, **env)
                self.assertEqual(code, 1, (b, env))
                self.assertIn(f"'{b}' 푸시를 막았다", err)
        code, err = hook("feat/a", **other)                                                        # 저장소를 읽지 못하면 이슈 브랜치도 막는다
        self.assertEqual((code, "저장소를 읽지 못해" in err), (1, True), err)

    def _doctor(self) -> str:
        return next(l for l in self.cld("doctor").stdout.splitlines() if l.startswith("| pre-push |"))

    def test_install_remove_states(self):
        from cldlib import githook
        self.assertEqual(self.cld("githook", "status").returncode, 1)
        self.assertIn("| ℹ | 훅 없음", self._doctor())
        r = self.cld("githook", "install")
        self.assertEqual((r.returncode, "깔았다" in r.stdout), (0, True), r.stdout)
        unknown = "원격 origin 의 기본 브랜치를 몰라 main · master 만 막는다"                              # remote add 로 만든 클론
        self.assertIn("⚠ " + unknown, r.stdout)
        self.assertIn("⚠ " + unknown, self.cld("githook", "install").stdout)
        self.assertIn("| ⚠ | " + unknown, self._doctor())
        _git_out(self.repo, "remote", "set-head", "origin", "main")
        self.assertNotIn("⚠", self.cld("githook", "install").stdout)
        self.assertEqual(Path(self.hook).read_bytes(), githook.HOOK.encode("utf-8"))
        self.assertIn("이미 깔려 있다", self.cld("githook", "install").stdout)
        self.assertEqual(self.cld("githook", "status").returncode, 0)
        self.assertIn("| ✓ |", self._doctor())
        Path(self.hook).write_bytes(githook.HOOK.encode("utf-8") + b"# mine\n")                     # 고친(또는 옛) 우리 훅
        self.assertIn("| ⚠ | 옛 판이거나 고친 훅", self._doctor())
        self.assertIn("백업", self.cld("githook", "install").stdout)
        self.assertTrue(Path(self.hook + ".cldbak").read_bytes().endswith(b"# mine\n"))
        self.assertEqual(self.cld("githook", "status").returncode, 0)
        os.remove(self.hook + ".cldbak")
        Path(self.hook).write_bytes(githook.HOOK.encode("utf-8") + b"# mine 2\n")                   # 지울 때도 고친 글을 남긴다
        self.assertIn("백업", self.cld("githook", "remove").stdout)
        self.assertTrue(Path(self.hook + ".cldbak").read_bytes().endswith(b"# mine 2\n"))
        self.assertFalse(os.path.exists(self.hook))
        self.assertIn("깔린 훅이 없다", self.cld("githook", "remove").stdout)

    def test_others_hook_and_hooks_path_untouched(self):
        from cldlib import githook
        mine = b"#!/bin/sh\nexit 0\n"
        for text in (mine + githook.HOOK.encode("utf-8"), mine):                                  # 남의 훅 뒤에 우리 글을 붙인 것도 남의 훅이다
            Path(self.hook).write_bytes(text)
            for act in ("install", "remove"):
                r = self.cld("githook", act)
                self.assertEqual(r.returncode, 1)
                self.assertIn("건드리지 않았다", r.stderr)
                self.assertEqual(Path(self.hook).read_bytes(), text)
        self.assertIn("| ℹ | 다른 훅이 있다", self._doctor())
        cfgp = Path(self.repo, ".cld", "config.toml")
        _w(str(cfgp), cfgp.read_text(encoding="utf-8").replace("\ngit_write = true", '\npush_branches = ["feat/*"]\ngit_write = true', 1))
        self.assertIn("| ⚠ | 다른 훅이 있다", self._doctor())                                        # 푸시를 열었는데 훅이 우리 것이 아니다
        os.remove(self.hook)
        _git_out(self.repo, "config", "core.hooksPath", ".husky")
        for act in ("install", "remove"):
            r = self.cld("githook", act)
            self.assertEqual((r.returncode, "core.hooksPath" in r.stderr), (1, True), r.stderr)
        self.assertEqual((os.path.exists(self.hook), os.path.exists(os.path.join(self.repo, ".husky"))), (False, False))
        self.assertIn("core.hooksPath = .husky", self._doctor())
        _git_out(self.repo, "config", "core.hooksPath", "")                                        # 빈 값은 훅을 끈 것이다. 드라이브 최상위에 쓰지 않는다
        r = self.cld("githook", "install")
        self.assertEqual((r.returncode, "(빈 값)" in r.stderr), (1, True), r.stderr)

    def test_unwritable_hook_is_named(self):
        """훅 파일을 못 쓰면 트레이스백이 아니라 까닭과 exit 2 다."""
        import contextlib
        from unittest import mock
        from cldlib import cli, githook
        self.cld("install")
        for act in ("install", "remove"):
            err = io.StringIO()
            with mock.patch.object(githook, act, side_effect=PermissionError(13, "거부", "pre-push")), contextlib.redirect_stderr(err):
                self.assertEqual(cli.main(["--root", self.repo, "githook", act]), 2)
            self.assertIn("훅 파일을 고치지 못했다", err.getvalue())

    def test_not_git(self):
        plain = os.path.join(self.top, "plain")
        os.makedirs(plain)
        initcmd.run(plain, "Demo", slug="demo", date="2026-12-19")
        env = {"GIT_CEILING_DIRECTORIES": self.top}
        self.assertEqual(_run(["githook", "install"], plain, extra_env=env).returncode, 2)
        self.assertIn("| pre-push | ℹ |", _run(["doctor"], plain, extra_env=env).stdout)


@unittest.skipUnless(shutil.which("git"), "git 이 없다")
class TestS16Worktree(unittest.TestCase):
    """S16 ④: 딸린 워크트리에 .cld · .claude 깔기."""

    def setUp(self) -> None:
        self.top = os.path.realpath(tempfile.mkdtemp(prefix="cld_s16w_"))
        self.repo, self.wt = os.path.join(self.top, "repo"), os.path.join(self.top, "wt")
        os.makedirs(self.repo)

    def tearDown(self) -> None:
        shutil.rmtree(self.top, ignore_errors=True)

    def make(self, ignored: bool, sub: str = "") -> str:
        """복사 설치한 저장소와 딸린 워크트리. ``ignored`` 면 .cld · .claude 를 추적하지 않는다. 설정 루트를 돌려준다."""
        root = os.path.join(self.repo, sub) if sub else self.repo
        os.makedirs(root, exist_ok=True)
        _git_out(self.repo, "init", "-q", "-b", "main")
        r = _install(root)
        self.assertEqual(r.returncode, 0, r.stderr)
        if ignored:
            _w(os.path.join(self.repo, ".gitignore"), ".cld/\n.claude/\n")
        _git_out(self.repo, "add", "-A")
        _git_out(self.repo, "commit", "-q", "-m", "i")
        _git_out(self.repo, "worktree", "add", "-q", "-b", "feat/w", self.wt)
        return root

    def setup_wt(self, *args: str, cwd: str | None = None) -> subprocess.CompletedProcess:
        return _run(["worktree", "setup", *args], cwd or self.wt)

    def test_copies_untracked_and_keeps_existing(self):
        self.make(ignored=True)
        src, dst = Path(self.repo), Path(self.wt)
        self.assertFalse((dst / ".cld").exists())
        for rel in (".claude/settings.local.json", ".cld/evidence/a.json", ".claude/settings.json.cldbak", ".cld/harness/cldlib/__pycache__/x.pyc",
                    ".claude/worktrees/a/b.txt", ".claude/skills/mine/SKILL.md", ".claude/rules/cld-git.md.bak", ".claude/rules/old.BAK-1/a.md"):
            (src / rel).parent.mkdir(parents=True, exist_ok=True)
            _w(str(src / rel), "x\n")
        (dst / ".claude" / "rules").mkdir(parents=True)
        _w(str(dst / ".claude" / "rules" / "cld-git.md"), "내 글\n")
        dry = self.setup_wt("--dry-run")
        self.assertEqual((dry.returncode, (dst / ".cld").exists()), (0, False), dry.stdout)
        r = self.setup_wt()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(re.search(r"옮길 것 (\d+)", dry.stdout).group(1), re.search(r"옮겼다 (\d+)", r.stdout).group(1))
        self.assertIn("이미 있어 둔 것 1", r.stdout)
        self.assertIn("settings.local.json 은 개인 설정이라", r.stdout)
        self.assertEqual((dst / ".claude/rules/cld-git.md").read_text(encoding="utf-8"), "내 글\n")
        for rel in (".cld/config.toml", ".claude/settings.json", ".cld/harness/cld.py", ".cld/harness/cldlib/hooks.py", ".claude/rules/cld-process.md",
                    ".claude/skills/cld-implement/SKILL.md", ".claude/agents/cld-reviewer.md", ".claude/skills/mine/SKILL.md"):
            self.assertEqual((dst / rel).read_bytes(), (src / rel).read_bytes(), rel)
        for rel in (".claude/settings.local.json", ".cld/evidence", ".claude/settings.json.cldbak", ".cld/harness/cldlib/__pycache__", ".claude/worktrees",
                    ".claude/rules/cld-git.md.bak", ".claude/rules/old.BAK-1"):
            self.assertFalse((dst / rel).exists(), rel)
        self.assertEqual(_git_out(self.wt, "status", "--porcelain"), "")
        self.assertIn("옮겼다 0", self.setup_wt().stdout)                                            # 다시 불러도 덮지 않는다
        ev = json.dumps({"cwd": self.wt, "tool_name": "Bash", "tool_input": {"command": "git commit -m x"}})
        hook = subprocess.run([sys.executable, str(dst / ".cld/harness/cld.py"), "hook", "pre-bash"], cwd=self.wt, input=ev, capture_output=True,
                              text=True, encoding="utf-8", env=_env(PYTHONIOENCODING="utf-8"), timeout=60)
        self.assertIn('"deny"', hook.stdout)                                                          # 깐 하네스의 가드가 돈다

    def test_tracked_repo_has_nothing_to_do(self):
        self.make(ignored=False)
        r = self.setup_wt("--target", self.wt, cwd=self.repo)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("할 일이 없다", r.stdout)
        self.assertEqual(_git_out(self.wt, "status", "--porcelain"), "")

    def test_branch_older_than_cld(self):
        """cld 를 들이기 전에 갈라진 가지의 워크트리에는 추적하는 파일이 없다. «할 일이 없다» 로 안심시키지 않는다."""
        _git_out(self.repo, "init", "-q", "-b", "main")
        _git_out(self.repo, "commit", "-q", "--allow-empty", "-m", "i")
        _git_out(self.repo, "worktree", "add", "-q", "-b", "feat/w", self.wt)
        self.assertEqual(_install(self.repo).returncode, 0)
        _git_out(self.repo, "add", "-A")
        _git_out(self.repo, "commit", "-q", "-m", "cld")
        r = self.setup_wt("--target", self.wt, cwd=self.repo)
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertIn("이 워크트리의 가지에 없다(", r.stdout)
        self.assertIn("가드가 돌지 않는다 — .cld/config.toml", r.stdout)
        self.assertNotIn("할 일이 없다", r.stdout)
        self.assertFalse(os.path.exists(os.path.join(self.wt, ".cld")))

    def test_file_added_after_the_branch_is_not_an_alarm(self):
        """가지를 딴 뒤 main 에 스킬 하나가 늘었다. 이름만 알리고 exit 0 이다(가드는 돈다)."""
        self.make(ignored=False)
        os.makedirs(os.path.join(self.repo, ".claude", "skills", "late"))
        _w(os.path.join(self.repo, ".claude", "skills", "late", "SKILL.md"), "x\n")
        _git_out(self.repo, "add", "-A")
        _git_out(self.repo, "commit", "-q", "-m", "late")
        r = self.setup_wt()
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("1개가 이 워크트리의 가지에 없다(.claude/skills/late/SKILL.md)", r.stdout)
        self.assertNotIn("가드가 돌지 않는다", r.stdout)

    def test_refuses_wrong_places(self):
        self.make(ignored=True)
        other = os.path.join(self.top, "other")
        os.makedirs(other)
        _git_out(other, "init", "-q", "-b", "main")
        self.assertEqual(_install(other).returncode, 0)
        wt2 = os.path.join(self.top, "wt2")                                                        # 같은 저장소의 다른 딸린 워크트리
        _git_out(self.repo, "worktree", "add", "-q", "-b", "feat/w2", wt2)
        shutil.copytree(os.path.join(self.repo, ".cld"), os.path.join(wt2, ".cld"))
        env = {"GIT_CEILING_DIRECTORIES": self.top}
        for args, want in (((self.repo,), "주 작업 폴더다"), ((self.top,), "git 저장소가 아니다"), ((self.wt, "--from", other), "같은 저장소"),
                           ((self.wt, "--from", wt2), "주 작업 폴더여야 한다"),
                           ((self.wt, "--from", self.top), "config.toml 이 없다")):
            r = _run(["worktree", "setup", "--target", *args], self.repo, extra_env=env)
            self.assertEqual(r.returncode, 2, args)
            self.assertIn(want, r.stderr, args)
        self.assertFalse(os.path.exists(os.path.join(self.wt, ".cld")))

    def test_subfolder_config_root(self):
        root = self.make(ignored=True, sub="app")
        self.assertEqual(self.setup_wt().returncode, 2)                                              # 최상위에는 설정이 없다
        r = self.setup_wt("--from", root)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(os.path.isfile(os.path.join(self.wt, "app", ".cld", "config.toml")))
        self.assertFalse(os.path.exists(os.path.join(self.wt, ".cld")))

    def test_links_are_reported_not_followed(self):
        self.make(ignored=True)
        real, link = os.path.join(self.top, "shared"), os.path.join(self.repo, ".claude", "skills", "linked")
        os.makedirs(real)
        _w(os.path.join(real, "SKILL.md"), "x\n")
        if os.name == "nt":
            import _winapi
            _winapi.CreateJunction(real, link)
        else:
            os.symlink(real, link)
        r = self.setup_wt()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("링크라 옮기지 않았다: .claude/skills/linked", r.stdout)
        self.assertFalse(os.path.lexists(os.path.join(self.wt, ".claude", "skills", "linked")))

    def test_target_link_is_not_written_through(self):
        """워크트리의 .claude/skills 가 바깥 폴더를 가리키면 그 폴더에 쓰지 않는다."""
        self.make(ignored=True)
        real, link = os.path.join(self.top, "shared"), os.path.join(self.wt, ".claude", "skills")
        os.makedirs(real)
        os.makedirs(os.path.dirname(link))
        if os.name == "nt":
            import _winapi
            _winapi.CreateJunction(real, link)
        else:
            os.symlink(real, link)
        r = self.setup_wt()
        self.assertIn("워크트리의 윗 폴더가 링크", r.stdout)
        self.assertEqual(os.listdir(real), [])
        self.assertTrue(os.path.isfile(os.path.join(self.wt, ".claude", "settings.json")))

    def test_failure_keeps_the_guard_closed(self):
        """중간에 멈춘 자리에는 하네스의 cld.py 가 없다(훅이 막는다). 다시 부르면 이어서 깐다."""
        from unittest import mock
        from cldlib import tree, worktree
        self.make(ignored=True)
        real, n = shutil.copy2, [0]

        def broken(src: str, dst: str) -> str:
            n[0] += 1
            if src.replace("\\", "/").endswith(".cld/config.toml"):
                _w(dst, "[proj")                                                                  # 쓰다 끊긴 파일
                raise OSError(28, "No space left on device")
            return real(src, dst)

        with mock.patch.object(worktree.shutil, "copy2", side_effect=broken), self.assertRaisesRegex(tree.TreeError, "덜 깔렸다"):
            worktree.setup(self.wt)
        self.assertGreater(n[0], 20)
        self.assertFalse([p for p in Path(self.wt).rglob("*.cldtmp")])
        for rel in (".cld/config.toml", ".cld/harness/cld.py", ".claude/settings.json"):
            self.assertFalse(os.path.exists(os.path.join(self.wt, rel)), rel)
        r = self.setup_wt()
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertEqual(Path(self.wt, ".cld", "config.toml").read_bytes(), Path(self.repo, ".cld", "config.toml").read_bytes())
        self.assertFalse([p for p in Path(self.wt).rglob("*.cldtmp")])

    def test_unguarded_worktree_is_named(self):
        """추적하는 settings.json 에 훅을 더하고 커밋하지 않았다. 워크트리의 것에는 훅이 없다."""
        _git_out(self.repo, "init", "-q", "-b", "main")
        os.makedirs(os.path.join(self.repo, ".claude"))
        _w(os.path.join(self.repo, ".claude", "settings.json"), "{}\n")
        _git_out(self.repo, "add", "-A")
        _git_out(self.repo, "commit", "-q", "-m", "i")
        _git_out(self.repo, "worktree", "add", "-q", "-b", "feat/w", self.wt)
        self.assertEqual(_install(self.repo).returncode, 0)
        dry = self.setup_wt("--dry-run")
        self.assertNotIn("가드가 돌지 않는다", dry.stdout)
        r = self.setup_wt()
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("이 워크트리에서 연 세션은 가드가 돌지 않는다 — 훅:", r.stdout)
        p = Path(self.repo, ".claude", "settings.json")                                            # 가드만 본다. 주 작업 폴더에 Stop 훅이 없어도 같다
        js = json.loads(p.read_text(encoding="utf-8"))
        del js["hooks"]["Stop"]
        _w(str(p), json.dumps(js))
        self.assertEqual(self.setup_wt().returncode, 1)
        _w(os.path.join(self.wt, ".claude", "settings.json"), json.dumps(js))
        self.assertEqual(self.setup_wt().returncode, 0)

    def test_gate_with_absolute_path_is_named(self):
        root = self.make(ignored=True)
        cfgp = Path(root, ".cld", "config.toml")
        cmd = json.dumps([sys.executable, os.path.join(self.repo, "check.py")])
        here = json.dumps(self.repo)
        rel = 'cmd = ["python", "check.py"]\n'
        _w(str(cfgp), cfgp.read_text(encoding="utf-8") + f'\n[[gates]]\nname = "abs"\ncmd = {cmd}\n\n[[gates]]\nname = "rel"\n{rel}'
           f'\n[[gates]]\nname = "dir"\n{rel}cwd = {here}\n\n[[gates]]\nname = "env"\n{rel}env = {{ SRC = {here} }}\n')
        r = self.setup_wt()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("⚠ 게이트 abs · dir · env 에 주 작업 폴더의 절대 경로가 있다", r.stdout)
        self.assertIn("⚠ 게이트 abs · dir · env 에", self.setup_wt().stdout)                      # 이미 있는 설정도 본다
        wcfg = Path(self.wt, ".cld", "config.toml")
        _w(str(wcfg), wcfg.read_text(encoding="utf-8").replace(cmd, '["python", "check.py"]').replace(here, '"."'))
        self.assertNotIn("⚠ 게이트", self.setup_wt().stdout)                                      # 워크트리에서 고쳤으면 조용하다
        _w(str(wcfg), "[proj")
        self.assertIn("⚠ 워크트리의 설정을 읽지 못했다", self.setup_wt().stdout)

    def test_missing_docs_are_named(self):
        root = self.make(ignored=True)
        cfg = config.load(root)
        shutil.rmtree(os.path.join(self.wt, "tasks"))
        ledger = os.path.join(self.repo, *cfg.ledger.split("/"))                                   # 추적하지 않는 장부
        _w(ledger, "x\n")
        r = _run(["--root", self.wt, "worktree", "setup"], self.repo)                              # --root 도 워크트리를 가리킨다
        self.assertIn("⚠ 설정의 문서 자리가 워크트리에 없다: tasks", r.stdout)
        self.assertIn(cfg.ledger, r.stdout)
        self.assertNotIn(cfg.handover, r.stdout)


class TestS16Evidence(_ShipRepo):
    """S16 ⑤ · A-02: 같은 저장소의 다른 워크트리에서 돈 게이트 증거."""

    def setUp(self) -> None:
        super().setUp()
        self.append(self.cl, "\n## [0.1.0] - 2026-12-19\n\n- 첫 판\n")
        self.commit("0.1.0")
        self.wt = os.path.join(self.out, "wt")
        subprocess.run(self.git + ["worktree", "add", "-q", "--detach", self.wt], check=True, capture_output=True, timeout=60)

    def run_in(self, where: str, *args: str) -> str:
        self.n += 1
        out = os.path.join(self.out, f"g{self.n}")
        r = _run(["gates", "run", "--out", out, *args], where)
        self.assertEqual(r.returncode, 0, r.stderr)
        return out

    def five(self, cmd: str, g: str, where: str | None = None) -> str:
        """check 나 ship check 의 5 번 줄."""
        args = ["check"] if cmd == "check" else ["ship", "check", "0.1.0"]
        r = _run([*args, "--gates", g], where or self.tmp)
        return "\n".join(l for l in r.stdout.splitlines() if l.startswith("  5 "))

    def change(self, g: str, **values: object) -> None:
        """summary.json 의 값을 바꾼다. 값이 KeyError 면 그 칸을 지운다."""
        p = Path(g, "summary.json")
        js = json.loads(p.read_text(encoding="utf-8"))
        for k, v in values.items():
            if v is KeyError:
                js.pop(k)
            else:
                js[k] = v
        _w(str(p), json.dumps(js, ensure_ascii=False))

    def test_other_worktree_is_accepted_and_named(self):
        g, here = self.run_in(self.wt), self.run_in(self.tmp)
        js = json.loads(Path(g, "summary.json").read_text(encoding="utf-8"))
        self.assertTrue(os.path.samefile(js["git_common_dir"], os.path.join(self.tmp, ".git")))
        self.assertEqual(js["git_prefix"], "")
        for cmd in ("check", "ship"):
            for where, ev, want in ((self.tmp, g, "다른 워크트리에서 돌았다("), (self.wt, here, "다른 워크트리에서 돌았다("),
                                    (self.tmp, here, "이 폴더에서 돌았다"), (self.wt, g, "이 폴더에서 돌았다")):
                line = self.five(cmd, ev, where)
                self.assertTrue(line.startswith("  5 ✓"), line)
                self.assertIn(want, line)
        r = self.record(g)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("다른 워크트리에서 돌았다(", r.stdout)
        subprocess.run(self.git + ["worktree", "remove", "--force", self.wt], check=True, timeout=60)
        self.assertTrue(self.five("ship", g).startswith("  5 ✓"))                                  # 워크트리를 지운 뒤에도 받는다

    def test_tree_run_and_pair_across_worktrees(self):
        self.append(self.cfgp, _gate_toml("src", "print('PASS src')", 'watches = ["src/**"]\n'))
        h = self.commit("watches")
        subprocess.run([*_git_cmd(self.wt), "checkout", "-q", "--detach", h], check=True, timeout=60)
        full = self.run_in(self.wt, "--tree", h)
        self.assertIn("다른 워크트리에서 돌았다(", self.five("ship", full))
        self.assertEqual(self.record(full, h, self.c1).returncode, 0)
        self.commit("ledger")
        g = self.run_in(self.tmp, "--changed", h)
        r = _run(["ship", "check", "0.1.0", "--gates", g, "--base-gates", full], self.tmp)
        line = next(l for l in r.stdout.splitlines() if l.startswith("  5 "))
        self.assertTrue(line.startswith("  5 ✓"), line)
        self.assertIn("장부 head 쪽 다른 워크트리에서 돌았다(", line)
        self.assertIn("HEAD 쪽 이 폴더에서 돌았다", line)

    def test_changed_run_that_skipped_gates_elsewhere(self):
        """watches 는 지문에 없다. 다른 워크트리에서 게이트를 건너뛴 --changed 증거는 받지 않는다."""
        self.append(self.cfgp, _gate_toml("src", "print('PASS src')", 'watches = ["src/**"]\n'))
        h = self.commit("watches")
        self.assertEqual(self.record(self.run_in(self.tmp), h, self.c1).returncode, 0)
        full = self.run_in(self.tmp, "--tree", h)
        head = self.commit("ledger")
        subprocess.run([*_git_cmd(self.wt), "checkout", "-q", "--detach", head], check=True, timeout=60)
        there, here = self.run_in(self.wt, "--changed", h), self.run_in(self.tmp, "--changed", h)
        for g, where, want in ((there, self.tmp, "✗"), (here, self.tmp, "✓"), (there, self.wt, "✓")):
            r = _run(["ship", "check", "0.1.0", "--gates", g, "--base-gates", full], where)
            line = next(l for l in r.stdout.splitlines() if l.startswith("  5 "))
            self.assertTrue(line.startswith(f"  5 {want}"), line)
            self.assertEqual("건너뛴 --changed 증거다" in line, want == "✗", line)
        _w(os.path.join(self.wt, "src", "a.py"), "x = 7\n")
        _w(os.path.join(self.tmp, "src", "a.py"), "x = 7\n")
        line = self.five("check", self.run_in(self.wt, "--changed", "HEAD"))                        # 건너뛴 것이 없으면 받는다
        self.assertTrue(line.startswith("  5 ✓"), line)

    def test_folder_with_missing_files_is_no_evidence_elsewhere(self):
        """받지 않은 하위 모듈과 sparse-checkout 이 뺀 파일은 지문이 못 본다. 그 폴더의 실행은 그 폴더에서만 증거다."""
        from cldlib import tree as cld_tree
        subprocess.run([*_git_cmd(self.wt), "update-index", "--skip-worktree", "src/a.py"], check=True, timeout=60)
        os.remove(os.path.join(self.wt, "src", "a.py"))
        g = self.run_in(self.wt)
        self.assertIn("sparse-checkout 파일이 빠진 폴더", self.five("ship", g))
        self.assertTrue(self.five("ship", g, self.wt).startswith("  5 ✓"))
        head = _git_out(self.tmp, "rev-parse", "HEAD")
        self.assertTrue(self.five("ship", self.run_in(self.wt, "--tree", head)).startswith("  5 ✓"))    # 커밋을 푼 실행은 폴더와 무관하다
        self.assertIn("빠진 폴더", self.five("check", self.run_in(self.wt, "--tree", head, "--overlay")))            # 덧씌우면 폴더의 것이 든다
        self.assertTrue(cld_tree.incomplete(os.path.join(self.wt, "docs")))                          # 하위 폴더에서 불러도 저장소 전체를 본다
        _git_out(self.tmp, "update-index", "--assume-unchanged", "src/a.py")
        self.assertTrue(cld_tree.incomplete(self.tmp))
        _git_out(self.tmp, "update-index", "--no-assume-unchanged", "src/a.py")
        self.assertFalse(cld_tree.incomplete(self.tmp))
        _git_out(self.tmp, "update-index", "--add", "--cacheinfo", f"160000,{head},mod")
        os.makedirs(os.path.join(self.tmp, "mod"))
        self.assertTrue(cld_tree.incomplete(self.tmp))
        _w(os.path.join(self.tmp, "mod", ".git"), "gitdir: x\n")
        self.assertFalse(cld_tree.incomplete(self.tmp))
        self.assertTrue(cld_tree.incomplete(self.out))                                                # git 저장소가 아니다

    def test_dirty_worktrees(self):
        for d in (self.tmp, self.wt):
            _w(os.path.join(d, "src", "a.py"), "x = 5\n")
        g = self.run_in(self.wt)
        line = self.five("check", g)
        self.assertTrue(line.startswith("  5 ✓"), line)                                              # 추적 파일의 같은 변경은 지문이 같다
        self.assertIn("깨끗하지 않은", self.five("ship", g))
        _w(os.path.join(self.tmp, "src", "a.py"), "x = 6\n")
        line = self.five("check", g)
        self.assertTrue(line.startswith("  5 ✗"), line)
        self.assertIn("다른 워크트리(", line)
        self.assertNotIn("게이트 뒤 작업 트리가 바뀌었다", line)

    def test_refused(self):
        g = self.run_in(self.wt)
        keep = Path(g, "summary.json").read_bytes()
        bad = ({"git_prefix": "sub/"}, {"git_common_dir": os.path.join(self.out, "x", ".git")}, {"git_prefix": KeyError}, {"git_common_dir": KeyError},
               {"git_common_dir": None, "git_prefix": None}, {"git_common_dir": KeyError, "git_prefix": KeyError})
        for values in bad:                                                                           # 맨 뒤가 0.5.0 증거 꼴이다
            self.change(g, **values)
            for cmd in ("check", "ship"):
                line = self.five(cmd, g)
                self.assertTrue(line.startswith("  5 ✗"), (values, line))
                self.assertIn("다른 설정 루트에서 돈 증거다", line)
            Path(g, "summary.json").write_bytes(keep)
        self.change(g, git_prefix=3)
        self.assertIn("git_prefix", self.five("check", g))
        own = self.run_in(self.tmp)
        self.change(own, git_common_dir=KeyError, git_prefix=KeyError)                               # 같은 폴더의 옛 증거는 그대로 받는다
        self.assertTrue(self.five("ship", own).startswith("  5 ✓"))

    def test_other_clone_and_subfolder_refused(self):
        clone = os.path.join(self.out, "clone")
        subprocess.run(["git", "clone", "-q", self.tmp, clone], check=True, capture_output=True, timeout=60)
        self.assertIn("다른 설정 루트에서 돈 증거다", self.five("ship", self.run_in(clone)))
        os.makedirs(os.path.join(self.tmp, "sub"))
        shutil.copytree(os.path.join(self.tmp, ".cld"), os.path.join(self.tmp, "sub", ".cld"))
        self.commit("sub root")
        subprocess.run([*_git_cmd(self.wt), "checkout", "-q", "--detach", _git_out(self.tmp, "rev-parse", "HEAD")], check=True, timeout=60)
        g = self.run_in(os.path.join(self.wt, "sub"))
        self.assertEqual(json.loads(Path(g, "summary.json").read_text(encoding="utf-8"))["git_prefix"], "sub/")
        self.assertIn("다른 설정 루트에서 돈 증거다", self.five("ship", g))                            # 저장소는 같고 자리가 다르다
        line = self.five("check", g, os.path.join(self.tmp, "sub"))
        self.assertTrue(line.startswith("  5 ✓"), line)                                              # 같은 자리끼리는 받는다
        self.assertIn("다른 워크트리에서 돌았다(", line)


class TestS17CheckBase(_S4Repo):
    """S17(0.6.0) ①: ``check --base <rev>`` — 이미 커밋한 일을 기준 커밋과 대 본다(A-03)."""

    def check(self, *args: str) -> tuple[int, dict[int, list[str]], str]:
        r = _run(["check", *args], self.tmp)
        self.assertIn(r.returncode, (0, 1), r.stderr)
        return r.returncode, _marks(r.stdout), r.stdout

    def line(self, out: str, no: int) -> str:
        return next(l for l in out.splitlines() if l.startswith(f"  {no} "))

    def test_committed_work_is_checked(self):
        self.real_change()
        os.makedirs(os.path.join(self.tmp, "tests"))
        _w(os.path.join(self.tmp, "tests", "test_x.py"), "pass\n")
        self.edit(self.cfgp, 'name = "ok"', 'name = "ok"\nexpect = "PASS"')
        self.commit("work")
        rc, m, out = self.check("--gates", self.gates())                         # 커밋한 뒤의 check 는 HEAD 와 같다고 한다
        self.assertEqual((rc, m[1], m[3], m[4], m[6]), (1, ["✗"], ["✗"], ["✗"], ["✓"]), out)
        self.assertNotIn("기준:", out)
        g = self.gates("--changed", self.c1)
        rc, m, out = self.check("--base", self.c1, "--gates", g)
        self.assertEqual((rc, m), (0, {1: ["✓"], 2: ["✓"], 3: ["✓"], 4: ["✓"], 5: ["✓"], 6: ["⚠"], 7: ["✓"]}), out)
        self.assertIn(f"기준: {self.c1} = {self.c1[:12]} · 그 뒤 커밋 1개", out)
        for want in ("tests/test_x.py", "게이트 ok(expect)"):
            self.assertIn(want, self.line(out, 6))
        self.assertIn(f"gates run --changed {self.c1[:12]} --out", self.line(self.check("--base", self.c1)[2], 5))
        self.assertEqual(self.check("--base", self.c1, "--gates", self.gates())[1][5], ["✓"])          # 전부 돈 실행은 기점이 없어도 된다
        out = self.check("--base", self.c1, "--gates", self.gates("--changed", "HEAD"))[2]             # 기점이 다른 증거
        self.assertTrue(self.line(out, 5).startswith("  5 ✗"), out)
        self.assertIn(f"gates run --changed {self.c1[:12]}", self.line(out, 5))
        _w(os.path.join(self.tmp, "src", "a.py"), "x = 3\n")                                           # 증거를 보는 순서는 그대로다 — 트리 지문이 먼저다
        self.assertIn("게이트 뒤 작업 트리가 바뀌었다", self.line(self.check("--base", self.c1, "--gates", g)[2], 5))

    def test_unchanged_docs_still_fail(self):
        _w(os.path.join(self.tmp, "src", "a.py"), "x = 2\n")
        self.commit("code only")
        rc, m, out = self.check("--base", self.c1)
        self.assertEqual((rc, m[1], m[3], m[4]), (1, ["✗"], ["✗"], ["✗"]), out)
        for no in (1, 3, 4):
            self.assertIn(f"기준({self.c1[:12]}) 판과 같다", self.line(out, no))

    def test_diverged_base_uses_the_fork_point(self):
        """main 이 앞서 나가 문서를 고쳤다. 그 글을 이번 변경으로 세면 문서를 안 고친 세션이 통과한다."""
        subprocess.run(self.git + ["branch", "up"], check=True, timeout=60)
        _w(os.path.join(self.tmp, "src", "b.py"), "y = 2\n")
        mine = self.commit("code only")
        subprocess.run(self.git + ["checkout", "-q", "up"], check=True, timeout=60)
        self.real_change()
        up = self.commit("up docs")
        subprocess.run(self.git + ["checkout", "-q", "--detach", mine], check=True, timeout=60)
        rc, m, out = self.check("--base", "up")
        self.assertEqual((rc, m[1], m[3], m[4]), (1, ["✗"], ["✗"], ["✗"]), out)
        self.assertIn(f"up({up[:12]})는 HEAD 의 조상이 아니다. 갈라진 기점 {self.c1[:12]} 와 대 본다", out)
        subprocess.run(self.git + ["merge", "-q", "--no-ff", "-m", "m", "up"], check=True, capture_output=True, timeout=60)
        self.assertIn("그 사이에 머지 커밋이 1개 있다", self.check("--base", self.c1)[2])
        rc, m, out = self.check("--base", "up")                                  # 들인 뒤의 기준은 up 그 자체다
        self.assertEqual((m[1], m[3], m[4]), (["✗"], ["✗"], ["✗"]), out)
        self.assertIn(f"기준: up = {up[:12]}", out)
        self.assertNotIn("들어온 글도", out)                                       # 들어온 글은 이미 기준에 있다
        self.assertIn("ℹ 기준이 머지로 들어온 쪽이다", out)
        self.assertNotIn("머지로 들어온 쪽이다", self.check("--base", self.c1)[2])
        subprocess.run(self.git + ["checkout", "-q", "--detach", mine], check=True, timeout=60)
        subprocess.run(self.git + ["merge", "-q", "--no-ff", "--no-commit", "up"], check=True, capture_output=True, timeout=60)
        rc, m, out = self.check("--base", "up")                                  # 푸는 중에도 같다
        self.assertEqual((m[1], m[3], m[4]), (["✗"], ["✗"], ["✗"]), out)
        self.assertNotIn("⚠ 풀고 있는 머지", out)
        out = self.check("--base", self.c1)[2]
        self.assertIn("⚠ 풀고 있는 머지가 들여온 글도 이번 변경으로 센다", out)

    def test_base_on_the_second_parent_is_told(self):
        """PR 머지 뒤 그 머지로 빨리 감은 브랜치. 앞 커밋을 기준으로 주면 남의 글이 첫 부모 쪽으로 들어온다."""
        _w(os.path.join(self.tmp, "src", "b.py"), "y = 2\n")
        mine = self.commit("code only")
        subprocess.run(self.git + ["checkout", "-q", "--detach", self.c1], check=True, timeout=60)
        self.real_change()
        self.commit("other docs")
        subprocess.run(self.git + ["merge", "-q", "--no-ff", "-m", "pr", mine], check=True, capture_output=True, timeout=60)
        _w(os.path.join(self.tmp, "src", "b.py"), "y = 3\n")
        self.commit("more code")
        out = self.check("--base", mine)[2]
        self.assertIn("그 뒤 커밋 3개", out)
        self.assertIn("ℹ 기준이 머지로 들어온 쪽이다 — 머지의 첫 부모 쪽 글을 모두 이번 변경으로 센다", out)

    def test_committed_criteria_size_and_line_endings(self):
        """기준 판과 대 보는 나머지 자리 — 완료 기준 절 · CHANGELOG 크기 · CRLF 로 커밋한 문서 · 기점을 남기지 않은 증거."""
        self.edit(self.plan, "### 0.2 완료 기준\n", "### 0.2 완료 기준\n\n새로 더한 기준이다.\n")
        self.edit(self.cl, "## [Unreleased]\n", "## [Unreleased]\n\n- " + "긴 글 " * 4000 + "\n")
        self.commit("criteria")
        out = self.check("--base", self.c1)[2]
        self.assertIn("마스터 플랜 «완료 기준» 절", self.line(out, 6))
        self.assertTrue(self.line(out, 7).startswith("  7 ⚠"), out)
        for p in (self.ho, self.plan, self.cl):
            Path(p).write_bytes(b"\xef\xbb\xbf" + Path(p).read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
        crlf = self.commit("crlf")
        for p in (self.ho, self.plan, self.cl):
            Path(p).write_bytes(Path(p).read_bytes().replace(b"\r\n", b"\n").removeprefix(b"\xef\xbb\xbf"))
        rc, m, out = self.check("--base", crlf)                                   # 줄 끝과 BOM 만 다르면 고친 것이 아니다
        self.assertEqual((m[1], m[3], m[4]), (["✗"], ["✗"], ["✗"]), out)
        g = self.gates("--changed", crlf)
        js = json.loads(Path(g, "summary.json").read_text(encoding="utf-8"))
        js["changed_base"] = None
        Path(g, "summary.json").write_text(json.dumps(js), encoding="utf-8")
        self.assertIn("기점 커밋을 남기지 않았다", self.line(self.check("--base", crlf, "--gates", g)[2], 5))

    def test_crossed_history_and_unreadable_base(self):
        """엇갈린 머지의 공통 조상 둘 · 기준 뒤에 커밋이 없음 · 기준 판이 UTF-8 이 아닌 문서를 밝힌다."""
        self.assertIn("ℹ HEAD 에 이 기준 뒤의 커밋이 없다", self.check("--base", "HEAD")[2])
        text = Path(self.cl).read_text(encoding="utf-8")
        Path(self.cl).write_bytes(text.encode("cp949", "replace"))
        old = self.commit("cp949")
        _w(self.cl, text + "\n- 더한 글\n")
        line = self.line(self.check("--base", old)[2], 4)
        self.assertTrue(line.startswith("  4 ℹ"), line)
        self.assertIn("가 UTF-8 이 아니다", line)
        tree_id = _git_out(self.tmp, "rev-parse", "HEAD^{tree}")
        new = lambda msg, *ps: _git_out(self.tmp, "commit-tree", tree_id, *(a for p in ps for a in ("-p", p)), "-m", msg)
        a, b = new("a", old), new("b", old)
        subprocess.run(self.git + ["checkout", "-q", "--detach", new("x", a, b)], check=True, timeout=60)
        self.assertIn("⚠ 공통 조상이 2개다 — 첫째만 쓴다", self.check("--base", new("y", b, a))[2])

    def test_wrong_base_stops(self):
        tree_id = _git_out(self.tmp, "rev-parse", "HEAD^{tree}")
        lone = _git_out(self.tmp, "commit-tree", tree_id, "-m", "lone")
        for rev, want in (("nosuch", "nosuch"), ("", "rev="), (lone, "공통 조상이 없다"), (tree_id, tree_id[:7])):
            r = _run(["check", "--base", rev], self.tmp)
            self.assertEqual((r.returncode, r.stdout), (2, ""), (rev, r.stderr))
            self.assertIn(want, r.stderr)

    def test_document_missing_in_base(self):
        rel = os.path.relpath(self.cl, self.tmp).replace("\\", "/")
        self.edit(self.cfgp, f'changelog = "{rel}"', 'changelog = "docs/LOG.md"')
        _w(os.path.join(self.tmp, "docs", "LOG.md"), "# L\n\n## [Unreleased]\n\n- 글\n")
        out = self.check("--base", self.c1)[2]
        self.assertTrue(self.line(out, 4).startswith("  4 ℹ"), out)
        self.assertIn("추적 안 함", self.line(out, 4))
        self.commit("new log")
        out = self.check("--base", self.c1)[2]
        self.assertTrue(self.line(out, 4).startswith("  4 ℹ"), out)
        self.assertIn("새 문서이거나 이름을 바꿨다", self.line(out, 4))

    def test_outside_documents_use_their_own_head(self):
        """다른 저장소와 다른 워크트리의 문서는 그쪽 HEAD 와 대 본다. 기준 커밋은 그 저장소에 없다."""
        notes = os.path.join(self.out, "notes")
        wt = os.path.join(self.out, "wt")
        ngit = _git_repo(notes)
        subprocess.run(self.git + ["worktree", "add", "-q", "--detach", wt], check=True, capture_output=True, timeout=60)
        rel = os.path.relpath(self.plan, self.tmp).replace("\\", "/")
        _w(os.path.join(notes, "plan.md"), Path(self.plan).read_text(encoding="utf-8"))
        subprocess.run(ngit + ["add", "-A"], check=True, timeout=60)
        subprocess.run(ngit + ["commit", "-q", "-m", "n"], check=True, timeout=60)
        now = f'"{rel}"'
        for ext in (os.path.join(notes, "plan.md"), os.path.join(wt, *rel.split("/"))):
            new = '"' + ext.replace("\\", "/") + '"'
            self.edit(self.cfgp, now, new)
            now = new
            out = self.check("--base", self.c1)[2]
            self.assertIn(f"이 작업 트리 밖의 문서는 그쪽 HEAD 와 대 본다: {os.path.basename(ext)}", out)
            self.assertTrue(self.line(out, 3).startswith("  3 ✗"), out)
            self.assertIn("그쪽 HEAD 판과 같다", self.line(out, 3))
            self.assertIn("커밋하기 전에 돈다", self.line(out, 3))
            self.edit(ext, "| 1 | 대기 |", "| 1 | 진행 |")
            self.assertTrue(self.line(self.check("--base", self.c1)[2], 3).startswith("  3 ✓"))


class TestS17DocsOnly(_S4Repo):
    """S17(0.6.0) ②: 문서만 바꿔 고른 게이트가 0 개인 실행(T-58 · 사용자 결정 2026-12-20)."""

    def setUp(self) -> None:
        super().setUp()
        self.edit(self.cfgp, 'name = "ok"\n', 'name = "ok"\nwatches = ["lib/**"]\n')      # src/ 는 어느 게이트도 보지 않는다
        self.c2 = self.commit("watches")

    def docs(self) -> None:
        """세션이 끝낼 때의 문서 변경만(코드 없음)."""
        self.real_change()
        _w(os.path.join(self.tmp, "src", "a.py"), "x = 1\n")

    def five(self, g: str, *args: str) -> str:
        r = _run(["check", "--gates", g, *args], self.tmp)
        self.assertIn(r.returncode, (0, 1), r.stderr)
        self.assertEqual(json.loads(Path(g, "summary.json").read_text(encoding="utf-8"))["gates"], [])
        return next(l for l in r.stdout.splitlines() if l.startswith("  5 "))

    def refused(self, want: str) -> None:
        line = self.five(self.gates("--changed", "HEAD"))
        self.assertTrue(line.startswith("  5 ✗"), line)
        for w in (want, "고른 게이트가 0", "--changed 없이 다시 돈다"):
            self.assertIn(w, line)

    def test_docs_only_passes(self):
        self.docs()
        g = self.gates("--changed", "HEAD")
        line = self.five(g)
        self.assertTrue(line.startswith("  5 ✓"), line)
        self.assertIn("돈 게이트 없음(changed:", line)
        self.assertIn("모두 code_paths 밖이다", line)
        self.assertIn("HEAD 뒤의 변경만 봤다", line)                                # 앞서 커밋한 코드는 보지 않았다
        self.assertEqual(_run(["check", "--gates", g], self.tmp).returncode, 0)
        js = json.loads(Path(g, "summary.json").read_text(encoding="utf-8"))
        self.assertIn("CHANGELOG.md", js["changed_files"])
        js["changed_files"] = None                                               # 0.5.0 하네스가 남긴 증거
        Path(g, "summary.json").write_text(json.dumps(js), encoding="utf-8")
        self.assertIn("바뀐 파일 목록(changed_files)이 없는 증거다", self.five(g))
        g = self.gates("--changed", "HEAD")
        self.append(self.ho, "\n뒤에 더한 줄\n")                                  # 지문을 먼저 본다
        self.assertIn("게이트 뒤 작업 트리가 바뀌었다", self.five(g))
        self.commit("docs")                                                      # 커밋한 뒤에는 기준을 준다
        g = self.gates("--changed", self.c2)
        line = self.five(g, "--base", self.c2)
        self.assertTrue(line.startswith("  5 ✓"), line)
        self.assertNotIn("HEAD 뒤의 변경만", line)
        self.assertIn("기점이", self.five(g))                                    # HEAD 와 대 보면 기점이 다르다
        self.refused("바뀐 파일이 없다")

    def test_code_is_refused(self):
        """코드가 섞였거나 어느 게이트도 보지 않는 코드만 바뀌면 ✗ 다."""
        self.docs()
        a, new = (os.path.join(self.tmp, "src", n) for n in ("a.py", "new.py"))
        _w(a, "x = 2\n")
        self.refused("코드가 섞였다(1개: src/a.py)")
        os.remove(a)
        self.refused("코드가 섞였다(1개: src/a.py)")                              # 지운 코드
        _w(a, "x = 1\n")
        _w(new, "y = 1\n")
        self.refused("코드가 섞였다(1개: src/new.py)")                            # 추적하지 않는 새 코드
        os.remove(new)
        self.commit("docs")
        _w(a, "x = 2\n")
        self.refused("코드가 섞였다(1개: src/a.py)")                              # 코드만
        _git_out(self.tmp, "add", "src/a.py")
        _w(a, "x = 1\n")
        self.append(self.cl, "\n- 더한 글\n")
        self.refused("코드가 섞였다(1개: src/a.py)")                              # 파일은 되돌렸지만 색인에는 남았다 — 커밋하면 들어간다
        _git_out(self.tmp, "add", "src/a.py")
        os.makedirs(os.path.join(self.tmp, "docs"), exist_ok=True)
        os.replace(a, os.path.join(self.tmp, "docs", "a.py"))
        self.refused("코드가 섞였다(1개: src/a.py)")                              # 코드를 문서 폴더로 옮겼다

    def test_code_reverted_only_in_the_tree_is_refused(self):
        """기준 뒤에 커밋한 코드를 작업 트리에서만 되돌렸다. 커밋에는 남아 있다."""
        a = os.path.join(self.tmp, "src", "a.py")
        _w(a, "x = 2\n")
        self.commit("code")
        _w(a, "x = 1\n")
        self.append(self.cl, "\n- 더한 글\n")
        line = self.five(self.gates("--changed", self.c2), "--base", self.c2)
        self.assertTrue(line.startswith("  5 ✗"), line)
        self.assertIn("코드가 섞였다(1개: src/a.py)", line)

    def test_code_outside_the_root_is_refused(self):
        """설정 루트가 하위 폴더이고 ``code_paths`` 가 그 밖을 가리킨다."""
        from cldlib import evidence
        with tempfile.TemporaryDirectory(prefix="cld_s17o_", ignore_cleanup_errors=True) as top:
            top = os.path.realpath(top)
            git, root = _git_repo(top), os.path.join(top, "sub")
            shutil.copytree(self.tmp, root, ignore=shutil.ignore_patterns(".git"))
            os.makedirs(os.path.join(top, "shared"))
            _w(os.path.join(top, "shared", "s.py"), "s = 1\n")
            cfgp = os.path.join(root, ".cld", "config.toml")
            self.edit(cfgp, 'code_paths = ["src"]', 'code_paths = ["src", "../shared"]')
            subprocess.run(git + ["add", "-A"], check=True, timeout=60)
            subprocess.run(git + ["commit", "-q", "-m", "c"], check=True, timeout=60)
            subprocess.run(git + ["config", "diff.relative", "true"], check=True, timeout=60)      # 사용자 설정이 폴더 밖을 가리지 않는다
            five = lambda: evidence.load(g) and checks._gates(config.load(root), g)
            self.append(os.path.join(root, "CHANGELOG.md"), "\n- 글\n")
            g = os.path.join(self.out, "o1")
            self.assertEqual(_run(["gates", "run", "--changed", "HEAD", "--out", g], root).returncode, 0)
            self.assertEqual(five().mark, "✓", five())
            _w(os.path.join(top, "shared", "s.py"), "s = 2\n")
            g = os.path.join(self.out, "o2")
            _run(["gates", "run", "--changed", "HEAD", "--out", g], root)
            self.assertEqual(five().mark, "✗", five())
            self.assertIn("코드가 섞였다(1개: :/shared/s.py)", five().detail)

    def test_untracked_config(self):
        """설정을 추적하지 않는 저장소 — 설정이 바뀌었는지 보지 못했다고 적는다. 게이트 뒤에 ``watches`` 를 넓히면 ✗ 다."""
        _git_out(self.tmp, "rm", "-q", "--cached", ".cld/config.toml")
        _w(os.path.join(self.tmp, ".gitignore"), ".cld/\n")
        self.commit("ignore")
        self.append(self.cl, "\n- 더한 글\n")
        g = self.gates("--changed", "HEAD")
        self.assertIn("config.toml 은 추적하지 않아 바뀌었는지 보지 못했다", self.five(g))
        self.edit(self.cfgp, 'watches = ["lib/**"]', 'watches = ["lib/**", "*.md"]')
        self.assertIn("지금 설정의 watches 로는 고를 게이트가 있다", self.five(g))

    def test_unknown_boundary_is_refused(self):
        self.docs()
        self.edit(self.cfgp, 'watches = ["lib/**"]', 'watches = ["lib/**", "lib2/**"]')
        self.refused("config.toml 이 바뀌었다")
        now = 'code_paths = ["src"]'
        for new, want in (('code_paths = []', "code_paths 가 비어"), ('code_paths = ["src", "Lib"]', "['Lib'] 에 맞는 추적 파일이 없어"),
                          ('code_paths = ["source/*.py"]', "['source/*.py'] 에 맞는 추적 파일이 없어")):
            self.edit(self.cfgp, now, new)
            now = new
            self.commit("cfg")
            self.append(self.cl, "\n- 더한 글\n")
            self.refused(want)
        for new in ('code_paths = ["src", "../../밖"]', 'code_paths = ["src", ""]'):   # git 이 거부하는 항목 — 나머지 항목은 그대로 낸다
            self.edit(self.cfgp, now, new)
            now = new
            self.commit("cfg")
            self.append(self.cl, "\n- 더한 글\n")
            self.refused("code_paths 로 문서만 바꿨는지 가릴 수 없다(")
        blob = _git_out(self.tmp, "rev-parse", "HEAD:src/a.py")                  # 색인의 폴더 철자가 설정과 대소문자만 다르다
        _git_out(self.tmp, "update-index", "--add", "--cacheinfo", f"100644,{blob},Src/c.py")
        self.edit(self.cfgp, now, 'code_paths = ["src"]')
        now = 'code_paths = ["src"]'
        subprocess.run(self.git + ["commit", "-q", "-m", "case", "--", ".cld/config.toml"], check=True, timeout=60)
        self.append(self.cl, "\n- 더한 글\n")
        self.refused("만 다르게 맞는 파일이 바뀌었다(1개: Src/c.py)")
        _git_out(self.tmp, "rm", "-q", "--cached", "Src/c.py")
        self.edit(self.cfgp, now, 'code_paths = ["src/*.py"]')                    # glob 은 git 처럼 읽는다
        self.commit("cfg")
        self.append(self.cl, "\n- 더한 글\n")
        _w(os.path.join(self.tmp, "src", "B.PY"), "b = 1\n")
        self.refused("만 다르게 맞는 파일이 바뀌었다(1개: src/B.PY)")
        os.remove(os.path.join(self.tmp, "src", "B.PY"))
        _w(os.path.join(self.tmp, "z.txt"), "z\n")
        line = self.five(self.gates("--changed", "HEAD"))
        self.assertTrue(line.startswith("  5 ✓"), line)
        self.assertIn("밖이다: z.txt · ", line)                                    # 문서가 아닌 이름을 먼저 보인다
        os.makedirs(os.path.join(self.tmp, "src", "pkg"), exist_ok=True)
        _w(os.path.join(self.tmp, "src", "pkg", "b.py"), "b = 1\n")
        self.edit(self.cfgp, 'code_paths = ["src/*.py"]', 'code_paths = ["src/**/*.py"]')
        self.commit("cfg")
        _w(os.path.join(self.tmp, "src", "a.py"), "x = 9\n")                      # git 의 `**/` 는 빈 폴더에 맞지 않는다
        self.refused("만 다르게 맞는 파일이 바뀌었다(1개: src/a.py)")


OURS = "우리 쪽에서 더한 글이다. 마흔 글자를 넘기려고 조금 더 길게 적어 둔 문장이다"
THEIRS = "들어온 쪽에서 더한 글이다. 마흔 글자를 넘기려고 조금 더 길게 적어 둔 문장이다"


@unittest.skipUnless(shutil.which("git"), "git 이 없다")
class TestS17Merge(unittest.TestCase):
    """S17(0.6.0) ③ · ④: 합성 머지 — 두 브랜치가 같은 문서들을 함께 고쳤다. 스킬 ``cld-merge`` 대로 푼 결과와 잘못 푼 결과를 점검한다."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.top = os.path.realpath(tempfile.mkdtemp(prefix="cld_s17m_"))
        cls.seed = os.path.join(cls.top, "seed")
        os.makedirs(cls.seed)
        initcmd.run(cls.seed, "Demo", slug="demo", date="2026-12-20")
        _git_out(cls.seed, "init", "-q", "-b", "main")
        cfg = config.load(cls.seed)
        rel = lambda p: os.path.relpath(cfg.path(p), cls.seed).replace("\\", "/")
        cls.ho, cls.plan, cls.gde, cls.cl, cls.idx, cls.led = (rel(p) for p in (
            cfg.handover, cfg.master_plan, cfg.session_prompts, cfg.changelog, cfg.tasks_dir + "/README.md", cfg.ledger))
        cls.ver, cls.code = "VERSION", "src/a.py"
        cls.docs = (cls.ho, cls.plan, cls.gde, cls.cl, cls.idx, cls.led)
        cls.n = 0
        cls.edit(cls.seed, cls.plan, "| ① | P1 | | | 1 | 대기 |", "| ① | P1 | 앞 | | 1 | 대기 |\n| ② | P2 | 뒤 | | 1 | 대기 |")
        cls.put(cls.seed, cls.ho, _filled(cls.text(cls.seed, cls.ho), "P0", title="바탕"))
        head = "| ID | 과제 | 상태 | 영역 | 승인 | 트리거 |\n|---|---|---|---|---|---|\n"
        cls.edit(cls.seed, cls.idx, head, head + "| T-01 | 옛 과제 | 열림 | 영역 | | 없음 |\n")
        cls.edit(cls.seed, cls.idx, "| 과제 | 무엇을 기다리나 | 상태 |\n|---|---|---|\n", "| 과제 | 무엇을 기다리나 | 상태 |\n|---|---|---|\n| T-01 | 자료 | 대기 |\n")
        cls.put(cls.seed, "tasks/T-01-old.md", "# T-01\n\n- 상태: 열림\n- 끝 줄\n")
        cls.put(cls.seed, cls.led, ledger.DOC_TEMPLATE + "| V-01 | 2026-12-01 | a..b | 1/1 | 0 | 0 | 0 | 4 | 없음 | x |\n")
        cls.put(cls.seed, cls.ver, "0.1.0\n")
        cls.put(cls.seed, cls.code, "".join(f"v{i} = {i}\n" for i in range(12)))
        cls.put(cls.seed, "src/one.py", "one = 1\n")
        cls.base = cls.commit(cls.seed, "base")
        _git_out(cls.seed, "checkout", "-q", "-b", "in")
        cls.side("들어온", THEIRS, "0.1.1", 9)
        cls.put(cls.seed, "src/one.py", "one = 2\n")
        cls.theirs = cls.commit(cls.seed, "theirs")
        _git_out(cls.seed, "checkout", "-q", "main")
        cls.side("우리", OURS, "0.2.0", 2)
        cls.ours = cls.commit(cls.seed, "ours")

    @classmethod
    def tearDownClass(cls) -> None:
        shutil.rmtree(cls.top, ignore_errors=True)

    @staticmethod
    def text(repo: str, rel: str) -> str:
        return Path(repo, rel).read_text(encoding="utf-8")

    @staticmethod
    def put(repo: str, rel: str, text: str) -> None:
        os.makedirs(os.path.dirname(os.path.join(repo, rel)), exist_ok=True)
        _w(os.path.join(repo, rel), text)

    @classmethod
    def edit(cls, repo: str, rel: str, old: str, new: str) -> None:
        text = cls.text(repo, rel)
        if old not in text:
            raise AssertionError(f"{rel} 에 없다: {old!r}")
        cls.put(repo, rel, text.replace(old, new, 1))

    @staticmethod
    def commit(repo: str, msg: str) -> str:
        _git_out(repo, "add", "-A")
        _git_out(repo, "commit", "-q", "-m", msg)
        return _git_out(repo, "rev-parse", "HEAD")

    @classmethod
    def side(cls, who: str, long: str, ver: str, line: int) -> None:
        """한쪽 브랜치의 변경 — 인수인계 · 같은 Phase 행 · CHANGELOG · 같은 과제 번호 · 장부 · 프롬프트 · VERSION · 코드."""
        repo, sid = cls.seed, "S1" if who == "우리" else "S2"
        new = handover.new_entry(cls.text(repo, cls.ho), sid, who, "2026-12-20", verdict_slot=True)
        new = handover.PLACEHOLDER_RE.sub(long, new, count=1)                     # 첫 자리에만 이 쪽의 글을 적는다
        cls.put(repo, cls.ho, handover.PLACEHOLDER_RE.sub("없음", new))
        cls.edit(repo, cls.plan, "| P1 | 앞 | | 1 | 대기 |", f"| P1 | 앞 | | 1 | 완료({who}) |")
        cls.edit(repo, cls.cl, "## [Unreleased]\n", f"## [Unreleased]\n\n- {who} 변경: {long}\n")
        row = "| T-01 | 옛 과제 | 열림 | 영역 | | 없음 |\n"
        cls.edit(repo, cls.idx, row, row + f"| T-02 | {who} 과제 | 열림 | 영역 | | 없음 |\n")
        cls.put(repo, f"tasks/T-02-{'ours' if who == '우리' else 'theirs'}.md", f"# T-02 {who}\n\n- {long}\n")
        cls.put(repo, cls.led, cls.text(repo, cls.led) + f"| V-02 | 2026-12-02 | b..{sid.lower()} | 1/1 | 0 | 0 | 0 | 4 | {who} | x |\n")
        cls.edit(repo, cls.gde, "## P1.", f"## {sid}. {who} 절\n\n{long}\n\n## P1.")
        cls.put(repo, cls.ver, ver + "\n")
        cls.edit(repo, cls.code, f"v{line} = {line}\n", f"v{line} = '{who}'\n")
        cls.edit(repo, cls.code, "v5 = 5\n", f"v5 = '{who}'\n")

    def copy(self) -> str:
        type(self).n += 1
        repo = os.path.join(self.top, f"r{self.n}")
        shutil.copytree(self.seed, repo)
        return repo

    def merging(self) -> str:
        """충돌을 푸는 중인 저장소 사본."""
        repo = self.copy()
        r = subprocess.run([*_git_cmd(repo), "merge", "--no-ff", "--no-edit", "in"], capture_output=True, timeout=60)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        return repo

    def at(self, rev: str, rel: str) -> str:
        return _git_out(self.seed, "show", f"{rev}:{rel}") + "\n"

    def resolve(self, repo: str) -> None:
        """스킬 ``cld-merge`` 의 문서별 푸는 법대로 푼다."""
        ours, theirs = (lambda rel, rev=rev: self.at(rev, rel) for rev in (self.ours, self.theirs))
        t = theirs(self.ho)
        sec = handover.entry(t, "S2")
        item = "\n".join(t.split("\n")[sec.start:sec.end])
        self.put(repo, self.ho, ours(self.ho).replace(handover.MARKER + "\n", f"{handover.MARKER}\n\n{item}\n", 1))        # 둘 다 남긴다
        self.put(repo, self.plan, ours(self.plan).replace("완료(우리)", "완료(우리 · 들어온)"))                            # 한 행으로 합친다
        self.put(repo, self.cl, ours(self.cl).replace(f"{OURS}\n", f"{OURS}\n- 들어온 변경: {THEIRS}\n", 1))
        row = "| T-02 | 우리 과제 | 열림 | 영역 | | 없음 |\n"
        self.put(repo, self.idx, ours(self.idx).replace(row, row + "| T-03 | 들어온 과제 | 열림 | 영역 | | 없음 |\n", 1))  # 들어온 쪽의 번호를 다시 매긴다
        os.remove(os.path.join(repo, "tasks", "T-02-theirs.md"))
        self.put(repo, "tasks/T-03-theirs.md", theirs("tasks/T-02-theirs.md").replace("T-02", "T-03"))
        self.put(repo, self.led, ours(self.led) + theirs(self.led).splitlines(True)[-1].replace("V-02", "V-03"))
        self.put(repo, self.gde, ours(self.gde).replace("## P1.", f"## S2. 들어온 절\n\n{THEIRS}\n\n## P1.", 1))
        self.put(repo, self.ver, "0.2.0\n")
        self.put(repo, self.code, ours(self.code).replace("v9 = 9\n", "v9 = '들어온'\n").replace("v5 = '우리'", "v5 = '우리 · 들어온'"))

    def run_check(self, repo: str, rev: str | None = None) -> tuple[int, dict[int, list[str]], str]:
        items = mergecheck.check(config.load(repo), mergecheck.find(repo, rev))
        out = checks.render("x", items)
        return checks.exit_code(items), _marks(out), out

    def fails(self, repo: str, *want: str) -> str:
        rc, _m, out = self.run_check(repo)
        self.assertEqual(rc, 1, out)
        bad = "\n".join(l for l in out.splitlines() if l[4:5] == "✗")
        for w in want:
            self.assertIn(w, bad, out)
        return out

    def test_resolved_by_the_skill_passes(self):
        """완료 기준 6: 스킬대로 푼 결과는 머지 점검을 통과하고 양쪽 글이 모두 남는다. 커밋 앞과 뒤가 같다."""
        repo = self.merging()
        out = self.fails(repo, "git 이 아직 충돌로 보는 파일", "충돌 표시가 남은 파일", self.ver)
        self.assertIn("충돌 표시를 먼저 푼다", out)
        self.resolve(repo)
        self.fails(repo, "git add")                                              # 풀었지만 아직 올리지 않았다
        _git_out(repo, "add", "-A")
        rc, m, out = self.run_check(repo)
        self.assertEqual(rc, 0, out)
        for no in (1, 2, 3, 4, 5, 7):
            self.assertIn("✓", m[no], out)
        for rel in (self.ho, self.cl, self.gde):
            for who in (OURS, THEIRS):
                self.assertEqual(self.text(repo, rel).count(who), 1, rel)
        self.assertEqual(re.findall(r"^\| (T-\d+) \| \S+ 과제", self.text(repo, self.idx), re.M), ["T-01", "T-02", "T-03"])
        self.assertIn("양쪽이 고쳤다(우리 쪽 0.2.0 · 들어온 쪽 0.1.1)", out)        # 판은 사람이 고른다
        self.assertEqual((m[6], m[8]), (["⚠", "✓"], ["⚠"]), out)                 # 골라야 하는 자리(판 · 같은 Phase 행)는 ⚠ 다
        r = _run(["merge", "check"], repo)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("merge check — 충돌을 푸는 중(작업 트리)", r.stdout)
        self.assertIn(f"우리 쪽 {self.ours[:12]} · 들어온 쪽 {self.theirs[:12]} · 기점 {self.base[:12]}", r.stdout)
        self.assertIn("보지 못하는 것", r.stdout)
        merge = self.commit(repo, "m")
        self.assertEqual(out.replace(" · 풀지 않은 파일 없음", ""), self.run_check(repo)[2])
        self.assertNotIn("아직 올리지 않은", out)
        self.put(repo, self.cl, "# 비움\n")                                       # 머지 커밋은 작업 트리를 보지 않는다
        self.commit(repo, "after")
        r = _run(["merge", "check"], repo)
        self.assertEqual(r.returncode, 2, r.stdout)
        self.assertIn(f"merge check {merge[:12]}", r.stderr)
        self.assertEqual(self.run_check(repo, merge)[0], 0)

    def test_dropped_item_fails(self):
        """음성 대조 ①: 한쪽 항목을 지운 결과."""
        repo = self.merging()
        self.resolve(repo)
        good = {rel: self.text(repo, rel) for rel in self.docs}
        for rel, text, want in ((self.ho, self.at(self.ours, self.ho), "빠진 항목 S2"), (self.ho, self.at(self.theirs, self.ho), "빠진 항목 S1"),
                                (self.cl, self.at(self.ours, self.cl), THEIRS[:30]), (self.gde, self.at(self.theirs, self.gde), "빠진 절 S1"),
                                (self.idx, self.at(self.ours, self.idx), "들어온 과제"), (self.led, self.at(self.ours, self.led), "b..s2"),
                                (self.ho, good[self.ho].replace(THEIRS, "없음"), THEIRS[:30])):
            self.put(repo, rel, text)
            _git_out(repo, "add", "-A")
            self.fails(repo, want)
            self.put(repo, rel, good[rel])
        os.remove(os.path.join(repo, "tasks", "T-03-theirs.md"))
        _git_out(repo, "add", "-A")
        self.fails(repo, "결과에 없는 문서 T-02-theirs.md")
        r = _run(["merge", "check"], repo)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)                   # 명령도 exit 1 이다

    def test_mixed_entries_fail(self):
        """git 은 같은 틀의 새 항목 둘을 여러 조각의 충돌로 쪼갠다. 조각마다 둘 다 남기면 줄은 모두 있지만 두 항목이 섞인다."""
        repo = self.merging()
        raw = self.text(repo, self.ho)
        self.resolve(repo)
        good = self.text(repo, self.ho)
        self.put(repo, self.ho, "".join(l for l in raw.splitlines(True) if not mergecheck.MARKER_RE.fullmatch(l.rstrip("\n").encode("utf-8"))))
        _git_out(repo, "add", "-A")
        self.fails(repo, "한 항목에 모두 있지 않다: S1.")
        lines = good.split("\n")
        a, b = lines.index(next(l for l in lines if OURS in l)), lines.index(next(l for l in lines if THEIRS in l))
        lines[a], lines[b] = lines[b], lines[a]                                  # 두 항목의 글 한 줄이 서로 바뀌었다
        self.put(repo, self.ho, "\n".join(lines))
        _git_out(repo, "add", "-A")
        self.fails(repo, "한 항목에 모두 있지 않다: S1 · S2.")
        x = mergecheck.Texts("## A. 가\n\nㄱ\n\n## B. 나\n\nㄴ\n", "## A. 가\n\nㄱ\n우1\n우2\n\n## B. 나\n\nㄴ\n", "## A. 가\n\nㄱ\n\n## B. 나\n\nㄴ\n들\n",
                             "## A. 가\n\nㄱ\n우1\n\n## B. 나\n\nㄴ\n우2\n들\n")
        self.assertEqual(mergecheck._scattered(x), ([], ["A"]))                  # 있던 절의 글이 흩어지면 ⚠ 다
        x = mergecheck.Texts(x.base, x.base, "## A. 가\n\nㄱ\n들\n\n## B. 나\n\nㄴ\n", "## A. 가\n\nㄱ\n\n## B. 나\n\nㄴ\n들\n")
        self.assertEqual(mergecheck._scattered(x), ([], ["A"]))                  # 더한 글이 통째로 다른 절에 들어갔다
        x = mergecheck.Texts("## A. 가\n\nㄱ\nㄴ\n", "## B. 가\n\nㄱ\nㄴ\n", "## A. 가\n\nㄷ\nㄴ\n", "## B. 가\n\nㄷ\nㄴ\n")
        self.assertEqual(mergecheck._scattered(x), ([], []))                     # 한쪽은 id 만 바꾸고 다른 쪽은 그 절의 줄을 고쳤다
        self.assertEqual(mergecheck._scattered(mergecheck.Texts(x.base, x.ours, x.theirs, "## B. 가\n\nㄷ\n")), (["B"], []))
        for text, n in ((good.replace(handover.MARKER + "\n", "", 1), 0), (good + handover.MARKER + "\n", 2)):
            self.put(repo, self.ho, text)
            _git_out(repo, "add", "-A")
            self.fails(repo, f"표식 {handover.MARKER} 이 {n}개다")
        self.put(repo, self.ho, good)
        text = self.text(repo, self.gde)                                         # 세션 프롬프트의 새 절 둘도 같다
        self.put(repo, self.gde, text.replace(OURS, "@@").replace(THEIRS, OURS).replace("@@", THEIRS))
        _git_out(repo, "add", "-A")
        self.fails(repo, "한 절에 모두 있지 않다: S1 · S2.")

    def test_scattered_exceptions(self):
        g = lambda *ts: mergecheck._scattered(mergecheck.Texts(*ts))
        same = "## A. 가\n우\n없음\n\n## B. 나\n들\n없음\n"
        self.assertEqual(g(same, same, same, same), ([], []))                    # 여러 번 나오는 줄은 어느 절의 것인지 알 수 없다
        self.assertEqual(g("", "## A. 가\n우1\n", "## A. 가\n들1\n", "## A. 가\n우1\n"), ([], []))       # 같은 id 를 저마다 새로 썼다(2 · 7 의 겹침과 8 이 본다)
        self.assertEqual(g("## A. 가\nㄱ\nㄴ\n", "## A. 가\nㄱ\nㄷ\n", "", "## A. 가\nㄱ\n"), ([], []))     # 다른 쪽이 지운 절
        self.assertEqual(g("", "## A. 가\n- T-2 본다\n", "", "## A. 가\n- T-3 본다\n"), ([], []))          # 번호를 다시 매겼다
        self.assertEqual(g("", "## A. 가\nㄱ\nㄴ\nㄱ\n", "", "## A. 가\nㄱ\nㄴ\n"), (["A"], []))          # 두 번 적은 줄 하나가 빠졌다

    def test_text_added_to_an_old_entry_stays_there(self):
        """들어온 쪽이 옛 항목에 더한 줄을 우리 새 항목에 옮겨 적었다 — ⚠ 다. 옛 항목의 머리만 고친 것이 빠지면 ✗ 다."""
        repo = self.copy()
        add, head = "들어온 쪽이 옛 항목에 보강한 글 한 줄이다", "## P0. 바탕 ("
        _git_out(repo, "checkout", "-q", "in")
        text = self.text(repo, self.ho)
        old = next(l for l in text.split("\n") if l.startswith(head))
        new = head + "**완료 — 독립 검증 · 🔴 1**)"
        self.put(repo, self.ho, text.replace(old, f"{new}\n\n{add}"))
        self.commit(repo, "more")
        _git_out(repo, "checkout", "-q", "main")
        subprocess.run([*_git_cmd(repo), "merge", "--no-ff", "--no-edit", "in"], capture_output=True, timeout=60)
        self.resolve(repo)
        good = self.text(repo, self.ho)
        for body, rc, want in ((good.replace(old, f"{new}\n\n{add}"), 0, "항목 3개 · 겹침 없음"),
                               (good.replace(old, new).replace(OURS, f"{OURS}\n\n{add}"), 0, "⚠ 인수인계 항목: " + self.ho + " — 한쪽이 한 항목에 둔 글이 다른 항목에 있다: P0."),
                               (good.replace(old, f"{old}\n\n{add}"), 1, f"한쪽만 손댄 자리의 글 1줄이 결과에 없다: «{new}»")):
            self.put(repo, self.ho, body)
            _git_out(repo, "add", "-A")
            got, _m, out = self.run_check(repo)
            self.assertEqual(got, rc, out)
            self.assertIn(want, out)
            self.assertEqual("다른 항목에 있다" in out, "다른 항목에 있다" in want, out)

    def test_kept_text_dropped_fails(self):
        """양쪽이 그대로 둔 글을 풀면서 지웠다. 한쪽이 지운 글이 되살아나면 ⚠ 다."""
        repo = self.merging()
        self.resolve(repo)
        good = self.text(repo, self.ho)
        sec = handover.entry(good, "P0")
        lines = good.split("\n")
        self.put(repo, self.ho, "\n".join(lines[:sec.start + 1] + lines[sec.end:]))     # 옛 항목의 본문
        _git_out(repo, "add", "-A")
        self.fails(repo, "양쪽이 그대로 둔 글")
        self.put(repo, self.ho, "\n".join(lines[:sec.start] + lines[sec.end:]))         # 옛 항목 전부
        _git_out(repo, "add", "-A")
        self.fails(repo, "빠진 항목 P0")
        self.put(repo, self.ho, good)
        self.edit(repo, self.idx, "| T-01 | 자료 | 대기 |\n", "")
        self.put(repo, self.code, self.text(repo, self.code).replace("v7 = 7\n", ""))
        _git_out(repo, "add", "-A")
        out = self.fails(repo, "«| T-01 | 자료 | 대기 |»")
        self.assertIn("양쪽이 그대로 둔 글 1줄이 결과에 없다: «v7 = 7»", out)        # 코드는 ⚠ 다

    def test_decisions_document_must_be_readable(self):
        repo = self.copy()
        self.put(repo, ".cld/config.toml", self.text(repo, ".cld/config.toml") + "\n[docsets.two]\n"                    # 둘째 문서 셋의 문서도 본다
                 + "".join(f'{k} = "docs/{v}.md"\n' for k, v in (("master_plan", "P2"), ("session_prompts", "G2"), ("handover", "H2"), ("decisions", "DEC"))))
        row = "| {} | {} |\n"
        self.put(repo, "docs/DEC.md", "# 결정\n\n| 날짜 | 결정 |\n|---|---|\n")
        base = self.commit(repo, "dec")
        for name, who in (("d1", "우리"), ("d2", "들어온")):
            _git_out(repo, "checkout", "-q", "-B", name, base)
            self.put(repo, "docs/DEC.md", self.text(repo, "docs/DEC.md") + row.format("2026-12-20", who + " 결정"))
            self.commit(repo, name)
        subprocess.run([*_git_cmd(repo), "merge", "-q", "--no-ff", "--no-edit", "d1"], capture_output=True, timeout=60)
        good = _git_out(repo, "show", f"{base}:docs/DEC.md") + "\n" + row.format("2026-12-20", "우리 결정") + row.format("2026-12-20", "들어온 결정")
        self.put(repo, "docs/DEC.md", good)
        _git_out(repo, "add", "-A")
        self.assertEqual(self.run_check(repo)[0], 0)
        Path(repo, "docs", "DEC.md").write_bytes(good.encode("cp949"))
        _git_out(repo, "add", "-A")
        self.fails(repo, "대 보지 못한 문서 1개: docs/DEC.md")
        os.remove(os.path.join(repo, "docs", "DEC.md"))
        _git_out(repo, "add", "-A")
        self.fails(repo, "대 보지 못한 문서 1개: docs/DEC.md")

    def test_unstaged_resolution_is_told(self):
        """번호를 바꾸며 지운 옛 파일을 올리지 않으면 커밋에 옛 문서가 남는다. 푸는 중의 점검은 작업 트리를 본다."""
        repo = self.merging()
        self.resolve(repo)
        _git_out(repo, "add", *self.docs, self.ver, self.code)
        rc, _m, out = self.run_check(repo)
        self.assertEqual(rc, 0, out)
        self.assertIn("아직 올리지 않은 고침 2개: tasks/T-02-theirs.md · tasks/T-03-theirs.md", out)
        self.put(repo, "tasks/NEW.md", "# 새 문서\n")
        _rc, m, out = self.run_check(repo)
        self.assertEqual(m[1], ["✓", "⚠"], out)
        self.assertIn("아직 올리지 않은 고침 3개: tasks/NEW.md · ", out)
        _git_out(repo, "commit", "-q", "-m", "m")
        self.fails(repo, "같은 번호의 문서 T-02(2번): tasks/T-02-ours.md · tasks/T-02-theirs.md")

    def test_moved_folder_and_absent_file(self):
        repo = self.copy()
        _git_out(repo, "checkout", "-q", "-b", "fold", self.base)
        os.rename(os.path.join(repo, "src"), os.path.join(repo, "core"))
        self.commit(repo, "fold")
        _git_out(repo, "checkout", "-q", "-b", "new", self.base)
        self.put(repo, "src/new.py", "new = 1\n")
        self.put(repo, "lib/a.py", self.text(repo, self.code))                   # 이름과 내용이 같은 파일이 다른 폴더에 있다
        self.commit(repo, "new")
        _git_out(repo, "checkout", "-q", "fold")
        subprocess.run([*_git_cmd(repo), "-c", "merge.renames=true", "-c", "merge.directoryRenames=conflict", "merge", "-q", "--no-ff", "--no-edit", "new"],
                       capture_output=True, timeout=60)
        self.assertTrue(os.path.isfile(os.path.join(repo, "core", "new.py")))    # git 이 바뀐 폴더로 옮겨 둔다
        _git_out(repo, "add", "-A")
        rc, _m, out = self.run_check(repo)
        self.assertEqual(rc, 0, out)
        self.assertIn("자리를 옮긴 새 파일 1개: src/new.py → core/new.py", out)
        os.remove(os.path.join(repo, "lib", "a.py"))
        _git_out(repo, "add", "-A")
        self.fails(repo, "결과가 기점 그대로인 파일 1개: lib/a.py")                # core/a.py 로 옮긴 것이 아니다
        _git_out(repo, "checkout", "new", "--", "lib/a.py")
        self.put(repo, "core/new.py", "")                                        # 이름만 같고 글이 다르다
        _git_out(repo, "add", "-A")
        self.fails(repo, "결과가 기점 그대로인 파일 1개: src/new.py")
        os.remove(os.path.join(repo, "core", "new.py"))
        _git_out(repo, "add", "-A")
        self.fails(repo, "결과가 기점 그대로인 파일 1개: src/new.py")
        repo = self.merging()
        self.resolve(repo)
        os.remove(os.path.join(repo, self.code))
        _git_out(repo, "add", "-A")
        self.assertIn(f"양쪽이 고쳤는데 결과에 없는 파일 1개: {self.code}", self.run_check(repo)[2])

    def test_shallow_clone_and_sub_root(self):
        repo = self.merging()
        self.resolve(repo)
        self.commit(repo, "m")
        for depth in "12":
            to = os.path.join(self.top, f"shallow{depth}")
            subprocess.run(["git", "clone", "-q", "--depth", depth, "--branch", "main", Path(repo).as_uri(), to], check=True, capture_output=True, timeout=60)
            with self.assertRaisesRegex(mergecheck.MergeError, "얕은 클론"):
                mergecheck.find(to)
        top = os.path.join(self.top, "sub")
        os.makedirs(os.path.join(top, "in"))
        _git_out(top, "init", "-q", "-b", "main")
        self.put(top, "in/.cld/config.toml", self.text(self.seed, ".cld/config.toml"))
        self.put(top, "o.txt", "0\n")
        self.put(top, "in/CHANGELOG.md", "# L\n\n## [Unreleased]\n")
        base = self.commit(top, "b")
        for name in ("x", "y"):
            _git_out(top, "checkout", "-q", "-B", name, base)
            self.put(top, "o.txt", name + "\n")
            self.put(top, "in/CHANGELOG.md", f"# L\n\n## [Unreleased]\n\n- {name} 쪽의 글\n")
            self.commit(top, name)
        subprocess.run([*_git_cmd(top), "merge", "-q", "--no-ff", "--no-edit", "x"], capture_output=True, timeout=60)
        root = os.path.join(top, "in")
        self.assertIn(":/o.txt", self.fails(root, "git 이 아직 충돌로 보는 파일 2개"))
        _git_out(top, "add", "-A")                                               # 표시를 둔 채 올렸다
        self.assertIn("설정 루트(in/) 밖의 파일은 보지 않았다", self.run_check(root)[2])
        self.put(top, "in/CHANGELOG.md", "# L\n\n## [Unreleased]\n\n- y 쪽의 글\n")
        self.fails(root, "글 1줄이 결과에 없다: «- x 쪽의 글»")                    # 폴더 안의 문서는 그 폴더 기준으로 읽는다

    def test_union_fails(self):
        """음성 대조 ②: union 으로 합쳐 같은 행이 둘인 결과."""
        repo = self.merging()
        for rel in _git_out(repo, "-c", "core.quotepath=false", "diff", "--name-only", "--diff-filter=U").splitlines():
            for stage in "123":
                blob = subprocess.run([*_git_cmd(repo), "show", f":{stage}:{rel}"], capture_output=True, check=True, timeout=60).stdout
                Path(self.top, f"m{stage}").write_bytes(blob)
            r = subprocess.run([*_git_cmd(repo), "merge-file", "-p", "--union", *(os.path.join(self.top, f"m{s}") for s in "213")],
                               capture_output=True, check=True, timeout=60)
            Path(repo, rel).write_bytes(r.stdout)
        _git_out(repo, "add", "-A")
        want = ("같은 Phase 행 P1(2번)", "같은 번호의 문서 T-02(2번)", "같은 과제 행 T-02(2번)", "같은 검증 줄 V-02(2번)", "VERSION 에 판이 2줄이다: 0.2.0 · 0.1.1")
        self.assertIn("  1 ✓", self.fails(repo, *want))                          # 충돌 표시는 없다 — 표시만 보면 통과한다
        self.commit(repo, "union")
        self.fails(repo, *want)

    def test_left_markers_fail(self):
        """음성 대조 ③: 충돌 표시가 남은 결과. ``git add`` 하면 git 은 더 묻지 않는다."""
        repo = self.merging()
        left = self.text(repo, self.cl)
        self.resolve(repo)
        good = self.text(repo, self.cl)
        for text in (left, left.replace("\n", "\r\n"), good + ">>>>>>> in\n", good + "=======\n", good + "||||||| 기점\n", good + "<<<<<<<<<< HEAD\n"):
            Path(repo, self.cl).write_bytes(text.encode("utf-8"))
            _git_out(repo, "add", "-A")
            self.fails(repo, f"충돌 표시가 남은 파일 1개: {self.cl}")
        self.put(repo, self.cl, good + "=" * 74 + "\n\n" + "=" * 8 + "\n")        # 구분선은 표시가 아니다
        Path(repo, self.code).write_bytes(Path(repo, self.code).read_bytes() + "# 한글\n<<<<<<< HEAD\n".encode("cp949"))
        _git_out(repo, "add", "-A")
        self.fails(repo, f"충돌 표시가 남은 파일 1개: {self.code}")                # UTF-8 이 아닌 파일의 표시도 본다

    def test_one_side_taken_whole(self):
        repo = self.merging()
        self.resolve(repo)
        self.put(repo, self.code, self.at(self.ours, self.code))
        _git_out(repo, "add", "-A")
        rc, m, out = self.run_check(repo)
        self.assertEqual((rc, m[9]), (0, ["⚠", "ℹ"]), out)                       # 코드는 게이트와 사람이 본다
        self.assertIn(f"{self.code}(우리 쪽 그대로)", out)
        self.put(repo, self.code, self.at(self.ours, self.code) + "# 풀면서 더한 줄\n")
        self.put(repo, "src/one.py", "one = 1\n")
        self.put(repo, "lib/one.py", "one = 2\n")                               # 같은 글이 다른 자리에 있어도 되돌린 파일은 되돌린 것이다
        _git_out(repo, "add", "-A")
        out = self.fails(repo, "결과가 기점 그대로인 파일 1개: src/one.py")        # 한쪽만 고친 파일을 되돌렸다
        self.assertIn("«v9 = '들어온'»", out)
        self.put(repo, "src/one.py", "one = 3\n")
        self.put(repo, self.ver, "0.1.0\n")
        self.edit(repo, self.cl, "## [Unreleased]\n", "## [Unreleased]\n\n## [0.3.0] - 2026-12-21\n")
        _git_out(repo, "add", "-A")
        out = self.run_check(repo)[2]
        self.assertIn(f"⚠ CHANGELOG: {self.cl} — 한쪽의 [Unreleased] 글 2줄이 그쪽이 끊지 않은 판 절에 들어갔다", out)
        self.assertIn("결과가 그 판과 다른 파일 1개: src/one.py", out)
        self.assertIn("VERSION = 0.1.0 — 양쪽이 고쳤다", out)

    def test_release_cut_and_late_text(self):
        """한쪽이 판을 끊고 다른 쪽이 [Unreleased] 에 더했다. 더한 글이 끊은 판에 들어가면 알린다."""
        x = mergecheck.Texts("## [Unreleased]\n\n- 앞 글\n", "## [Unreleased]\n\n## [0.2.0]\n\n- 앞 글\n", "## [Unreleased]\n\n- 앞 글\n- 늦은 글\n",
                             "## [Unreleased]\n\n## [0.2.0]\n\n- 앞 글\n- 늦은 글\n")
        self.assertEqual(mergecheck._mixed(x), ["- 늦은 글"])
        self.assertEqual(mergecheck._mixed(mergecheck.Texts(x.base, x.theirs, x.ours, x.result)), ["- 늦은 글"])
        good = mergecheck.Texts(x.base, x.ours, x.theirs, "## [Unreleased]\n\n- 늦은 글\n\n## [0.2.0]\n\n- 앞 글\n")
        self.assertEqual((mergecheck._mixed(good), mergecheck.lost(good).sure), ([], ()))
        tail = "\n## [0.1.0]\n\n- 나간 글\n"                                       # 이미 나간 판 절에 넣었다
        out = mergecheck.Texts(*(t + tail for t in (x.base, x.base, x.theirs, x.base[:-1])))
        out = mergecheck.Texts(out.base, out.ours, out.theirs, x.base + tail + "- 늦은 글\n")
        self.assertEqual(mergecheck._mixed(out), ["- 늦은 글"])
        cut = "## [Unreleased]\n\n## [0.2.0] - 2026-12-{}\n\n- 앞 글\n"                # 같은 판을 다른 날짜로 끊었다 — 하나를 고른다
        got = mergecheck.lost(mergecheck.Texts(x.base, cut.format(20), cut.format(19), cut.format(20)))
        self.assertEqual((got.sure, got.pick), ((), ("## [0.2.0] - 2026-12-19",)))

    def test_version_marks(self):
        """판 파일의 판정 다섯 — 한쪽만 올린 판은 그대로 남아야 한다."""
        repo = self.copy()
        _git_out(repo, "checkout", "-q", "-b", "v", self.base)
        self.put(repo, "src/two.py", "two = 1\n")
        self.commit(repo, "v")
        subprocess.run([*_git_cmd(repo), "merge", "-q", "--no-ff", "--no-edit", "--no-commit", "main"], capture_output=True, timeout=60)
        for text, mark, want in (("0.2.0\n", "✓", "VERSION = 0.2.0"), ("0.1.0\n", "✗", "한쪽만 고친 판 0.2.0"), ("\n", "✗", "이 비었거나"),
                                 ("0.2.0\n0.1.0\n", "✗", "판이 2줄이다")):
            self.put(repo, self.ver, text)
            line = next(l for l in self.run_check(repo)[2].splitlines() if "판 파일" in l)
            self.assertEqual(line[4:5], mark, line)
            self.assertIn(want, line)
        self.put(repo, self.ver, "0.2.0\n")
        _git_out(repo, "add", "-A")
        rel, ho = "src/two.py", self.text(repo, self.ho)                         # 한쪽만 고친 파일과 문서
        os.remove(os.path.join(repo, rel))
        self.fails(repo, f"결과가 기점 그대로인 파일 1개: {rel}")
        _git_out(repo, "checkout", "v", "--", rel)
        cl = self.text(repo, self.cl)
        self.put(repo, self.cl, self.at(self.base, self.cl))
        self.fails(repo, f"결과가 기점 그대로인 파일 1개: {self.cl}")
        self.put(repo, self.cl, cl.replace(f"- 우리 변경: {OURS}\n", ""))
        self.put(repo, self.ho, ho + handover.MARKER + "\n")
        self.fails(repo, f"{self.cl} — 한쪽만 손댄 자리의 글 1줄이 결과에 없다", f"표식 {handover.MARKER} 이 2개다")
        self.put(repo, self.ho, ho)
        self.put(repo, self.cl, cl + "\n## [0.0.9] - 2026-01-01\n\n- 글\n\n## [0.0.9] - 2026-01-01\n")
        self.fails(repo, "같은 판 절 0.0.9(2번)")

    def test_lost_lines(self):
        L = mergecheck.Lost
        g = lambda b, o, th, r: mergecheck.lost(mergecheck.Texts(b, o, th, r))
        none = L((), (), (), (), (), ())
        pick = lambda *ls: L((), (), ls, (), (), ())
        self.assertEqual(g("a\nb\nc\n", "a\nB\nc\n", "a\nb\nC\n", "a\nB\nC\n"), none)
        self.assertEqual(g("a\nb\n", "a\nx\nb\n", "a\ny\nb\n", "a\nx\nb\n").sure, ("y",))            # 같은 자리에 끼워 넣은 글은 둘 다 남는다
        self.assertEqual(g("a\nb\n", "a\nB1\n", "a\nB2\n", "a\nB1\n"), pick("B2"))         # 같은 줄을 고쳤다 — 고르는 자리
        self.assertEqual(g("a\nb\nc\nd\n", "a\nd\n", "a\nb\nnew\nc\nd\n", "a\nd\n"), pick("new"))   # 지운 절 안에 더했다
        self.assertEqual(g(None, "a\nb\n", "a\nc\n", "a\nb\n"), pick("c"))                # 양쪽이 저마다 만든 파일
        self.assertEqual(g("", "| P5 | 같은 일 | 대기 |\n", "| P5 | 같은 일 | 완료 |\n", "| P5 | 같은 일 | 완료 |\n").sure, ())
        self.assertEqual(g("", "| T-5 | 이 일 | 대기 |\n", "| T-5 | 저 일 | 대기 |\n", "| T-5 | 저 일 | 대기 |\n").sure, ("| T-5 | 이 일 | 대기 |",))
        self.assertEqual(g("1. a\n", "1. a\n2. b\n", "1. a\n2. c\n", "1. a\n2. b\n3. c\n"), none)   # 순번을 다시 매겼다
        self.assertEqual(g("a\nb\nc\n", "a\nb\nc\nx\n", "y\na\nb\nc\n", "y\na\nc\nx\n").gone, ("b",))       # 양쪽이 그대로 둔 줄
        self.assertEqual(g("a\nb\nc\n", "a\nc\n", "a\nb\nc\ny\n", "a\nb\nc\ny\n").back, ("b",))             # 한쪽이 지운 줄이 되살아났다
        twice = "x\na\nx\nb\n"                                                                          # 두 번 나오는 줄은 수로 센다
        self.assertEqual(g(twice, twice, twice, "x\na\nb\n").gone, ("x",))
        self.assertEqual(g(twice, "a\nx\nb\n", "x\na\nb\n", "a\nb\n"), none)                           # 저마다 하나씩 지웠다
        self.assertEqual(g("x\na\n", "x\na\nx\n", "x\na\n", "x\na\n").sure, ("x",))
        self.assertEqual(g("x\n", "x\na\nx\nb\nx\n", "", "a\nx\nb\nx\n"), none)                        # 한쪽은 지우고 다른 쪽은 둘을 더했다
        head = "## P0. 바탕 ({})\n글\n"                                                                  # 한쪽만 고친 머리 — 다른 쪽이 그대로 둔 머리는 «고른 것» 이 아니다
        self.assertEqual(g(head.format("진행"), "## S1. 새 (끝)\n우\n" + head.format("진행"), head.format("끝 · 🔴 1"), "## S1. 새 (끝)\n우\n" + head.format("진행")).sure,
                         ("## P0. 바탕 (끝 · 🔴 1)",))
        rows = ("| P5 | 일 | 대기 |", "| P5 | 일 | 완료 |")
        self.assertEqual(g("", rows[0], rows[1], "").sure, rows)                                        # 같은 행의 두 판이 모두 없다
        self.assertEqual(g("a\n", "a\n- T-2 를 본다\n", "a\n- T-7 을 본다\n", "a\n- T-2 를 본다\n").sure, ("- T-7 을 본다",))
        self.assertEqual(g("a\n", "a\n- T-2 본다\n", "a\n- T-7 본다\n", "a\n- T-2 본다\n").pick, ("- T-7 본다",))    # 번호만 다른 줄
        self.assertEqual(g("a\n", "a\n- T-2 본다\n", "a\n- T-7 본다\n", "a\n- T-2 본다\n- T-8 본다\n"), none)
        rows = "| T-2 | 갑 |\n| T-3 | 을 |\n"                                                          # 번호를 잇달아 밀었다
        self.assertEqual(g("", "| T-2 | 병 |\n", rows + "| T-2 | 대기 중 |\n", "| T-2 | 병 |\n| T-3 | 갑 |\n| T-4 | 을 |\n| T-3 | 대기 중 |\n").twice, ())
        self.assertEqual(g("", "| ③ | P5 | 일 | 진행 |\n", "| ③ | P4 | 앞 | 대기 |\n| ④ | P5 | 일 | 완료 |\n",
                           "| ③ | P4 | 앞 | 대기 |\n| ④ | P5 | 일 | 진행 · 완료 |\n").sure, ())              # 순번이 밀린 같은 행
        rows = "| T-1 | 장비 | 대기 |\n| 시험대 | 하나 |\n"                                                                # 기점의 과제 행은 번호를 다시 매긴 문서에서도 센다
        self.assertEqual(g(rows, rows + "| T-2 | 갑 |\n", rows + "| T-2 | 을 |\n", rows * 2 + "| T-2 | 갑 |\n| T-3 | 을 |\n").twice,
                         ("| T-1 | 행 2개", "| 시험대 | 행 2개"))
        long = "가" * 50
        self.assertEqual(g(long, long, long, f"{long}\n{long}\n").twice, (long,))
        self.assertEqual(g("", long, long, f"{long}\n{long}\n").maybe, (long,))
        row = "| T-5 | 대기 | {} |\n"
        self.assertEqual(g(row.format(1), row.format(2), row.format(3), row.format(2) + row.format(3)).twice, ("| T-5 | 행 2개",))

    def test_marks_of_lost_text(self):
        """빠진 글과 겹친 글은 문서에서 ✗ 다. 정당할 수 있는 것은 ⚠ 로 보인다."""
        long = "가" * 50 + "\n"
        for texts, mark, want in ((("a\n", "a\nx\n", "a\n", "a\n"), "✗", "한쪽만 손댄 자리"), ((long, long, long, long * 2), "✗", "겹친 글"),
                                  (("a\nb\n", "a\nB1\n", "a\nB2\n", "a\nB1\n"), "⚠", "버린 것이 맞는지 본다"),
                                  (("", long, long, long * 2), "⚠", "결과에 두 번 있다"), (("a\nb\n", "a\n", "a\nb\n", "a\nb\n"), "⚠", "되살아났다")):
            items = mergecheck._lost_items(8, "t", "n", mergecheck.Texts(*texts), "✗")
            self.assertEqual([(i.mark, want in i.detail) for i in items], [(mark, True)], items)

    def test_moved_task(self):
        """한쪽이 ``archive/`` 로 옮긴 과제를 다른 쪽이 고쳤다. 이름으로 짝짓는다."""
        repo = self.copy()
        old, new = "tasks/T-01-old.md", "tasks/archive/T-01-old.md"
        _git_out(repo, "checkout", "-q", "-b", "mv", self.base)
        self.put(repo, new, self.text(repo, old).replace("열림", "완료"))
        os.remove(os.path.join(repo, old))
        self.commit(repo, "archive")
        _git_out(repo, "checkout", "-q", "-b", "ed", self.base)
        self.edit(repo, old, "- 끝 줄\n", f"- 끝 줄\n- {THEIRS}\n")
        self.commit(repo, "edit")
        subprocess.run([*_git_cmd(repo), "merge", "-q", "--no-ff", "--no-edit", "--no-commit", "mv"], capture_output=True, timeout=60)
        moved = self.at(self.base, old).replace("열림", "완료")
        if os.path.exists(os.path.join(repo, old)):
            os.remove(os.path.join(repo, old))
        self.put(repo, new, moved + f"- {THEIRS}\n")
        self.put(repo, old, moved)            # 옛 자리를 지우지 않았다
        _git_out(repo, "add", "-A")
        self.fails(repo, f"같은 번호의 문서 T-01(2번): {old} · {new}")
        os.remove(os.path.join(repo, old))
        for text, rc in ((moved + f"- {THEIRS}\n", 0), (moved, 1), (None, 1)):
            if text:
                self.put(repo, new, text)
            else:
                os.remove(os.path.join(repo, new))
            _git_out(repo, "add", "-A")
            got, _m, out = self.run_check(repo)
            self.assertEqual(got, rc, out)

    def test_deleted_files(self):
        """한쪽이 지운 파일 — 다른 쪽이 고쳤으면 ⚠, 그대로면 빠진 것이 아니다."""
        repo = self.copy()
        _git_out(repo, "checkout", "-q", "-b", "rm", self.base)
        for rel in (self.code, "tasks/T-01-old.md"):
            os.remove(os.path.join(repo, rel))
        self.commit(repo, "rm")
        subprocess.run([*_git_cmd(repo), "merge", "-q", "--no-ff", "--no-edit", "--no-commit", "main"], capture_output=True, timeout=60)
        _git_out(repo, "add", "-A")
        rc, _m, out = self.run_check(repo)
        self.assertEqual(rc, 0, out)
        self.assertIn("src/a.py — 우리 쪽에는 글이 없고(지웠거나 옮겼거나 UTF-8 글이 아니다) 다른 쪽은 고쳤다. 결과에는 있다", out)
        self.assertNotIn("T-01", "".join(l for l in out.splitlines() if l[4:5] in "✗⚠"))
        _git_out(repo, "commit", "-q", "-m", "m")
        _git_out(repo, "checkout", "-q", "-b", "ed", self.base)
        self.edit(repo, "tasks/T-01-old.md", "- 끝 줄\n", f"- 끝 줄\n- {THEIRS}\n")
        self.commit(repo, "edit")
        _git_out(repo, "checkout", "-q", "rm")
        _git_out(repo, "reset", "-q", "--hard", "HEAD^1")
        subprocess.run([*_git_cmd(repo), "merge", "-q", "--no-ff", "--no-edit", "ed"], capture_output=True, timeout=60)
        os.remove(os.path.join(repo, "tasks", "T-01-old.md"))
        _git_out(repo, "add", "-A")
        self.fails(repo, "결과에 없는 문서 T-01-old.md")                          # 다른 쪽이 고친 과제다

    def test_not_a_merge(self):
        repo = self.copy()
        find = lambda rev=None: mergecheck.find(repo, rev)
        for rev in (None, "HEAD", self.base):
            with self.assertRaisesRegex(mergecheck.MergeError, "squash 와 rebase"):
                find(rev)
        tree_id = _git_out(repo, "rev-parse", "HEAD^{tree}")
        three = _git_out(repo, "commit-tree", tree_id, "-p", self.ours, "-p", self.theirs, "-p", self.base, "-m", "o")
        with self.assertRaisesRegex(mergecheck.MergeError, "부모가 3개"):
            find(three)
        lone = _git_out(repo, "commit-tree", tree_id, "-m", "lone")
        two = _git_out(repo, "commit-tree", tree_id, "-p", self.ours, "-p", lone, "-m", "unrelated")
        self.assertIsNone(find(two).base)
        self.assertIn("이력이 이어지지 않는다", mergecheck.render_head(find(two)))
        self.assertEqual(self.run_check(repo, two)[0], 0)
        r = _run(["merge", "check", "nosuch"], repo)
        self.assertEqual((r.returncode, r.stdout), (2, ""))
        for name, what in (("rebase-merge", "rebase"), ("REVERT_HEAD", "revert"), ("SQUASH_MSG", "squash 머지")):
            at = Path(repo, ".git", name)
            at.write_text("x\n", encoding="utf-8")
            with self.assertRaisesRegex(mergecheck.MergeError, f"머지가 아니라 {what} 을"):
                find()
            at.unlink()
        subprocess.run([*_git_cmd(repo), "cherry-pick", "in"], capture_output=True, timeout=60)
        with self.assertRaisesRegex(mergecheck.MergeError, "cherry-pick 을"):
            find()

    def test_outside_and_untracked_documents_are_not_ok(self):
        """대 보지 못한 문서를 ✓ 로 내지 않는다."""
        repo = self.merging()
        self.resolve(repo)
        _git_out(repo, "add", "-A")
        out_doc = os.path.join(self.top, "plan.md").replace("\\", "/")
        _w(out_doc, self.text(repo, self.plan))
        self.put(repo, "docs/local.md", self.text(repo, self.ho))
        text = self.text(repo, ".cld/config.toml").replace(f'"{self.plan}"', f'"{out_doc}"').replace(f'"{self.ho}"', '"docs/local.md"')
        self.put(repo, ".cld/config.toml", text)
        _rc, m, out = self.run_check(repo)
        self.assertEqual((m[2], m[3]), (["ℹ"], ["ℹ"]), out)
        self.assertIn("설정 루트 밖의 문서라 보지 않았다: plan.md", out)

    def test_guard_lets_the_merge_commit_through(self):
        """④ 머지 중인 작업 트리의 커밋은 허용 판정을 지나고 머지 커밋이 된다. 머지 명령은 여전히 막힌다."""
        repo = self.merging()
        self.edit(repo, ".cld/config.toml", "\ngit_write = true", "\nallow_commit = true\ngit_write = true")
        self.resolve(repo)
        self.put(repo, "m.txt", "merge: in\n")

        def refused(cmd: str) -> bool:
            ev = {"cwd": repo, "hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": {"command": cmd}}
            r = _run(["hook", "pre-bash"], repo, json.dumps(ev))
            self.assertEqual(r.returncode, 0, r.stderr)
            return '"deny"' in r.stdout

        for cmd in ('git add -A; git commit -F "m.txt"', "git show :2:VERSION", "git ls-files -u", "git --no-pager log --oneline HEAD...MERGE_HEAD -- VERSION"):
            self.assertFalse(refused(cmd), cmd)
        for cmd in ("git merge in", "git merge --continue", "git merge --abort", "git commit --no-edit", "git checkout --ours -- VERSION"):
            self.assertTrue(refused(cmd), cmd)
        _git_out(repo, "add", "-A")
        _git_out(repo, "commit", "-q", "-F", "m.txt")
        self.assertEqual(_git_out(repo, "rev-parse", "HEAD^1", "HEAD^2").split(), [self.ours, self.theirs])
        self.assertEqual(self.run_check(repo)[0], 0)
        self.put(repo, ".cld/config.toml", "<<<<<<< HEAD\n" + self.text(repo, ".cld/config.toml"))       # 설정이 충돌 중이면 닫힌다
        self.assertTrue(refused('git add -A; git commit -F "m.txt"'))


class TestS17Skill(unittest.TestCase):
    """S17(0.6.0) ④: 스킬 ``cld-merge`` 가 들어갈 자리와 안내하는 명령."""

    def test_registered_everywhere(self):
        for rel, want in (("README.md", "| 머지 충돌 풀기 | `cld-merge` |"), ("README.md", "| `merge check [<머지 커밋>]` |"),
                          ("templates/AGENTS-cld.md", "| `cld-merge` |"), ("rules/cld-process.md", "`cld-merge`"),
                          ("rules/cld-git.md", "`cld-merge`"), ("skills/cld-implement/SKILL.md", "`cld-merge`"), ("skills/cld-master/SKILL.md", "`cld-merge`")):
            self.assertIn(want, Path(ROOT, rel).read_text(encoding="utf-8"), rel)
        with tempfile.TemporaryDirectory(prefix="cld_s17i_", ignore_cleanup_errors=True) as t:
            r = _install(t, "--codex", "--cursor")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            for rel in (".claude/skills/cld-merge/SKILL.md", ".agents/skills/cld-merge/SKILL.md", ".cursor/rules/cld-merge.mdc", ".cld/harness/cldlib/mergecheck.py"):
                self.assertTrue(os.path.isfile(os.path.join(t, rel)), rel)
            self.assertIn("`cld-merge`", Path(t, "AGENTS.md").read_text(encoding="utf-8"))

    def test_every_document_has_a_way_and_commands_parse(self):
        text = Path(ROOT, "skills", "cld-merge", "SKILL.md").read_text(encoding="utf-8")
        for doc in ("인수인계", "Phase 표", "CHANGELOG", "`VERSION`", "과제 문서와 인덱스", "검증 장부", "세션 프롬프트"):
            self.assertRegex(text, rf"(?m)^\| [^|]*{re.escape(doc)}[^|]* \| \S")
        for args in (["merge", "check"], ["merge", "check", "abc"], ["check", "--base", "abc"], ["gates", "run", "--out", "x"], ["prompt", "build", "P1"]):
            cli.build_parser().parse_args(args)
        for word in ("merge=union", "풀기 전에", "git merge --abort", "git commit -am"):
            self.assertIn(word, text)


if __name__ == "__main__":
    unittest.main()
