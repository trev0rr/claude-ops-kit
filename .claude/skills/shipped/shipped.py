#!/usr/bin/env python3
"""Read-only status report for /shipped: where every change stands, by stage.

Why this exists
---------------
"Done" hides six different states, and a status that mixes them up gets acted
on wrongly. A change is:

    Built                  its PR is open
    Merged                 it is on the default branch
    Released               a deploy carries it
    Switched on            its switch is on
    Data synced            the data it needs is in production
    Checked on production  someone has looked at the real thing

A merged PR is not live, and a finished run is not published. This script
answers "where does everything stand" with evidence: it names the stage of
each change and the next step a person has to take by hand. "Data synced" is
skipped for a project whose PROJECT.md says it has no data step.

Every number comes from a command run this minute. Nothing is kept between
runs, because a status that is a day old is worse than none. A read that
fails is named under "Reads that failed" and shown as NOT READ in its table;
the others carry on, and no gap is ever filled with a guess.

What it reads
-------------
    the live commit          the `live_sha_command` fact in PROJECT.md
    is origin current        git ls-remote, compared with the local copy
    merged, not released     git log <live>..origin/<default branch>
    recently released        the last 10 commits at or before live, or --since
    PR titles and bodies     gh pr view, gh pr list
    go-live issues           gh issue list --label go-live
    worktrees                git worktree list
    untracked handoffs       git ls-files --others, in every worktree

It can see commits, PRs and issues. It cannot see a switch or a production
page. So it reports "Switched on", "Data synced" and "Checked on production"
only through a change's go-live issue: while that issue is open the change is
"Released, waiting on go-live #N" with the first unticked step, and once it is
closed the change is "Checked on production".

What it writes
--------------
One file: docs/status/<date>-shipped.md, in the main checkout, never in a
linked worktree (those get removed). It has a State section for the owner and
a "What's new" section in plain words for stakeholders. The plain lines come
from each PR's `## Release note` section and are refused when they hold an
internal word, a PR number, a commit hash, a file name or a switch name.

    shipped.py [--since YYYY-MM-DD]            run 1
    shipped.py --whats-new <file>              run 2, when run 1 asked for lines
    shipped.py --pending-notes                 for /land's release preparation

`--whats-new` takes `N: text` lines, N being a PR number; `N: skip` leaves a
change out of the stakeholder section.

It never fetches, merges, pushes, deploys, comments, labels or edits an issue,
and it never reads the secrets file or any variable store.

Exit codes: 0 = report written (failed reads are named inside it); 3 = lines
needed, nothing written; 4 = a supplied line broke a rule, nothing written;
5 = --pending-notes could not read what it needs; 1 = not inside a git
checkout, or PROJECT.md could not be read; 2 = a usage error, or a
--whats-new file that could not be opened.

Standard library only.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import shlex
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

# This script lives at .claude/skills/shipped/; the contract modules are in opskit/.
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "opskit"))

import boundaries  # noqa: E402
import project  # noqa: E402

#: The six stages of done, in order. The wording is fixed.
STAGES = ("Built", "Merged", "Released", "Switched on", "Data synced", "Checked on production")
BUILT, MERGED, RELEASED, SWITCHED_ON, DATA_SYNCED, CHECKED = STAGES

RUN_TIMEOUT_S = 60
RECENT_RELEASED = 10
STEP_LIMIT = 100
HOLD_LABEL = "hold"
CHORE_LABEL = "chore"
GO_LIVE_LABEL = "go-live"
RELEASE_NOTE_SECTION = "Release note"
GO_LIVE_SECTION = "Go live"
PR_FIELDS = "number,title,body,labels,createdAt,isDraft,files"
UNREADABLE = "UNREADABLE"
#: What a table or a line shows in place of something this run could not read.
NOT_READ = "NOT READ"

_PR_IN_SUBJECT = re.compile(r"\(#(\d+)\)\s*$")
_SHA = re.compile(r"\b[0-9a-f]{7,40}\b")
_CHECK_OPEN = re.compile(r"^\s*[-*] \[ \]\s*(.*)$")
_CHECK_DONE = re.compile(r"^\s*[-*] \[[xX]\]")
_ISSUE_LINK = re.compile(r"(?:#|/issues/)(\d+)")
_SUPPLIED = re.compile(r"^\s*#?(\d+)\s*:\s*(.+?)\s*$")

# What a stakeholder line may not hold, besides the project's own internal words.
_NUMBER_REF = re.compile(r"#\d+")
_HEX = re.compile(r"\b[0-9a-fA-F]{7,40}\b")
_CODE_FILE = re.compile(
    r"(?<![\w/.-])[\w./-]+\.(?:py|pyi|js|jsx|ts|tsx|json|ya?ml|toml|md|html?|css|sh|sql|rb|go|rs|"
    r"java|kt|c|h|cpp|cs|php|ini|cfg|lock)\b", re.I)
_CAPS_NAME = re.compile(r"\b[A-Z][A-Z0-9]*_[A-Z0-9_]*[A-Z0-9]\b")


@dataclass
class Row:
    """One commit on the default branch, with its PR when it has one."""

    sha: str
    subject: str
    pr: int | None
    released: bool
    docs_only: bool = False
    title: str = ""
    body: str | None = None  # None means the PR's details were not read
    labels: tuple[str, ...] = ()


@dataclass
class Issue:
    """A go-live issue: its checklist counts and the first step still open."""

    number: int
    title: str
    state: str  # "OPEN", "CLOSED" or UNREADABLE
    todo: int = 0
    done: int = 0
    next_step: str = ""


@dataclass
class Report:
    """Everything one run read. A field left at None was not read; `failed` says why."""

    branch: str
    live: str | None = None
    live_note: str = ""
    fresh: bool | None = None
    rows: list[Row] | None = None
    open_prs: list[dict] | None = None
    open_issues: list[Issue] | None = None
    issues: dict[int, Issue] = field(default_factory=dict)
    worktrees: list[dict] | None = None
    untracked: list[tuple[str, str]] = field(default_factory=list)
    failed: dict[str, str] = field(default_factory=dict)

    def fail(self, label: str, why: str) -> None:
        """Record a read that failed, once per label."""
        self.failed.setdefault(label, why)


# --- pure helpers ---

def pr_number(subject: str) -> int | None:
    """The PR a squash commit came from: the trailing `(#N)` of its subject."""
    found = _PR_IN_SUBJECT.search(subject)
    return int(found.group(1)) if found else None


def first_sha(text: str) -> str | None:
    """The first token of 7 to 40 hex characters in a command's output."""
    found = _SHA.search(text)
    return found.group(0) if found else None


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
    """The text under the first heading that starts with `title`, or None when there is none.

    It runs to the next heading of equal or higher level. A line inside a
    fenced block is never a heading: a pasted diff can start a line with `#`.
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


def release_note(body: str | None) -> str | None:
    """The one plain line a PR body carries under `## Release note`, or None."""
    section = body_section(body, RELEASE_NOTE_SECTION)
    for line in (section or "").splitlines():
        text = re.sub(r"^\s*[-*]\s+", "", line).strip()
        if text:
            return text
    return None


def go_live_link(body: str | None) -> int | None:
    """The issue number a PR body links under `## Go live`, or None."""
    found = _ISSUE_LINK.search(body_section(body, GO_LIVE_SECTION) or "")
    return int(found.group(1)) if found else None


def checklist(body: str | None) -> tuple[int, int, str]:
    """A go-live issue's checklist: `(open steps, ticked steps, first open step)`.

    The first open step is the next thing a person does by hand. It is cut to
    about STEP_LIMIT characters so it fits a table cell and a phone screen.
    """
    todo = done = 0
    first = ""
    for line in (body or "").splitlines():
        open_step = _CHECK_OPEN.match(line)
        if open_step:
            todo += 1
            if not first:
                first = open_step.group(1).replace("**", "").strip()
        elif _CHECK_DONE.match(line):
            done += 1
    if len(first) > STEP_LIMIT:
        first = first[:STEP_LIMIT].rstrip() + "..."
    return todo, done, first


def issue_from(record: dict) -> Issue:
    """Build an Issue from one `gh issue` JSON record."""
    todo, done, first = checklist(record.get("body"))
    return Issue(number=int(record["number"]), title=record.get("title") or "",
                 state=(record.get("state") or "OPEN").upper(), todo=todo, done=done, next_step=first)


def stage_of(released: bool, link: int | None, issue: Issue | None,
             docs_only: bool = False) -> tuple[str, str]:
    """`(stage, next hand step)` for one merged change.

    This script sees commits and issues, not switches or pages, so the three
    last stages are reported only through the change's go-live issue: open
    means still waiting on a hand step, closed means checked on production.
    """
    if not released:
        if docs_only:
            return f"{MERGED} (docs-only: nothing to release)", "none"
        return MERGED, "release it (PROJECT.md, Release)"
    if link is None:
        return f"{RELEASED}: nothing to switch on", "check it on production"
    if issue is None or issue.state == UNREADABLE:
        return f"{RELEASED}, go-live #{link} could not be read", f"read go-live #{link}"
    if issue.state == "CLOSED":
        return f"{CHECKED} (go-live #{link} closed)", "none"
    step = issue.next_step or f"close go-live #{link} once it is checked on production"
    return f"{RELEASED}, waiting on go-live #{link}: {step}", step


def lint(text: str, internal_words: list[str]) -> tuple[str, str] | None:
    """Why a line may not go to stakeholders, as `(kind, what was found)`, or None when it may.

    Refused: one of the project's internal words (whole word, any case), a
    `#123` reference, a commit hash, a file name with a code ending, and an
    ALL_CAPS_NAME with an underscore (a switch or a constant). A hash here is
    7 to 40 hex characters holding both a digit and a letter, so an ordinary
    word or a plain number is not mistaken for one.
    """
    for word in internal_words:
        if re.search(r"(?<!\w)" + re.escape(word) + r"(?!\w)", text, re.I):
            return "internal word", word
    found = _NUMBER_REF.search(text)
    if found:
        return "PR or issue number", found.group(0)
    for token in _HEX.findall(text):
        if re.search(r"[0-9]", token) and re.search(r"[a-fA-F]", token):
            return "commit hash", token
    found = _CODE_FILE.search(text)
    if found:
        return "file name", found.group(0)
    found = _CAPS_NAME.search(text)
    if found:
        return "switch or constant name", found.group(0)
    return None


def parse_supplied(text: str) -> dict[int, str]:
    """`N: text` lines from a --whats-new file, keyed by PR number. Other lines are skipped."""
    lines: dict[int, str] = {}
    for raw in text.splitlines():
        found = _SUPPLIED.match(raw)
        if found:
            lines[int(found.group(1))] = found.group(2)
    return lines


def site_lines(rows: list[Row], supplied: dict[int, str],
               internal_words: list[str]) -> tuple[list[tuple[int, str]], list[str], list[str]]:
    """The stakeholder lines: `(lines, lines still needed, supplied lines that broke a rule)`.

    One line per released PR that is not labelled chore. A supplied line wins
    over the PR's own release note, and passes through the identical lint. A
    PR whose details were not read is left out; that failed read is named
    elsewhere, and no line is invented for it.
    """
    lines: list[tuple[int, str]] = []
    needed: list[str] = []
    broken: list[str] = []
    for row in rows:
        if not row.released or row.pr is None or CHORE_LABEL in row.labels:
            continue
        if row.pr in supplied:
            text = supplied[row.pr]
            if text.strip().lower() == "skip":
                continue
            bad = lint(text, internal_words)
            if bad:
                broken.append(f"{row.pr}: {bad[0]} `{bad[1]}`")
            else:
                lines.append((row.pr, text))
            continue
        if row.body is None:
            continue
        note = release_note(row.body)
        if not note:
            needed.append(f"{row.pr}: {row.title or row.subject} (no `## {RELEASE_NOTE_SECTION}` section)")
            continue
        bad = lint(note, internal_words)
        if bad:
            needed.append(f"{row.pr}: {row.title or row.subject} (its release note was refused: "
                          f"{bad[0]} `{bad[1]}`)")
        else:
            lines.append((row.pr, note))
    return lines, needed, broken


def is_docs_only(paths: list[str], globs: list[str], release_file: str) -> bool:
    """Whether a commit changed docs only, so that no release is needed for it.

    An empty file list is not docs-only, and neither is a change to the
    release file: the version it carries reaches production only with a deploy.
    """
    if not paths or (release_file and release_file in paths):
        return False
    return all(any(boundaries.matches(glob, path) for glob in globs) for path in paths)


def next_action(*, branch: str, fresh: bool | None, go_live_why: str, open_issues: list[Issue],
                pending: int | None, pending_why: str, merge_deploys: bool, open_why: str,
                old_open: int, waiting_days: int) -> str:
    """The one thing to do next, the earliest that applies.

    Order: fetch a stale origin; the first open go-live step; release what is
    merged; land what has waited too long; else nothing. A read this depends
    on that failed gives "cannot tell" at its place in that order, never a
    guess. The `*_why` arguments are empty when their read worked.
    """
    if fresh is False:
        return f"git fetch origin (the local copy of origin/{branch} is behind the remote)"
    if go_live_why:
        return f"cannot tell what is pending ({go_live_why})"
    for issue in sorted(open_issues, key=lambda i: i.number):
        step = issue.next_step or "close it once it is checked on production"
        return f"go-live #{issue.number}: {step}"
    if pending is None:
        return f"cannot tell what is pending ({pending_why})"
    if pending and not merge_deploys:
        return f"release: {pending} merged PR{'s are' if pending != 1 else ' is'} waiting"
    if open_why:
        return f"cannot tell what is pending ({open_why})"
    if old_open:
        return (f"land: {old_open} open PR{'s' if old_open != 1 else ''} older than "
                f"{waiting_days} day{'s' if waiting_days != 1 else ''}")
    return "nothing waiting"


def tier_label(tier: str) -> str:
    """A landing tier as the State table shows it."""
    return {"frozen": "FROZEN", "tier2": "2", "tier1": "1"}.get(tier, "?")


def age_days(stamp: str | None, now: dt.datetime) -> int | None:
    """Whole days since an ISO timestamp, or None when it cannot be read."""
    try:
        made = dt.datetime.fromisoformat((stamp or "").replace("Z", "+00:00"))
    except ValueError:
        return None
    if made.tzinfo is None:
        made = made.replace(tzinfo=dt.timezone.utc)
    return (now - made).days


def label_names(record: dict) -> tuple[str, ...]:
    """The label names on one `gh` PR record."""
    return tuple(item.get("name", "") for item in record.get("labels") or [] if isinstance(item, dict))


# --- reads (each one may fail alone) ---

def _run(args: list[str], cwd: Path, rep: Report, label: str) -> str | None:
    """Run one command and return its output; on any failure record it under `label` and return None."""
    try:
        done = subprocess.run(args, cwd=cwd, capture_output=True, text=True, timeout=RUN_TIMEOUT_S,
                              check=False)
    except FileNotFoundError:
        rep.fail(label, f"`{args[0]}` was not found on PATH")
        return None
    except subprocess.TimeoutExpired:
        rep.fail(label, f"`{args[0]}` did not answer in {RUN_TIMEOUT_S}s")
        return None
    except OSError as exc:
        rep.fail(label, f"`{args[0]}` could not start ({type(exc).__name__})")
        return None
    if done.returncode != 0:
        tail = (done.stderr or done.stdout).strip().splitlines()
        rep.fail(label, tail[-1] if tail else f"`{args[0]}` exited {done.returncode}")
        return None
    return done.stdout


def _json(text: str | None, rep: Report, label: str) -> object | None:
    """Parse a command's JSON output; a parse failure is a failed read."""
    if text is None:
        return None
    try:
        return json.loads(text)
    except ValueError:
        rep.fail(label, "the answer was not JSON")
        return None


