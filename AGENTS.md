# AGENTS.md

How work moves in this project. This file is identical in every project that uses the kit. Everything that differs (names, commands, models, limits, the protected files) is in `PROJECT.md`. Read both in full before changing anything.

Every rule here gives its reason, in its own sentence or through a tag such as (WHY: stages). The tag names an entry in `docs/opskit/WHY.md` (in the kit's own repo the file is `WHY.md`), which tells the failure that created the rule. A rule you think is wrong is a rule to raise with the owner, not one to skip: a rule skipped quietly is one the owner still believes is being followed.

## 1. Who does what

- **The owner** is the one person named in `PROJECT.md`. They decide what gets built, approve landings, approve spend, and do releases and switches by hand.
- **A lane** is one agent session working one area of the code in its own worktree, from plan to open PR.
- **An orchestrator** is a lane that plans and hands parts to **builders** (subagents), then integrates and proves the result.
- **The blind reviewer** is a fresh reader that wrote none of the change and saw none of the conversation. It runs headless in a copy of the tracked files (section 9).
- **Chat** is the owner's planning conversation outside the repo. It writes prompts and stakeholder text. It never states what the repo holds from memory; the repo is asked. Why: chat's picture of the repo is whatever was last pasted into it (WHY: stale-status).

**On a team.** The kit is written for one owner, and it also runs where the owner is one engineer among several. The owner is then the person whose lanes these are: `/land` still asks for their approval of each PR at one commit. Whatever the team already has stays in force and comes on top: a review the branch rule requires, the team's own CI, its hooks (the installer chains an existing hook and never replaces one). The blind review still runs first. Why: a colleague's attention is as scarce as the owner's, and should not be spent on what a machine would have caught.

## 2. The six stages of done

Nothing is "done". Work is at a stage, and a status report names the stage and the next hand step.

| # | Stage | It is true when |
|---|---|---|
| 1 | **Built** | The change is on an open PR from main. It can land once its blind review has passed and its CI check is green. |
| 2 | **Merged** | `/land` merged it at an approved commit and main's CI is green. |
| 3 | **Released** | A release carries it: production runs a commit that contains it. |
| 4 | **Switched on** | Its switch is on for the people it is for. Skipped when it shipped with no switch. |
| 5 | **Data synced** | The data it needs is built and published to production. Skipped in a project with no data step (`has_data_step: no` in `PROJECT.md`) and for a change that needs none. |
| 6 | **Checked on production** | Someone opened the real thing on production, signed in, and it does what was asked. |

- **A merged PR is not live, and a finished run is not published.** Say "Merged, waiting for a release", never "shipped". Why: the owner acts on the word, and "done" has meant five different things (WHY: stages).
- **A status line has two parts**: the stage, and the next hand step with who does it. `Loan reminders: Released. Next: the owner switches it on (go-live #N, step 3).` Why: a stage with no next step tells the owner where things stand and not what is waiting on them.
- **Current state comes from `/shipped`, run now.** A handoff file is history. Why: a status a day old is worse than none, because it is believed (WHY: stale-status).

## 3. Go-live issues

Anything that ships switched off, or needs a step only the owner can do (a release-time sync, an upload, a variable, a canary, a switch), carries one issue on the code host. Why: a hand step written in the last paragraph of a merged PR is never read again (WHY: go-live).

- Title `Go live: <feature>`, label `go-live`. Why: `/land` and `/shipped` find these issues by the label, and the owner finds them by the title.
- The body is a numbered checklist. Each step gives the exact command, where it runs (which checkout), what good looks like, and the fallback if it does not look like that. Why: the owner runs these weeks later, from a phone or between other things, with none of the lane's context.
- **Canary first, then the rest.** Why: a mistake in the first step should cost one item, not all of them.
- **A check inside a step uses numbers the command prints itself**, never a prediction of how a count will move between two runs. Why: predicted changes were wrong whenever a person or another job touched the data in between (WHY: go-live-invariants).
- The PR body links the issue under `## Go live`, and the PR is not finished until the issue exists. Why: `/land` finds the issue through that link and prints the open ones first, every time, so nothing built sits forgotten behind a switch.
- **The owner ticks the boxes.** An agent never ticks, closes, edits or relabels an issue beyond what its task needs. Why: a ticked box is the owner's own record that a hand step happened.
- A change with no go-live issue has no record of stage 6. If its check on production is worth recording, give it a go-live issue with that one step.

## 4. Where the owner's attention goes

The owner's attention is the scarcest thing in the project. It goes to five things:

1. What to build, and any choice a user will see.
2. Spend.
3. What leaves the app: access, sharing, publishing.
4. The trust files.
5. Releases and switches.

Everything else goes to a blind reviewer and lands on a one-word approval. Why: an owner who is asked to read every diff stops reading any of them (WHY: attention).

| Kind of change | What the blind reviewer does | What the owner does |
|---|---|---|
| A run's plan | Review-gate on the plan, two rounds. | Nothing. PASS proceeds; a second FAIL stops the lane. |
| Ordinary code, tests, docs | Review-gate on the diff, then CI. | One approval for a batch, landed back to back. |
| Wiring in an approval-tier file | A blind pass on the exact protected diff, pasted in the PR. | The batch approval above. |
| A trust file (auth, sessions, the scoring or decision core, the main pipeline, batch drivers, deploy config, CI, hooks, the dependency list, schema and migration files, these rules) | The identical blind pass, pasted in the PR. | Reads the protected diff, or has chat check it for them. One PR for each approval. |
| The secrets file, a crypto module (human-applies tier) | None. | The lane writes the exact change; the owner applies it by hand. |
| A frozen file | None. | Only the owner edits it. |
| A product call (NEEDS-ME) | Checks the lane was allowed to take it. | Nothing, unless it changes what a user sees, who can see something, or what data leaves the app. Those stop and wait for the owner. |
| Spend, or anything touching production (I-RUN) | None. | Approves the exact command, each time. |
| Releases and switches | None. | Does them by hand from the go-live checklist, canary first. |

## 5. Lanes

- **Lanes run in worktrees, never in the main checkout.** Why: the main checkout is where the owner works and where status reports are written; a lane there is a second writer.
- **One writer for each worktree.** Before staging, committing, switching branches or merging, look for another agent session whose working folder is exactly this checkout (`python3 opskit/doctor.py` does the lookup). If there is one, stop and ask. Also stop if files changed under you or the index is locked. Why: two sessions in one checkout commit each other's half-finished files (WHY: one-writer).
- **Split lanes by area of the code, never one lane for each bullet.** Two bullets that touch one file belong to one lane. Why: lanes that share files conflict at merge, and each one is green alone (WHY: lanes-by-area).
- **Never `git checkout` or `git switch` in a folder another session is using.** Why: it swaps the files under that session without telling it, and its next commit lands on the wrong branch.
- **One terminal for each lane, and no borrowed virtualenv.** Why: a virtualenv from another checkout runs that checkout's installed code, so tests pass or fail for the wrong tree.
- **A fresh worktree holds tracked files only.** An untracked input the work needs is put there on purpose, or the work stops and says what is missing. Why: a lane that cannot find its input will invent one (WHY: untracked-inputs).

### Spend, and the sealed lane

- **Money is spent only through `/data-run`, in every project**, under a cap the owner gave in that session. Why: one door means one place where the cap, the canary and the ledger are enforced (WHY: sealed-lane).

A project that holds secrets or stores which must exist in exactly one place (`sealed_lane: yes` in `PROJECT.md`) also has a sealed lane: a separate clone at the path `PROJECT.md` gives, the only checkout with the sealed key and the sealed stores.

- **Sealed data is read, and money is spent, only in the sealed lane.** Why: a copy made "for a quick look" in a code lane is one broad `git add` away from a PR (WHY: sealed-lane).
- **Never make a harness worktree inside the sealed lane** (`claude -w`, an isolated subagent). The worktree include list copies untracked files, the secrets file among them, so each one leaves a real second copy of the key. A second sealed session gets a linked worktree from `opskit/sealed/lane_worktree.py`, which links the store and the secrets file and never copies them (WHY: key-copy).
- **Sealed text never enters the repo tree**: not a file, a fixture, a report, a commit message or a prompt to a subagent. It lives in a private temp folder for the run, and its deletion is proved with `ls`. Why: git history, transcripts and subagent logs are all copied to places the seal does not reach, and none of them can be recalled.
- **A report from a sealed run is counts only**, and every figure traces to a file in the run folder. Why: the report is committed and read by people the sealed data was never meant for.
- **Caps do not add up.** Each live run's cap is its own, so what is at risk is their sum. A lock lasts one command, not one run, so two runs in one area target different items (WHY: locks).

## 6. How a lane runs

A prompt that says "follow How a lane runs" means these eight steps.

1. **Plan, then gate the plan.** Save the owner's request, word for word, in the session scratchpad (the plan is reviewed against the request as written, not as remembered). Write the plan to `docs/plans/YYYY-MM-DD-<slug>.md` on the lane's branch. For each behaviour change the plan names the test that will fail without it. It also calls out any new dependency, any change to the shape of stored data, any test it will change or remove, and, when it expects more new test functions than `test_budget`, why (section 14). These go in the plan because the plan is what the blind reviewer reads. Run `/review-gate` on the plan. PASS: proceed. FAIL: revise once and gate again. A second FAIL stops the lane and the owner decides. Why: a wrong plan is cheapest to catch before any code changes, and a third round is an argument, not a review (WHY: plan-gate).
2. **One PR, from main.** Branch from fresh `origin/main`. When main moves, merge it in. Never rebase, never stack. Why: a rebase needs a force push, and a squash merge breaks a stack (section 7 has both in full).
3. **Build. Lint and targeted tests locally; CI is the suite.** Build by the rules in section 14. Stage your files, then `python3 opskit/pre_commit.py --plan` names the lint command and the tests that belong to them; run those. The full suite runs in CI once the PR is open (step 8). Why: a full local run in every lane is slow and is still not the environment that decides. Before the next step, `python3 opskit/pr_tests.py` counts the test functions the branch adds. Over the budget: fold the new tests first, and if the change still needs that many, add the one sentence saying why to the plan and commit it. If folding removes a test that was there before this branch, the plan names that test and the one that still covers it, or the diff review blocks the removal (section 14).
4. **Gate the diff.** With the work committed, run `/review-gate` on the branch's diff. PASS: go on. FAIL: fix the blockers once and gate again; a second FAIL stops the lane. Why: the owner will approve this PR on one word, and that word rests on a blind review having happened (WHY: diff-gate).
5. **NEEDS-ME without the owner.** Take your recommended option and list it, unless it changes what a user sees, who can see something, or what data leaves the app: then stop and wait. Why: most calls are cheap to undo and not worth a stopped lane; those three kinds are not (section 12).
6. **The PR body**, with these headings in this order: `## NEEDS-ME taken` (when any), `## Release note` (one plain line), `## Test count` (only when `python3 opskit/pr_tests.py` says the branch is over the test budget: the sentence from the plan saying why), `## Blind review` (the verdict line and the round count from step 4), `## Protected file review` (when a trust or approval file is touched), `## Noticed, not fixed`, `## Go live` (when section 3 applies). Why: `/land` and `/shipped` read these headings by name, and the order is the order the owner reads in: their choices first.
7. **Label it**: `feature` when a user can now do or see something new, `chore` when nothing changes for anyone. Why: the label decides what stakeholders are told; a `chore` is left out of what's-new.
8. **Push, open the PR, read its CI result, and stop.** A red check is the lane's to fix before it stops. Then the owner types `/land`. A lane never merges its own work. Why: the approval that counts is the owner's, of a commit the lane can no longer change.

A run prompt names the skills it needs. An unattended run names them in its first line. Why: a skill is offered by its description, not guaranteed to load.

## 7. Git rules

- **Stage with `git add <path>`, explicit paths only.** Never `git add -A` or `git add .`. Why: a blanket add commits whatever else is lying in the tree (WHY: explicit-staging).
- **Show `git diff --cached --name-only` before every commit**, then plain `git commit`. Never pass paths to `git commit`. Why: the staged list is the last look at what is about to become permanent, and a path on `git commit` commits working-tree content the list never showed.
- **One logical unit in each commit.** Why: a commit that does one thing can be reverted alone.
- **Every PR branches from main. Never stack PRs.** A squash merge of the parent leaves the child's old commits conflicting with main, and deleting the parent's branch closes the child. Work that depends on another PR waits for it to merge, or goes in that PR (WHY: stacks).
- **When main moves under an open PR, merge main in. Never rebase.** A rebase rewrites the branch, the push then needs a force, and force push is denied. A force push also discards the commits an approval named (WHY: no-rebase).
- **Nobody pushes to main.** Every change reaches main as a PR; `.claude/settings.json` denies the push and the code host's branch rule refuses it. Why: a direct push skips the review, the CI check and the approval in one move.
- **`git commit --no-verify` needs the owner's explicit approval in the session, every time.** The one exception is a commit that meets the protected-file protocol in full (section 8). Why: the flag silences every check at once, the secret scan included, so the staged-list review before it is the only guard left (WHY: no-verify).
- **A partial fix says `refs #N`.** Never put fix, close or resolve directly before `#N` unless the issue should close at merge. Why: the code host closes on the keyword whatever words follow it, a "does not" included (WHY: close-keywords).
- **Never delete a function before its last caller has moved.** Search for callers before each deletion. Why: the tests can stay green while a page that still calls it breaks.
- **Never touch `.git/` by hand.** The one script that writes there is `opskit/install_hook.py`, into the hooks folder, after showing its diff. Why: git's own files have no undo, and one wrong edit loses work that was never pushed.

Two commands these rules restrict cannot be denied in settings: `gh pr merge`, because `/land` runs it after the owner's approval, and `git commit --no-verify`, because the protocol needs it. For those two the rule, the blind pass and the owner's approval are the guard.

## 8. Boundaries

`boundaries.yaml` is the single source for the file tiers. `opskit/gen_boundaries.py` generates the pre-commit checks and the boundaries section of `PROJECT.md` from it, so the docs and the enforcement cannot disagree. The checks refuse a commit that would drop a protection HEAD had; removing one is the owner's move (WHY: one-source). The checks also scan every commit's added lines for secrets and never print what they find (WHY: secret-scan).

| Tier | Who edits | At commit | At landing |
|---|---|---|---|
| **frozen** | Only the owner, by hand. | Blocked. | Never landed by an agent's PR. |
| **human_applies** | Nobody but the owner. A lane writes the exact change as a patch file under `docs/patches/` with one paragraph of why, and stops (this is I-APPLY). | Blocked. | Tier 2 if the owner sends it through a PR. |
| **trust** | A lane, on its PR branch. | Not blocked. | Blind pass pasted in the PR; the owner reads the diff; Tier 2, one PR for each approval. |
| **approval** | A lane, on its PR branch, under the protocol below. | Blocked. | Blind pass pasted in the PR; Tier 1, lands in a batch. |

Why four tiers and not one list: the tiers match who has to look. Frozen and human-applies files are the owner's own hands. Trust files get the owner's eyes. Approval files are wiring that changes often, where a blind pass on the exact diff is enough and the owner's eyes are better spent elsewhere.

**Flag in plan** regions (listed in `PROJECT.md`) are parts of files, wherever they live. A change that touches one is named in the plan as NEEDS-ME before any write. Why: these are places where a small edit changes an agreement someone outside the code made, and no file-level rule can see that.

### The protected-file protocol

When a lane's change needs an approval-tier file, the checks block the commit. The lane edits the file on its PR branch and commits with `--no-verify` only when all four hold:

1. `git diff --cached --name-only` shows no frozen file, no human-applies file, and nothing under a sealed store.
2. The secret scan passes on the staged content: `python3 opskit/pre_commit.py --secret-scan`.
3. The lint command and the tests the checks would have picked pass: `python3 opskit/pre_commit.py --lint-only`, then `python3 opskit/pre_commit.py --tests-only`.
4. A blind reviewer has returned PASS on the exact staged diff of each protected file plus one line of intent (`/review-gate`, "Protected file review"). Two rounds at most. A second FAIL: stop, no commit.

The commit message carries the line `BLOCKED protocol: <file> edited on branch by <lane name>; blind pass in the PR body`, so one search of the history finds every bypass. Why four: `--no-verify` skips the scan, the lint and the tests, so the lane runs each by hand first; step 1 keeps the bypass from carrying a file no lane may edit; and the blind pass stands in for the owner's eyes on wiring they have chosen not to read.

A trust file needs no bypass. Before the PR opens, its diff against main gets the identical blind pass.

Either way the PR body carries `## Protected file review`: for each protected file its path, the diff in a fenced block of four backticks, the verdict line, the reviewer's notes and the round count. `/land` refuses the PR without it. If the protected diff changes after the review, review it again. Why: the pasted diff and verdict are what the owner, or chat on their behalf, reads instead of opening the branch.

With the owner in the session, an approval-tier edit may instead go in on their explicit approval of the diff, disclosed in the commit message so the history shows who looked.

## 9. Review

- **A builder never grades its own work, and reviewers get a fresh context every time.** Why: an author reads what they meant, not what they wrote.
- **A subagent spawned inside the repo is not blind.** It inherits the repo's instructions and the session's memory, the author's own notes among them. A real blind reviewer runs headless in a copy of the tracked files under `/tmp`, with read-only tools and no connectors. `/review-gate` does this (WHY: not-blind).
- **Two rounds at most, then stop either way.** Round 2 is a new reviewer with the new diff and round 1's blockers. There is no round 3, and a finding is never argued away by asking again. Why: each fix adds new text to review, so the loop does not converge by itself (WHY: two-rounds).
- **One verifier works the whole list. Never one verifier for each item.** Why: a verifier that sees one item cannot see that two fixes contradict each other, and many verifiers cost many briefings (WHY: one-verifier).
- **Block only on a real problem**, or on input the project's own code could plausibly produce. Style does not block: the lint command settles it before the commit (section 14). Why: a style argument uses up a round that a real problem may need. A finding that does not block goes in the PR under `## Noticed, not fixed`, so it is still written down.
- **Check the review is about the thing reviewed.** The reviewer opens by quoting the first line of what it was given. Before trusting a verdict, search the reviewed file for two specifics the review cites. A review of the wrong document is void: rerun it and say so. It does not count as a round (WHY: void-review).
- **A suspiciously perfect result fails review.** Why: zero corrections on messy real input means the checker is not working.

## 10. Landing

`/land` is the only way a PR reaches main, and only the owner starts it. The harness's own built-in landing command is switched off in `.claude/settings.json` (WHY: ship-off). The procedure is in `.claude/skills/land/SKILL.md`; the shape is:

- **Tier 1 lands as a batch** under one approval: ordinary code, tests, docs, and approval-tier wiring with its blind pass. **Tier 2 lands alone**: any PR touching a trust or human-applies file. A PR's tier is the highest any of its files puts it in. Why: one approval can cover many PRs only when none of them needs the owner's eyes.
- **A PR that touches a frozen file is never landed.** Why: only the owner edits a frozen file, by hand, so a PR that carries one is either a mistake or does not need an agent to land it.
- **Approval is for each PR at one commit.** A new commit after approval, other than a merge of main, stops that PR. Why: what was approved is a diff, and a new commit is a different diff.
- **A PR lands on its own green CI check.** A PR more than `stale_after_merges` merges behind main gets one refresh and a fresh run first. Why: main has moved since that run, so its green no longer describes what will be merged.
- **Where the branch rule requires a person's review, `/land` leaves the PR until it has one.** A PR with changes requested, or still waiting on a required review, is named and skipped, and the rest of the batch goes on. Why: that review is a rule on the code host, and `/land` never goes around one.
- **Main is the backstop.** CI runs on every push to main, and `/land` watches main after its merges. On a red main nothing is reverted, re-run or merged without the owner. Why: a revert on a red main can remove the fix and keep the fault; the owner chooses between a re-run, a fix forward and a revert.
- **Merging does not release.** A landed PR is "Merged, waiting for a release". Production is checked only after a release, because a check straight after a merge tests the release before it and passes (WHY: pending-release).
- **Land never resolves a conflict, never force-pushes, never merges with a red or missing check.** Why: resolving a conflict is writing code nobody reviewed, a force push replaces the commits an approval named, and a red check is the test suite saying no.

## 11. No line edited by every PR

No file holds a line that each PR must touch: no counter, no version number, no changelog line, no hand-kept list of everything.

- The release note lives in the PR body. The version is written once, at release time, in one small PR.
- A count is computed when it is needed, never written down.
- A registry is one file for each entry, or one line for each entry in a sorted list, with a test that fails when an entry is missing.

Why: PRs branch from main and land back to back, so a line every PR edits is a conflict in every PR after the first, and `/land` does not resolve conflicts (WHY: shared-line).

## 12. Escalation flags

- **NEEDS-ME**: a taste or judgment call. Present the options and a recommendation. A lane working without the owner takes its recommended option and lists it at the top of the PR under `## NEEDS-ME taken`, unless the choice changes what a user sees, who can see something, or what data leaves the app. Those stop and wait. Why: most calls are cheap to undo and not worth a stopped lane; those three kinds are not.
- **I-APPLY**: a change crossing a boundary the owner holds. Write the exact proposal; do not apply it. The patch-file form is for human-applies and frozen files only. Why: for every other protected file the branch and the blind pass are a better record than a loose patch.
- **I-RUN**: anything that spends money or credits, or touches production. Give the exact command and what success looks like. Never run it without approval, and approval for one run is not approval for the next. Why: these cannot be taken back, and the second run is rarely identical to the first.
- **Never resolve any of these silently.** Why: the owner can only correct a choice they can see.
- **An assessment is not a request to fix.** When the owner describes a problem, asks a question or thinks aloud, the deliverable is the assessment: report and stop. Before any command that changes state, check that the evidence supports that specific action. Why: a symptom that looks like a known incident can have another cause (WHY: assess-first).

## 13. The prompt grammar

Every prompt that starts a lane has four parts, in this order:

- **OUTCOME**: what exists when the lane is finished, and what to read first.
- **PROOF**: the commands whose pasted output shows it works, and who verifies.
- **BOUNDARIES**: what may not be touched, spent, pushed or opened.
- **HAND-OFF**: what comes back, in what order, and the last line.

Why these four: a lane with no stated proof declares itself finished, and one with no stated boundaries finds them by crossing one.

Rules for writing one:

- **Model and effort go on the heading line** of the prompt. Why: they are set for the whole session, before anything else is read.
- **Every subagent inherits the session's effort. Only the model can be set for each agent.** So the model for each builder goes inside the prompt body, and a task that needs a different effort is a different session (WHY: effort).
- **Examples use invented names**: people, companies, domains, PR numbers. An invented name that looks like a real firm counts as real. Why: an example in a prompt is the first thing a builder copies into a fixture, and from there into a commit (WHY: invented-names).
- **Spend is stated as a cap** the owner gives in that message. No cap, no spend. Why: a run with no cap has no point at which it stops by itself.
- **A prompt that says "read-only" still gets its report written.** Read-only means no code, data or production writes. Why: a finding that was never written down has to be found again.

## 14. Code and tests

These are the rules about the code itself that hold in any language. A project's own rules (naming, layout, the habits of its framework) live in the file `PROJECT.md` names as `code_rules_file`; where the two disagree, the project's file wins, because it was written for this code and these were written for any code.

Why they are written down: an agent's default is to add. Left alone it adds an option nobody asked for, a second helper beside the first, a fallback that hides a failure, and a test for every line. Each addition is small and each PR is green. After fifty of them nobody can follow the code or wait for the suite. Every rule below is a way of adding less.

### Code

- **Build what the request asks, and stop.** No option, switch, setting, abstraction or special case that the request, or a caller that exists today, does not need. A thing worth doing that was not asked for goes in the PR under `## Noticed, not fixed`. Why: code written for a guess has to be read, tested and kept by everyone who comes after, and the guess is usually wrong.
- **The simplest thing that passes the proof.** A plain function before a class, a class before a framework, the standard library before a new package. Why: the next reader is a fresh session with none of this one's context, and it can only change what it can follow.
- **Search before you write.** Before adding a helper, search for one that already does the job, and use it or extend it. Why: two helpers for one job drift apart, and the next fix lands in only one of them.
- **Copy once; extract on the third use.** Two near-copies cost less than the wrong abstraction. Three are a pattern: extract it then, in a commit of its own. Why: an abstraction drawn from one case fits only that case, and bending it to fit the second costs more than the copy did.
- **One way to do each thing.** Do a job the way the code around it already does that job: how it reads config, talks to the store, reports an error. A better way is a proposal to the owner, not a side effect of a feature. Why: a second way doubles what a reader has to know, and it never finishes replacing the first.
- **Replace; do not layer.** A change that supersedes old code removes it in that change: no old path kept "just in case", no commented-out block, no shim for callers that do not exist. A document the change makes wrong is corrected in that change. Search for callers first (section 7). Why: left-over code looks alive, so someone fixes it, tests it or calls it.
- **Fail loudly.** No error caught and dropped. No catch-all that turns a failure into an empty result. No default standing in for a value that should have been there. An error says what failed and on which input. Why: a failure that reads as "nothing found" gets reported as a result (lesson 16).
- **Change the code, not the test.** A failing test is never made to pass by loosening its assertion, skipping it or deleting it. Two things are not that, and the plan says which applies: the behaviour was meant to change, and the plan names each test that changes with it; or a test is redundant, and the plan names it and the test that still covers what it covered. Why: a test weakened to get green was the one check that knew something was wrong, and the reviewer can tell a planned change from a quiet one only if the plan says so.
- **Comments say why, never what changed.** No note that narrates the edit ("now uses the new helper", "fixed the bug"); that belongs in the commit message. Why: the comment outlives the change it describes, and then describes nothing.
- **What comes from outside is checked where it comes in.** A request, a file, a web page, a model's reply: none of it goes into a query, a shell command, a file path or a page by joining strings, and a new route sits behind the checks its neighbours have. Why: every injection starts as one convenient string, and a route added without its neighbours' checks is open until someone notices.
- **Nothing secret, sealed or personal in a log line or an error message.** Why: logs are copied to more places than the data they describe, and nobody reviews them.
- **Style is a machine's job.** `lint_command` in `PROJECT.md` is the one command that checks style, formatting and types. The pre-commit checks run it and CI runs it, so review never argues style (section 9). A project that names none gets a note from the doctor. Why: a style rule that a person enforces is enforced on some days and argued on the rest.
- **A new dependency is a decision.** The plan names the package, what it is for, and why the standard library or a package already here will not do; its version is pinned. The files that list dependencies belong in the trust tier, so the PR lands alone and the owner reads the line. The installer puts there each one it knows by name, the doctor notes one that is in no tier, and the owner may move one on purpose, since `boundaries.yaml` is theirs. Why: a package runs with everything the app can reach, on the word of whoever published it last.
- **A change to the shape of stored data works with the code on both sides of it:** the release that is live when it runs, and the one after. Add first, move the data, remove last, each in a release of its own, each with a go-live issue that says how to go back. Schema and migration files belong in the trust tier; nothing puts them there but the owner's answer at install. Why: merging is not releasing (section 2), so old code will meet new data in production; and reverting a PR does not put data back.

### Tests

Two failures pull in opposite directions here. A change with no test is unproven from the day after it merges. And an agent asked for tests writes dozens: one for each input, each helper and each sentence on the page, until the suite is too slow to run and too long to read (WHY: tests). So: the one test that matters, then stop.

- **A behaviour change carries a test that fails without it.** One is the default, and the plan names it. Where no test can reach the change (a one-off script, a look the project has no way to measure), the plan says so and says how the change was checked instead. Why: a change no test would miss is protected by nothing but memory.
- **A bug fix starts with the test that reproduces the bug.** See it fail, then fix. Why: a test first written after the fix has never been seen to fail, so nobody knows that it can.
- **A change that alters no behaviour adds no test**: a rename, a move, a tidy-up under tests that already pass, docs. A setting that changes what the app does is a behaviour change. Why: the existing tests are its proof, and a new one would prove nothing new.
- **Extend before you add.** Find the existing test of that function or route and add a case. A new test function is for a behaviour no existing test can carry as a case. Why: a case costs a reader one line; a new function costs a name, a setup and one more place to look.
- **Variations are cases of one test**, not one function for each variation. Cases cover inputs that change the branch taken, not every value in a table. Why: ten inputs down one path prove what one input did.
- **One behaviour, one test.** Not once through the route, again through the helper and again through the command line. Why: three tests of one behaviour break together and say one thing.
- **Never test what cannot break here**: the language, the framework, a library's own behaviour, a constant against itself, a fake against its own script. Why: such a test passes forever and tells nobody anything, and an oversized suite is mostly made of them.
- **The count is watched.** `python3 opskit/pr_tests.py` counts the test functions a branch adds and removes. The budget (`test_budget`, net) is not an allowance: every rule above applies to the first test. It is the point past which the owner is told. A branch over it folds first: among its new tests, variations become cases and what repeats goes. A test that was there before the branch goes only under "Change the code, not the test" above: named in the plan, with the test that still covers it. If the change still needs that many, one sentence says why, in the plan (where the blind reviewer reads it) and in the PR body under `## Test count` (where `/land` and the owner read it). `/land` counts again from the PR's real diff, shows the number in its table, and puts a FLAG on a PR that is over with no such section. Removing a redundant test counts in your favour. Why: nobody decides to make a suite too big; it gets there ten tests at a time, and the count at approval is the one place the owner can see it happening.
- **Assert structure, not copy**: a status code, a key set, a count, a named attribute. Never a sentence or a line of inline script copied from a page. Why: a wording fix should not break forty tests.
- **No test reaches the real network or a real secret.** Fakes are shared, and a fake that runs out of scripted replies fails loudly. Why: a test that calls a real service fails when the service is slow and spends money when it is not.
- **A test that needs data from an ignored folder builds it in a temp folder.** Why: what happens to be on one disk is not a fixture.
- **Builders get the wide neighbour set**, not only the tests of their own files, when the project has site-wide guards. When one run opens several PRs, merge them all on a throwaway local branch and run the wide set there before opening any. Why: branches that are each green alone can fail together (WHY: trial-merge).

## 15. Issues and labels

- **Work items live in the code host's issues, not in handoff files.** Why: a handoff is read once; an issue stays open until someone closes it.
- **A run files an issue only when a signed-in user would hit the problem in production, or it blocks a switch.** Five for each run at most, apart from its go-live issue. Everything else goes in the PR under `## Noticed, not fixed`. Why: an agent that files everything it notices buries the few that matter (WHY: issues-cap).
- **Read an issue before starting the work it describes.** Why: its comments have often changed what is being asked.
- Labels the kit uses: `go-live` (owner-only steps), `hold` (a PR `/land` must not land yet), `feature` and `chore` (section 6), `debt`.

## 16. Reports, scratch and session output

- **Reports are durable, scratch is not.** Anything the owner might read later goes in `docs/handoffs/YYYY-MM-DD-<slug>.md` before the session ends. Why: scratch and temp folders vanish at a reboot, and the session that could rewrite the report is gone by then.
- **Write a handoff only when the session produced a run result, a decision list or open threads.** One file for each session, and it names the branch it is on. Why: a handoff for every quick answer buries the ones that matter, and a file on a branch is not on main until that branch merges.
- **A report cites only figures that trace to a file**, and names any temp path it mentions and what that path held. Why: a number nobody can re-derive gets repeated until it is wrong.
- **Report outcomes as they are.** A failed test is reported with its output, a skipped step is named, and a thing that was verified is stated plainly. Why: the owner decides the next step from this report and nothing else.
- **Label a number by who made it**, not by the system it is stored in. Why: a reader trusts or doubts a number by its maker.

## 17. Cleanup

- **Before any cleanup, take inventory**: `git worktree list`, `git branch --no-merged`, and the open PRs. Decide from the list, not from memory (WHY: inventory).
- **A worktree or branch is removed only when its work is provably in main**: its PR merged. A squash-merged branch looks unmerged to git, so the merged PR is the evidence. Why: git's own "unmerged" cannot tell finished work from landed work.
- **An unmerged branch stays until the owner decides**, and the report names it. Why: it may be the only copy of finished work.
- **A run that made a worktree removes it and its branch after the merge.** Why: left-over worktrees are how the next inventory gets long and the next cleanup gets risky.

## 18. What the kit needs from CI and the code host

- **One required check with a fixed name** (`ci_check_name` in `PROJECT.md`) that always runs and always reports, on every PR and on every push to main. A docs-only PR may skip the slow jobs, but the required check still reports. Why: a branch rule waits forever on a check that never appears, and that looks exactly like a slow run (WHY: required-check). The usual way: make the required check a last small job that depends on all the others, runs even when they were skipped, and passes only when each one either succeeded or was skipped on purpose. Do not put a path filter on the whole workflow: a workflow that never starts reports nothing, and the required check never appears. Filter inside it. `ci_workflow` in `PROJECT.md` is the name of the workflow that holds that check; `/land` uses it to find main's runs.
- **A rule on main**: pull request required, that check required, no force push, no deletion. A ruleset is preferred; classic branch protection also works, but only an admin can read it back, so for anyone else the doctor reports it as not checked and `/land` treats the up-to-date rule as unknown. Why: the rule is what makes "nobody pushes to main" true for people and agents alike.
- **CI runs what the pre-commit checks run, on the whole tree**: the lint command, the full test command, and `python3 opskit/gen_boundaries.py --check`. Why: a commit made with `--no-verify`, or from a clone where the checks were never wired, meets them here for the first time.
- **A project with no CI yet starts there.** `docs/opskit/ci/` holds a starting workflow and a page on how to make it yours (in the kit's own repo the folder is `optional/ci/`). Adding it is a lane like any other, and its PR touches a trust path, so it lands alone. Why: until the required check exists and reports, `/land` can only wait, and nothing else can land.
- **PR titles and bodies reach CI steps through the environment or a file, never pasted into a script.** Why: a title is text someone else wrote; pasted into a script it runs as a command.
- The `gh` command line, signed in, for `/land`, `/shipped` and the doctor.

The checks are wired into each clone's hooks folder without changing which folder git uses (WHY: hook-wiring).

## 19. Hard-won lessons

Short forms. Each has its story in `docs/opskit/WHY.md` under "Lessons".

1. Changing the hooks path turns off every hook in the old folder. Wire into the folder git already uses.
2. A merge that deletes the branch can remove the worktree holding it. Move untracked handoffs out first.
3. An isolated builder starts from the remote main as it is at launch, not from the lane's branch. Merge main into the lane first, then give builders that commit.
4. A builder that hands back with nothing committed loses its worktree. Relaunch a fresh one; do not resume it.
5. Before planning a fix to what a page says, drive the page and confirm a control reaches that code.
6. A diff review that can run code finds what a plan review cannot. Both are needed.
7. Before a plan gate, search the tests for pins on everything the change moves, and check each planned test for duplicate coverage.
8. Replacing a shared helper drops the rules it enforced. List its filters first and carry each across.
9. A picture of a number is drawn from the number the page prints, not from the raw value.
10. A researched claim is checked against the exact passage it cites, by the writer and by the reviewer.
11. A model call that is shown sealed text saves nothing it writes in its own words. Split the call.
12. A hung run: stop it first, quote the output that exists, find the cause in the source, and only then propose a rerun. Never rerun a paid run as a reflex.
13. A reviewer told "web only" still called a paid connector. Limit tools mechanically, not by brief.
14. A budget check must hold its estimate while the call is in flight, or two calls pass on one remaining amount.
15. When code moves out of a protected file, the protection moves with it, in that change.
16. An empty scan must never read as a clean one. Checks fail closed.
