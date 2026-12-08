---
name: land
description: Explicit-only. Runs ONLY when the owner types /land, /land <N>, /land <N> <N> ... (a Tier 1 batch), /land prepare or /land release. Never start it because work sounds finished - a merge is the owner's decision, made by typing the command. Lands PRs into the default branch by tier - two or more numbers are a Tier 1 batch under one approval; Tier 2 is one PR for each invocation. A landed PR is Merged, not Released. /land prepare writes the release entry as a docs-only PR. /land release lists what is waiting, waits for the owner's release, then checks production.
disable-model-invocation: true
---

# Land a branch

Gets a branch from open PR to the default branch (called main below; `PROJECT.md` names it), prepares a release entry with `/land prepare`, and with `/land release` checks production after the owner releases. Main is protected on the code host: a PR is required and so is the CI check `PROJECT.md` names. Nobody pushes to main.

Project specifics come from two files: the tiers from `boundaries.yaml`, and the check name, the release steps, the live-commit command and the production checks from `PROJECT.md`. The helper `land_plan.py` in this folder reads both and makes every judgement from fresh state, because a judgement made at approval time has drifted by the time each PR merges. It never merges, pushes, updates a branch or comments.

The reasons behind the rules here are in `AGENTS.md` section 10 and `docs/opskit/WHY.md`. Where a step below adds a rule of its own, the reason is beside it.

## How landing works: the PR's own green, then main's

- **A PR lands on its own green required check.** Approved and green means merged, one after another, with no update-branch.
- **A PR more than `stale_after_merges` merges behind main gets one `gh pr update-branch` and a fresh CI run first.** Main has moved since its run, so that green no longer describes what will be merged.
- **Main is the backstop.** CI runs on every push to main. After its merges, `/land` watches main's runs (section 6).
- **The up-to-date rule is read, never assumed.** If the branch rule requires branches to be up to date, the code host refuses a behind PR, so each behind PR is updated first. The helper reads the rule on every run and says which case holds. `/land` never changes a rule on the code host: the rules are the owner's, and a landing that edits them has approved itself.

The helper turns this into each PR's `land` cell:

| `land` cell | What `/land` does |
|---|---|
| `merge (...)` | Merge now. No update-branch. |
| `update-branch first (...)` | One `gh pr update-branch N`, wait for the fresh run, read again. |
| `wait ...` | `gh pr checks N --watch`, then read again. |
| `no: conflicts ...` / `no: <check> red` | This PR stops here and is named. The others go on. |
| `no: a reviewer asked for changes` / `no: waiting on a review the branch rule requires` | This PR stops here and is named. A person's review is a rule on the code host; `/land` waits for it and never asks for it to be waived. |

## Waiting on you: first, every time

Every invocation opens with one command, before anything else:

`python3 .claude/skills/land/land_plan.py --waiting`

Print its output as it is. It lists the open `go-live` issues with their open steps, and the open PRs older than `waiting_pr_days` days with age, tier and merge state. It informs and never blocks or delays a landing (it always exits 0): its job is to keep hand steps in front of the owner, and a list that held up landings would get skipped.

## Merged is not Released

Whether a merge deploys by itself is the `merge_deploys` fact.

- **`no`** (the usual case): a landed PR is "Merged, waiting for a release". Nothing is deployed, polled or fetched from production after a normal merge, because a production check straight after a merge tests the release before it and passes. Production is checked only by `/land release`, after the owner releases by the steps under "Release" in `PROJECT.md`.
- **`yes`**: each merge is itself a release. After each one, run section 7 from step (e) for that PR before going on to the next.

## Tiers: what one approval covers

A PR's tier is the highest any of its files puts it in (`boundaries.yaml`).

- **Never landed:** a PR that touches a **frozen** file. STOP. Only the owner edits a frozen file, by hand, so a PR carrying one is a mistake to look at, not to land.
- **Tier 2, one PR for each approval:** a PR that touches a **trust** or **human-applies** file. The owner reads the protected diff, which the helper prints in full, or has chat check it for them. A human-applies file in a PR is flagged: the owner confirms they applied it by hand.
- **Tier 1, batch:** everything else, approval-tier wiring included. One approval covers the batch.