def read_live(root: Path, facts: project.Facts, rep: Report) -> None:
    """Find the commit that is live in production.

    The project's own command says. With no command, a project whose merges
    deploy by themselves has the default branch's tip as live; any other
    project's live commit is simply not known, and nothing is guessed.
    """
    command = facts.get("live_sha_command")
    if not command:
        if facts.flag("merge_deploys"):
            tip = _run(["git", "rev-parse", f"origin/{rep.branch}"], root, rep, "live commit")
            if tip:
                rep.live = tip.strip()
                rep.live_note = "merges deploy by themselves, so the default branch's tip is live"
            else:
                rep.live_note = "not known (origin's default branch could not be read)"
            return
        rep.live_note = "not known (no live_sha_command in PROJECT.md)"
        return
    try:
        args = shlex.split(command)
    except ValueError:
        args = []
    if not args:
        rep.fail("live commit", "the live_sha_command in PROJECT.md could not be split into a command")
        rep.live_note = "not known (live_sha_command could not be run)"
        return
    out = _run(args, root, rep, "live commit")
    sha = first_sha(out or "")
    if not sha:
        if out is not None:
            rep.fail("live commit", "live_sha_command printed no commit")
        rep.live_note = "not known (live_sha_command gave no commit)"
        return
    full = subprocess.run(["git", "rev-parse", "--verify", "--quiet", f"{sha}^{{commit}}"], cwd=root,
                          capture_output=True, text=True, check=False)
    if full.returncode != 0 or not full.stdout.strip():
        rep.fail("live commit", f"{sha[:8]} is live but is not in this checkout (git fetch origin)")
        rep.live_note = f"not known ({sha[:8]} is live but is not in this checkout)"
        return
    rep.live = full.stdout.strip()


