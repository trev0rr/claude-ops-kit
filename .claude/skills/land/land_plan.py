#!/usr/bin/env python3
"""Preflight report for /land: tier, docs-only flag, land plan and verdict for each PR.

Why this exists
---------------
Landing a pull request is a chain of small judgements: which tier is it, is its
required check green, is that green too old to trust, does its body carry the
blind review it owes, can it share one approval with the PRs beside it. Made
from memory, those judgements drift between the moment a batch is approved and
the moment each PR merges. This script makes them from fresh state on every
run and prints one verdict, so /land (`.claude/skills/land/SKILL.md`) acts on
what is true now.

It reads PRs, issues, the branch rules and CI runs through the `gh` CLI. It
never merges, pushes, updates a branch or comments, and it never prints the
contents of the secrets file.

    land_plan.py --waiting          "Waiting on you": first in every /land; always exits 0
    land_plan.py 41 36              preflight for those PRs, in landing order
    land_plan.py --dry-run 41       plan only (no git, no diffs); the fresh re-read before a merge
    land_plan.py --main-ci          the default branch's latest CI run
    land_plan.py --main-ci 41 36    the default branch's runs for those merged PRs

Run it from inside the repo. Nothing about the project is written in this
file: the file tiers come from `boundaries.yaml` and every name and limit from
the facts block of `PROJECT.md` (`default_branch`, `ci_check_name`,
`ci_workflow`, `stale_after_merges`, `waiting_pr_days`, `docs_only_globs`,
`secrets_file`, `release_file`, `switch_registry`, `merge_deploys`, `owner`,
`test_budget`, `test_name_pattern`).

Default mode also runs `git fetch origin pull/<N>/head` and prints, in full,
the diff of every file the owner reads before approving (the trust and
human_applies tiers). The secrets file is the exception: it is named and its
diff is withheld. `--dry-run` runs `gh` only.

The `land` column says what /land does with each PR: `merge`,
`update-branch first`, `wait` or `no: <why>`. It is decided from the PR's own
required check, how many merges it is behind the default branch, whether the
branch rules require branches to be up to date, and whether a person's review
that the rules require is still owed. "Main CI" in the output means CI on the
default branch, whatever that branch is called.

The `tests` column is how many test functions the PR's diff adds and removes,
counted from `gh pr diff` by `opskit/pr_tests.py`, never read from the PR
body. Over the project's `test_budget` with no "Test count" section saying
why, it shows a FLAG. A FLAG informs the owner; it never refuses a PR.

Exit codes: 0 = OK to ask for approval (a batch of Tier 1 PRs, or one PR of
any tier); 2 = REFUSE, reasons listed; 1 = a `gh` or `git` error, or a
PROJECT.md or boundaries.yaml that cannot be read, in one line.
`--main-ci`: 0 = green, 2 = red, 3 = still running. `--waiting` always exits
0: it informs and never blocks.

Standard library only.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "opskit"))

import boundaries  # noqa: E402  (needs the opskit folder on sys.path first)
import pr_tests  # noqa: E402
import project  # noqa: E402

DOCS_ONLY_LINE = "docs-only: no release needed, no production check"
#: Docs-only to merge and review, but the version it carries goes live only with a release.
RELEASE_ENTRY_LINE = "release entry: docs-only to review, and it needs a release to go live"
GH_FIELDS = ("number,title,state,url,baseRefName,headRefOid,mergeStateStatus,mergeable,"
             "statusCheckRollup,files,changedFiles,body,labels,reviewDecision")
WAITING_PR_FIELDS = "number,title,createdAt,mergeStateStatus,files,changedFiles,labels"

#: PR body sections /land reads (AGENTS.md "How a lane runs").
REVIEW_SECTION = "Protected file review"
#: The section holding the blind review of the whole diff.
BLIND_SECTION = "Blind review"
NEEDS_ME_SECTION = "NEEDS-ME taken"
#: Where a PR over the test budget says why it needs that many. Not "Tests": a team's own PR template
#: often has that heading, and it would then pass for the reason.
TESTS_SECTION = pr_tests.REASON_SECTION
GO_LIVE_SECTION = "Go live"
GO_LIVE_LABEL = "go-live"
#: A PR with this label is parked by the owner and is never landed.
HOLD_LABEL = "hold"

MAIN_CI_FIELDS = "databaseId,headSha,status,conclusion,url,createdAt"
MAIN_CI_GREEN, MAIN_CI_RED, MAIN_CI_RUNNING = 0, 2, 3


@dataclass(frozen=True)
class Settings:
    """What this project's boundaries.yaml and PROJECT.md say, gathered once per run."""

    bounds: boundaries.Boundaries
    default_branch: str
    required_check: str
    ci_workflow: str
    stale_after_merges: int
    waiting_pr_days: int
    docs_globs: tuple[str, ...]
    secrets_file: str
    release_file: str
    switch_registry: str
    merge_deploys: bool
    owner: str
    test_budget: int | None      # None: PROJECT.md's test_budget is not a whole number
    test_pattern: str