**Blind review.** Every PR body carries `## Blind review` with the verdict of the review-gate on its diff. The helper shows `PASS` or a `FLAG` in the table and on the approval line. A FLAG does not refuse the PR, but it is said first in the ask: the owner is about to approve on one word because a blind review passed, and here one did not. The release-entry PR from `/land prepare` is the one PR where the FLAG is expected; its whole text is shown in the ask instead.

**Tests.** The helper counts the test functions each PR's diff adds and removes (`opskit/pr_tests.py`, from `gh pr diff`; never from the PR body) and shows `+N / -M` in the table. A PR that is over `test_budget`, net, and has no `## Test count` section saying why gets a `FLAG`, said on the approval line like a blind-review FLAG. Files that are docs by `docs_only_globs` are left out of the count. A count that could not be made shows as `?` with its cause, and stops nothing. It does not refuse the PR: the owner decides whether this change needs that many. Why here: a suite gets too big ten tests at a time, and the approval is the one place the owner sees each ten.

**Protected file review.** A PR that touches a trust or approval file must carry a `## Protected file review` section: each protected diff, the blind reviewer's verdict and notes. The helper refuses the PR, in one line saying what is missing, when there is no section, a protected file the section does not show, or no PASS. The section never replaces the real diff for a trust file.

**On hold.** A PR labelled `hold` is refused until the label comes off. The label is how the owner parks a PR without closing it.

## A stacked PR: base is not main

A child PR's base is another PR's branch. Squash merges break stacks: the parent's squash leaves the child's old commits conflicting, and deleting the parent's branch closes the child. Rebuild the child as a new PR; never repair the old one.

1. Do not merge the parent while the child points at it. Retarget the child first (`gh pr edit <child> --base main`), land the parent, then rebuild.
2. Note both head commits (`gh pr view <PR> --json headRefOid`), then `git fetch origin main pull/<parent>/head pull/<child>/head`.
3. The child's own commits, oldest first: `git log --reverse --format=%H <parent head>..<child head>`. A merge commit in that list: STOP and show it, because a merge commit cannot be picked as one patch.
4. `git switch -c <new branch> origin/main`, then `git cherry-pick <sha> ...` in order, unchanged. A conflict: `git cherry-pick --abort`, STOP. Never resolve it by hand: a hand-resolved pick is code nobody reviewed.
5. Prove the rebuild carries the child's changes and nothing else: `git range-diff <parent head>..<child head> origin/main..HEAD`. Every line must be marked `=`. Anything else: STOP and show it; the owner judges it.
6. Push the new branch, open a new PR against main carrying the old PR's body sections and labels, and comment on the old PR that it was rebuilt as the new number. Leave the old PR for the owner to close, so its discussion is not lost by an agent's tidy-up.
7. Ask for approval of the new PR at its own head commit. Approval of the old commit does not carry over.

## The run, step by step

### 0. Which form

- PR numbers: one number is a single landing of any tier; two or more is a Tier 1 batch.
- No number, on a branch other than main: this branch. Run section 1, then section 1a to push it and open its PR, then land that PR as a single landing.
- No number, on main: STOP, there is nothing to land.
- `/land prepare`: section 8. `/land release`: section 7.

### 1. Preflight (once for the run)

1. One writer for each checkout: `python3 opskit/doctor.py` and read its "other sessions" line. Another session in this checkout: STOP.
2. `git status --porcelain` is empty. If not, STOP and list what is uncommitted. Land never commits for you: what goes into a commit is the lane's decision, shown as a staged list.
3. `git fetch origin`.

### 1a. This branch has no PR yet (the no-number form)

This is how a data run's branch, or any lane that stopped before pushing, reaches a PR.