def read_freshness(root: Path, rep: Report) -> None:
    """Compare the local copy of origin's default branch with the remote. Never fetches."""
    remote = _run(["git", "ls-remote", "origin", rep.branch], root, rep, "origin freshness")
    local = _run(["git", "rev-parse", f"origin/{rep.branch}"], root, rep, "origin freshness")
    if remote is None or local is None:
        return
    heads = [line.split()[0] for line in remote.splitlines()
             if line.strip() and line.split()[-1] == f"refs/heads/{rep.branch}"]
    if not heads:
        rep.fail("origin freshness", f"the remote has no branch {rep.branch}")
        return
    rep.fresh = heads[0] == local.strip()


def _log_rows(text: str, released: bool) -> list[Row]:
    """Turn `sha<TAB>subject` lines into rows."""
    rows = []
    for line in text.splitlines():
        sha, _, subject = line.partition("\t")
        if sha:
            rows.append(Row(sha=sha, subject=subject, pr=pr_number(subject), released=released))
    return rows


def read_commits(root: Path, facts: project.Facts, rep: Report, since: dt.date | None) -> None:
    """List what is merged but not released, and what was released recently.

    Needs the live commit. Without one the list stays unread, and the report
    says it cannot tell what is pending.
    """
    if rep.live is None:
        rep.fail("merged, not released", f"the live commit is {rep.live_note or 'not known'}")
        return
    label = "merged, not released"
    tip = f"origin/{rep.branch}"
    ancestor = subprocess.run(["git", "merge-base", "--is-ancestor", rep.live, tip], cwd=root,
                              capture_output=True, text=True, check=False)
    if ancestor.returncode != 0:
        rep.fail(label, f"the live commit {rep.live[:8]} is not on {tip}")
        return
    pending_text = _run(["git", "log", "--reverse", "--format=%H%x09%s", f"{rep.live}..{tip}"],
                        root, rep, label)
    if pending_text is None:
        return
    pending = _log_rows(pending_text, released=False)
    waiting = {row.sha for row in pending}
    if since is not None:
        window = _run(["git", "log", "--reverse", "--first-parent", f"--since={since.isoformat()}T00:00:00Z",
                       "--format=%H%x09%s", tip], root, rep, "recently released")
        rows = [Row(sha=r.sha, subject=r.subject, pr=r.pr, released=r.sha not in waiting)
                for r in _log_rows(window or "", released=True)]
        rows += [row for row in pending if row.sha not in {r.sha for r in rows}]
    else:
        recent = _run(["git", "log", "--first-parent", "-n", str(RECENT_RELEASED), "--format=%H%x09%s",
                       rep.live], root, rep, "recently released")
        rows = list(reversed(_log_rows(recent or "", released=True))) + pending
    globs = facts.list("docs_only_globs")
    release_file = facts.get("release_file")
    for row in rows:
        if row.released:
            continue
        names = _run(["git", "show", "--name-only", "--format=", row.sha], root, rep, "changed files")
        if names is not None:
            row.docs_only = is_docs_only([n for n in names.splitlines() if n.strip()], globs, release_file)
    rep.rows = rows


