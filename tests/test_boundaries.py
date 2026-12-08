"""Tests for the two contract readers and the generated checks' pure parts.

opskit/boundaries.py, opskit/project.py, and the matcher and secret scan inside
the checks that opskit/gen_boundaries.py renders. Nothing here touches git.
"""
from __future__ import annotations

import contextlib
import importlib.util
import io
import os
import shlex
import sys
import tempfile
import time
import unittest
from pathlib import Path

KIT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(KIT / "opskit"))

import boundaries  # noqa: E402
import gen_boundaries  # noqa: E402
import project  # noqa: E402

TEXT = """# a comment
version: 1

frozen:
  data/answer_key.csv: The answer key. A changed row moves every score.
human_applies:
  .env: Live secrets.
trust:
  ".github/**": CI decides what merges.
  app/auth.py: Decides who is signed in.
approval:
  app/wiring.py: Mounts every route.
  "app/**": A wide rule, weaker than the ones above.
flag_in_plan:
  Fee sums: The rounding was agreed with the bookkeeper.
"""

MATCH_TABLE = (
    ("app/auth.py", "app/auth.py", True),
    ("app/auth.py", "app/auth.pyc", False),
    ("app/*.py", "app/auth.py", True),
    ("app/*.py", "app/sub/auth.py", False),
    ("app/**", "app/sub/deep/auth.py", True),
    ("app/", "app/sub/auth.py", True),
    ("**/*.md", "README.md", True),
    ("**/*.md", "docs/guide/intro.md", True),
    ("**/.env", ".env", True),
    ("**/.env", "deploy/.env", True),
    ("docs/**", "docs", False),
    ("file?.txt", "file1.txt", True),
    ("file?.txt", "file12.txt", False),
    ("a.b", "aXb", False),
)