def settings_from(bounds: boundaries.Boundaries, facts: project.Facts) -> Settings:
    """Build the settings from a parsed boundaries file and a parsed facts block."""
    try:
        test_budget = pr_tests.budget(facts)
    except pr_tests.PrTestsError:
        test_budget = None       # shown in the tests cell; a typo in one fact never stops a landing
    return Settings(
        bounds=bounds,
        default_branch=facts.get("default_branch", "main"),
        required_check=facts.get("ci_check_name"),
        ci_workflow=facts.get("ci_workflow"),
        stale_after_merges=facts.number("stale_after_merges", 20),
        waiting_pr_days=facts.number("waiting_pr_days", 3),
        docs_globs=tuple(facts.list("docs_only_globs")),
        secrets_file=facts.get("secrets_file"),
        release_file=facts.get("release_file"),
        switch_registry=facts.get("switch_registry"),
        merge_deploys=facts.flag("merge_deploys"),
        owner=facts.get("owner", "the owner"),
        test_budget=test_budget,
        test_pattern=facts.get("test_name_pattern"),
    )


def load_settings() -> Settings:
    """Read this repo's boundaries.yaml and PROJECT.md; exit 1 with one line if either fails."""
    try:
        root = project.repo_root()
        return settings_from(boundaries.load(root), project.load_facts(root))
    except (project.ProjectError, boundaries.BoundariesError) as exc:
        sys.exit(f"land_plan: {exc}")


# --- Pure helpers (no I/O) ---

def is_secrets_file(path: str, secrets_name: str) -> bool:
    """The secrets file and its variants (`<name>.<anything>`), by file name, anywhere in the tree."""
    if not secrets_name:
        return False
    name = PurePosixPath(path).name
    return name == secrets_name or name.startswith(secrets_name + ".")


def is_docs_only(paths: list[str], globs: tuple[str, ...]) -> bool:
    """True when every path falls under one of the project's docs globs.

    An empty list is not docs-only: a PR with no files is a `gh` anomaly, and
    the careful answer treats it as code.
    """
    if not paths or not globs:
        return False
    return all(any(boundaries.matches(glob, p) for glob in globs) for p in paths)


def is_release_entry(paths: list[str], release_file: str) -> bool:
    """True when a PR changes the project's release file, if the project has one."""
    return bool(release_file) and release_file in paths


def is_held(pr: dict) -> bool:
    """Whether a PR carries the `hold` label. Labels arrive as `{"name": ...}` objects from gh."""
    names = [(label.get("name") if isinstance(label, dict) else label) for label in pr.get("labels") or []]
    return HOLD_LABEL in names


def tier_label(tier: str) -> str:
    """The word a person reads for a landing tier."""
    return {"frozen": "FROZEN", "tier2": "2", "tier1": "1"}[tier]


def protected_cell(paths: list[str], bounds: boundaries.Boundaries) -> str:
    """Each protected path with its tier, for the table; "none" when there is none."""
    return ", ".join(f"{p} [{bounds.tier_of(p)}]" for p in bounds.protected(paths)) or "none"


def annotate_pr(data: dict, cfg: Settings) -> dict:
    """Add what the report needs to one `gh pr view` record: paths, tier, docs-only, hold."""
    paths = sorted(f["path"] for f in data.get("files") or [])
    changed = data.get("changedFiles")
    if changed is None:
        changed = len(paths)
    data["paths"] = paths
    data["changedFiles"] = changed
    data["truncated"] = len(paths) != changed
    data["tier"] = cfg.bounds.landing_tier(paths)
    data["docs_only"] = is_docs_only(paths, cfg.docs_globs)
    data["release_entry"] = is_release_entry(paths, cfg.release_file)
    data["held"] = is_held(data)
    return data


FENCE = re.compile(r"^\s{0,3}(`{3,}|~{3,})(.*)$")


def fence_after(line: str, open_fence: str | None) -> str | None:
    """The fence that is open once this line has been read, or None.

    A fenced block closes only on a line of the mark that opened it, at least
    as long, with nothing after it. So a diff pasted inside a four-mark fence
    can hold three-mark lines of its own without ending the block.
    """
    found = FENCE.match(line)
    if not found:
        return open_fence
    marks, rest = found.group(1), found.group(2)
    if open_fence is None:
        return marks
    if marks[0] == open_fence[0] and len(marks) >= len(open_fence) and not rest.strip():
        return None
    return open_fence