def read_prs(root: Path, bounds: boundaries.Boundaries | None, rep: Report) -> None:
    """Read the title, body and labels of each listed PR, and the open PRs."""
    for row in rep.rows or []:
        if row.pr is None:
            continue
        if rep.failed.get("PR details", "").endswith("was not found on PATH"):
            break  # no gh at all: asking again for each PR would only repeat the failure
        record = _json(_run(["gh", "pr", "view", str(row.pr), "--json", PR_FIELDS], root, rep, "PR details"),
                       rep, "PR details")
        if isinstance(record, dict):
            row.title = record.get("title") or ""
            row.body = record.get("body") or ""
            row.labels = label_names(record)
    listed = _json(_run(["gh", "pr", "list", "--state", "open", "--limit", "100", "--json", PR_FIELDS],
                        root, rep, "open PRs"), rep, "open PRs")
    if not isinstance(listed, list):
        return
    now = dt.datetime.now(dt.timezone.utc)
    rep.open_prs = []
    for record in sorted(listed, key=lambda r: r.get("number", 0)):
        paths = [f.get("path", "") for f in record.get("files") or [] if isinstance(f, dict)]
        labels = label_names(record)
        rep.open_prs.append({
            "number": record.get("number"),
            "title": record.get("title") or "",
            "tier": tier_label(bounds.landing_tier(paths)) if bounds is not None else "?",
            "age": age_days(record.get("createdAt"), now),
            "held": HOLD_LABEL in labels,
            "draft": bool(record.get("isDraft")),
        })


