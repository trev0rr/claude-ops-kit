"""Tests for optional/sealed-lane/lane_worktree.py: linked worktrees that never copy the key.

Each test builds a throwaway lane (a git repo with one commit, an untracked
store file and an invented secrets file) and points OPSKIT_SEALED_LANE at it.
"""
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

MODULE_DIR = Path(__file__).resolve().parents[1] / "optional" / "sealed-lane"
sys.path.insert(0, str(MODULE_DIR))

import lane_worktree  # noqa: E402
import sealed_guard  # noqa: E402

PROJECT_MD = "# Demo\n\n## Facts\n\n```yaml\nproject_name: Demo\nlock_areas: reports, index\n```\n"
SECRETS_TEXT = "DEMO_FLAG=placeholder\n"


def git(cwd: Path, *args: str) -> str:
    """Run git in a throwaway repo and return its output."""
    done = subprocess.run(["git", "-c", "user.name=Kit Test", "-c", "user.email=kit@example.invalid", *args],
                          cwd=cwd, capture_output=True, text=True, check=True)
    return done.stdout


class LaneWorktreeCase(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.lane = self.base / "lane"
        (self.lane / "data").mkdir(parents=True)
        git(self.lane, "init", "-q", "-b", "main")
        (self.lane / "PROJECT.md").write_text(PROJECT_MD, encoding="utf-8")
        (self.lane / "data" / "tracked.txt").write_text("a tracked file in the store folder\n", encoding="utf-8")
        git(self.lane, "add", "PROJECT.md", "data/tracked.txt")
        git(self.lane, "commit", "-q", "-m", "start")
        (self.lane / "data" / "store.bin").write_text("untracked store content\n", encoding="utf-8")
        (self.lane / ".env").write_text(SECRETS_TEXT, encoding="utf-8")
        env = mock.patch.dict(os.environ, {sealed_guard.LANE_ENV: str(self.lane)})
        env.start()
        self.addCleanup(env.stop)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(self.lane)

    def call(self, function, *args) -> str:
        """Run one command function and return what it printed."""
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(function(*args), 0)
        return out.getvalue()

    def add(self, slug: str) -> Path:
        """Make a worktree from the local main branch, with no fetch."""
        self.call(lane_worktree.cmd_add, slug, "main", False)
        return self.base / "lane-worktrees" / slug

    def test_add_links_the_store_and_the_key_and_stays_clean(self) -> None:
        tree = self.add("alpha")
        for name in ("data", ".env"):
            with self.subTest(link=name):
                self.assertTrue((tree / name).is_symlink())
                self.assertEqual((tree / name).resolve(), self.lane / name)
        self.assertEqual(git(tree, "status", "--porcelain"), "")
        self.assertTrue((tree / "PROJECT.md").is_file())
        settings = json.loads((tree / ".claude" / "settings.local.json").read_text(encoding="utf-8"))
        self.assertIn(str(self.lane / "data"), settings["permissions"]["additionalDirectories"])
        run = sealed_guard.acquire(tree, mode="scoped", area="reports", wait_s=0)
        self.addCleanup(run.release)
        self.assertEqual(run.run_dir.parent, self.lane / "data" / "runs", "runs live in the lane's real store")

    def test_a_third_worktree_is_refused(self) -> None:
        self.add("alpha")
        self.add("beta")
        with self.assertRaises(SystemExit) as stop:
            lane_worktree.cmd_add("gamma", "main", False)
        self.assertIn(f"the limit is {lane_worktree.MAX_WORKTREES}", str(stop.exception))
        self.assertFalse((self.base / "lane-worktrees" / "gamma").exists())

    def test_remove_takes_the_worktree_and_leaves_the_store_and_the_key(self) -> None:
        tree = self.add("alpha")
        printed = self.call(lane_worktree.cmd_remove, "alpha")
        self.assertFalse(tree.exists())
        self.assertIn("Deleted merged branch", printed)
        self.assertEqual((self.lane / ".env").read_text(encoding="utf-8"), SECRETS_TEXT)
        self.assertTrue((self.lane / "data" / "store.bin").is_file())
        self.assertTrue((self.lane / "data" / "tracked.txt").is_file())
        self.assertIn("No worktrees", self.call(lane_worktree.cmd_list))

    def test_a_real_secrets_file_in_a_worktree_is_reported_as_a_copy(self) -> None:
        tree = self.add("alpha")
        (tree / ".env").unlink()
        (tree / ".env").write_text(SECRETS_TEXT, encoding="utf-8")
        self.assertIn("KEY COPY", self.call(lane_worktree.cmd_list))
        refusals = (
            ("the guard", lambda: sealed_guard.acquire(tree, mode="shared", wait_s=0)),
            ("remove", lambda: lane_worktree.cmd_remove("alpha")),
            ("another add", lambda: lane_worktree.cmd_add("beta", "main", False)),
        )
        for name, attempt in refusals:
            with self.subTest(name):
                with self.assertRaises(SystemExit) as stop:
                    attempt()
                self.assertIn("copy of the key", str(stop.exception))
        self.assertTrue(tree.is_dir(), "nothing deletes the copy or the worktree for the owner")


if __name__ == "__main__":
    unittest.main()
