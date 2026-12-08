"""Tests for opskit/pr_tests.py: what counts as a test function, and when a count is over budget.

The command line is driven in a throwaway repo with one branch. Nothing here
reaches the network.
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

KIT = Path(__file__).resolve().parents[1]
SCRIPT = KIT / "opskit" / "pr_tests.py"
sys.path.insert(0, str(KIT / "opskit"))

import pr_tests  # noqa: E402

PROJECT_MD = "# P\n\n## Facts\n\n```yaml\ndefault_branch: main\n{extra}```\n"

DIFF = """diff --git a/tests/test_fees.py b/tests/test_fees.py
--- a/tests/test_fees.py
+++ b/tests/test_fees.py
@@ -1,0 +2,3 @@
+def test_grace_days():
+    assert late_fee(0) == 0
+def test_rounding():
-def test_old_name():
+def test_new_name():
-def test_duplicate_of_rounding():
- def helper():
diff --git a/docs/plans/fees.md b/docs/plans/fees.md
--- a/docs/plans/fees.md
+++ b/docs/plans/fees.md
@@ -0,0 +1,2 @@
+The one test that will fail without this change:
+def test_quoted_in_a_plan():
diff --git a/tests/test_gone.py b/tests/test_gone.py
--- a/tests/test_gone.py
+++ /dev/null
@@ -1 +0,0 @@
-def test_in_a_deleted_file():
"""


class Counting(unittest.TestCase):
    """The default pattern, and the arithmetic on a diff."""

    def test_the_default_pattern_knows_the_usual_spellings(self):
        pattern = pr_tests.compile_pattern()
        counted = (
            "def test_late_fee(self):", "    async def test_sync():", "def testRounding(self):",
            "it('rounds up', () => {", '  test("renews a loan", async () => {', "it.each(table)('adds %i', (a) => {",
            "func TestLateFee(t *testing.T) {", "#[test]", "    #[tokio::test]", "@Test", "  @ParameterizedTest",
            "it 'renews a loan' do", "test.only('renews a loan', async () => {",
            "    public function testLateFee(): void", "    [Fact]",
        )
        not_counted = (
            "def tests_for(module):", "def helper():", "describe('fees', () => {", "item('drill')",
            "testing(the_water)", "func TestdataPath() string", "func TestMain(m *testing.M) {",
            "# def test_old():", "iterate(rows)", "class TestFees(unittest.TestCase):",
            "test.describe('fees', () => {", "test.beforeEach(async ({ page }) => {", "test.use({ locale: 'en' })",
            "function testHelper() {",
        )
        for line in counted:
            with self.subTest(counted=line):
                self.assertTrue(pattern.match(line))
        for line in not_counted:
            with self.subTest(not_counted=line):
                self.assertFalse(pattern.match(line))

    def test_a_diff_is_counted_by_side_outside_the_docs_and_judged_net(self):
        pattern = pr_tests.compile_pattern()
        self.assertEqual(pr_tests.count_tests(DIFF, pattern, ["docs/**"]), (3, 3))
        self.assertEqual(pr_tests.count_tests(DIFF, pattern), (4, 3))      # no docs globs: the plan's line counts
        self.assertFalse(pr_tests.over_budget(12, 2, 10))                  # removals count in the PR's favour
        self.assertTrue(pr_tests.over_budget(11, 0, 10))
        with self.assertRaises(pr_tests.PrTestsError):
            pr_tests.compile_pattern("(")

    def test_the_budget_is_a_whole_number_or_an_error_never_a_quiet_default(self):
        facts = pr_tests.project_mod.Facts
        self.assertEqual(pr_tests.budget(facts({})), 10)
        self.assertEqual(pr_tests.budget(facts({"test_budget": "none"})), 10)
        self.assertEqual(pr_tests.budget(facts({"test_budget": "4"})), 4)
        for typo in ("ten", "-3", "4.5"):
            with self.subTest(typo), self.assertRaises(pr_tests.PrTestsError):
                pr_tests.budget(facts({"test_budget": typo}))


class CommandLine(unittest.TestCase):
    """The script run on a branch of a throwaway repo."""

    def run_in(self, repo: Path, *cmd: str) -> subprocess.CompletedProcess:
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", GIT_AUTHOR_NAME="Owner",
                   GIT_AUTHOR_EMAIL="owner@example.invalid", GIT_COMMITTER_NAME="Owner",
                   GIT_COMMITTER_EMAIL="owner@example.invalid")
        return subprocess.run(list(cmd), cwd=repo, env=env, capture_output=True, text=True, check=False)

    def test_a_branch_is_counted_against_the_default_branch_and_a_bad_pattern_stops(self):
        repo = Path(tempfile.mkdtemp(prefix="kit-test-")).resolve()
        self.run_in(repo, "git", "init", "-q", "-b", "main")
        (repo / "PROJECT.md").write_text(PROJECT_MD.format(extra=""), encoding="utf-8")
        (repo / "test_fees.py").write_text("def test_one():\n    pass\n", encoding="utf-8")
        self.run_in(repo, "git", "add", "PROJECT.md", "test_fees.py")
        self.run_in(repo, "git", "commit", "-q", "-m", "start")
        self.run_in(repo, "git", "switch", "-q", "-c", "more-tests")
        (repo / "test_fees.py").write_text("".join(f"def test_{n}():\n    pass\n" for n in ("a", "b", "c", "d")),
                                           encoding="utf-8")
        self.run_in(repo, "git", "add", "test_fees.py")
        self.run_in(repo, "git", "commit", "-q", "-m", "more")

        counted = self.run_in(repo, sys.executable, str(SCRIPT))
        self.assertEqual(counted.returncode, 0, counted.stdout + counted.stderr)
        self.assertIn(pr_tests.summary(4, 1), counted.stdout)

        (repo / "PROJECT.md").write_text(PROJECT_MD.format(extra="test_name_pattern: (\n"), encoding="utf-8")
        self.assertEqual(self.run_in(repo, sys.executable, str(SCRIPT)).returncode, 2)


if __name__ == "__main__":
    unittest.main()