def read_go_live(root: Path, rep: Report) -> None:
    """Read the open go-live issues, then any issue a listed PR links that is not among them."""
    listed = _json(_run(["gh", "issue", "list", "--label", GO_LIVE_LABEL, "--state", "open", "--limit", "100",
                         "--json", "number,title,body"], root, rep, "go-live issues"), rep, "go-live issues")
    if isinstance(listed, list):
        rep.open_issues = [issue_from({**record, "state": "OPEN"}) for record in listed]
        rep.issues = {issue.number: issue for issue in rep.open_issues}
    for row in rep.rows or []:
        link = go_live_link(row.body)
        if link is None or link in rep.issues:
            continue
        record = _json(_run(["gh", "issue", "view", str(link), "--json", "number,title,body,state"],
                            root, rep, f"go-live #{link}"), rep, f"go-live #{link}")
        rep.issues[link] = (issue_from(record) if isinstance(record, dict)
                            else Issue(number=link, title="", state=UNREADABLE))


def parse_worktrees(text: str) -> list[dict]:
    """Rows of `git worktree list --porcelain`: path, branch, and whether a session holds it."""
    rows: list[dict] = []
    current: dict | None = None
    for line in [*text.splitlines(), ""]:
        if line.startswith("worktree "):
            current = {"path": line[len("worktree "):], "branch": "", "locked": False, "detached": False}
        elif current is not None and line.startswith("branch refs/heads/"):
            current["branch"] = line[len("branch refs/heads/"):]
        elif current is not None and line.startswith("locked"):
            current["locked"] = True
        elif current is not None and line.strip() == "detached":
            current["detached"] = True
        elif not line.strip() and current is not None:
            rows.append(current)
            current = None
    return rows


