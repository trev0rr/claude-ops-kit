"""Tests for .claude/skills/shipped/shipped.py.

The pure functions are tested directly. The end-to-end cases run the script
in a throwaway git repo (with a bare "origin" beside it, so origin/main
exists) and a fake `gh` first on PATH that answers from canned JSON and logs
every call. Nothing here reaches the network or a real `gh`.
"""
from __future__ import annotations

import datetime as dt
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

KIT = Path(__file__).resolve().parents[1]
SCRIPT = KIT / ".claude" / "skills" / "shipped" / "shipped.py"

_spec = importlib.util.spec_from_file_location("shipped", SCRIPT)
shipped = importlib.util.module_from_spec(_spec)
sys.modules["shipped"] = shipped
_bytecode = sys.dont_write_bytecode
sys.dont_write_bytecode = True  # leave no cache folder beside the script under test
try:
    _spec.loader.exec_module(shipped)
finally:
    sys.dont_write_bytecode = _bytecode

FAKE_GH = """#!{python}
import json, os, sys
args = sys.argv[1:]
with open(os.environ["FAKE_GH_LOG"], "a", encoding="utf-8") as log:
    log.write(" ".join(args[:2]) + "\\n")
if os.environ.get("FAKE_GH_FAIL") == "1":
    sys.stderr.write("gh: not logged in\\n")
    sys.exit(1)
with open(os.environ["FAKE_GH_DATA"], encoding="utf-8") as handle:
    data = json.load(handle)
def answer(value):
    print(json.dumps(value))
    sys.exit(0)
def one(table, key):
    record = data[table].get(key)
    if record is None:
        sys.stderr.write("not found\\n")
        sys.exit(1)
    answer(record)
if args[:2] == ["pr", "view"]:
    one("prs", args[2])
if args[:2] == ["pr", "list"]:
    answer(data["open"])
if args[:2] == ["issue", "list"]:
    answer(data["issues_open"])
if args[:2] == ["issue", "view"]:
    one("issues", args[2])
sys.stderr.write("unexpected gh call\\n")
sys.exit(2)
"""

READ_ONLY_CALLS = {"pr view", "pr list", "issue list", "issue view"}


