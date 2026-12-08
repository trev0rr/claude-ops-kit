"""End-to-end tests of adopt.py, the generated checks, the hook wiring and the doctor.

Each test installs the kit into a throwaway git repo under a temp folder and
drives real `git commit` calls through the wired checks. Git's global and
system config are switched off for every call, so a developer's own hooks or
signing setup cannot change a result. Nothing reaches the network.
"""
from __future__ import annotations

import json
import os
import re
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

KIT = Path(__file__).resolve().parents[1]
ADOPT = KIT / "adopt.py"
ANSWERS = json.loads((KIT / "answers.example.json").read_text(encoding="utf-8"))
ENV = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
       "GIT_AUTHOR_NAME": "Owner", "GIT_AUTHOR_EMAIL": "owner@example.invalid",
       "GIT_COMMITTER_NAME": "Owner", "GIT_COMMITTER_EMAIL": "owner@example.invalid"}
ENV.pop("VIRTUAL_ENV", None)
INSTALLED = ["AGENTS.md", "CLAUDE.md", "PROJECT.md", "boundaries.yaml", "opskit", ".claude", ".gitignore",
             ".worktreeinclude", "docs"]


def run(cmd: list[str], cwd: Path, **more) -> subprocess.CompletedProcess:
    """One command with git's outside config switched off and no terminal on stdin."""
    return subprocess.run(cmd, cwd=cwd, env=ENV, capture_output=True, text=True,
                          stdin=subprocess.DEVNULL, check=False, **more)


def git(repo: Path, *args: str) -> subprocess.CompletedProcess:
    """One git command in the throwaway repo."""
    return run(["git", *args], repo)


def write(repo: Path, rel: str, text: str) -> None:
    """Write one file, folders included."""
    path = repo / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


LINT = """import pathlib
import sys

tabbed = [str(p) for p in sorted(pathlib.Path("app").glob("*.py")) if "\\t" in p.read_text()]
for name in tabbed:
    print(f"{name}: indented with a tab")
sys.exit(1 if tabbed else 0)
"""


def new_repo() -> Path:
    """A throwaway repo with one commit: a fee table, a module, its test, a lint script and a manifest."""
    repo = Path(tempfile.mkdtemp(prefix="kit-test-")).resolve()
    git(repo, "init", "-q", "-b", "main")
    write(repo, "data/fee_schedule.csv", "tool,late_fee\ndrill,1.50\n")
    write(repo, "app/fees.py", "def late_fee(days):\n    return days * 1.5\n")
    write(repo, "tests/test_fees.py",
          "import unittest\n\n\nclass Fees(unittest.TestCase):\n    def test_runs(self):\n        self.assertTrue(True)\n")
    write(repo, "tools/lint.py", LINT)
    write(repo, "requirements.txt", "# nothing beyond the standard library yet\n")
    git(repo, "add", "data/fee_schedule.csv", "app/fees.py", "tests/test_fees.py", "tools/lint.py", "requirements.txt")
    assert git(repo, "commit", "-q", "-m", "start").returncode == 0
    return repo


def adopt(repo: Path, *extra: str, answers: dict | None = None) -> subprocess.CompletedProcess:
    """Run the installer against the repo with the example answers, or the ones given."""
    path = Path(tempfile.mkdtemp()) / "answers.json"
    path.write_text(json.dumps(ANSWERS if answers is None else answers), encoding="utf-8")
    return run([sys.executable, str(ADOPT), str(repo), "--answers", str(path), *extra], repo)


def installed_repo() -> Path:
    """A repo with the kit installed and the install committed through the wired checks."""
    repo = new_repo()
    done = adopt(repo)
    assert done.returncode == 0, done.stdout + done.stderr
    git(repo, "add", *[p for p in INSTALLED if (repo / p).exists()])
    committed = git(repo, "commit", "-q", "-m", "install the kit")
    assert committed.returncode == 0, committed.stdout + committed.stderr
    return repo