def read_worktrees(root: Path, rep: Report) -> None:
    """List the worktrees, and the untracked handoffs and plans sitting in each."""
    text = _run(["git", "worktree", "list", "--porcelain"], root, rep, "worktrees")
    if text is None:
        return
    rep.worktrees = parse_worktrees(text)
    for tree in rep.worktrees:
        if not Path(tree["path"]).is_dir():
            continue
        names = _run(["git", "-C", tree["path"], "ls-files", "--others", "--exclude-standard", "--",
                      "docs/handoffs", "docs/plans"], root, rep, "untracked handoffs")
        for name in (names or "").splitlines():
            if name.strip():
                rep.untracked.append((tree["path"], name.strip()))


def main_checkout(root: Path, rep: Report) -> Path:
    """The main checkout: the first row of the worktree list. The report is written there."""
    if rep.worktrees:
        return Path(rep.worktrees[0]["path"])
    return root


# --- rendering ---

def _cell(text: object, limit: int = 110) -> str:
    """One table cell: no pipes or line breaks, cut to `limit` characters."""
    flat = " ".join(str(text).replace("|", "/").split())
    return flat if len(flat) <= limit else flat[: limit - 3].rstrip() + "..."


def _table(head: list[str], rows: list[list[object]]) -> list[str]:
    """A markdown table."""
    lines = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    lines += ["| " + " | ".join(_cell(cell) for cell in row) + " |" for row in rows]
    return lines


def row_stage(row: Row, rep: Report) -> tuple[str, str]:
    """`(stage, next hand step)` for one row, through its go-live issue when it links one.

    A released PR whose body was not read may link a go-live issue this run
    never saw, so its later stages are reported as not read, never assumed.
    """
    if row.released and row.pr is not None and row.body is None:
        return f"{RELEASED} (PR details {NOT_READ}, so its go-live issue is not known)", "cannot tell"
    link = go_live_link(row.body)
    return stage_of(row.released, link, rep.issues.get(link) if link is not None else None, row.docs_only)