class PureFunctions(unittest.TestCase):
    """Parsing, stage naming, the stakeholder lint and the next-action order."""

    def test_pr_number_reads_only_a_trailing_reference(self):
        cases = {
            "Late-fee report for the treasurer (#12)": 12,
            "Late-fee report for the treasurer (#12)  ": 12,
            "Mentions (#3) in the middle of the subject": None,
            "No reference at all": None,
        }
        for subject, expected in cases.items():
            with self.subTest(subject=subject):
                self.assertEqual(shipped.pr_number(subject), expected)

    def test_stage_of_names_each_case(self):
        waiting = shipped.Issue(number=7, title="Go live: reminders", state="OPEN", todo=2, done=1,
                                next_step="2. Switch on.")
        ticked = shipped.Issue(number=7, title="Go live: reminders", state="OPEN", todo=0, done=3)
        closed = shipped.Issue(number=7, title="Go live: reminders", state="CLOSED")
        unread = shipped.Issue(number=7, title="", state=shipped.UNREADABLE)

        stage, step = shipped.stage_of(False, None, None)
        self.assertEqual(stage, shipped.MERGED)
        self.assertNotEqual(step, "none")

        stage, step = shipped.stage_of(False, None, None, docs_only=True)
        self.assertTrue(stage.startswith(shipped.MERGED))
        self.assertEqual(step, "none")

        stage, step = shipped.stage_of(True, None, None)
        self.assertEqual(stage, f"{shipped.RELEASED}: nothing to switch on")
        self.assertEqual(step, "check it on production")

        stage, step = shipped.stage_of(True, 7, waiting)
        self.assertTrue(stage.startswith(f"{shipped.RELEASED}, waiting on go-live #7"))
        self.assertEqual(step, waiting.next_step)

        stage, step = shipped.stage_of(True, 7, ticked)
        self.assertTrue(stage.startswith(shipped.RELEASED))
        self.assertIn("#7", step)

        stage, step = shipped.stage_of(True, 7, closed)
        self.assertEqual(stage, f"{shipped.CHECKED} (go-live #7 closed)")
        self.assertEqual(step, "none")

        for issue in (None, unread):
            with self.subTest(issue=issue):
                stage, step = shipped.stage_of(True, 7, issue)
                self.assertTrue(stage.startswith(shipped.RELEASED))
                self.assertIn("#7", step)

    def test_later_stages_are_reached_only_through_a_closed_go_live_issue(self):
        waiting = shipped.Issue(number=7, title="", state="OPEN", todo=1, next_step="Switch on.")
        for args in ((False, None, None), (True, None, None), (True, 7, waiting), (True, 7, None)):
            with self.subTest(args=args):
                stage, _ = shipped.stage_of(*args)
                for later in (shipped.SWITCHED_ON, shipped.DATA_SYNCED, shipped.CHECKED):
                    self.assertFalse(stage.startswith(later))

    def test_lint_refuses_each_kind_and_passes_plain_words(self):
        words = ["ledger", "cron"]
        refused = {
            "internal word": "The ledger now balances every night.",
            "PR or issue number": "Members can renew a loan (see #41).",
            "commit hash": "Fixed in 3f2a9c1 for the desk view.",
            "file name": "The desk view reads booking.py for its list.",
            "switch or constant name": "Reminders are behind REMINDERS_ENABLED for now.",
        }
        for kind, line in refused.items():
            with self.subTest(kind=kind):
                found = shipped.lint(line, words)
                self.assertIsNotNone(found)
                self.assertEqual(found[0], kind)
        passes = [
            "Members can now renew a loan from their phone.",
            "The ledgers page loads faster.",          # an internal word matches whole words only
            "The fence was defaced, so the notice changed.",  # hex letters alone are a word, not a hash
            "The library passed 1234567 loans.",       # digits alone are a number, not a hash
        ]
        for line in passes:
            with self.subTest(line=line):
                self.assertIsNone(shipped.lint(line, words))

    def test_checklist_counts_and_finds_the_first_open_step(self):
        body = "\n".join([
            "Intro line.",
            "- [x] **1. Release.** MAIN CHECKOUT",
            "- [ ] **2. Switch on.** Set the switch.",
            "* [ ] 3. Check the page.",
        ])
        self.assertEqual(shipped.checklist(body), (2, 1, "2. Switch on. Set the switch."))
        self.assertEqual(shipped.checklist("No boxes here."), (0, 0, ""))
        self.assertEqual(shipped.checklist(None), (0, 0, ""))
        long_step = "- [ ] " + "x" * 300
        self.assertLessEqual(len(shipped.checklist(long_step)[2]), shipped.STEP_LIMIT + 3)

    def test_body_sections_release_note_and_go_live_link(self):
        body = "\n".join([
            "## NEEDS-ME taken", "- kept the old wording",
            "## Release note", "", "- Members can renew a loan from their phone.", "second line",
            "## Protected file review", "```diff", "# not a heading", "+ line", "```", "PASS",
            "## Go live", "See #19 for the steps.",
        ])
        self.assertEqual(shipped.release_note(body), "Members can renew a loan from their phone.")
        self.assertEqual(shipped.go_live_link(body), 19)
        self.assertIn("PASS", shipped.body_section(body, "Protected file review"))
        self.assertIsNone(shipped.release_note("## Other\ntext"))
        self.assertIsNone(shipped.go_live_link("## Release note\nmentions #4 outside the go-live section"))
        self.assertIsNone(shipped.go_live_link(None))

    def test_site_lines_sorts_into_lines_needed_and_broken(self):
        def row(number, body, labels=(), released=True):
            return shipped.Row(sha=f"{number:040d}", subject=f"Change (#{number})", pr=number,
                               released=released, title=f"Change {number}", body=body, labels=labels)
        rows = [
            row(1, "## Release note\nTooling only.", labels=("chore",)),
            row(2, "## Release note\nMembers can renew a loan."),
            row(3, "No section here."),
            row(4, "## Release note\nReads the ledger nightly."),
            row(5, None),
            row(6, "## Release note\nNot live yet.", released=False),
            row(7, "## Release note\nLeft out on purpose."),
            row(8, "## Release note\nOriginal line."),
        ]
        supplied = {7: "skip", 8: "Volunteers see today's pickups first.", 4: "Fixed in booking.py."}
        lines, needed, broken = shipped.site_lines(rows, supplied, ["ledger"])
        self.assertEqual([number for number, _ in lines], [2, 8])
        self.assertEqual(dict(lines)[8], supplied[8])
        self.assertEqual(len(needed), 1)
        self.assertTrue(needed[0].startswith("3:"))
        self.assertEqual(len(broken), 1)
        self.assertTrue(broken[0].startswith("4:"))

        _, needed, broken = shipped.site_lines(rows, {7: "skip"}, ["ledger"])
        self.assertEqual(sorted(item.split(":")[0] for item in needed), ["3", "4"])
        self.assertEqual(broken, [])

    def test_parse_supplied_reads_numbered_lines_only(self):
        text = "2: A plain line.\n#3: Another one.\nnot a line\n4: skip\n"
        self.assertEqual(shipped.parse_supplied(text), {2: "A plain line.", 3: "Another one.", 4: "skip"})

    def test_docs_only_needs_every_path_to_be_docs_and_never_the_release_file(self):
        globs = ["docs/**", "**/*.md"]
        cases = [
            (["docs/guide.md", "README.md"], "", True),
            (["docs/guide.md", "app.py"], "", False),
            ([], "", False),
            (["docs/releases.json"], "docs/releases.json", False),
        ]
        for paths, release_file, expected in cases:
            with self.subTest(paths=paths):
                self.assertEqual(shipped.is_docs_only(paths, globs, release_file), expected)

    def test_next_action_takes_the_earliest_that_applies(self):
        issue = shipped.Issue(number=9, title="Go live: report", state="OPEN", todo=1, next_step="Switch on.")
        base = dict(branch="main", fresh=True, go_live_why="", open_issues=[], pending=0, pending_why="",
                    merge_deploys=False, open_why="", old_open=0, waiting_days=3)
        everything = dict(base, fresh=False, open_issues=[issue], pending=2, old_open=4)

        self.assertTrue(shipped.next_action(**everything).startswith("git fetch origin"))
        self.assertTrue(shipped.next_action(**dict(everything, fresh=True)).startswith("go-live #9"))
        self.assertTrue(shipped.next_action(**dict(everything, fresh=True, open_issues=[]))
                        .startswith("release: 2"))
        self.assertTrue(shipped.next_action(**dict(everything, fresh=True, open_issues=[], pending=0))
                        .startswith("land: 4"))
        self.assertEqual(shipped.next_action(**base), "nothing waiting")
        # Merges that deploy by themselves leave nothing to release.
        self.assertEqual(shipped.next_action(**dict(base, pending=2, merge_deploys=True)), "nothing waiting")

    def test_next_action_says_cannot_tell_when_a_read_it_needs_failed(self):
        base = dict(branch="main", fresh=True, go_live_why="", open_issues=[], pending=0, pending_why="",
                    merge_deploys=False, open_why="", old_open=0, waiting_days=3)
        failures = [
            dict(base, go_live_why="go-live issues: gh failed"),
            dict(base, pending=None, pending_why="no live_sha_command in PROJECT.md"),
            dict(base, open_why="open PRs: gh failed"),
        ]
        for kwargs in failures:
            with self.subTest(kwargs=kwargs):
                self.assertTrue(shipped.next_action(**kwargs).startswith("cannot tell what is pending ("))
        # An unknown freshness is not a reason to fetch.
        self.assertEqual(shipped.next_action(**dict(base, fresh=None)), "nothing waiting")

    def test_parse_worktrees_marks_a_locked_row(self):
        text = "\n".join([
            "worktree /repo", "HEAD abc", "branch refs/heads/main", "",
            "worktree /repo/.claude/worktrees/lane", "HEAD def", "branch refs/heads/lane",
            "locked a session holds it", "",
            "worktree /repo/.claude/worktrees/loose", "HEAD 123", "detached", "",
        ])
        rows = shipped.parse_worktrees(text)
        self.assertEqual([row["path"] for row in rows],
                         ["/repo", "/repo/.claude/worktrees/lane", "/repo/.claude/worktrees/loose"])
        self.assertEqual([row["locked"] for row in rows], [False, True, False])
        self.assertEqual(rows[2]["branch"], "")