def try_commit(repo: Path, rel: str, text: str) -> subprocess.CompletedProcess:
    """Stage one file and try to commit it; the stage is undone afterwards either way."""
    write(repo, rel, text)
    git(repo, "add", rel)
    done = git(repo, "commit", "-m", f"change {rel}")
    if done.returncode != 0:
        git(repo, "reset", "-q", "--", rel)
        git(repo, "checkout", "-q", "--", rel)
        if git(repo, "ls-files", "--error-unmatch", rel).returncode != 0:
            (repo / rel).unlink(missing_ok=True)
    return done


def make_hook(repo: Path, name: str, text: str, folder: str = ".git/hooks") -> Path:
    """Put an executable hook in a hooks folder."""
    path = repo / folder / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


class Checks(unittest.TestCase):
    """What a commit meets once the kit is installed."""

    @classmethod
    def setUpClass(cls):
        cls.repo = installed_repo()

    def test_protected_and_secret_commits_are_blocked_and_others_pass(self):
        secret = "q7Lk29xPzR4mN8vTb3Wd"
        cases = (
            ("a frozen file", "data/fee_schedule.csv", "tool,late_fee\ndrill,9.99\n", 1, "[frozen]"),
            ("an approval file", "app/main.py", "ROUTES = []\n", 1, "[approval]"),
            ("a named secret", "app/conf.py", f'GATEWAY_API_KEY = "{secret}"\n', 1, "GATEWAY_API_KEY"),
            ("a trust file", "app/auth.py", "def signed_in():\n    return False\n", 0, ""),
            ("code with its test", "app/fees.py", "def late_fee(days):\n    return round(days * 1.5, 2)\n", 0, "tests/test_fees.py"),
            ("code the lint command refuses", "app/fees.py", "def late_fee(days):\n\treturn days\n", 1,
             "BLOCK: the lint command"),
            ("docs only", "docs/notes.md", "# Notes\n", 0, "docs-only"),
        )
        for name, rel, text, code, expect in cases:
            with self.subTest(name):
                done = try_commit(self.repo, rel, text)
                out = done.stdout + done.stderr
                self.assertEqual(done.returncode, code, out)
                self.assertIn(expect, out)
                self.assertNotIn(secret, out)

    def test_a_forced_add_of_the_secrets_file_is_blocked(self):
        write(self.repo, ".env", "DEMO_FLAG=placeholder\n")
        git(self.repo, "add", "-f", ".env")
        done = git(self.repo, "commit", "-m", "oops")
        git(self.repo, "reset", "-q", "--", ".env")
        (self.repo / ".env").unlink()
        self.assertEqual(done.returncode, 1)
        self.assertIn("[human_applies]", done.stdout + done.stderr)

    def test_modes_run_one_step_alone(self):
        for mode in ("--secret-scan", "--lint-only", "--tests-only", "--plan"):
            with self.subTest(mode):
                done = run([sys.executable, "opskit/pre_commit.py", mode], self.repo)
                self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
                if mode == "--plan":
                    self.assertIn("lint: " + ANSWERS["lint_command"], done.stdout)


class Boundaries(unittest.TestCase):
    """The checks guard the file that configures them."""

    def test_an_edit_without_regenerating_is_refused_and_a_dropped_protection_too(self):
        repo = installed_repo()
        path = repo / "boundaries.yaml"
        original = path.read_text(encoding="utf-8")

        path.write_text(original + "# a note\n", encoding="utf-8")
        git(repo, "add", "boundaries.yaml")
        stale = git(repo, "commit", "-m", "note")
        self.assertEqual(stale.returncode, 1)          # git reports any refusing hook as 1
        self.assertIn("gen_boundaries.py", stale.stdout + stale.stderr)

        dropped = "\n".join(line for line in original.splitlines() if "fee_schedule" not in line) + "\n"
        path.write_text(dropped.replace("frozen:\n", "frozen: {}\n", 1), encoding="utf-8")
        regen = run([sys.executable, "opskit/gen_boundaries.py"], repo)
        self.assertEqual(regen.returncode, 0, regen.stdout + regen.stderr)
        git(repo, "add", "boundaries.yaml", "opskit/pre_commit.py", "PROJECT.md")
        refused = git(repo, "commit", "-m", "unfreeze the fee table")
        self.assertEqual(refused.returncode, 1)
        self.assertIn("drops protection", refused.stdout + refused.stderr)

        added = original.replace("approval:\n", "approval:\n  app/routes.py: Routes are wired here too.\n", 1)
        path.write_text(added, encoding="utf-8")
        run([sys.executable, "opskit/gen_boundaries.py"], repo)
        git(repo, "add", "boundaries.yaml", "opskit/pre_commit.py", "PROJECT.md")
        allowed = git(repo, "commit", "-m", "protect one more file")
        self.assertEqual(allowed.returncode, 0, allowed.stdout + allowed.stderr)
        self.assertEqual(run([sys.executable, "opskit/gen_boundaries.py", "--check"], repo).returncode, 0)