def render_state(rep: Report, facts: project.Facts, date: str) -> str:
    """The State section: numbers and commits for the owner, no narrative."""
    out = [f"# Status {date}", "",
           "Stages, in order: " + ", ".join(STAGES) + "."]
    if not facts.flag("has_data_step"):
        out.append(f'"{DATA_SYNCED}" is skipped: this project has no data step.')
    out += ["A merged PR is not live, and a finished run is not published.", "", "## State", ""]
    out.append("Live commit: " + (f"`{rep.live[:8]}`" + (f" ({rep.live_note})" if rep.live_note else "")
                                  if rep.live else rep.live_note or "not known"))
    fresh = {True: "current", False: "BEHIND the remote: run `git fetch origin`",
             None: NOT_READ}[rep.fresh]
    out += [f"origin/{rep.branch}: {fresh}", "", "### Merged PRs", ""]
    if rep.rows is None:
        out.append(NOT_READ)
    elif not rep.rows:
        out.append("None in this window.")
    else:
        body = []
        for row in rep.rows:
            stage, step = row_stage(row, rep)
            body.append([f"#{row.pr}" if row.pr else "no PR", row.title or row.subject, f"`{row.sha[:8]}`",
                         stage, step])
        out += _table(["PR", "Title", "Commit", "Stage", "Next hand step"], body)
    out += ["", "### Open PRs", ""]
    if rep.open_prs is None:
        out.append(NOT_READ)
    elif not rep.open_prs:
        out.append("None.")
    else:
        out += _table(["PR", "Title", "Stage", "Tier", "Age (days)", "Held"],
                      [[f"#{pr['number']}", pr["title"], BUILT + (" (draft)" if pr["draft"] else ""), pr["tier"],
                        "?" if pr["age"] is None else pr["age"], "HELD" if pr["held"] else "-"]
                       for pr in rep.open_prs])
    out += ["", "### Go-live issues", ""]
    if rep.open_issues is None:
        out.append(NOT_READ)
    elif not rep.open_issues:
        out.append("None open.")
    else:
        out += _table(["Issue", "Title", "Steps open", "Next hand step"],
                      [[f"#{issue.number}", issue.title, f"{issue.todo} of {issue.todo + issue.done}",
                        issue.next_step or "close it once it is checked on production"]
                       for issue in sorted(rep.open_issues, key=lambda i: i.number)])
    out += ["", "### Worktrees", ""]
    if rep.worktrees is None:
        out.append(NOT_READ)
    else:
        out += _table(["Path", "Branch", "State"],
                      [[tree["path"], tree["branch"] or "(detached)",
                        "a session is running" if tree["locked"] else "idle"] for tree in rep.worktrees])
    out += ["", "### Untracked handoffs and plans", ""]
    out += [f"- {path}: `{name}`" for path, name in rep.untracked] or ["None."]
    out += ["", "### Reads that failed", ""]
    out += [f"- {label}: {why}" for label, why in rep.failed.items()] or ["None."]
    return "\n".join(out)


def unread_released(rep: Report) -> list[Row]:
    """Released PRs whose title and body this run could not read."""
    return [row for row in rep.rows or [] if row.released and row.pr is not None and row.body is None]


def waiting_line(rep: Report, lines: dict[int, str]) -> str:
    """The closing stakeholder line: what is released but still waits on a hand step.

    When the reads behind it failed it says NOT READ. It never says "nothing
    is waiting" on the strength of something it could not see.
    """
    if rep.rows is None:
        return f"{NOT_READ}: what is released and what is waiting ({rep.live_note or 'the live commit is not known'})."
    if rep.open_issues is None or unread_released(rep):
        return f"{NOT_READ}: what is waiting to be switched on (PR details or go-live issues could not be read)."
    waiting = []
    for row in rep.rows:
        link = go_live_link(row.body)
        issue = rep.issues.get(link) if link is not None else None
        if row.released and issue is not None and issue.state == "OPEN":
            waiting.append(row)
    if not waiting:
        return "Nothing released is waiting to be switched on."
    named = [f'"{lines[row.pr]}"' for row in waiting if row.pr in lines]
    count = f"{len(waiting)} released change{'s are' if len(waiting) != 1 else ' is'} not switched on yet"
    return count + (": " + "; ".join(named) if named else ".")


def render_site(rep: Report, lines: list[tuple[int, str]]) -> str:
    """The "What's new" section: plain lines for stakeholders, written to be pasted."""
    out = ["## What's new", ""]
    out += [f"- {text}" for _, text in lines]
    unread = unread_released(rep)
    if unread:
        out.append(f"- {NOT_READ}: {len(unread)} released PR{'s' if len(unread) != 1 else ''}; "
                   "no line is written for a change that could not be read.")
    elif rep.rows is not None and not lines:
        out.append("- Nothing new is live in this window.")
    out += ["", waiting_line(rep, dict(lines))]
    return "\n".join(out)


def gather(root: Path, facts: project.Facts, since: dt.date | None) -> Report:
    """Run every read. None of them stops the others."""
    rep = Report(branch=facts.get("default_branch", "main"))
    try:
        bounds: boundaries.Boundaries | None = boundaries.load(root)
    except boundaries.BoundariesError as exc:
        bounds = None
        rep.fail("boundaries.yaml", str(exc))
    read_freshness(root, rep)
    read_live(root, facts, rep)
    read_commits(root, facts, rep, since)
    read_prs(root, bounds, rep)
    read_go_live(root, rep)
    read_worktrees(root, rep)
    return rep