def body_section(body: str | None, title: str) -> str | None:
    """The text under the first heading that starts with `title`, or None if there is none.

    It runs to the next heading of an equal or higher level. Lines inside a
    fenced block are never headings: a "Protected file review" section holds
    diffs, and a diff can carry a line that starts with `#`.
    """
    found: list[str] | None = None
    level = 0
    fence: str | None = None
    for line in (body or "").splitlines():
        was_open = fence is not None
        fence = fence_after(line, fence)
        heading = None if (was_open or fence is not None) else re.match(r"(#{1,6})\s+(.*)", line)
        if heading and found is None:
            if heading.group(2).strip().lower().startswith(title.lower()):
                found, level = [], len(heading.group(1))
        elif heading and found is not None and len(heading.group(1)) <= level:
            break
        elif found is not None:
            found.append(line)
    return None if found is None else "\n".join(found).strip()


def review_gap(paths: list[str], body: str | None, bounds: boundaries.Boundaries) -> str | None:
    """What a PR touching a trust or approval file lacks, in one line; None if nothing.

    The protected-file protocol (AGENTS.md) puts a "Protected file review"
    section in the PR body: each protected diff, the blind reviewer's verdict
    and notes. This only checks the section is there, names every such file
    the PR touches, and holds a PASS. It never replaces reading the diff.
    """
    files = bounds.needs_blind_pass(paths)
    if not files:
        return None
    section = body_section(body, REVIEW_SECTION)
    if section is None:
        return (f'touches {", ".join(files)} and its body has no "{REVIEW_SECTION}" section '
                "(AGENTS.md, the protected-file protocol)")
    unnamed = [p for p in files if p not in section]
    if unnamed:
        return f'its "{REVIEW_SECTION}" section does not show {", ".join(unnamed)}'
    if not re.search(r"\bPASS\b", section):
        return f'its "{REVIEW_SECTION}" section has no PASS verdict'
    return None


def blind_review_cell(body: str | None) -> str:
    """What a PR body says about the blind review of its diff: "PASS", or a FLAG saying what is missing.

    AGENTS.md has every lane gate its diff and paste the verdict under
    "Blind review". This never refuses a PR: it puts a FLAG in front of the
    owner, who is about to approve on one word because a blind review passed.
    """
    section = body_section(body, BLIND_SECTION)
    if section is None:
        return f'FLAG: no "{BLIND_SECTION}" section'
    if re.search(r"\bnot (blind|obtained)\b", section, re.IGNORECASE):
        return "FLAG: the review was not blind"
    if not re.search(r"\bPASS\b", section):
        return "FLAG: no PASS verdict"
    return "PASS"


def tests_cell(pr: dict, cfg: Settings) -> str:
    """The table's `tests` cell: the count from the PR's real diff, or a FLAG when it is over budget unexplained.

    `pr["tests"]` is `(added, removed)` test functions, counted from the diff
    and never taken from the PR body, or a few words saying why no count
    could be made. Over the project's budget, the body owes a "Test count"
    section saying why. Like the blind-review cell this never refuses a PR:
    it puts the number in front of the owner, who is the only one placed to
    see a suite growing ten tests at a time.
    """
    if pr.get("docs_only"):
        return "n/a"
    counted = pr.get("tests")
    if not isinstance(counted, tuple):
        return f"? ({counted or 'not counted'})"
    if cfg.test_budget is None:
        return "? (test_budget in PROJECT.md is not a whole number)"
    added, removed = counted
    cell = pr_tests.summary(added, removed)
    if pr_tests.over_budget(added, removed, cfg.test_budget) and not body_section(pr.get("body"), TESTS_SECTION):
        return f"FLAG: {cell}, over the budget of {cfg.test_budget}, no reason given"
    return cell


def needs_me_taken(body: str | None) -> list[str]:
    """The choices a lane took without the owner, as the PR body lists them (bullets, else lines)."""
    section = body_section(body, NEEDS_ME_SECTION)
    if not section:
        return []
    lines = [x.strip() for x in section.splitlines() if x.strip()]
    bullet = re.compile(r"([-*]|\d+[.)])\s+")
    return [bullet.sub("", x, count=1) for x in lines if bullet.match(x)] or lines


def go_live_issue(body: str | None) -> str | None:
    """The "Go live" issue a PR body links, as `#N`; None if it links none."""
    match = re.search(r"(?:#|/issues/)(\d+)", body_section(body, GO_LIVE_SECTION) or "")
    return f"#{match.group(1)}" if match else None


