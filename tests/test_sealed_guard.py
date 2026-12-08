"""Tests for optional/sealed-lane/sealed_guard.py: where it runs, who runs together, stale handling.

Every test builds its own throwaway git repo and points OPSKIT_SEALED_LANE at it.
Another process holds the lock where a test needs a second holder, because one
process may hold a store's lock only once.
"""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

MODULE_DIR = Path(__file__).resolve().parents[1] / "optional" / "sealed-lane"
sys.path.insert(0, str(MODULE_DIR))

import sealed_guard  # noqa: E402

PROJECT_MD = "# Demo\n\n## Facts\n\n```yaml\nproject_name: Demo\nlock_areas: reports, index\n```\n"

HOLDER = """
import sys
sys.path.insert(0, {module_dir!r})
import sealed_guard
run = sealed_guard.acquire({lane!r}, mode={mode!r}, area={area!r}, wait_s=0)
print("held", flush=True)
sys.stdin.read()
"""


def git(cwd: Path, *args: str) -> str:
    """Run git in a throwaway repo and return its output."""
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True).stdout


class GuardCase(unittest.TestCase):
    """A fresh lane with an empty store, and helpers to hold and try locks."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.lane = self.base / "lane"
        self.lane.mkdir()
        git(self.lane, "init", "-q", "-b", "main")
        (self.lane / "PROJECT.md").write_text(PROJECT_MD, encoding="utf-8")
        (self.lane / "data").mkdir()
        env = mock.patch.dict(os.environ, {sealed_guard.LANE_ENV: str(self.lane)})
        env.start()
        self.addCleanup(env.stop)
        self.children: list[subprocess.Popen] = []
        self.addCleanup(self._reap)

    def _reap(self) -> None:
        for child in self.children:
            if child.poll() is None:
                child.kill()
            child.wait(timeout=10)
            for stream in (child.stdin, child.stdout, child.stderr):
                if stream and not stream.closed:
                    stream.close()

    def hold(self, mode: str, area: str | None = None) -> subprocess.Popen:
        """Start another process that takes a lock and keeps it until told to let go."""
        code = HOLDER.format(module_dir=str(MODULE_DIR), lane=str(self.lane), mode=mode, area=area)
        child = subprocess.Popen([sys.executable, "-c", code], stdin=subprocess.PIPE,
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.children.append(child)
        line = child.stdout.readline()
        if line.strip() != "held":
            self.fail(f"the holder did not get its lock: {child.stderr.read()}")
        return child

    def let_go(self, child: subprocess.Popen) -> None:
        """End a holder cleanly, so it removes its label."""
        child.stdin.close()
        child.wait(timeout=10)

    def kill(self, child: subprocess.Popen) -> None:
        """End a holder with a signal, so its label is left behind."""
        child.kill()
        child.wait(timeout=10)

    def take(self, mode: str, area: str | None = None, root: Path | None = None) -> str:
        """Try for a lock in this process without waiting. "" means it was granted; else the STOP text."""
        try:
            run = sealed_guard.acquire(root or self.lane, mode=mode, area=area, wait_s=0)
        except SystemExit as stop:
            return str(stop)
        run.release()
        return ""

    def labels(self) -> list[Path]:
        """The holder labels on disk."""
        return sorted((self.lane / "data" / ".locks" / "holders").glob("*.json"))


class WhereItRuns(GuardCase):
    def test_refused_outside_the_lane(self) -> None:
        other = self.base / "other"
        other.mkdir()
        git(other, "init", "-q", "-b", "main")
        loose = self.base / "loose"
        loose.mkdir()
        for name, root, expected in (("another checkout", other, "only in the sealed lane"),
                                     ("no checkout at all", loose, "not inside a git checkout")):
            with self.subTest(name):
                self.assertIn(expected, self.take("shared", root=root))
        with self.subTest("no lane configured"), mock.patch.dict(os.environ):
            del os.environ[sealed_guard.LANE_ENV]
            self.assertIn("no sealed lane configured", self.take("shared", root=other))
        self.assertFalse((other / "data").exists(), "a refusal must not create a store")

    def test_granted_in_the_lane_with_a_run_folder_and_no_leftover_label(self) -> None:
        run = sealed_guard.acquire(self.lane, mode="scoped", area="reports", wait_s=0)
        self.assertEqual(run.run_dir.parent, self.lane / "data" / "runs")
        self.assertTrue(run.run_dir.is_dir())
        self.assertEqual(len(self.labels()), 1)
        run.release()
        self.assertEqual(self.labels(), [])

    def test_unknown_mode_or_area_is_refused(self) -> None:
        cases = (("scoped", "nowhere", "lock_areas"), ("scoped", None, "lock_areas"),
                 ("shared", "reports", "only makes sense"), ("sideways", None, "unknown lock mode"))
        for mode, area, expected in cases:
            with self.subTest(mode=mode, area=area):
                self.assertIn(expected, self.take(mode, area))
        self.assertFalse((self.lane / "data" / ".locks").exists(), "a refused mode must touch nothing")


class WhoRunsTogether(GuardCase):
    def test_modes_side_by_side(self) -> None:
        cases = (
            ("shared", None, "shared", None, True),
            ("shared", None, "scoped", "reports", True),
            ("scoped", "reports", "scoped", "index", True),
            ("scoped", "reports", "scoped", "reports", False),
            ("scoped", "reports", "exclusive", None, False),
            ("shared", None, "exclusive", None, False),
            ("exclusive", None, "shared", None, False),
            ("exclusive", None, "scoped", "index", False),
        )
        for held_mode, held_area, mode, area, together in cases:
            with self.subTest(held=(held_mode, held_area), wants=(mode, area)):
                child = self.hold(held_mode, held_area)
                result = self.take(mode, area)
                self.let_go(child)
                if together:
                    self.assertEqual(result, "")
                else:
                    self.assertIn("is held by", result)
        self.assertEqual(self.labels(), [], "clean exits leave no label")


class StaleHolders(GuardCase):
    def test_dead_writer_stops_the_next_run_until_cleared(self) -> None:
        self.kill(self.hold("scoped", "reports"))
        (label,) = self.labels()
        stopped = self.take("scoped", "reports")
        self.assertIn("a writer died without releasing its lock", stopped)
        self.assertIn(f"clear-stale {label.stem}", stopped)
        with self.assertLogs("sealed_guard", level="WARNING"):
            self.assertEqual(self.take("scoped", "index"), "", "another area carries on")
        self.assertEqual(self.labels(), [label], "the label stays until it is cleared by hand")
        done = subprocess.run([sys.executable, str(MODULE_DIR / "sealed_guard.py"), "clear-stale", label.stem],
                              cwd=self.lane, capture_output=True, text=True, check=False)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("cleared", done.stdout)
        self.assertEqual(self.take("scoped", "reports"), "")
        self.assertTrue((self.lane / "data" / ".locks" / "cleared.log").is_file())

    def test_dead_reader_is_cleared_with_a_warning(self) -> None:
        self.kill(self.hold("shared"))
        self.assertEqual(len(self.labels()), 1)
        with self.assertLogs("sealed_guard", level="WARNING") as logs:
            self.assertEqual(self.take("exclusive"), "")
        self.assertIn("stale lock from dead pid", "\n".join(logs.output))
        self.assertEqual(self.labels(), [])


class CommandLine(GuardCase):
    def run_cli(self, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, str(MODULE_DIR / "sealed_guard.py"), *args], cwd=self.lane,
                              capture_output=True, text=True, check=False)

    def test_hold_returns_the_childs_exit_code(self) -> None:
        done = self.run_cli("hold", "--mode", "scoped", "--area", "index", "--wait-s", "0", "--",
                            sys.executable, "-c", "import sys; sys.exit(7)")
        self.assertEqual(done.returncode, 7, done.stderr)
        self.assertEqual(self.labels(), [])

    def test_installed_layout_reads_the_projects_facts(self) -> None:
        """Installed, the script sits in <project>/opskit/sealed/ with project.py one folder up."""
        installed = self.lane / "opskit" / "sealed"
        installed.mkdir(parents=True)
        kit = MODULE_DIR.parents[1]
        (installed / "sealed_guard.py").write_text((MODULE_DIR / "sealed_guard.py").read_text(encoding="utf-8"),
                                                   encoding="utf-8")
        (installed.parent / "project.py").write_text((kit / "opskit" / "project.py").read_text(encoding="utf-8"),
                                                     encoding="utf-8")
        script = str(installed / "sealed_guard.py")
        for area, code in (("index", 0), ("nowhere", 1)):
            with self.subTest(area=area):
                done = subprocess.run([sys.executable, script, "hold", "--mode", "scoped", "--area", area,
                                       "--wait-s", "0", "--", sys.executable, "-c", "pass"],
                                      cwd=self.lane, capture_output=True, text=True, check=False)
                self.assertEqual(done.returncode, code, done.stderr)
        self.assertIn("STOP: scoped mode needs an area", done.stderr)
        self.assertNotIn("Traceback", done.stderr)

    def test_status_names_a_live_holder(self) -> None:
        self.assertIn("Locks: none", self.run_cli("status").stdout)
        child = self.hold("exclusive")
        listing = self.run_cli("status").stdout
        self.let_go(child)
        self.assertIn("live ", listing)
        self.assertIn("exclusive", listing)


if __name__ == "__main__":
    unittest.main()
