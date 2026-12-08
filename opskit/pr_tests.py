#!/usr/bin/env python3
"""Count the test functions a change adds and removes.

Why this exists
---------------
Nobody decides to make a test suite too big. It gets there a few tests at a
time: each PR adds a handful, each one looks reasonable, and a year on the
suite is too slow to run and too long to read. A rule that says "do not add
too many" changes nothing, because no single PR is where it happens.

So the count is measured, and shown where the owner approves. This script
counts, in a diff, the lines that start a test function: added and removed.
A branch whose net count is over the project's budget owes one sentence
saying why, in its plan and under `## Test count` in its PR body. `/land`
counts again from the PR's real diff, so the number is never self-reported.

    python3 opskit/pr_tests.py      this branch against the default branch

What counts as a test is one regular expression, matched at the start of a
line. The default knows the usual spellings in Python, JavaScript and
TypeScript, Ruby, Go, Rust, Java, Kotlin, PHP and C#. A project whose tests
look different sets `test_name_pattern` in PROJECT.md; with no pattern that
fits, every count reads +0 / -0. The budget is `test_budget` there. Files that are docs by `docs_only_globs` are skipped, so a plan that
quotes a test does not count as one.

A changed test body moves nothing. A renamed test counts once on each side,
so its net is zero. A case added to a table-driven test is not counted: that
is the cheap way to cover a variation, and the count should not punish it.

Exit codes: 0 = counted, over budget or not (this informs; the reviewer and
the owner decide); 2 = the diff could not be read, or the pattern is not a
regular expression. An unreadable diff is never reported as zero.

Standard library only.
"""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import boundaries as boundaries_mod  # noqa: E402
import project as project_mod  # noqa: E402

#: The PR body heading under which an over-budget PR says why.
REASON_SECTION = "Test count"
#: Calls on `test.` or `it.` that group or set up tests and are not tests themselves.
_NOT_A_TEST = "describe|beforeEach|afterEach|beforeAll|afterAll|use|step|extend|setTimeout|info|slow|expect"
#: The line that starts one test function, in the usual spellings.
DEFAULT_PATTERN = (
    r"\s*(?:"
    r"(?:async\s+)?def\s+test(?:_|[A-Z0-9]|\b)"                                  # Python, Ruby
    r"|(?:it|test)(?!\.(?:" + _NOT_A_TEST + r")\b)(?:\.\w+)*\s*[(\"'`]"          # JavaScript, TypeScript, RSpec
    r"|func\s+Test(?!Main\s*\()(?:[A-Z0-9_]\w*)?\s*\("                           # Go (TestMain is setup)
    r"|#\[(?:\w+::)*test\b"                                                      # Rust
    r"|@(?:Parameterized|Repeated)?Test\b"                                       # Java, Kotlin
    r"|public\s+function\s+test(?:_|[A-Z0-9])"                                   # PHP
    r"|\[(?:Fact|Theory|Test|TestMethod)\b"                                      # C#
    r")"
)
OVER_BUDGET_ADVICE = (
    "Over the budget. First fold the new tests into cases of existing ones and remove any that repeat. "
    f"If the change still needs this many, say why in one sentence: in the plan, and under `## {REASON_SECTION}` "
    "in the PR body.")


class PrTestsError(ValueError):
    """The diff or the pattern could not be read."""


def compile_pattern(text: str = "") -> re.Pattern[str]:
    """The project's pattern, or the default when it sets none."""
    try:
        return re.compile(text or DEFAULT_PATTERN)
    except re.error as exc:
        raise PrTestsError(f"test_name_pattern is not a regular expression ({exc})") from None


def count_tests(diff_text: str, pattern: re.Pattern[str], docs_globs: tuple[str, ...] | list[str] = ()) -> tuple[int, int]:
    """`(added, removed)`: the lines of a git diff that start a test function, outside the project's docs."""
    added = removed = 0
    in_header, old_path, path = False, "", ""
    for line in diff_text.splitlines():
        if line.startswith("diff --git "):
            in_header, old_path, path = True, "", ""
            continue
        if in_header:
            if line.startswith("--- "):
                old_path = line[4:].removeprefix("a/")
            elif line.startswith("+++ "):
                new_path = line[4:].removeprefix("b/")
                path = old_path if new_path == "/dev/null" else new_path
            elif line.startswith("@@"):
                in_header = False
            continue
        if path and any(boundaries_mod.matches(glob, path) for glob in docs_globs):
            continue
        if line.startswith("+") and pattern.match(line[1:]):
            added += 1
        elif line.startswith("-") and pattern.match(line[1:]):
            removed += 1
    return added, removed


def budget(facts: project_mod.Facts) -> int:
    """The project's test budget. An answer that is not a whole number is an error, never a quiet default.

    Every reader of the fact comes through here, so the doctor, this script
    and /land cannot disagree about what `test_budget: ten` means.
    """
    raw = facts.get("test_budget")
    if not raw.isdigit():
        raise PrTestsError(f"test_budget in PROJECT.md is `{raw}`, not a whole number")
    return int(raw)


def over_budget(added: int, removed: int, limit: int) -> bool:
    """Whether the net count is past the budget. Removing a redundant test counts in the PR's favour."""
    return added - removed > limit


def summary(added: int, removed: int) -> str:
    """The count as it is printed everywhere: `+3 / -1`."""
    return f"+{added} / -{removed}"


def default_base(root: Path, facts: project_mod.Facts) -> str:
    """The default branch as the remote has it, or the local one in a repo with no remote."""
    branch = facts.get("default_branch")
    known = subprocess.run(["git", "rev-parse", "--verify", "--quiet", f"refs/remotes/origin/{branch}"],
                           cwd=root, capture_output=True, text=True, check=False)
    return f"origin/{branch}" if known.returncode == 0 else branch


def branch_diff(root: Path, base: str) -> str:
    """What HEAD changes since it left ``base``, as a zero-context diff. A git failure is an error, never empty."""
    done = subprocess.run(["git", "diff", "--no-color", "--no-ext-diff", "-U0", f"{base}...HEAD"],
                          cwd=root, capture_output=True, text=True, check=False)
    if done.returncode != 0:
        why = (done.stderr.strip().splitlines() or ["no output"])[-1]
        raise PrTestsError(f"could not diff against {base} ({why})")
    return done.stdout


def main() -> int:
    """Print the count for this branch against the default branch."""
    if len(sys.argv) > 1:
        print("usage: pr_tests.py   (no arguments; run it on the lane's branch)")
        return 2
    try:
        root = project_mod.repo_root()
        facts = project_mod.load_facts(root)
        pattern = compile_pattern(facts.get("test_name_pattern"))
        limit = budget(facts)
        text = branch_diff(root, default_base(root, facts))
    except (PrTestsError, project_mod.ProjectError) as exc:
        print(f"STOP: {exc}")
        return 2
    added, removed = count_tests(text, pattern, facts.list("docs_only_globs"))
    print(f"tests: {summary(added, removed)} (net {added - removed:+d}, budget {limit})")
    if over_budget(added, removed, limit):
        print(OVER_BUDGET_ADVICE)
    return 0


if __name__ == "__main__":
    sys.exit(main())