def human_applies_flags(prs: list[dict], bounds: boundaries.Boundaries) -> list[str]:
    """One FLAG line per human-applies file a PR carries: only the owner may have put it there."""
    return [f"#{pr['number']} carries a human-applies file ({path}): confirm the owner applied it by hand"
            for pr in prs for path in bounds.in_tiers(pr["paths"], (boundaries.HUMAN_APPLIES,))]


def strict_from_rules(rules: object) -> bool | None:
    """Whether the branch rules require branches to be up to date; None if they do not say."""
    for rule in rules if isinstance(rules, list) else []:
        if isinstance(rule, dict) and rule.get("type") == "required_status_checks":
            value = (rule.get("parameters") or {}).get("strict_required_status_checks_policy")
            if isinstance(value, bool):
                return value
    return None


def check_state(rollup: list[dict] | None, required_check: str) -> str:
    """The PR's own required check: "green", "red", "running" or "missing"."""
    runs = [c for c in rollup or [] if (c.get("name") or c.get("context")) == required_check]
    if not runs:
        return "missing"
    latest = max(runs, key=lambda c: c.get("startedAt") or "")
    result = (latest.get("conclusion") or latest.get("state") or "").upper()
    if (latest.get("status") or "COMPLETED").upper() != "COMPLETED" or result in ("", "PENDING", "EXPECTED"):
        return "running"
    return "green" if result == "SUCCESS" else "red"


def landing_plan(pr: dict, strict: bool | None, cfg: Settings) -> tuple[str, str]:
    """What /land does with one PR now: ("merge" | "update" | "wait" | "skip", the table cell).

    A PR lands on its own green required check with no update-branch. Two
    things still earn one: more merges behind the default branch than the
    project allows (old green is weak green), and branch rules that require
    up-to-date branches (`strict` True, or unreadable while GitHub reports
    BEHIND), because GitHub then refuses the merge. A conflict, a red check,
    or a person's review that the branch rule requires and the PR lacks stops
    that PR alone.
    """
    check = cfg.required_check
    behind = pr.get("behind")
    state = pr.get("mergeStateStatus")
    count = "? behind" if behind is None else f"{behind} behind"
    if pr.get("mergeable") == "CONFLICTING" or state == "DIRTY":
        return "skip", f"no: conflicts with {cfg.default_branch}"
    review = (pr.get("reviewDecision") or "").upper()
    if review == "CHANGES_REQUESTED":
        return "skip", "no: a reviewer asked for changes"
    if review == "REVIEW_REQUIRED":
        return "skip", "no: waiting on a review the branch rule requires"
    result = check_state(pr.get("statusCheckRollup"), check)
    if result == "red":
        return "skip", f"no: {check} red"
    if (strict is True and (behind or 0) > 0) or (strict is None and state == "BEHIND"):
        return "update", f"update-branch first ({count}; GitHub requires up to date)"
    if (behind or 0) > cfg.stale_after_merges:
        return "update", f"update-branch first ({count}, over {cfg.stale_after_merges})"
    if result != "green":
        return "wait", f"wait for {check} ({'no check yet' if result == 'missing' else result})"
    if state == "UNKNOWN":
        return "wait", "wait: GitHub is still working out the merge state"
    return "merge", f"merge ({check} green, {count})"


def not_landing(prs: list[dict]) -> list[str]:
    """`#N (why)` for each PR its land plan leaves out."""
    return [f"#{pr['number']} ({pr['land'][1].removeprefix('no: ')})"
            for pr in prs if pr.get("land", ("", ""))[0] == "skip"]


def run_state(run: dict | None) -> str:
    """One CI run on the default branch: "green", "red", or "running" (which covers not started yet)."""
    if not run or (run.get("status") or "").lower() != "completed":
        return "running"
    return "green" if (run.get("conclusion") or "").lower() == "success" else "red"


def latest_runs(runs: list[dict]) -> dict[str, dict]:
    """The default branch's CI runs keyed by commit, the newest run for a commit winning."""
    by_sha: dict[str, dict] = {}
    for run in sorted(runs, key=lambda r: r.get("createdAt") or ""):
        by_sha[run["headSha"]] = run
    return by_sha