class Refusals(unittest.TestCase):
    """adopt.py never writes over a differing file, or an existing hook, without a yes."""

    def test_bad_input_is_refused_before_anything_is_written(self):
        cases = {
            "a required answer missing": {k: v for k, v in ANSWERS.items() if k != "ci_check_name"},
            "an answer with no slot": {**ANSWERS, "favourite_colour": "green"},
            "a boundary with no reason": {**ANSWERS, "boundaries": {"frozen": {"data/x.csv": ""}}},
            "an unknown tier": {**ANSWERS, "boundaries": {"locked": {"data/x.csv": "why"}}},
        }
        for name, answers in cases.items():
            with self.subTest(name):
                repo = new_repo()
                done = adopt(repo, answers=answers)
                self.assertEqual(done.returncode, 2, done.stdout)
                self.assertFalse((repo / "AGENTS.md").exists())
        with self.subTest("a target that is not a repo top"):
            repo = new_repo()
            self.assertEqual(adopt(repo / "app").returncode, 2)

    def test_dry_run_writes_nothing(self):
        repo = new_repo()
        done = adopt(repo, "--dry-run")
        self.assertEqual(done.returncode, 0)
        self.assertFalse((repo / "AGENTS.md").exists())
        self.assertFalse((repo / ".git/hooks/pre-commit").exists())

    def test_a_differing_file_needs_overwrite_and_keeps_the_old_copy(self):
        repo = new_repo()
        write(repo, "CLAUDE.md", "# My own instructions\nAlways answer in rhyme.\n")
        write(repo, ".claude/settings.json", json.dumps({"permissions": {"deny": ["Bash(rm -rf *)"]}}))
        first = adopt(repo)
        self.assertEqual(first.returncode, 3)
        self.assertIn("--- CLAUDE.md (now)", first.stdout)
        self.assertIn("rhyme", (repo / "CLAUDE.md").read_text(encoding="utf-8"))
        self.assertTrue((repo / "AGENTS.md").exists())              # the files with no clash went in
        self.assertTrue((repo / "docs/opskit/ci/github-actions.yml").is_file())
        self.assertFalse((repo / ".github").exists())               # the workflow travels as a document only

        second = adopt(repo, "--overwrite", "CLAUDE.md", "--overwrite", ".claude/settings.json")
        self.assertEqual(second.returncode, 0, second.stdout)
        self.assertEqual((repo / "CLAUDE.md").read_text(encoding="utf-8"), "@AGENTS.md\n@PROJECT.md\n")
        self.assertIn("rhyme", (repo / "CLAUDE.md.before-kit").read_text(encoding="utf-8"))
        deny = json.loads((repo / ".claude/settings.json").read_text(encoding="utf-8"))["permissions"]["deny"]
        self.assertIn("Bash(rm -rf *)", deny)                       # merged, not replaced
        self.assertIn("Bash(git push origin main)", deny)
        self.assertEqual(adopt(repo).returncode, 0)                 # a rerun is all "unchanged"