class EndToEnd(unittest.TestCase):
    """Run the script in a throwaway repo with a fake gh."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.base = Path(self._tmp.name).resolve()
        self.work = self.base / "work"
        self.env = {
            "HOME": str(self.base),
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_AUTHOR_NAME": "Kit Test", "GIT_AUTHOR_EMAIL": "kit@test.invalid",
            "GIT_COMMITTER_NAME": "Kit Test", "GIT_COMMITTER_EMAIL": "kit@test.invalid",
            "FAKE_GH_DATA": str(self.base / "gh.json"),
            "FAKE_GH_LOG": str(self.base / "gh.log"),
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        fake_bin = self.base / "bin"
        fake_bin.mkdir()
        gh = fake_bin / "gh"
        gh.write_text(FAKE_GH.format(python=sys.executable), encoding="utf-8")
        gh.chmod(0o755)
        self.env["PATH"] = str(fake_bin) + os.pathsep + os.environ.get("PATH", "")

        self.git(self.base, "init", "-q", "--bare", "-b", "main", "origin.git")
        self.git(self.base, "init", "-q", "-b", "main", "work")
        self.shas = [
            self.commit("README.md", "Set up the repo (#1)", when="2001-01-01T12:00:00+00:00"),
            self.commit("fees.py", "Late-fee report for the treasurer (#2)"),
            self.commit("docs/guide.md", "Guide for desk volunteers (#3)"),
            self.commit("booking.py", "Reserve a tool from a phone (#4)"),
        ]
        self.git(self.work, "remote", "add", "origin", str(self.base / "origin.git"))
        self.git(self.work, "push", "-q", "-u", "origin", "main")
        self.write_project(self.work)
        self.write_gh(release_note_on_2=False)

    def git(self, cwd: Path, *args: str, env: dict | None = None) -> str:
        done = subprocess.run(["git", *args], cwd=cwd, env=env or self.env, capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        return done.stdout.strip()

    def commit(self, name: str, subject: str, when: str | None = None) -> str:
        path = self.work / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(subject + "\n", encoding="utf-8")
        self.git(self.work, "add", name)
        env = dict(self.env, GIT_AUTHOR_DATE=when, GIT_COMMITTER_DATE=when) if when else None
        self.git(self.work, "commit", "-q", "-m", subject, env=env)
        return self.git(self.work, "rev-parse", "HEAD")

    def write_project(self, folder: Path, live_command: str | None = None) -> None:
        command = live_command if live_command is not None else f"git rev-parse {self.shas[1]}"
        facts = [
            "# Toolshed", "", "A booking app for a tool library.", "", "## Facts", "", "```yaml",
            "project_name: Toolshed", "owner: the owner", "default_branch: main", "merge_deploys: no",
            f"live_sha_command: {command}", "internal_words: ledger, cron", "waiting_pr_days: 3", "```", "",
        ]
        (folder / "PROJECT.md").write_text("\n".join(facts), encoding="utf-8")
        (folder / "boundaries.yaml").write_text(
            "version: 1\ntrust:\n  deploy/**: Deploy config decides what runs in production.\n",
            encoding="utf-8")

    def write_gh(self, release_note_on_2: bool) -> None:
        old = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=10)).strftime("%Y-%m-%dT%H:%M:%SZ")
        note_2 = "## Release note\nThe treasurer can print a month's late fees.\n\n" if release_note_on_2 else ""

        def pr(number, title, body, labels=(), files=("app.py",)):
            return {"number": number, "title": title, "body": body, "createdAt": old, "isDraft": False,
                    "labels": [{"name": name} for name in labels], "files": [{"path": p} for p in files]}
        data = {
            "prs": {
                "1": pr(1, "Set up the repo", "## Release note\nSetup only.", labels=("chore",)),
                "2": pr(2, "Late-fee report", note_2 + "## Go live\nSteps are in #9.", labels=("feature",)),
                "3": pr(3, "Guide for desk volunteers", "## Release note\nA guide for the desk.",
                        files=("docs/guide.md",)),
                "4": pr(4, "Reserve from a phone", "## Release note\nMembers can reserve a tool from a phone.",
                        labels=("feature",)),
            },
            "open": [
                pr(5, "Text reminders", "## Release note\nReminders by text.", files=("deploy/app.toml",)),
                pr(6, "New desk layout", "## Release note\nA new desk layout.", labels=("hold",)),
            ],
            "issues_open": [{
                "number": 9, "title": "Go live: late-fee report",
                "body": "- [x] **1. Release.**\n- [ ] **2. Switch on.** Set the switch.\n- [ ] 3. Check the page.",
            }],
            "issues": {},
        }
        (self.base / "gh.json").write_text(json.dumps(data), encoding="utf-8")

    def run_script(self, *args: str, cwd: Path | None = None, extra_env: dict | None = None):
        env = dict(self.env, **(extra_env or {}))
        return subprocess.run([sys.executable, str(SCRIPT), *args], cwd=cwd or self.work, env=env,
                              capture_output=True, text=True)

    def report(self) -> Path:
        return self.work / "docs" / "status" / f"{dt.date.today().isoformat()}-shipped.md"

    def test_lines_needed_then_report_written(self):
        first = self.run_script()
        self.assertEqual(first.returncode, 3, first.stdout + first.stderr)
        self.assertFalse((self.work / "docs" / "status").exists())
        self.assertIn("2:", first.stdout)

        lines = self.base / "lines.txt"
        lines.write_text("2: The treasurer can print a month's late fees.\n", encoding="utf-8")
        second = self.run_script("--whats-new", str(lines))
        self.assertEqual(second.returncode, 0, second.stdout + second.stderr)
        text = self.report().read_text(encoding="utf-8")
        self.assertIn("## State", text)
        self.assertIn("## What's new", text)
        for heading in ("### Merged PRs", "### Open PRs", "### Go-live issues", "### Worktrees",
                        "### Reads that failed"):
            self.assertIn(heading, text)
        self.assertIn("| #5 |", text)
        self.assertIn("HELD", text)
        self.assertIn(self.shas[3][:8], text)
        last = second.stdout.strip().splitlines()[-1]
        self.assertTrue(last.startswith("Next: go-live #9"), last)
        self.assertIn(str(self.report()), second.stdout)

    def test_a_supplied_line_that_breaks_a_rule_writes_nothing(self):
        lines = self.base / "lines.txt"
        lines.write_text("2: See fees.py for the report (#2).\n", encoding="utf-8")
        done = self.run_script("--whats-new", str(lines))
        self.assertEqual(done.returncode, 4, done.stdout + done.stderr)
        self.assertFalse(self.report().exists())

    def test_report_lands_in_the_main_checkout_from_a_linked_worktree(self):
        self.write_gh(release_note_on_2=True)
        lane = self.base / "lane"
        self.git(self.work, "worktree", "add", "-q", "-b", "lane", str(lane))
        self.write_project(lane)
        done = self.run_script(cwd=lane)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertTrue(self.report().is_file())
        self.assertFalse((lane / "docs" / "status").exists())

    def test_failed_reads_are_named_and_nothing_is_guessed(self):
        done = self.run_script(extra_env={"FAKE_GH_FAIL": "1"})
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        text = self.report().read_text(encoding="utf-8")
        self.assertIn(shipped.NOT_READ, text.split("## What's new", 1)[0])
        self.assertIn(shipped.NOT_READ, text.split("## What's new", 1)[1])
        failed = text.split("### Reads that failed", 1)[1]
        for label in ("PR details", "open PRs", "go-live issues"):
            self.assertIn(label, failed)
        self.assertIn("Could not read", done.stdout)
        self.assertTrue(done.stdout.strip().splitlines()[-1].startswith("Next: cannot tell what is pending ("))

    def test_no_live_command_means_pending_is_not_known(self):
        self.write_gh(release_note_on_2=True)
        self.write_project(self.work, live_command="none")
        done = self.run_script()
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        text = self.report().read_text(encoding="utf-8")
        merged = text.split("### Merged PRs", 1)[1].split("###", 1)[0]
        self.assertIn(shipped.NOT_READ, merged)
        self.assertIn(shipped.NOT_READ, text.split("## What's new", 1)[1])

    def test_since_swaps_the_window_for_commits_from_that_date(self):
        self.write_gh(release_note_on_2=True)
        yesterday = (dt.date.today() - dt.timedelta(days=1)).isoformat()
        done = self.run_script("--since", yesterday)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        merged = self.report().read_text(encoding="utf-8").split("### Merged PRs", 1)[1].split("###", 1)[0]
        # The first commit is dated years back, so the window leaves it out and keeps the rest.
        self.assertNotIn(self.shas[0][:8], merged)
        for sha in self.shas[1:]:
            self.assertIn(sha[:8], merged)
        for bad in ("not-a-date", "2999-01-01"):
            with self.subTest(since=bad):
                self.assertEqual(self.run_script("--since", bad).returncode, 2)

    def test_pending_notes_lists_what_is_merged_and_not_released(self):
        done = self.run_script("--pending-notes")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        rows = [line.split("\t") for line in done.stdout.strip().splitlines()]
        self.assertEqual({row[0] for row in rows}, {"3", "4"})
        self.assertTrue(all(len(row) == 3 for row in rows))
        self.assertEqual({row[0]: row[1] for row in rows}, {"3": "-", "4": "feature"})
        self.assertFalse((self.work / "docs" / "status").exists())

        self.write_project(self.work, live_command="none")
        self.assertEqual(self.run_script("--pending-notes").returncode, 5)

    def test_outside_a_git_checkout_exits_1(self):
        done = self.run_script(cwd=self.base / "bin")
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)

    def test_every_gh_call_is_a_read(self):
        lines = self.base / "lines.txt"
        lines.write_text("2: The treasurer can print a month's late fees.\n", encoding="utf-8")
        self.run_script()
        self.run_script("--whats-new", str(lines))
        self.run_script("--pending-notes")
        calls = set((self.base / "gh.log").read_text(encoding="utf-8").split("\n")) - {""}
        self.assertTrue(calls)
        self.assertLessEqual(calls, READ_ONLY_CALLS)


if __name__ == "__main__":
    unittest.main()