def main_ci_verdict(pushes: list[tuple[str, str]], runs: dict[str, dict]) -> tuple[int, list[str]]:
    """Judge the default branch's CI for some pushes, oldest first, each a (label, sha) pair.

    Green only when every push's run is green. A red run wins over a running
    one: the first red push is named, and every push after it is listed as
    possibly affected. Nothing here reverts anything.
    """
    def show(label: str, sha: str) -> str:
        url = (runs.get(sha) or {}).get("url")
        return f"{label} at {sha[:8]}" + (f" ({url})" if url else "")

    if not pushes:
        return MAIN_CI_GREEN, ["Main CI: nothing merged, nothing to watch"]
    states = [run_state(runs.get(sha)) for _, sha in pushes]
    if "red" in states:
        first = states.index("red")
        later = [show(*push) for push in pushes[first + 1:]]
        lines = ["Main CI: RED",
                 f"  first red push: {show(*pushes[first])}",
                 "  possibly affected (merged after it): " + ("; ".join(later) or "none")]
        if first:
            lines.append("  green before it: " + "; ".join(show(*push) for push in pushes[:first]))
        return MAIN_CI_RED, lines
    if "running" in states:
        lines = ["Main CI: still running"]
        for push, state in zip(pushes, states):
            run_id = (runs.get(push[1]) or {}).get("databaseId")
            watch = f"gh run watch {run_id}" if run_id else "no run yet"
            lines.append(f"  {show(*push)}: {state}" + (f" — {watch}" if state == "running" else ""))
        return MAIN_CI_RUNNING, lines
    return MAIN_CI_GREEN, ["Main CI: green for " + "; ".join(show(*push) for push in pushes)]


def waiting_lines(issues: list[dict], prs: list[dict], now: datetime, cfg: Settings) -> list[str]:
    """ "Waiting on you": open go-live issues, open PRs past the project's age limit, and held PRs."""
    def days(stamp: str) -> int:
        return (now - datetime.fromisoformat(stamp.replace("Z", "+00:00"))).days

    lines = ["Waiting on you"]
    for issue in sorted(issues, key=lambda i: i["number"]):
        body = issue.get("body") or ""
        todo = len(re.findall(r"^\s*[-*] \[ \]", body, re.M))
        done = len(re.findall(r"^\s*[-*] \[[xX]\]", body, re.M))
        lines.append(f"  go live #{issue['number']}: {issue['title']} "
                     f"({todo} of {todo + done} steps open)")
    listed = [pr for pr in prs if days(pr["createdAt"]) > cfg.waiting_pr_days or is_held(pr)]
    for pr in sorted(listed, key=lambda p: p["createdAt"]):
        paths = [f["path"] for f in pr.get("files") or []]
        whole = len(paths) == (pr.get("changedFiles") or len(paths))
        tier = tier_label(cfg.bounds.landing_tier(paths)) if whole else "? (file list cut short)"
        hold = ", on hold" if is_held(pr) else ""
        lines.append(f"  PR #{pr['number']}: {days(pr['createdAt'])} days old, Tier {tier}, "
                     f"{pr.get('mergeStateStatus') or 'UNKNOWN'}{hold} — {pr['title'][:70]}")
    if len(lines) == 1:
        return ["Waiting on you: nothing"]
    return lines + ["  (This informs. It never blocks a landing.)"]


def batch_verdict(prs: list[dict], numbers: list[int], cfg: Settings) -> tuple[bool, list[str]]:
    """Decide whether the set can go to one approval request.

    `prs` are the annotated gh records in the order given; `numbers` is the raw
    argument list (so duplicates are caught before any lookup is trusted). A PR
    that cannot land now (a conflict, a red check) is not a refusal: it is left
    out and named, unless that leaves nothing to land.
    """
    reasons: list[str] = []
    for n, count in Counter(numbers).items():
        if count > 1:
            reasons.append(f"#{n} listed {count} times")
    batch = len(prs) > 1
    for pr in prs:
        n = pr["number"]
        paths = pr["paths"]
        if pr["state"] != "OPEN":
            reasons.append(f"#{n} is {pr['state']}, not OPEN")
        if pr["baseRefName"] != cfg.default_branch:
            reasons.append(f"#{n} base is {pr['baseRefName']}, not {cfg.default_branch} (stacked: "
                           "see SKILL.md 'A stacked PR')")
        if pr["truncated"]:
            reasons.append(f"#{n}: file list truncated (changedFiles="
                           f"{pr['changedFiles']}, listed={len(paths)}); tier and "
                           "docs-only cannot be judged")
        if pr.get("held"):
            reasons.append(f"#{n} is on hold (label {HOLD_LABEL})")
        tier = pr["tier"]
        if tier == "frozen":
            frozen = cfg.bounds.in_tiers(paths, (boundaries.FROZEN,))
            reasons.append(f"#{n} edits a FROZEN file ({', '.join(frozen)}): never landed")
        elif tier == "tier2" and batch:
            alone = cfg.bounds.owner_reads(paths)
            reasons.append(f"#{n} is Tier 2 ({', '.join(alone)}) — land it alone: /land {n}")
        gap = review_gap(paths, pr.get("body"), cfg.bounds)
        if gap:
            reasons.append(f"#{n} {gap}")
    stuck = not_landing(prs)
    if prs and len(stuck) == len(prs) and not reasons:
        reasons.append("nothing can land: " + "; ".join(stuck))
    return (not reasons, reasons)


