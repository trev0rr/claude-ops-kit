---
name: shipped
description: Read-only status report by stage. Use for "/shipped", "what's been done", "what shipped", "what's live", "what's waiting to release", "status for the team" - any request to see where each change stands (Built, Merged, Released, Switched on, Data synced, Checked on production) and the next hand step. Reads the live commit, git, the code host and the worktrees; writes only docs/status/<date>-shipped.md in the main checkout. Never deploys, merges, pushes or fetches.
---

# Shipped

Answers "where does everything stand" with evidence, short enough to read on a phone, with a second half the owner can paste to stakeholders. Every number comes from a command run this minute. Nothing is remembered between runs, because a status that is a day old is worse than none.

## The six stages

Built, Merged, Released, Switched on, Data synced, Checked on production. **A merged PR is not live, and a finished run is not published.** Every line this skill prints names the stage and the next hand step. "Data synced" is skipped when `PROJECT.md` says `has_data_step: no`.

The helper can see commits, PRs and issues. It cannot see a switch or a production page. So the last three stages are read from a change's go-live issue: while that issue is open the change is "Released, waiting on go-live #N" with its first unticked step, and once the owner closes it the change is "Checked on production". Never promote a change past Released on any other evidence: the helper cannot see production, and a guess here is the "done" that was not.

A change with no go-live issue is shown as Released, with "check it on production" as its next step, until it leaves the window. Nothing records that check. If it is worth recording, the change wants a go-live issue.

## How to run

The helper does every read and the rendering: `.claude/skills/shipped/shipped.py`. Run it from inside the repo, from any lane.

1. **Run it plain:** `python3 .claude/skills/shipped/shipped.py`. For a longer look ("what shipped since the first of the month"), add `--since YYYY-MM-DD` and pass it again on the second run.
2. **Exit 3 means lines are needed.** The plain lines for stakeholders come from each released PR's `## Release note`. The helper lists every PR whose note is missing or was refused, and has written nothing. For each one:
   - Read its title and body: `gh pr view N --json title,body`.
   - Write one sentence on what a user can now do or see, the way one stakeholder would say it to another. No internal words (the `internal_words` list in `PROJECT.md`), no PR number, no commit hash, no file name, no switch name. Stakeholders do not use those words, and some of them name things nobody has been told about yet.
   - Save them all to one scratchpad file as `N: text`, one for each line. Use `N: skip` only when nothing changed that a user could see.
3. **Rerun with `--whats-new <file>`.** That run checks the lines. **Exit 4** names the line and the word; rewrite just those and rerun. Do not loosen the check or edit the helper to get past it: the check is what keeps an internal name out of a message to a stakeholder.
4. **Exit 0:** the report is written. Reply with the helper's output as it stands: the "What's new" section, any failed read, the report path and the final `Next:` line. Add nothing before or after it: the owner reads it on a phone and pastes half of it onward.

## What a failed read looks like

A read that fails is named under "Reads that failed" and shown as `NOT READ` in its table; the others carry on. The helper never fills a gap with a guess, so the last line reads `Next: cannot tell what is pending` when it cannot tell.

**The helper does not fetch.** When the local copy of main is behind the code host, it says so and prints `git fetch origin` instead of listing a stale set. Tell the owner; do not fetch unless they say so, because a fetch changes the checkout and this skill only reads.

## Where the report goes

`docs/status/<date>-shipped.md` in the **main checkout**, never a linked worktree, because worktrees get removed. Running it again that day replaces the file. The pattern is git-ignored, so a report never trips `/land`'s clean-tree check.

## Rules

- Read-only. No merge, push, fetch, deploy, comment, label or issue edit.
- Never read the secrets file or a variable store: a status report needs none of what they hold, and the transcript is a copy. A switch's state comes from its go-live issue, or from the owner.
- Cache nothing: no reuse of an earlier run's output, even from today.
- Not a replacement for `/land release`, which waits for a release and checks production. This only reports.