1. `git push -u origin <branch>`. Never main, never `--force`.
2. `gh pr view --json number,url,state`. If there is no PR, write the body to a scratchpad file with the sections `AGENTS.md` section 6 lists (`## Release note` and `## Blind review` at least, and `## Test count` when `python3 opskit/pr_tests.py` says the branch is over the test budget; if this lane has not gated its diff yet, run `/review-gate` on it first), then `gh pr create --title "<what changes>" --body-file <file>` with `--label feature` or `--label chore`. Note the number.
3. A PR that is already merged or closed: STOP and say so.

### 2. Read the PRs

`python3 .claude/skills/land/land_plan.py <numbers as typed>`

It prints one table row for each PR (state, base, head commit, merge state, tier, docs-only, blind review, tests, protected files, `land` cell), whether the up-to-date rule is on, main's CI before the batch, the full diff of every file the owner reads, each PR's `NEEDS-ME taken` list and `Go live` issue, and ends `VERDICT: OK` or `VERDICT: REFUSE` with reasons.

`REFUSE`: STOP before touching anything and print the reasons. It refuses a PR that is not open, has a base other than main, touches a frozen file, is listed twice, has a cut-short file list, lacks its protected file review, is on hold, or is Tier 2 inside a batch (`land it alone: /land N`). It also refuses when nothing given can land.

"Main CI before this batch: RED" is not a refusal. Say it first in the approval message, so a main that was already red is the owner's call and is not blamed on this batch afterwards.

### 3. Ask once

One message: the whole batch for Tier 1, in landing order; one PR for Tier 2.

- For each PR: `#N (Tier X) - <what changes>. Could break: <page, route or job>.` Any blind-review or tests FLAG goes on this line.
- Each PR's `NEEDS-ME taken` list as the helper printed it ("none listed" is said too), and its go-live issue.
- Each PR's `land` cell, so the owner sees what merges as it is, what is refreshed first, and what is not landing and why.
- For Tier 2: the protected diff in full, as the helper printed it.
- Each PR's full head commit. **Approval covers those PRs at those commits, nothing else**, because what the owner approved is a diff, and a new commit is a different diff.

A one-word approval is enough for a Tier 1 batch. That is the design: the blind reviewer and CI have read it.

### 4. Land, in order, no stops

After approval, for each PR in the approved order:

1. **Read it fresh:** `python3 .claude/skills/land/land_plan.py --dry-run N`. The plan is never carried over from preflight: an earlier merge in this batch can leave this PR behind. Act on this run's `land` cell.
2. **Diff check:** `gh pr view N --json commits,files`. The only commits after the approved one are merges of main, and the file list matches the approved one. Anything else: this PR stops; show the new diff.
3. **Green:** act on the `land` cell (table above). A check that never registers after one more wait: this PR stops, because a landing must not wait forever on a run that may never start. A non-required check failing, or a merge state the helper does not explain: this PR stops; name it and let the owner decide, since nothing here knows what that check guards.
4. **Rollback line** (skip if the PR already has one). Post one comment and print it: `Rollback: revert PR #N (one squash commit) if <a concrete symptom on a named page, route or job>.` Written now, while the change is fresh, it is what someone needs when production misbehaves later.
5. **Step off the PR's branch** so it can be deleted: in a worktree lane `git switch --detach`; in the main checkout `git switch main`.
6. **Merge:** `gh pr merge N --squash --delete-branch`. Never `--admin`: it goes around the branch rule, and the rule is the point. If the code host refuses, this PR stops: print what it said and never work around it. In the main checkout, `git pull --ff-only` afterwards; in a worktree lane, nothing more.
7. **Sweep** (section 5), then print its state: `docs-only: no release needed` when every changed path is docs by `docs_only_globs` (the release file is the exception: it is docs to review, and it still needs a release to go live), otherwise `Merged, waiting for a release`.

A PR stops alone, named, and the next approved PR goes on, when it conflicts with main, its check is red or missing, a required review is owed or asks for changes, or its diff differs from what was approved. The whole run stops on a `gh` or git error, a failed one-writer check, or a PR whose base is not main.