# --- I/O ---

def run(cmd: list[str]) -> str:
    """Run one command (list form, never a shell); exit 1 with one line on failure."""
    try:
        done = subprocess.run(cmd, capture_output=True, text=True, check=False)
    except FileNotFoundError:
        sys.exit(f"land_plan: `{cmd[0]}` not found on PATH")
    if done.returncode != 0:
        err = (done.stderr or done.stdout).strip().splitlines()
        sys.exit(f"land_plan: `{' '.join(cmd)}` failed: {err[-1] if err else 'no output'}")
    return done.stdout


def read_json(cmd: list[str]) -> object:
    """Run one `gh` command and parse its JSON; exit 1 on either failure."""
    raw = run(cmd)
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        sys.exit(f"land_plan: `{' '.join(cmd[:3])}` returned non-JSON")


def read_test_count(number: int, cfg: Settings) -> tuple[int, int] | str:
    """Test functions the PR's diff adds and removes, or a few words saying why they could not be counted.

    A count that cannot be made is shown as unknown, with its cause, and never
    stops a landing: the host refuses to print a very large diff, and that is
    not the PR's fault.
    """
    try:
        pattern = pr_tests.compile_pattern(cfg.test_pattern)
    except pr_tests.PrTestsError:
        return "test_name_pattern in PROJECT.md is not a regular expression"
    try:
        diff = run(["gh", "pr", "diff", str(number)])
    except SystemExit as failed:
        return "gh would not print the diff: " + str(failed).rsplit("failed: ", 1)[-1]
    return pr_tests.count_tests(diff, pattern, cfg.docs_globs)


def fetch_pr(number: int, cfg: Settings) -> dict:
    """One `gh pr view` call, annotated, plus how many merges the PR is behind the default branch."""
    data = read_json(["gh", "pr", "view", str(number), "--json", GH_FIELDS])
    if not isinstance(data, dict):
        sys.exit(f"land_plan: gh returned something other than one PR for #{number}")
    annotate_pr(data, cfg)
    data["tests"] = None if data["docs_only"] else read_test_count(number, cfg)
    behind = run(["gh", "api",
                  f"repos/{{owner}}/{{repo}}/compare/{cfg.default_branch}...{data['headRefOid']}",
                  "--jq", ".behind_by"]).strip()
    data["behind"] = int(behind) if behind.isdigit() else None
    return data


def read_strict(cfg: Settings) -> bool | None:
    """The up-to-date flag in the default branch's rules, read now; None if GitHub would not say."""
    try:
        return strict_from_rules(
            read_json(["gh", "api", f"repos/{{owner}}/{{repo}}/rules/branches/{cfg.default_branch}"]))
    except SystemExit:
        return None


def read_main_runs(cfg: Settings) -> dict[str, dict]:
    """The default branch's recent CI runs (one per push), keyed by commit.

    With no `ci_workflow` in PROJECT.md every push run on the branch is read,
    which is right for a repo with one workflow and noisy for one with many.
    """
    cmd = ["gh", "run", "list", "--branch", cfg.default_branch]
    if cfg.ci_workflow:
        cmd += ["--workflow", cfg.ci_workflow]
    cmd += ["--event", "push", "--limit", "50", "--json", MAIN_CI_FIELDS]
    runs = read_json(cmd)
    return latest_runs(runs if isinstance(runs, list) else [])


def main_tip(cfg: Settings) -> str:
    """The commit the default branch points at on GitHub."""
    return run(["gh", "api", f"repos/{{owner}}/{{repo}}/commits/{cfg.default_branch}",
                "--jq", ".sha"]).strip()


def print_main_ci(numbers: list[int], cfg: Settings) -> int:
    """`--main-ci`: the default branch's latest run, or the runs for the given merged PRs, oldest first."""
    pushes: list[tuple[str, str]] = []
    for n in numbers:
        pr = read_json(["gh", "pr", "view", str(n), "--json", "number,state,mergeCommit"])
        sha = (pr.get("mergeCommit") or {}).get("oid") if isinstance(pr, dict) else None
        if isinstance(pr, dict) and pr.get("state") == "MERGED" and sha:
            pushes.append((f"#{n}", sha))
        else:
            state = pr.get("state") if isinstance(pr, dict) else "unreadable"
            print(f"#{n} is {state}, not merged: not watched")
    if not numbers:
        pushes.append((cfg.default_branch, main_tip(cfg)))
    code, lines = main_ci_verdict(pushes, read_main_runs(cfg))
    print("\n".join(lines))
    return code