class Hooks(unittest.TestCase):
    """The checks go into the hooks folder git already uses; an existing hook is chained."""

    def hooks_path(self, repo: Path) -> str:
        return git(repo, "config", "--get", "core.hooksPath").stdout.strip()

    def test_existing_hooks_are_chained_and_the_hooks_path_is_left_alone(self):
        shell = "#!/bin/sh\necho ran >> .their-hook-ran\n"
        other = f"#!{sys.executable}\nopen('.their-hook-ran', 'a').write('ran\\n')\n"
        cases = (
            ("a shell hook gets the block inserted", shell, False),
            ("a hook in another language is moved aside and called", other, True),
        )
        for name, text, moved in cases:
            with self.subTest(name):
                repo = new_repo()
                hook = make_hook(repo, "pre-commit", text)
                push_hook = make_hook(repo, "pre-push", "#!/bin/sh\nexit 0\n")

                refused = adopt(repo)
                self.assertEqual(refused.returncode, 3)
                self.assertEqual(hook.read_text(encoding="utf-8"), text)     # untouched without a yes

                done = adopt(repo, "--overwrite", "hook")
                self.assertEqual(done.returncode, 0, done.stdout)
                self.assertEqual(self.hooks_path(repo), "")                  # never set
                self.assertEqual(push_hook.read_text(encoding="utf-8"), "#!/bin/sh\nexit 0\n")
                self.assertIs((repo / ".git/hooks/pre-commit.chained").exists(), moved)

                git(repo, "add", *[p for p in INSTALLED if (repo / p).exists()])
                committed = git(repo, "commit", "-m", "install")
                self.assertEqual(committed.returncode, 0, committed.stdout + committed.stderr)
                self.assertTrue((repo / ".their-hook-ran").exists())         # theirs still runs
                blocked = try_commit(repo, "data/fee_schedule.csv", "tool,late_fee\ndrill,9.99\n")
                self.assertEqual(blocked.returncode, 1)                      # and ours runs first

    def test_a_repo_with_its_own_hooks_folder_keeps_it(self):
        repo = new_repo()
        git(repo, "config", "core.hooksPath", "tools/hooks")
        done = adopt(repo)
        self.assertEqual(done.returncode, 0, done.stdout)
        self.assertEqual(self.hooks_path(repo), "tools/hooks")
        self.assertTrue((repo / "tools/hooks/pre-commit").is_file())
        self.assertFalse((repo / ".git/hooks/pre-commit").exists())


class Doctor(unittest.TestCase):
    """The doctor passes on a fresh install and flags what is broken."""

    def doctor(self, repo: Path) -> subprocess.CompletedProcess:
        return run([sys.executable, "opskit/doctor.py"], repo)

    def test_passes_after_install_and_flags_an_unwired_clone(self):
        repo = installed_repo()
        healthy = self.doctor(repo)
        self.assertEqual(healthy.returncode, 0, healthy.stdout + healthy.stderr)
        self.assertNotIn("FLAG", healthy.stdout)
        self.assertRegex(healthy.stdout, r"branch protection\s+not checked")   # no remote: never read as ok

        (repo / ".git/hooks/pre-commit").unlink()
        unwired = self.doctor(repo)
        self.assertEqual(unwired.returncode, 1)
        self.assertRegex(unwired.stdout, r"pre-commit\s+FLAG")
        self.assertIn("python3 opskit/install_hook.py", unwired.stdout)

        rewired = run([sys.executable, "opskit/install_hook.py"], repo)
        self.assertEqual(rewired.returncode, 0, rewired.stdout + rewired.stderr)
        self.assertEqual(self.doctor(repo).returncode, 0)

    def test_a_manifest_is_protected_at_install_and_one_added_later_is_noted(self):
        repo = installed_repo()
        self.assertIn("\n  requirements.txt: ", (repo / "boundaries.yaml").read_text(encoding="utf-8"))
        healthy = self.doctor(repo).stdout
        self.assertRegex(healthy, r"dependency files\s+ok")
        self.assertRegex(healthy, r"lint\s+ok")

        write(repo, "web/package.json", "{}\n")
        git(repo, "add", "web/package.json")
        self.assertEqual(git(repo, "commit", "-q", "-m", "a second manifest").returncode, 0)
        noted = self.doctor(repo)
        self.assertEqual(noted.returncode, 0, noted.stdout)             # a note, never a flag
        self.assertRegex(noted.stdout, r"dependency files\s+note\s+.*web/package\.json")

    def test_flags(self):
        repo = installed_repo()
        cases = {
            "an extra line in CLAUDE.md": ("CLAUDE.md", lambda old: old + "more\n", "CLAUDE.md"),
            "an unanswered slot": ("PROJECT.md", lambda old: old + "\n{{left_over}}\n", "PROJECT.md slots"),
            "settings without the denies": (".claude/settings.json", lambda old: "{}\n", "settings denies"),
            "a test pattern that is not a regular expression":
                ("PROJECT.md", lambda old: old.replace("test_name_pattern: none", "test_name_pattern: ("), "test count"),
        }
        for name, (rel, change, line) in cases.items():
            with self.subTest(name):
                path = repo / rel
                before = path.read_text(encoding="utf-8")
                path.write_text(change(before), encoding="utf-8")
                done = self.doctor(repo)
                path.write_text(before, encoding="utf-8")
                self.assertEqual(done.returncode, 1)
                self.assertRegex(done.stdout, re.escape(line) + r"\s+FLAG")