def rendered_checks(config_over: dict | None = None):
    """Import a freshly rendered copy of the checks, the way a project would run it."""
    bounds = boundaries.parse(TEXT)
    facts = project.Facts({"secret_names": "GATEWAY_API_KEY", "test_file_pattern": "tests/test_{stem}.py",
                           "targeted_test_command": "python3 -m unittest"})
    config = gen_boundaries.hook_config(bounds, facts, TEXT)
    config.update(config_over or {})
    folder = Path(tempfile.mkdtemp())
    path = folder / "rendered_checks.py"
    path.write_text(gen_boundaries.render_checks(config), encoding="utf-8")
    spec = importlib.util.spec_from_file_location("rendered_checks", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Parse(unittest.TestCase):
    """boundaries.yaml: what is read, and what is refused with a line number."""

    def test_reads_every_tier_and_the_plan_flags(self):
        bounds = boundaries.parse(TEXT)
        self.assertEqual(set(bounds.tiers), set(boundaries.TIERS))
        self.assertEqual(bounds.tiers["trust"][".github/**"], "CI decides what merges.")
        self.assertEqual(list(bounds.flag_in_plan), ["Fee sums"])

    def test_refusals_name_the_line(self):
        cases = {
            "no reason": ("version: 1\nfrozen:\n  data/x.csv:\n", "line 3"),
            "unknown key": ("version: 1\nlocked:\n", "line 2"),
            "tab indent": ("version: 1\nfrozen:\n\tdata/x.csv: why\n", "line 3"),
            "listed twice": ("frozen:\n  a: one\n  a: two\n", "line 3"),
            "entry before a tier": ("  a: one\n", "line 1"),
            "another version": ("version: 2\n", "line 1"),
            "value on a tier key": ("frozen: nope\n", "line 1"),
        }
        for name, (text, where) in cases.items():
            with self.subTest(name):
                with self.assertRaises(boundaries.BoundariesError) as caught:
                    boundaries.parse(text)
                self.assertIn(where, str(caught.exception))

    def test_dump_round_trips_awkward_reasons(self):
        tiers = {tier: {} for tier in boundaries.TIERS}
        tiers["frozen"] = {"data/a.csv": "`quoted()` first", "*.lock": "holds: a colon", "b c.txt": "plain"}
        flags = {"A region": "- starts with a dash"}
        again = boundaries.parse(boundaries.dump(tiers, flags, "# header"))
        self.assertEqual(again.tiers["frozen"], tiers["frozen"])
        self.assertEqual(again.flag_in_plan, flags)


class Tiers(unittest.TestCase):
    """What a path's tier means for the commit and for landing."""

    def setUp(self):
        self.bounds = boundaries.parse(TEXT)

    def test_patterns(self):
        for pattern, path, expected in MATCH_TABLE:
            with self.subTest(pattern=pattern, path=path):
                self.assertIs(boundaries.matches(pattern, path), expected)

    def test_the_stronger_tier_wins(self):
        self.assertEqual(self.bounds.tier_of("app/auth.py"), "trust")       # also under approval's app/**
        self.assertEqual(self.bounds.tier_of("app/pages.py"), "approval")
        self.assertIsNone(self.bounds.tier_of("README.md"))

    def test_blocked_at_commit_is_frozen_human_applies_and_approval(self):
        rows = self.bounds.blocked(["data/answer_key.csv", ".env", "app/wiring.py", "app/auth.py", "README.md"])
        self.assertEqual([tier for _, tier, _ in rows], ["frozen", "human_applies", "approval"])

    def test_landing_tier(self):
        cases = {
            ("README.md",): "tier1",
            ("app/wiring.py", "README.md"): "tier1",          # approval-tier wiring lands in a batch
            ("app/auth.py",): "tier2",
            (".env",): "tier2",
            ("app/auth.py", "data/answer_key.csv"): "frozen",
            (): "tier1",
        }
        for paths, expected in cases.items():
            with self.subTest(paths=paths):
                self.assertEqual(self.bounds.landing_tier(list(paths)), expected)

    def test_who_gets_which_diff(self):
        paths = ["app/auth.py", "app/wiring.py", ".env", "README.md"]
        self.assertEqual(self.bounds.needs_blind_pass(paths), ["app/auth.py", "app/wiring.py"])
        self.assertEqual(self.bounds.owner_reads(paths), ["app/auth.py", ".env"])

    def test_manifests_are_known_by_name_in_any_folder_and_lockfiles_are_not(self):
        paths = ["requirements.txt", "api/requirements-dev.txt", "api/requirements/base.txt", "web/package.json",
                 "web/package-lock.json", "go.mod", "docs/requirements.md", "app/setup_helpers.py",
                 "tests/fixtures/demo/package.json", "vendor/lib/composer.json"]
        self.assertEqual(boundaries.dependency_manifests(paths),
                         ["requirements.txt", "api/requirements-dev.txt", "api/requirements/base.txt",
                          "web/package.json", "go.mod"])


class Facts(unittest.TestCase):
    """PROJECT.md's facts block."""

    DOC = "# P\n\n## Facts\n\ntext\n\n```yaml\n# note\nowner: Mira\nmerge_deploys: yes\ndocs_only_globs: none\n" \
          "secret_names: A_KEY, B_TOKEN\nstale_after_merges: twenty\n```\n\n## Next\n"

    def test_typed_readers_and_defaults(self):
        facts = project.parse_facts(self.DOC)
        self.assertEqual(facts.get("owner"), "Mira")
        self.assertTrue(facts.flag("merge_deploys"))
        self.assertEqual(facts.list("secret_names"), ["A_KEY", "B_TOKEN"])
        self.assertEqual(facts.list("docs_only_globs"), ["docs/**", "**/*.md"])   # `none` reads as the default
        self.assertEqual(facts.get("default_branch"), "main")
        self.assertEqual(facts.number("stale_after_merges", 20), 20)             # not a number: the fallback
        self.assertEqual(facts.get("live_sha_command"), "")

    def test_refusals(self):
        cases = {
            "no heading": "# P\n```yaml\nowner: x\n```\n",
            "no block": "## Facts\n\n## Next\n",
            "a line that is not key: value": "## Facts\n```yaml\njust words\n```\n",
        }
        for name, text in cases.items():
            with self.subTest(name):
                with self.assertRaises(project.ProjectError):
                    project.parse_facts(text)


class Protection(unittest.TestCase):
    """The doctor's reading of the code host's two ways of protecting a branch."""

    def test_verdict(self):
        import doctor  # opskit/doctor.py

        ruleset = [{"type": "pull_request"},
                   {"type": "required_status_checks",
                    "parameters": {"required_status_checks": [{"context": "tests"}]}}]
        classic = {"required_pull_request_reviews": {}, "required_status_checks": {"contexts": ["tests"]}}
        classic_new_shape = {"required_pull_request_reviews": {},
                             "required_status_checks": {"contexts": [], "checks": [{"context": "tests"}]}}
        cases = (
            ("a ruleset", ruleset, None, True),
            ("classic protection", [], classic, True),
            ("classic protection, the newer reply shape", None, classic_new_shape, True),
            ("a ruleset that requires another check", [ruleset[0], {"type": "required_status_checks",
             "parameters": {"required_status_checks": [{"context": "lint"}]}}], None, False),
            ("no PR rule", ruleset[1:], None, False),
            ("classic with no PR requirement", [], {**classic, "required_pull_request_reviews": None}, False),
            ("nothing at all", [], None, False),
        )
        for name, rules, old_style, expected in cases:
            with self.subTest(name):
                self.assertIs(doctor.protection_verdict(rules, old_style, "tests")[0], expected)


class RenderedChecks(unittest.TestCase):
    """The checks file the generator writes: its matcher and its secret scan."""

    @classmethod
    def setUpClass(cls):
        cls.checks = rendered_checks()

    def test_matcher_agrees_with_the_library(self):
        for pattern, path, _ in MATCH_TABLE:
            with self.subTest(pattern=pattern, path=path):
                self.assertIs(self.checks.matches(pattern, path), boundaries.matches(pattern, path))

    def test_blocked_hits_take_the_strongest_tier(self):
        hits = self.checks.blocked_hits(["app/wiring.py", "data/answer_key.csv", "app/auth.py"])
        self.assertEqual([(path, tier) for path, tier, _ in hits],
                         [("app/wiring.py", "approval"), ("data/answer_key.csv", "frozen"),
                          ("app/auth.py", "approval")])   # trust is not blocked; the wide approval rule is

    def test_secret_scan_lines(self):
        key = "sk-ant-" + "a1B2c3D4" * 4
        long_value = "q7Lk29xPzR4mN8vTb3Wd"
        blocked = {
            "a bare provider key": f'client = Client("{key}")',
            "a value on a named secret": 'GATEWAY_API_KEY = "hunter-two"',
            "a secret-looking value on a key-like name": f"export DEPLOY_TOKEN={long_value}",
            "a private key block": "-----BEGIN RSA PRIVATE KEY-----",
        }
        allowed = {
            "a placeholder": 'GATEWAY_API_KEY = "<your key here>"',
            "read from the environment": 'GATEWAY_API_KEY = os.environ["GATEWAY_API_KEY"]',
            "a number on a token-ish name": "MAX_TOKENS = 4096",
            "a spelled-out fake key": 'KEY = "sk-ant-fake-key-for-the-unit-tests-only"',
            "the opt-out mark": f'DEPLOY_TOKEN = "{long_value}"  # secret-scan: allow',
            "an empty value": "GATEWAY_API_KEY=",
            "ordinary code": "total = count_tokens(text)",
        }
        for name, line in blocked.items():
            with self.subTest(blocked=name):
                found = self.checks.line_findings(line)
                self.assertTrue(found)
                self.assertFalse(any(key in label or long_value in label or "hunter" in label for label in found))
        for name, line in allowed.items():
            with self.subTest(allowed=name):
                self.assertEqual(self.checks.line_findings(line), [])

    def test_findings_name_the_file_and_never_the_value(self):
        diff = "+++ b/app/conf.py\n@@ -0,0 +1 @@\n+GATEWAY_API_KEY = 'hunter-two'\n-GATEWAY_API_KEY = 'old-removed'\n"
        self.assertEqual(self.checks.secret_findings(diff), ["app/conf.py: a value assigned to GATEWAY_API_KEY"])

    def test_test_picking_follows_the_pattern(self):
        root = Path(tempfile.mkdtemp())
        (root / "tests").mkdir()
        (root / "app").mkdir()
        for rel in ("tests/test_fees.py", "app/fees.py", "app/other.py", "app/notes.txt"):
            (root / rel).write_text("", encoding="utf-8")
        picked = self.checks.pick_tests(["app/fees.py", "app/other.py", "app/notes.txt", "app/gone.py"], root)
        self.assertEqual(picked, ["tests/test_fees.py"])
        self.assertEqual(self.checks.plan(["docs/a.md", "README.md"], root), ("docs", []))
        self.assertEqual(self.checks.plan(["app/other.py"], root), ("none", []))

    def test_lint_is_skipped_for_docs_and_blocks_when_it_cannot_start(self):
        root = Path(tempfile.mkdtemp())
        failing = f'{shlex.quote(sys.executable)} -c "import sys; sys.exit(3)"'
        cases = (
            ("no command set", "", ["app/fees.py"], 0),
            ("docs only: the command never runs", failing, ["docs/a.md", "README.md"], 0),
            ("a command the shell could not find or run", "exit 127", ["app/fees.py"], 1),
            ("two tools joined with &&, and the second one fails", f'{shlex.quote(sys.executable)} -c "pass" && exit 3',
             ["app/fees.py"], 1),
        )
        for name, command, staged, expected in cases:
            with self.subTest(name), contextlib.redirect_stdout(io.StringIO()):
                checks = rendered_checks({"lint_command": command})
                self.assertEqual(checks.run_lint(staged, root), expected)

    def test_lint_past_its_time_is_stopped_with_the_tool_it_started(self):
        root = Path(tempfile.mkdtemp())
        checks = rendered_checks({"lint_command": "sleep 30 & echo $! > child.pid; wait", "hook_test_timeout_s": 1})
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(checks.run_lint(["app/fees.py"], root), 0)      # past the cap: CI decides
        child = int((root / "child.pid").read_text())
        for _ in range(50):
            try:
                os.kill(child, 0)
            except ProcessLookupError:
                return
            time.sleep(0.1)
        self.fail("the tool the lint command started is still running")


if __name__ == "__main__":
    unittest.main()