def print_waiting() -> int:
    """`--waiting`: what is waiting on the owner. A read that fails says so; the exit is always 0."""
    try:
        cfg = load_settings()
        issues = read_json(["gh", "issue", "list", "--label", GO_LIVE_LABEL, "--state", "open",
                            "--limit", "100", "--json", "number,title,body"])
        prs = read_json(["gh", "pr", "list", "--state", "open", "--limit", "100", "--json",
                         WAITING_PR_FIELDS])
    except SystemExit as failed:
        print(f"Waiting on you: could not read ({failed})")
        return 0
    print("\n".join(waiting_lines(issues if isinstance(issues, list) else [],
                                  prs if isinstance(prs, list) else [],
                                  datetime.now(timezone.utc), cfg)))
    return 0


def main_ci_now(cfg: Settings) -> str:
    """One word on the default branch's CI before a batch, so an already-red branch is seen before approval."""
    try:
        code, _ = main_ci_verdict([(cfg.default_branch, main_tip(cfg))], read_main_runs(cfg))
    except SystemExit:
        return "unknown (could not read)"
    return {MAIN_CI_GREEN: "green", MAIN_CI_RED: "RED", MAIN_CI_RUNNING: "running"}[code]


def print_table(prs: list[dict], cfg: Settings) -> None:
    """One markdown row per PR: state, head SHA, tier, docs-only, blind review, tests, protected paths, land plan."""
    print("| PR | state | base | head SHA | mergeState | tier | docs-only | blind review | tests | protected | land |")
    print("|---|---|---|---|---|---|---|---|---|---|---|")
    for pr in prs:
        state = pr["state"] + (" (hold)" if pr.get("held") else "")
        print(f"| #{pr['number']} | {state} | {pr['baseRefName']} | "
              f"{pr['headRefOid'][:8]} | {pr['mergeStateStatus']} | "
              f"{tier_label(pr['tier'])} | {'yes' if pr['docs_only'] else 'no'} | "
              f"{blind_review_cell(pr.get('body'))} | {tests_cell(pr, cfg)} | "
              f"{protected_cell(pr['paths'], cfg.bounds)} | {pr.get('land', ('', '-'))[1]} |")


def print_lane_notes(prs: list[dict], cfg: Settings) -> None:
    """Before the approval lines: what each lane decided without the owner, and its Go live issue."""
    print("\nFrom the PR bodies:")
    for pr in prs:
        n, body = pr["number"], pr.get("body")
        taken = needs_me_taken(body)
        print(f"  #{n} {NEEDS_ME_SECTION}: " + (str(len(taken)) if taken else "none listed"))
        for item in taken:
            print(f"      - {item}")
        issue = go_live_issue(body)
        if issue:
            print(f"  #{n} {GO_LIVE_SECTION}: {issue}")
        elif cfg.switch_registry and cfg.switch_registry in pr["paths"]:
            print(f"  #{n} FLAG: changes {cfg.switch_registry} and links no {GO_LIVE_SECTION} issue")
    for line in human_applies_flags(prs, cfg.bounds):
        print(f"  FLAG: {line}")


def print_approval_skeleton(prs: list[dict], cfg: Settings) -> None:
    """The "Ask once" lines, one per PR, with the full head SHA to approve."""
    print("\nApproval request (fill `Could break` from the diff):")
    prs = [pr for pr in prs if pr.get("land", ("", ""))[0] != "skip"]
    for pr in prs:
        reads = cfg.bounds.owner_reads(pr["paths"])
        review = blind_review_cell(pr.get("body"))
        tests = tests_cell(pr, cfg)
        print(f"  #{pr['number']} (Tier {tier_label(pr['tier'])}) at {pr['headRefOid']} — "
              f"{pr['title']}. Could break: <page, route or job>."
              + (f" {cfg.owner} reads: " + ", ".join(reads) if reads else "")
              + ("" if review == "PASS" else f" Blind review {review}.")
              + (f" Tests {tests}." if tests.startswith("FLAG") else ""))
    if len(prs) == 1:
        print(f"  {prs[0]['url']}")
    elif prs:
        print("  URLs: " + " ".join(p["url"] for p in prs))