Do not ask between PRs, and do not re-explain a merged PR: the owner approved the batch once, and each extra question is attention the batch was meant to save.

### 5. Sweep leftover builder worktrees (after each merge)

Builders that an orchestrator spawned in isolated worktrees leave those folders behind, and a merge that deletes the branch can take a worktree with it. After each merge:

1. Inventory first: `git worktree list --porcelain`.
2. For each agent-made worktree (under `.claude/worktrees/agent-*`) whose head is contained in the merged PR's head commit (`git merge-base --is-ancestor <worktree head> <PR head>`): look at `git -C <path> status --porcelain`.
   - Clean: `git worktree remove <path>`, then delete its branch (`-D` for the PR's own branch and for harness-named branches, since git cannot see a squash merge; the merged PR is the evidence).
   - Untracked files under `docs/handoffs/` or `docs/plans/` only: copy each into the main checkout at the identical path first, say `rescued <file>`, then remove.
   - Anything else dirty: keep it and name it.
3. Never touch the main checkout, a named lane, the worktree this session runs in, or a worktree whose head is not in the merged PR or in main: each of those may hold the only copy of someone's work.

A sweep problem never stops the landing: report `Worktrees: not swept (<why>)` and go on. Tidying must not hold up a merge the owner approved.

### 6. Watch main (once, after the last merge)

`python3 .claude/skills/land/land_plan.py --main-ci <the PR numbers that merged, in merge order>`

- Exit 3, still running: `gh run watch <id>` for each run it lists, then run it again.
- Exit 0, green: copy the line into the final output.
- Exit 2, RED: print its lines as they are. They name the first red push and its PR, then every later merge as possibly affected. Read what failed (`gh run view <id> --log-failed`) and **recommend** one of: re-run the job (no test failed, the runner did); fix forward as a new PR from main; revert the first red PR. Then STOP. Never revert, re-run or merge anything else on a red main without the owner: a revert can remove the fix and keep the fault, and the choice between the three is theirs.

## 7. `/land release`

No PR numbers. It lists what main holds that production does not, waits for the owner to release, then checks production. It never deploys, rolls back or runs a data step itself: each of those is an I-RUN.

- **(a) Main's CI first:** `land_plan.py --main-ci`. Red or still running: say so with the run's link, do the read-only steps (b) and (c), and STOP before (d). The owner is never told to release a main that is red, because a release of a red main puts a known failure in front of users.
- **(b) Live commit:** run the `live_sha_command` from `PROJECT.md`. No such command: ask the owner which commit is live. It must be an ancestor of `origin/main`; if not, STOP and show both: production is then running something main does not contain, and no list made from main can be trusted until that is explained.
- **(c) Waiting list:** `git log --reverse --format='%H %s' <live>..origin/main`, one squash commit for each PR. Print `#N <sha8> <title> - docs-only: yes|no`. Nothing waiting: say so and go to verify-only, steps (e) and (f) against the live commit. Only docs-only PRs waiting and no release file among them: `no release needed`, stop.
- **(d) Released yet?** Ask the owner whether they have released. If not, print the steps under "Release" in `PROJECT.md` as an I-RUN, with "Success = the live-commit command prints one of the waiting commits", and wait for their reply.
- **(e) Wait for it:** run the live-commit command again, up to 10 minutes, until it prints one of the waiting commits. That is the release commit; PRs after it are still waiting. No match after 10 minutes: STOP as **unconfirmed**. Unconfirmed is not unhealthy: no rollback, no revert.
- **(f) Production:** run each command under "Checks after a release" in `PROJECT.md` and compare with what is written beside it. All match: healthy. Then name, for each released code PR, what the owner should open on production. Signed in first: a refusal on a gated page proves nothing.
- **(g) Unhealthy:** print the rollback from `PROJECT.md` as an I-RUN, then name every released code PR as a suspect. Exactly one: draft its revert PR (`git switch -c revert-pr-N origin/main`, `git revert --no-edit <squash sha>`, push, `gh pr create --draft`); a conflict means `git revert --abort` and STOP. Two or more: NEEDS-ME with the suspects and a recommendation, no draft, because reverting the wrong one costs a second release. Then STOP.
- **(h) Next hand steps:** only after (f) passed. For each released PR with an open go-live issue, print the issue and its first unticked step. For a project with a data step, print the commands under "Data step" in `PROJECT.md` for the owner to run, dry run first. Never run them: they write to production.

Each released change is now **Released**. It is Switched on, Data synced and Checked on production only when its go-live steps say so.

## 8. `/land prepare`

No PR numbers. Writes the release entry before the owner releases, as one small docs-only PR, so no feature PR ever edits the release file.

It makes a branch, so it runs in a worktree lane. In the main checkout: STOP and say so, because switching the main checkout off main changes the files under the owner.

1. "Waiting on you", then `land_plan.py --main-ci`. Red or running: STOP; no entry is written for a main that is not green. Then preflight and `git switch -c release-prep-<date> origin/main`.
2. `python3 .claude/skills/shipped/shipped.py --pending-notes` prints one line for each merged, unreleased PR: number, label, and its `## Release note` line or `MISSING`. Exit 5 means it could not read the live commit or the log: print why and STOP. Never guess at what is waiting.
3. Write the entry in the release file `PROJECT.md` names, by its "Version rule": one plain line for each PR, for stakeholders, no file names or code terms, nothing the PR does not support. Work that ships switched off is never listed as new, because nobody can use it yet and a stakeholder will go looking. For a `MISSING` note, write the line from the PR's title and body.
4. Standard staging, push, `gh pr create --label chore`. Ask once: the version, the reason for it, the whole entry, the head commit. One approval covers the version and the merge.
5. Land it by section 4, ending with section 6. Only then say the owner can release, then `/land release`.

## Never

Each of these is a way a landing has gone wrong. The reason is in the section named, or beside it.

- Push to main, force-push, or resolve a conflict (`AGENTS.md` sections 7 and 10).
- Merge with a red or missing required check, or while on the PR's own branch (the branch could not then be deleted, and the merge half-finishes).
- `gh pr merge --admin`, or any other way around the branch rule; change a rule or setting on the code host (the rules are the owner's).
- Merge without the owner's approval of that PR at that commit ("Ask once").
- Batch a Tier 2 PR with anything else, or merge a batch PR that is not in the approved list (Tiers).
- Land a PR that touches a trust or approval file and has no protected file review (Tiers).
- Carry a `land` cell over from preflight to the merge: read it fresh (section 4).
- `gh pr update-branch` a PR whose cell says `merge`: it restarts CI for nothing and discards a green run.
- Revert, re-run or fix anything on a red main without the owner; tell the owner to release while main is red or running (sections 6 and 7).
- Deploy, roll back, switch a feature on or run a data step: each is an I-RUN for the owner.
- Report a change as Released before `/land release` saw the release and the production checks passed (Merged is not Released).
- Let "Waiting on you" block or delay a landing.
- Sweep a worktree that is not agent-made, whose head is not in the merged PR or main, or that holds files outside the handoff rescue (section 5).

## Final output

`/land` with PR numbers:

```
Waiting on you: <the helper's lines, printed first>
| PR | Tier | Landed | Squash sha | Stage | Next hand step |
Not landed: none | #N (<why>)
Stopped: none | #N at <step>: <why>
Main CI: green for <pushes> | RED: first red #N at <sha8>, possibly affected #a #b, recommend <...> | still running
Go live: none | #N <issue title> (steps waiting on the owner)
Worktrees: removed <n>, kept <m> | not swept (<why>)
```

`/land release`:

```
Main CI: green at <sha8> | RED at <sha8> (stopped before the release step) | still running
Live commit: <before> -> <release> | verify-only (<live> already live) | unconfirmed | unhealthy (rollback I-RUN printed)
| PR | Squash sha | Docs-only | Stage | Next hand step |
Production checks: <each command: matched | did not match> | not checked (unconfirmed)
Stopped: none | <step>: <why>
```
