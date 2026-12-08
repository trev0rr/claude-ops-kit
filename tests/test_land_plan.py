"""Tests for .claude/skills/land/land_plan.py.

The pure functions are driven with a hand-built Boundaries and Facts. The
command-line paths are driven end to end with a fake `gh` put first on PATH,
inside a throwaway repo that holds a PROJECT.md and a boundaries.yaml. Nothing
here reaches the network or a real GitHub repo.
"""
from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

KIT = Path(__file__).resolve().parents[1]
SCRIPT = KIT / ".claude" / "skills" / "land" / "land_plan.py"


def _load():
    """Import the helper from its path under .claude/, which is not a package."""
    spec = importlib.util.spec_from_file_location("land_plan", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules["land_plan"] = module
    spec.loader.exec_module(module)
    return module


lp = _load()

TIERS = {
    "frozen": {"data/fee_table.csv": "The fee table the treasurer signed off."},
    "human_applies": {".env": "Live secrets.", ".env.*": "Variants of the secrets file."},
    "trust": {"app/auth.py": "Decides who is signed in.", ".github/**": "CI decides what merges."},
    "approval": {"app/wiring.py": "Mounts every route."},
}
BOUNDS = lp.boundaries.Boundaries(tiers=TIERS, flag_in_plan={})
FACTS = lp.project.Facts({
    "owner": "Mira", "ci_check_name": "tests", "ci_workflow": "ci",
    "release_file": "docs/releases.json", "switch_registry": "app/switches.py",
})
CFG = lp.settings_from(BOUNDS, FACTS)

GREEN = [{"name": "tests", "status": "COMPLETED", "conclusion": "SUCCESS", "startedAt": "2030-01-01T00:00:00Z"}]
RED = [{"name": "tests", "status": "COMPLETED", "conclusion": "FAILURE", "startedAt": "2030-01-01T00:00:00Z"}]
RUNNING = [{"name": "tests", "status": "IN_PROGRESS", "conclusion": "", "startedAt": "2030-01-01T00:00:00Z"}]
REVIEW_BODY = "## Protected file review\n\n`{path}`\n\n```diff\n+x = 1\n```\n\nVERDICT: PASS (round 1)\n"


def raw_pr(number: int = 12, paths: tuple[str, ...] = ("app/pages.py",), **over) -> dict:
    """One PR as `gh pr view --json` would hand it back."""
    data = {
        "number": number, "title": f"Change {number}", "state": "OPEN",
        "url": f"https://example.invalid/pull/{number}", "baseRefName": "main",
        "headRefOid": f"{number:040x}", "mergeStateStatus": "CLEAN", "mergeable": "MERGEABLE",
        "statusCheckRollup": GREEN, "files": [{"path": p} for p in paths],
        "changedFiles": len(paths), "body": "", "labels": [],
    }
    data.update(over)
    return data


def pr(number: int = 12, paths: tuple[str, ...] = ("app/pages.py",), strict: bool | None = False,
       behind: int | None = 0, tests: tuple[int, int] | str | None = (0, 0), **over) -> dict:
    """An annotated PR with its land plan, as main() builds it."""
    data = lp.annotate_pr(raw_pr(number, paths, **over), CFG)
    data["behind"] = behind
    data["tests"] = tests
    data["land"] = lp.landing_plan(data, strict, CFG)
    return data


class PureHelpers(unittest.TestCase):
    """Tier sort, docs-only, the secrets file and the PR body readers."""

    def test_tier_and_docs_only_by_file_list(self):
        cases = [
            (("app/pages.py",), "tier1", False),
            (("app/wiring.py", "app/pages.py"), "tier1", False),
            (("app/auth.py",), "tier2", False),
            ((".github/workflows/ci.yml", "docs/notes.md"), "tier2", False),
            ((".env",), "tier2", False),
            (("data/fee_table.csv", "app/auth.py"), "frozen", False),
            (("docs/plan.md", "README.md"), "tier1", True),
            (("docs/plan.md", "app/pages.py"), "tier1", False),
            ((), "tier1", False),
        ]
        for paths, tier, docs_only in cases:
            with self.subTest(paths=paths):
                data = lp.annotate_pr(raw_pr(paths=paths), CFG)
                self.assertEqual(data["tier"], tier)
                self.assertEqual(data["docs_only"], docs_only)

    def test_annotate_flags_truncation_hold_and_release_entry(self):
        cut = lp.annotate_pr(raw_pr(changedFiles=140), CFG)
        held = lp.annotate_pr(raw_pr(labels=[{"name": "chore"}, {"name": "hold"}]), CFG)
        entry = lp.annotate_pr(raw_pr(paths=("docs/releases.json",)), CFG)
        self.assertTrue(cut["truncated"])
        self.assertTrue(held["held"])
        self.assertFalse(cut["held"])
        self.assertTrue(entry["release_entry"] and entry["docs_only"])

    def test_secrets_file_is_matched_by_file_name(self):
        for path, expected in [(".env", True), ("deploy/.env.local", True), ("env.py", False),
                               ("docs/.envrc", False)]:
            with self.subTest(path=path):
                self.assertEqual(lp.is_secrets_file(path, ".env"), expected)
        self.assertFalse(lp.is_secrets_file(".env", ""))

    def test_review_gap(self):
        fenced = ("## Protected file review\n\n`app/auth.py`\n\n```diff\n# a comment line in the diff\n"
                  "## not a heading\n+x = 1\n```\n\nVERDICT: PASS\n\n## Noticed, not fixed\n- nothing\n")
        cases = [
            ("no protected file", ("app/pages.py",), "", None),
            ("no section", ("app/wiring.py",), "## Release note\nA line.\n", "no \"Protected file review\" section"),
            ("file not shown", ("app/auth.py", "app/wiring.py"), REVIEW_BODY.format(path="app/auth.py"),
             "does not show app/wiring.py"),
            ("no PASS", ("app/auth.py",), REVIEW_BODY.format(path="app/auth.py").replace("PASS", "FAIL"),
             "no PASS verdict"),
            ("complete", ("app/auth.py",), REVIEW_BODY.format(path="app/auth.py"), None),
            ("verdict after a fenced diff with # lines", ("app/auth.py",), fenced, None),
            ("human-applies owes no blind pass", (".env",), "", None),
        ]
        for name, paths, body, expected in cases:
            with self.subTest(name):
                gap = lp.review_gap(list(paths), body, BOUNDS)
                if expected is None:
                    self.assertIsNone(gap)
                else:
                    self.assertIn(expected, gap)

    def test_a_longer_fence_holds_shorter_ones_and_blind_review_is_read(self):
        nested = ("## Protected file review\n\n`app/auth.py`\n\n````diff\n+```\n+## not a heading\n+```\n````\n\n"
                  "VERDICT: PASS\n\n## Blind review\nVERDICT: PASS (round 1)\n")
        self.assertIsNone(lp.review_gap(["app/auth.py"], nested, BOUNDS))
        cases = {
            nested: "PASS",
            "## Release note\nA line.\n": 'FLAG: no "Blind review" section',
            "## Blind review\nVERDICT: FAIL (round 2)\n": "FLAG: no PASS verdict",
            "## Blind review\nVERDICT: PASS, from a subagent, not blind\n": "FLAG: the review was not blind",
        }
        for body, expected in cases.items():
            with self.subTest(expected):
                self.assertEqual(lp.blind_review_cell(body), expected)

    def test_tests_cell_shows_the_count_and_flags_an_unexplained_excess(self):
        why = f"## {lp.TESTS_SECTION}\nEach of the twelve fee bands has its own rounding rule.\n"
        team_template = "## Tests run\n- [x] unit\n"
        count = lp.pr_tests.summary(12, 0)
        cases = [
            ("under the budget", pr(tests=(3, 1)), False, lp.pr_tests.summary(3, 1)),
            ("over, with no reason", pr(tests=(12, 0)), True, count),
            ("over, and a team's own Tests heading is not the reason", pr(tests=(12, 0), body=team_template),
             True, count),
            ("over, with the reason in the body", pr(tests=(12, 0), body=why), False, count),
            ("a count that could not be made says why", pr(tests="gh would not print the diff"), False,
             "gh would not print the diff"),
            ("docs only", pr(paths=("docs/plan.md",), tests=None), False, "n/a"),
        ]
        for name, data, flagged, holds in cases:
            with self.subTest(name):
                cell = lp.tests_cell(data, CFG)
                self.assertIs(cell.startswith("FLAG"), flagged)
                self.assertIn(holds, cell)
        typo = lp.settings_from(BOUNDS, lp.project.Facts({"ci_check_name": "tests", "test_budget": "ten"}))
        self.assertTrue(lp.tests_cell(pr(tests=(12, 0)), typo).startswith("?"))     # unknown, never a quiet 10

    def test_body_readers(self):
        body = ("## NEEDS-ME taken\n- Kept the old column order\n- Capped the list at 50\n\n"
                "## Release note\nMembers can now renew a loan.\n\n## Go live\nSteps are in #31.\n")
        self.assertEqual(lp.needs_me_taken(body), ["Kept the old column order", "Capped the list at 50"])
        self.assertEqual(lp.go_live_issue(body), "#31")
        self.assertEqual(lp.needs_me_taken("## Release note\nx\n"), [])
        self.assertIsNone(lp.go_live_issue("## Release note\nSee #9.\n"))

    def test_human_applies_flag_names_the_file(self):
        flags = lp.human_applies_flags([pr(18, (".env", "app/auth.py")), pr(19)], BOUNDS)
        self.assertEqual(len(flags), 1)
        self.assertTrue(flags[0].startswith("#18 carries a human-applies file (.env)"))


class LandingPlan(unittest.TestCase):
    """The `land` cell, decided from one PR's fresh state."""

    def test_each_cell(self):
        cases = [
            ("conflict", dict(mergeable="CONFLICTING"), False, 0, "skip"),
            ("dirty", dict(mergeStateStatus="DIRTY"), False, 0, "skip"),
            ("red check", dict(statusCheckRollup=RED), False, 0, "skip"),
            ("a reviewer asked for changes", dict(reviewDecision="CHANGES_REQUESTED"), False, 0, "skip"),
            ("a required review is still owed", dict(reviewDecision="REVIEW_REQUIRED"), False, 0, "skip"),
            ("reviewed and approved", dict(reviewDecision="APPROVED"), False, 0, "merge"),
            ("rule on and behind", {}, True, 2, "update"),
            ("rule unreadable and GitHub says behind", dict(mergeStateStatus="BEHIND"), None, None, "update"),
            ("stale green", {}, False, 21, "update"),
            ("behind but within the limit", {}, False, 20, "merge"),
            ("check running", dict(statusCheckRollup=RUNNING), False, 0, "wait"),
            ("no check yet", dict(statusCheckRollup=[]), False, 0, "wait"),
            ("merge state unknown", dict(mergeStateStatus="UNKNOWN"), False, 0, "wait"),
            ("green and current", {}, True, 0, "merge"),
        ]
        for name, over, strict, behind, action in cases:
            with self.subTest(name):
                got = pr(strict=strict, behind=behind, **over)["land"]
                self.assertEqual(got[0], action)
                self.assertTrue(got[1].startswith({"skip": "no:", "update": "update-branch first",
                                                   "wait": "wait", "merge": "merge"}[action]))

    def test_only_the_required_check_counts(self):
        other_red = GREEN + [{"name": "lint", "status": "COMPLETED", "conclusion": "FAILURE"}]
        self.assertEqual(lp.check_state(other_red, "tests"), "green")
        self.assertEqual(lp.check_state(other_red, "lint"), "red")
        self.assertEqual(lp.check_state(None, "tests"), "missing")

    def test_strict_flag_is_read_from_the_rules(self):
        rules = [{"type": "pull_request"},
                 {"type": "required_status_checks", "parameters": {"strict_required_status_checks_policy": True}}]
        self.assertIs(lp.strict_from_rules(rules), True)
        self.assertIsNone(lp.strict_from_rules([{"type": "pull_request"}]))
        self.assertIsNone(lp.strict_from_rules({"message": "Not Found"}))


class BatchVerdict(unittest.TestCase):
    """What refuses a batch, and what is only left out of it."""

    def test_refusal_reasons(self):
        reviewed = REVIEW_BODY.format(path="app/auth.py")
        cases = [
            ("listed twice", [pr(12), pr(12)], [12, 12], "#12 listed 2 times"),
            ("not open", [pr(12, state="MERGED")], [12], "#12 is MERGED, not OPEN"),
            ("stacked", [pr(12, baseRefName="feature/base")], [12], "not main (stacked"),
            ("file list cut short", [pr(12, changedFiles=140)], [12], "file list truncated"),
            ("frozen", [pr(12, ("data/fee_table.csv",))], [12], "edits a FROZEN file (data/fee_table.csv)"),
            ("tier 2 in a batch", [pr(12), pr(15, ("app/auth.py",), body=reviewed)], [12, 15],
             "#15 is Tier 2 (app/auth.py) — land it alone: /land 15"),
            ("on hold", [pr(12, labels=[{"name": "hold"}])], [12], "#12 is on hold (label hold)"),
            ("no blind pass", [pr(12, ("app/wiring.py",))], [12], "Protected file review"),
            ("nothing can land", [pr(12, statusCheckRollup=RED)], [12], "nothing can land: #12"),
        ]
        for name, prs, numbers, expected in cases:
            with self.subTest(name):
                ok, reasons = lp.batch_verdict(prs, numbers, CFG)
                self.assertFalse(ok)
                self.assertTrue(any(expected in reason for reason in reasons), reasons)

    def test_what_is_allowed(self):
        reviewed = REVIEW_BODY.format(path="app/auth.py")
        wired = REVIEW_BODY.format(path="app/wiring.py")
        cases = [
            ("two tier 1 PRs", [pr(12), pr(14)], [12, 14]),
            ("tier 2 alone", [pr(15, ("app/auth.py",), body=reviewed)], [15]),
            ("approval-tier wiring in a batch", [pr(12), pr(16, ("app/wiring.py",), body=wired)], [12, 16]),
            ("one stuck PR beside one that can land", [pr(12), pr(14, statusCheckRollup=RED)], [12, 14]),
        ]
        for name, prs, numbers in cases:
            with self.subTest(name):
                ok, reasons = lp.batch_verdict(prs, numbers, CFG)
                self.assertTrue(ok, reasons)
        self.assertEqual(lp.not_landing([pr(12), pr(14, statusCheckRollup=RED)]), ["#14 (tests red)"])


class MainCi(unittest.TestCase):
    """The default branch's CI, judged across the pushes of one landing."""

    def test_verdict(self):
        def done(sha, conclusion):
            return {"headSha": sha, "status": "completed", "conclusion": conclusion,
                    "databaseId": 500 + len(sha), "url": f"https://example.invalid/runs/{sha[:4]}",
                    "createdAt": "2030-01-02T00:00:00Z"}

        a, b, c = "a" * 40, "b" * 40, "c" * 40
        pushes = [("#12", a), ("#14", b), ("#15", c)]
        cases = [
            ("all green", {a: done(a, "success"), b: done(b, "success"), c: done(c, "success")}, 0, "green for"),
            ("first red is named", {a: done(a, "success"), b: done(b, "failure"), c: done(c, "success")}, 2,
             "first red push: #14"),
            ("red wins over running", {a: done(a, "failure"), b: {"headSha": b, "status": "in_progress"}}, 2,
             "RED"),
            ("a push with no run yet", {a: done(a, "success"), b: done(b, "success")}, 3, "no run yet"),
        ]
        for name, runs, code, expected in cases:
            with self.subTest(name):
                got, lines = lp.main_ci_verdict(pushes, runs)
                self.assertEqual(got, code)
                self.assertIn(expected, "\n".join(lines))
        self.assertEqual(lp.main_ci_verdict([], {})[0], 0)

    def test_newest_run_for_a_commit_wins(self):
        old = {"headSha": "a" * 40, "status": "completed", "conclusion": "failure", "createdAt": "2030-01-01T00:00:00Z"}
        new = {"headSha": "a" * 40, "status": "completed", "conclusion": "success", "createdAt": "2030-01-03T00:00:00Z"}
        self.assertEqual(lp.run_state(lp.latest_runs([new, old])["a" * 40]), "green")


class Waiting(unittest.TestCase):
    """ "Waiting on you": go-live issues, old PRs and held PRs."""

    NOW = datetime(2030, 3, 10, tzinfo=timezone.utc)

    def test_lines(self):
        issues = [{"number": 31, "title": "Go live: loan renewals",
                   "body": "- [x] 1. Release\n- [ ] 2. Dry run\n* [ ] 3. Switch on\n"}]
        old = {"number": 12, "title": "Renew a loan", "createdAt": "2030-03-01T00:00:00Z",
               "mergeStateStatus": "CLEAN", "files": [{"path": "app/auth.py"}], "changedFiles": 1, "labels": []}
        young = dict(old, number=14, createdAt="2030-03-09T00:00:00Z", files=[{"path": "app/pages.py"}])
        young_held = dict(young, number=15, labels=[{"name": "hold"}])
        cut = dict(old, number=16, changedFiles=300)
        lines = lp.waiting_lines(issues, [young, old, young_held, cut], self.NOW, CFG)
        text = "\n".join(lines)
        self.assertEqual(lines[0], "Waiting on you")
        self.assertIn("go live #31", text)
        self.assertIn("(2 of 3 steps open)", text)
        self.assertIn("PR #12: 9 days old, Tier 2", text)
        self.assertNotIn("PR #14", text)
        self.assertIn("on hold", next(line for line in lines if "PR #15" in line))
        self.assertIn("Tier ?", next(line for line in lines if "PR #16" in line))

    def test_nothing_waiting_is_one_line(self):
        self.assertEqual(lp.waiting_lines([], [], self.NOW, CFG), ["Waiting on you: nothing"])


FAKE_GH = '''#!{python}
"""A stand-in for the gh CLI: answers from one JSON file, never touches the network."""
import json
import os
import sys

with open(os.environ["FAKE_GH_DATA"], encoding="utf-8") as handle:
    data = json.load(handle)
args = sys.argv[1:]


def answer(value):
    print(value if isinstance(value, str) else json.dumps(value))
    sys.exit(0)


if data.get("down"):
    sys.stderr.write("fake gh: could not reach the host\\n")
    sys.exit(1)
if args[:2] == ["pr", "view"] and args[2] in data["prs"]:
    answer(data["prs"][args[2]])
if args[:2] == ["pr", "diff"]:
    answer(data.get("diffs", {}).get(args[2], ""))
if args[:2] == ["pr", "list"]:
    answer(data["open_prs"])
if args[:2] == ["issue", "list"]:
    answer(data["issues"])
if args[:2] == ["run", "list"]:
    answer(data["runs"])
if args[:1] == ["api"]:
    if "/compare/" in args[1]:
        answer(str(data["behind"]))
    if "/rules/branches/" in args[1]:
        answer(data["rules"])
    if "/commits/" in args[1]:
        answer(data["tip"])
sys.stderr.write("fake gh: no canned answer for " + " ".join(args) + "\\n")
sys.exit(1)
'''

PROJECT_MD = """# Tool Library

A booking app for a community tool library.

## Facts

```yaml
project_name: Tool Library
owner: Mira
default_branch: main
ci_check_name: tests
ci_workflow: ci
release_file: docs/releases.json
```
"""


class CommandLine(unittest.TestCase):
    """The script run as a subprocess, with a fake gh and a throwaway repo."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        base = Path(cls.tmp.name)
        cls.repo = base / "repo"
        cls.repo.mkdir()
        cls.git("init", "-q", "-b", "main", str(cls.repo), cwd=base)
        (cls.repo / "PROJECT.md").write_text(PROJECT_MD, encoding="utf-8")
        (cls.repo / "boundaries.yaml").write_text(lp.boundaries.dump(TIERS), encoding="utf-8")
        # A local bare repo stands in for the host, with one PR head at refs/pull/15/head.
        origin = base / "origin.git"
        cls.git("init", "-q", "--bare", "-b", "main", str(origin), cwd=base)
        (cls.repo / "app").mkdir()
        (cls.repo / "app" / "auth.py").write_text("def signed_in():\n    return False\n", encoding="utf-8")
        cls.git("remote", "add", "origin", str(origin))
        cls.git("add", "PROJECT.md", "boundaries.yaml", "app/auth.py")
        cls.git("commit", "-q", "-m", "start")
        cls.git("push", "-q", "origin", "main")
        cls.git("switch", "-q", "-c", "change")
        (cls.repo / "app" / "auth.py").write_text("def signed_in():\n    return True\n", encoding="utf-8")
        cls.git("add", "app/auth.py")
        cls.git("commit", "-q", "-m", "change")
        cls.git("push", "-q", "origin", "change:refs/pull/15/head")
        cls.git("switch", "-q", "main")
        cls.bin = base / "bin"
        cls.bin.mkdir()
        fake = cls.bin / "gh"
        fake.write_text(FAKE_GH.replace("{python}", sys.executable), encoding="utf-8")
        fake.chmod(0o755)
        cls.data = base / "gh.json"

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    @staticmethod
    def _clean_env() -> dict:
        """The environment without GIT_* variables, so a hook's settings cannot redirect git."""
        return {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}

    @classmethod
    def git(cls, *args: str, cwd: Path | None = None) -> None:
        """One git command for the fixture, with its own identity and no hooks or signing."""
        subprocess.run(["git", "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                        "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null", *args],
                       cwd=cwd or cls.repo, env=cls._clean_env(), check=True, capture_output=True)

    def canned(self, **over) -> dict:
        """One GitHub state: three open PRs, green CI on the default branch, the rule off."""
        tip = "d" * 40
        reviewed = REVIEW_BODY.format(path="app/auth.py")
        state = {
            "prs": {
                "12": raw_pr(12, body="## NEEDS-ME taken\n- Kept the old column order\n"),
                "14": raw_pr(14, ("docs/guide.md",)),
                "15": raw_pr(15, ("app/auth.py",), body=reviewed),
                "20": {"number": 20, "state": "MERGED", "mergeCommit": {"oid": tip}},
            },
            "open_prs": [dict(raw_pr(12), createdAt="2020-01-01T00:00:00Z")],
            "issues": [{"number": 31, "title": "Go live: loan renewals", "body": "- [ ] 1. Release\n"}],
            "runs": [{"databaseId": 501, "headSha": tip, "status": "completed", "conclusion": "success",
                      "url": "https://example.invalid/runs/501", "createdAt": "2030-01-02T00:00:00Z"}],
            "rules": [{"type": "required_status_checks",
                       "parameters": {"strict_required_status_checks_policy": False}}],
            "tip": tip,
            "behind": 0,
        }
        state.update(over)
        return state

    def land_plan(self, *args: str, **over) -> subprocess.CompletedProcess:
        """Run the script in the throwaway repo against one canned GitHub state."""
        self.data.write_text(json.dumps(self.canned(**over)), encoding="utf-8")
        env = self._clean_env()
        env["PATH"] = str(self.bin) + os.pathsep + env.get("PATH", "")
        env["FAKE_GH_DATA"] = str(self.data)
        return subprocess.run([sys.executable, str(SCRIPT), *args], cwd=self.repo, env=env,
                              capture_output=True, text=True, check=False)

    def test_dry_run_verdicts(self):
        red = [dict(self.canned()["runs"][0], conclusion="failure")]
        cases = [
            ("a tier 1 batch", ("--dry-run", "12", "14"), {}, 0, ["VERDICT: OK", "| #12 |", "| #14 |",
                                                                   "Kept the old column order"]),
            ("tier 2 alone", ("--dry-run", "15"), {}, 0, ["VERDICT: OK", "app/auth.py [trust]", "Mira reads"]),
            ("tier 2 in a batch", ("--dry-run", "12", "15"), {}, 2, ["VERDICT: REFUSE", "land it alone: /land 15"]),
            ("a red default branch is said, not refused", ("--dry-run", "12"), {"runs": red}, 0,
             ["Main CI before this batch: RED", "VERDICT: OK"]),
            ("a stale PR is updated first", ("--dry-run", "12"), {"behind": 33}, 0, ["update-branch first"]),
            ("the test count in the table is read from the PR's diff", ("--dry-run", "12"),
             {"diffs": {"12": "+def test_band():\n" * 2}}, 0, ["| " + lp.pr_tests.summary(2, 0) + " |"]),
        ]
        for name, args, over, code, expected in cases:
            with self.subTest(name):
                done = self.land_plan(*args, **over)
                self.assertEqual(done.returncode, code, done.stdout + done.stderr)
                for piece in expected:
                    self.assertIn(piece, done.stdout)

    def test_waiting_always_exits_zero(self):
        done = self.land_plan("--waiting")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stdout.splitlines()[0], "Waiting on you")
        self.assertIn("go live #31", done.stdout)
        self.assertIn("PR #12", done.stdout)
        failed = self.land_plan("--waiting", down=True)
        self.assertEqual(failed.returncode, 0)
        self.assertIn("could not read", failed.stdout)

    def test_preflight_prints_the_diffs_the_owner_reads(self):
        reviewed = REVIEW_BODY.format(path="app/auth.py")
        prs = dict(self.canned()["prs"], **{"15": raw_pr(15, (".env", "app/auth.py"), body=reviewed)})
        done = self.land_plan("15", prs=prs)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("=== #15 protected diff: app/auth.py [trust] ===", done.stdout)
        self.assertIn("+    return True", done.stdout)
        self.assertIn(".env — secrets file, diff withheld", done.stdout)
        self.assertIn("FLAG: #15 carries a human-applies file (.env)", done.stdout)
        self.assertNotIn("protected diff: .env", done.stdout)

    def test_main_ci_exit_codes(self):
        running = [dict(self.canned()["runs"][0], status="in_progress", conclusion=None)]
        red = [dict(self.canned()["runs"][0], conclusion="failure")]
        cases = [
            ("green tip", ("--main-ci",), {}, 0),
            ("green for a merged PR", ("--main-ci", "20"), {}, 0),
            ("red", ("--main-ci", "20"), {"runs": red}, 2),
            ("still running", ("--main-ci",), {"runs": running}, 3),
        ]
        for name, args, over, code in cases:
            with self.subTest(name):
                done = self.land_plan(*args, **over)
                self.assertEqual(done.returncode, code, done.stdout + done.stderr)
                self.assertTrue(done.stdout.startswith("Main CI:"))

    def test_errors_exit_one(self):
        cases = [
            ("no arguments", ()),
            ("an unknown PR", ("--dry-run", "999")),
            ("numbers with --waiting", ("--waiting", "12")),
        ]
        for name, args in cases:
            with self.subTest(name):
                done = self.land_plan(*args)
                self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
                self.assertIn("land_plan:", done.stderr)


if __name__ == "__main__":
    unittest.main()