def print_diffs(prs: list[dict], cfg: Settings) -> None:
    """Default mode only: fetch each head and show, in full, the diffs the owner reads.

    Those are the trust and human_applies paths. The secrets file is the
    exception: it is named, and its contents are never printed anywhere.
    """
    for pr in prs:
        reads = cfg.bounds.owner_reads(pr["paths"])
        if not reads:
            continue
        n = pr["number"]
        run(["git", "fetch", "-q", "origin", f"pull/{n}/head"])
        for path in reads:
            if is_secrets_file(path, cfg.secrets_file):
                print(f"\n=== #{n} protected: {path} — secrets file, diff withheld ===")
                continue
            print(f"\n=== #{n} protected diff: {path} [{cfg.bounds.tier_of(path)}] ===")
            print(run(["git", "diff", f"origin/{cfg.default_branch}...FETCH_HEAD", "--", path]).rstrip())


def print_deploy_plan(prs: list[dict], cfg: Settings) -> None:
    """Say what a merge means for production here, or that the batch is docs-only."""
    union_docs_only = all(pr["docs_only"] for pr in prs)
    if union_docs_only and any(pr.get("release_entry") for pr in prs):
        print(f"\nRelease: {RELEASE_ENTRY_LINE}.")
        return
    if union_docs_only:
        print(f"\nRelease: none needed — {DOCS_ONLY_LINE}.")
        return
    if cfg.merge_deploys:
        print("\nRelease: merging deploys here (PROJECT.md 'Release'). Each merge is itself a release, "
              f"and {cfg.owner} checks production after it.")
    else:
        print("\nRelease: merging does not deploy (PROJECT.md 'Release'); each PR lands pending "
              f"release, and /land release checks production after {cfg.owner} releases.")
    for pr in prs:
        if pr["docs_only"]:
            print(f"  #{pr['number']}: docs-only, nothing to release.")


class _Parser(argparse.ArgumentParser):
    """argparse exits 2 on a usage error; keep 2 for REFUSE and use 1 here."""

    def error(self, message: str) -> None:
        """Print the usage line and exit 1 with the message."""
        self.print_usage(sys.stderr)
        sys.exit(f"land_plan: {message}")


def main(argv: list[str] | None = None) -> int:
    """Parse the arguments, print the report, return the exit code (module docstring)."""
    ap = _Parser(description=(__doc__ or "").strip().splitlines()[0])
    ap.add_argument("numbers", nargs="*", type=int, metavar="PR")
    ap.add_argument("--dry-run", action="store_true",
                    help="gh only: no git fetch, no diffs")
    ap.add_argument("--waiting", action="store_true",
                    help="print \"Waiting on you\"; takes no PR numbers; always exits 0")
    ap.add_argument("--main-ci", action="store_true",
                    help="the default branch's latest CI run, or its runs for the given merged PRs")
    args = ap.parse_args(argv)
    if args.waiting and args.numbers:
        ap.error("--waiting takes no PR numbers")
    if args.waiting:
        return print_waiting()
    cfg = load_settings()
    if not cfg.required_check:
        sys.exit("land_plan: PROJECT.md does not set ci_check_name, the one check a PR must pass to merge")
    if args.main_ci:
        return print_main_ci(args.numbers, cfg)
    if not args.numbers:
        ap.error("give at least one PR number, or --waiting or --main-ci")

    prs = [fetch_pr(n, cfg) for n in args.numbers]
    strict = read_strict(cfg)
    for pr in prs:
        pr["land"] = landing_plan(pr, strict, cfg)
    mode = "dry-run (no git, no diffs)" if args.dry_run else "preflight"
    print(f"land_plan {mode}: {len(prs)} PR{'s' if len(prs) > 1 else ''} in landing order")
    print(f"Up-to-date rule on {cfg.default_branch}: "
          + {True: "on (GitHub refuses a behind PR, so each one is updated first)",
             False: "off (a green PR merges as it is)",
             None: "unknown (could not read the branch rules)"}[strict])
    print(f"Main CI before this batch: {main_ci_now(cfg)}\n")
    print_table(prs, cfg)

    ok, reasons = batch_verdict(prs, args.numbers, cfg)
    if not args.dry_run:
        print_diffs(prs, cfg)
    print_deploy_plan(prs, cfg)
    print_lane_notes(prs, cfg)
    if ok:
        print_approval_skeleton(prs, cfg)
        print("\nVERDICT: OK — one approval request for the PRs above at those head SHAs.")
        left_out = not_landing(prs)
        if left_out:
            print("Not landing: " + "; ".join(left_out))
        return 0
    print("\nVERDICT: REFUSE — touch nothing:")
    for r in reasons:
        print(f"  - {r}")
    return 2


if __name__ == "__main__":
    sys.exit(main())