def report_next(rep: Report, facts: project.Facts) -> str:
    """Feed what was read into next_action."""
    waiting_days = facts.number("waiting_pr_days", 3)
    old = [pr for pr in rep.open_prs or []
           if not pr["held"] and not pr["draft"] and pr["age"] is not None and pr["age"] > waiting_days]
    pending = None if rep.rows is None else sum(
        1 for row in rep.rows if not row.released and not row.docs_only)
    return next_action(
        branch=rep.branch, fresh=rep.fresh,
        go_live_why="" if rep.open_issues is not None else "go-live issues: " + rep.failed.get(
            "go-live issues", "not read"),
        open_issues=rep.open_issues or [],
        pending=pending,
        pending_why=rep.failed.get("merged, not released", rep.live_note or "not read"),
        merge_deploys=facts.flag("merge_deploys"),
        open_why="" if rep.open_prs is not None else "open PRs: " + rep.failed.get("open PRs", "not read"),
        old_open=len(old), waiting_days=waiting_days)


def pending_notes(root: Path, facts: project.Facts) -> int:
    """`--pending-notes`: one line per merged, unreleased change, for the release entry.

    `key<TAB>label or -<TAB>release note or MISSING`, the key being the PR
    number or, for a commit with no PR, its first 8 characters.
    """
    rep = Report(branch=facts.get("default_branch", "main"))
    read_live(root, facts, rep)
    read_commits(root, facts, rep, None)
    if rep.rows is None:
        why = rep.failed.get("merged, not released") or rep.live_note or "not read"
        print(f"could not read what is pending: {why}")
        return 5
    read_prs(root, None, rep)
    for row in rep.rows:
        if row.released:
            continue
        key = str(row.pr) if row.pr is not None else row.sha[:8]
        label = next((name for name in row.labels if name in ("feature", CHORE_LABEL)), "-")
        print(f"{key}\t{label}\t{release_note(row.body) or 'MISSING'}")
    return 0


def since_date(text: str) -> dt.date:
    """Parse --since, refusing anything that is not YYYY-MM-DD or that lies in the future.

    git does not refuse a year it cannot read; it quietly lists the whole
    history. A mistyped year would then pass for a window, so it is refused here.
    """
    try:
        parsed = dt.date.fromisoformat(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{text!r} is not a date like 2030-01-31") from None
    if parsed > dt.date.today() + dt.timedelta(days=1):
        raise argparse.ArgumentTypeError(f"{text!r} is in the future")
    return parsed


def main(argv: list[str] | None = None) -> int:
    """Read everything, lint the stakeholder lines, write the report, print the summary."""
    parser = argparse.ArgumentParser(description="Read-only status report: every change by stage.")
    parser.add_argument("--since", type=since_date, metavar="YYYY-MM-DD",
                        help="list every commit on the default branch from this UTC date on")
    parser.add_argument("--whats-new", metavar="FILE",
                        help="`N: text` lines that replace or supply a PR's stakeholder line")
    parser.add_argument("--pending-notes", action="store_true",
                        help="print merged, unreleased PRs with their release notes, and write nothing")
    args = parser.parse_args(argv)
    try:
        root = project.repo_root()
        facts = project.load_facts(root)
    except project.ProjectError as exc:
        print(f"STOP: {exc}")
        return 1
    if args.pending_notes:
        return pending_notes(root, facts)

    supplied: dict[int, str] = {}
    if args.whats_new:
        try:
            supplied = parse_supplied(Path(args.whats_new).read_text(encoding="utf-8"))
        except OSError as exc:
            print(f"STOP: {args.whats_new} could not be read ({type(exc).__name__})")
            return 2
    rep = gather(root, facts, args.since)
    lines, needed, broken = site_lines(rep.rows or [], supplied, facts.list("internal_words"))
    if broken:
        print("A supplied line broke a rule; nothing was written. Rewrite only these:")
        for item in broken:
            print(f"  {item}")
        return 4
    if needed:
        print("Lines needed; nothing was written. Write one plain line for each, as `N: text`,")
        print("in a file, and run again with --whats-new <file> (`N: skip` leaves one out):")
        for item in needed:
            print(f"  {item}")
        return 3

    date = dt.date.today().isoformat()
    site = render_site(rep, lines)
    target = main_checkout(root, rep) / "docs" / "status" / f"{date}-shipped.md"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(render_state(rep, facts, date) + "\n\n" + site + "\n", encoding="utf-8")
    print(site)
    for label, why in rep.failed.items():
        print(f"Could not read {label}: {why}")
    print(f"Report: {target}")
    print(f"Next: {report_next(rep, facts)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
