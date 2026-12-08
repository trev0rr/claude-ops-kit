---
name: review-gate
description: Use when a branch, PR, plan or protected-file diff needs its blind review - "/review-gate", "review gate", "blind review this diff/PR", "/review-gate on the plan", the protected-file review. One fresh reviewer that wrote none of the change, run headless in a copy under /tmp, reviews against a fixed rubric; at most two rounds; PASS or FAIL with file and line for each finding. A plan and a protected-file diff each have a short section of their own.
---

# Review gate

A blind review by one fresh reader that wrote none of the change. A builder never grades its own lane, and reviewers get a fresh context every time.

**The reviewer is not a subagent of this session.** A subagent starts in this repo and inherits its instructions and this session's memory, your own notes among them, so it is not blind. The reviewer runs as a separate headless session in a copy of the tracked files under `/tmp`, with Read, Grep and Glob only and no connectors. `blind_review.py` in this folder does the copy, the launch and the cleanup. The model is `reviewer_model` in `PROJECT.md`.

If the headless session cannot start here (the helper exits 127, or the harness refuses the command), do not fall back quietly. Say so, print the command the helper gave for the owner to run, and report the review as **not obtained**. A subagent review may be offered as second best only when it is labelled "not blind" wherever its verdict appears.

## 1. Build the input (you, the author)

1. The diff, written to this session's scratchpad (never the repo, where a stray diff file gets staged with the work):
   - a branch: `git fetch origin`, then `git diff origin/main...HEAD --output=<scratchpad>/review-diff.patch` (use the default branch from `PROJECT.md` where this says main)
   - a PR: `gh pr diff <N> > <scratchpad>/review-diff.patch`
2. The changed-file list: `git diff --name-only origin/main...HEAD`.
   The commit messages, since the reviewer's copy has no history: `git log origin/main..HEAD --format='%h %s%n%b' --output=<scratchpad>/review-commits.txt` (for a PR: `gh pr view <N> --json commits --jq '.commits[] | .messageHeadline + "\n" + .messageBody' > <scratchpad>/review-commits.txt`).
3. **Look at the diff yourself before sending it.** If it holds sealed text, a key or a value from the secrets file, STOP: that is already a FAIL, and sending it on spreads it.
4. If the change touches pages or styles, take the measurements listed under "Checks" in `PROJECT.md` yourself and put the results in the brief. The reviewer cannot render a page. If you could not measure, write "not measured".
5. Commit your work first. The reviewer's copy is the tracked files at `HEAD`, so an uncommitted change is invisible to it.

## 2. Write the brief and run the reviewer

Write the brief to `<scratchpad>/review-brief.md`, in this order:

1. "You are a blind reviewer. You wrote none of this change. You are in a copy of the project's tracked files. The diff is `_review/review-diff.patch` and its commit messages are `_review/review-commits.txt`. The plan it was built from is `<the plan's path under docs/plans/>` (leave this sentence out when the change had no plan). Read `AGENTS.md`, `PROJECT.md` (its Boundaries section above all) and the changed files listed below; you may read and search anything else in this folder, the tests included. Read nothing outside this folder. Open your reply by quoting the first line of the diff file."
2. The changed-file list, and the measurements from step 1.4.
3. The rubric (section 3) and the blocking rule (section 4), word for word.
4. The output format (section 6), ending with: "Last, list every file you opened."

Then one command:

`python3 .claude/skills/review-gate/blind_review.py --brief <scratchpad>/review-brief.md --file <scratchpad>/review-diff.patch --file <scratchpad>/review-commits.txt`

Print its reply as it came. Paste the verdict line and the round count into the PR body under `## Blind review`; `/land` shows a FLAG for a PR without it.

## 3. The rubric (fixed; every item answered, "n/a" where it does not apply)