class Upgrade(unittest.TestCase):
    """--upgrade refreshes the kit's files and leaves the project's own two files as the truth."""

    def upgrade(self, repo: Path, *extra: str) -> subprocess.CompletedProcess:
        return run([sys.executable, str(ADOPT), str(repo), "--upgrade", *extra], repo)

    def test_the_projects_own_edits_stay_and_changed_kit_files_need_a_yes(self):
        repo = installed_repo()
        project = repo / "PROJECT.md"
        project.write_text(project.read_text(encoding="utf-8")
                           .replace("session_effort: high", "session_effort: medium")
                           .replace("waiting_pr_days: none\n", ""), encoding="utf-8")
        for rel in ("AGENTS.md", "opskit/doctor.py", ".claude/skills/land/SKILL.md"):
            (repo / rel).write_text("an older copy\n", encoding="utf-8")

        refused = self.upgrade(repo)
        self.assertEqual(refused.returncode, 3)
        self.assertEqual((repo / "AGENTS.md").read_text(encoding="utf-8"), "an older copy\n")

        done = self.upgrade(repo, "--overwrite", "AGENTS.md", "--overwrite", "opskit/**",
                            "--overwrite", ".claude/skills/**")
        self.assertEqual(done.returncode, 0, done.stdout)
        self.assertEqual((repo / "AGENTS.md").read_text(encoding="utf-8"),
                         (KIT / "AGENTS.md").read_text(encoding="utf-8"))
        self.assertIn("session_effort: medium", project.read_text(encoding="utf-8"))   # never re-rendered
        self.assertIn("waiting_pr_days", done.stdout)                                  # the missing fact is named
        self.assertEqual(run([sys.executable, "opskit/gen_boundaries.py", "--check"], repo).returncode, 0)
        self.assertEqual(self.upgrade(repo).returncode, 0)                             # nothing left to change

    def test_refusals(self):
        repo = new_repo()
        self.assertEqual(self.upgrade(repo).returncode, 2)                             # never installed
        self.assertFalse((repo / "AGENTS.md").exists())
        self.assertEqual(adopt(repo, "--upgrade").returncode, 2)                       # answers and upgrade together


class Template(unittest.TestCase):
    """The template, the questions and the sealed module stay in step."""

    def test_every_slot_has_a_question(self):
        text = (KIT / "PROJECT.template.md").read_text(encoding="utf-8")
        asked = {q["slot"] for q in json.loads(
            run([sys.executable, str(ADOPT), "--questions"], KIT).stdout)}
        used = set(re.findall(r"\{\{([a-z_]+)\}\}", text))
        self.assertEqual(used - asked, set())
        self.assertEqual(asked - used, {"boundaries"})        # asked for, and written to boundaries.yaml

    def test_a_sealed_project_gets_the_module(self):
        repo = new_repo()
        answers = {**ANSWERS, "sealed_lane": True, "sealed_lane_path": "~/work/tool-library-sealed",
                   "sealed_stores": ["data"], "lock_areas": ["reports", "index"], "sealed_key_name": "STORE_KEY"}
        done = adopt(repo, answers=answers)
        self.assertEqual(done.returncode, 0, done.stdout)
        for name in ("sealed_guard.py", "lane_worktree.py", "ledger.py"):
            self.assertTrue((repo / "opskit/sealed" / name).is_file(), name)
        self.assertIn("sealed_lane: yes", (repo / "PROJECT.md").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