1. **Correctness and edge cases.** Does the code do what its commit says, for the empty, missing and duplicate inputs it can actually receive? Are errors handled with a clear message?
2. **Security.** A new route or page sits behind the checks its neighbours have. No injection (queries, shell, paths, templates). No link built from data without a scheme check. No secret, key or secrets-file value in code, tests or docs.
3. **No sealed text.** Nothing from a sealed store, and no quote from one, anywhere in the diff: code, fixtures, tests, docs, commit text.
4. **No real names in fixtures.** Fixtures, tests and examples use invented people, companies and domains. An invented name that looks like a real firm counts as real.
5. **Nothing new under a sealed store.** No added or modified path under the folders `PROJECT.md` lists as sealed.
6. **Boundaries.** No edit to a frozen or human-applies file. An edit to an approval-tier file carries the `BLOCKED protocol:` line or discloses the owner's approval in its commit message. A patch file exists only for a human-applies or frozen file. Any touched flag-in-plan region is named.
7. **Page checks**, only if pages or styles changed: each check in `PROJECT.md` "Checks", judged from the author's measurements. "Not measured" makes the item "unverified", not a blocker; the reviewer reads the styles for the obvious cases instead.
8. **Test economy.** For each added test: does it reach a line, branch or invariant no sibling reaches, or is it one more input on a shared path that belongs as a case of an existing test? Does any assertion compare output to a sentence copied from it? Does any test exercise a function nothing outside tests calls? Does the diff add more test functions, net, than `test_budget` in `PROJECT.md` allows, where the plan does not say why? These are findings, not blockers.
9. **Duplicate coverage.** Does a new test assert a behaviour that an existing test already asserts, with no new input and no new branch? If yes, blocker; name the existing test by file and line. (A new input on a path an existing test already takes is item 8, a finding: it belongs as a case, but it does cover something.)
10. **Scope.** Does the diff do what its plan and commit messages say, and only that? Name any option, setting, abstraction, fallback or special case that nothing in the plan asks for and no caller in the code uses. An extra that changes what a user can see or do is a blocker; any other is a finding. (The plan rubric blocks every extra, because cutting one from a plan is free. Here the code exists: an extra a user can see is a product choice nobody made, so it blocks, and any other costs upkeep the owner can weigh from the PR's list.)
11. **A test for the change.** For each behaviour change, is there an added or changed test that would fail without it? Blocker when there is none, unless the plan says no test can reach the change and says how it was checked instead. A change that alters no behaviour needs none: "n/a".
12. **No weakened test, no hidden failure.** Is an assertion loosened, or a test skipped or deleted? That is a blocker unless the plan covers it: it says the behaviour was meant to change and names the test, or it names the test as redundant together with the test that still covers what it covered. Does new code catch an error and carry on with an empty or default result? Blocker; name the line.
13. **Reuse and leftovers.** Does a new function repeat one that already exists (search for it)? Is the code this change replaces still there? Does the change do a job a second way where the code around it already has one? These are findings. A dependency the diff adds and the plan does not name is a blocker.

Items 10 to 13 are `AGENTS.md` section 14 as a reviewer sees it. They are in the rubric because an author cannot see their own extras: every addition looked needed while it was being written.

## 4. What blocks

Block only on a real problem, or on input the project's own code could plausibly produce: a value from a store, a file the app reads, a form it renders, another module here. A finding that needs exotic or hostile input nothing in the system produces is not a blocker. Style is never a blocker: the lint command settles style before the commit, and a style argument uses up a round that a real problem may need. Items 9, 11 and 12 block, and items 10 and 13 block in the one case each names; item 8 does not.

The author lists each non-blocking finding in the PR under `## Noticed, not fixed`, with file and line. One becomes an issue only when it meets the bar in `AGENTS.md` section 15.

## 5. Rounds: at most two, then stop either way

1. Round 1: review.
2. FAIL: the author fixes the blockers once, commits, and builds a fresh diff (section 1). Before sending it back, check the fix against every input the blocker named, not only the one that failed. Add nothing new: every added line is a fresh chance of a round-2 blocker.
3. Round 2: a **new** headless reviewer gets the new diff plus round 1's blocker list, and says whether each is fixed and whether the fix added a new one.
4. Stop. A round-2 FAIL is reported as FAIL with its findings. There is no round 3. Do not argue a finding away by asking again: a reviewer asked often enough will agree, and each fix adds new text to review, so the loop does not end by itself.

One reviewer takes the whole diff. Never split a list of fixes across one reviewer each: a reviewer that sees one fix cannot see that two of them contradict each other.

## 6. Output

The reviewer returns, and you print word for word:

```
VERDICT: PASS | FAIL
Blockers:
- path/to/file:123 - what is wrong - why it blocks (rubric item N)
Non-blocking (for the PR's "Noticed, not fixed"):
- path/to/file:45 - finding
Rubric: 1 ok | 2 ok | 3 ok | 4 ok | 5 ok | 6 ok | 7 n/a | 8 ok | 9 ok | 10 ok | 11 ok | 12 ok | 13 ok
Files opened: ...
```

PASS means zero blockers. After the last round add the round count. Delete the scratchpad diff and brief when finished, so the next review cannot pick up a stale one.

## 7. Checking the review before you trust it

- Its first line quotes the first line of what you sent. If not, it read something else.
- Pick two specifics it cites (a function name, a number, a file) and search for them in the diff. If they are not there, the review is void.
- Its "Files opened" list stays inside the copy.
- A fast, off-format, unusually clean verdict is a reason to look, not a reason to relax.

A void review is rerun with a fresh reviewer and disclosed in the PR. It does not count as a round, because it reviewed nothing; it is disclosed because the owner should know a verdict was thrown away.

## 8. Reviewing a plan ("/review-gate on the plan")

`AGENTS.md` section 6 gates the plan before any file changes. The reviewer, the two rounds and the output shape are the ones above. What differs:

- **Input.** Two files: the request as the owner wrote it, word for word (saved in the scratchpad at the start of the lane), and the plan (`docs/plans/YYYY-MM-DD-<slug>.md` on the lane's branch). No conversation, no reasoning beyond the plan: the reviewer judges what is written, which is all the builder will have.
  `python3 .claude/skills/review-gate/blind_review.py --brief <brief> --file <request> --file <plan>`
- **Rubric.** (1) Every item of the request is covered, as its words say. (2) Nothing off-limits is touched: a frozen or human-applies file, anything the request rules out, a boundary in `AGENTS.md` or `PROJECT.md`. (3) The plan is correct in each state the change can meet. (4) No old rule or behaviour is left standing beside the new one. (5) No boundary is weakened beyond what the request asks. (6) Test economy, items 8 and 9 above, applied to the planned tests. (7) Each NEEDS-ME the plan takes is one a lane may take. (8) Nothing beyond the request: no feature, option, abstraction or dependency that the request does not ask for and the work does not need. (9) Each behaviour change names the test that will fail without it (or says why none can reach it and how it will be checked instead). Any new dependency, any change to the shape of stored data, any test to be changed or removed, and a planned count of new test functions over `test_budget` is called out with its reason.
- **Why (8) and (9):** they are `AGENTS.md` section 14 applied before any code exists. An extra is cheapest to cut from a plan, and the diff reviewer can only tell a planned change to a test from a quiet one if the plan named it.
- **Blocks:** a request item missed or contradicted, an off-limits file, a state in which the result does the wrong thing, a weakened boundary, a duplicate test, something built that the request does not ask for and the work does not need, a behaviour change with neither a test named nor a reason none can reach it, a dependency or stored-data change the plan does not call out. Wording and structure do not block.
- PASS: build. FAIL: revise the plan once, and a new reviewer gets the new plan plus round 1's blockers. **A second FAIL stops the lane.** The owner decides what happens next.

Before the gate, do two searches yourself, because the reviewer will: search the tests for anything that pins what the plan moves (a constant, a status, a sentence), and check each planned test against the existing ones.

## 9. Protected file review (the protected-file protocol)

One blind pass on the exact diff of each trust or approval file. Reviewer and rounds as above. What differs:

- **Input, and nothing else:** the diff of each protected file and one line of intent for each. No plan, no other files, no tests, no project copy. Anything more lets the reviewer explain the diff to itself.
  - approval tier, before the `--no-verify` commit: `git diff --cached --output=<scratchpad>/protected-<name>.patch -- <file>`
  - trust tier, before the PR opens: `git diff origin/main...HEAD --output=<scratchpad>/protected-<name>.patch -- <file>`
  - then: `python3 .claude/skills/review-gate/blind_review.py --brief <brief> --file <each patch> --source empty`
  Look at each diff yourself first (section 1 step 3).
- **The brief** for this review is its own, because the copy is empty. It opens: "You are a blind reviewer. You wrote none of this. You are in an empty folder that holds only `_review/`: one patch for each protected file. You have no project files and need none. For each patch, the one line of intent is given below. Open your reply by quoting the first line of the first patch." Then the intent lines, the question and blockers below, and the output format.
- **Question:** does the diff do what the one line says, and only that? Blockers: a change the line does not explain; a change to who is signed in, to a secret, to a sealed store or to deploy config that the line does not name; a touched flag-in-plan region the line does not name; a secret or sealed text; a behaviour change with no guard for the inputs the file already handles.
- **Output:** section 6's shape. PASS means zero blockers.
- **A second FAIL: STOP. No commit, no `--no-verify`.** The bypass is earned only by a PASS.
- **In the PR body**, under `## Protected file review`, for each protected file: its path, the diff in a fenced block of four backticks (so a diff that holds three-backtick lines cannot end the block early), the verdict line, the reviewer's notes and the round count. `/land` refuses the PR without this section, with a protected file the section does not show, or with no PASS in it. If the protected diff changes after the review, review it again.
