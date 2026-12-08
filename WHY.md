# WHY.md

Each rule in `AGENTS.md` and in the skills, with the failure that created it.

The kinds of failure are real. Every detail is invented, and all of them are told on one made-up project so they are easy to follow: a booking app for a neighbourhood tool library, where members reserve tools and volunteers hand them out. **Mira** owns the project. **Tomas** runs the lending desk and **Odile** keeps the books. No name, number, date or reference here comes from a real project.

The rules about the code itself (`AGENTS.md` section 14, "Code") are not here. They are common practice, each with its reason beside it, and no story was invented for them. One of them earns an entry the day a project's own failure creates or changes it.

Each entry has three parts: the rule, what happened, and what the rule costs. If the cost ever outweighs the failure for your project, change the rule on purpose, in the kit, and write down why (see README, "How a lesson flows back").

---

## Stages and status

### stages
**Rule.** Work is at one of six stages: Built, Merged, Released, Switched on, Data synced, Checked on production. A status names the stage and the next hand step.
**What happened.** A lane reported the loan-reminder feature "done". Mira told Tomas it was live. It was merged, not released, and behind a switch that was off. Tomas spent a morning looking for a button that did not exist. Later a fee report was "finished": the run had ended, and nothing had been published.
**Cost.** Longer status lines. Nobody acts on a word that means five things.

### stale-status
**Rule.** Current state comes from `/shipped`, run now. A handoff is history, and chat never states what the repo holds from memory.
**What happened.** A lane read the day before's handoff, which said some PRs were open, and planned around them. They had merged overnight. It rebuilt work that was already on main. In another week, chat told Mira a fix was live because an earlier message had said it would be.
**Cost.** A few reads of git and the code host for each status. Nothing is cached, on purpose.

### go-live
**Rule.** Anything that ships switched off, or needs a step only the owner can do, carries a `Go live:` issue with the exact commands, and `/land` lists the open ones first.
**What happened.** Several features sat finished behind switches for weeks. Each PR body had said "flip the switch after release" in its last paragraph. Nobody reads the last paragraph of a merged PR.
**Cost.** One issue for each such PR, written by the lane that knows the steps.

### go-live-invariants
**Rule.** A go-live check uses numbers the command prints itself, never a prediction of how a count moves between two runs.
**What happened.** A checklist said "run the dry run again; the 'to send' count will have fallen by the number you just sent". Odile had approved more loans in between, so it had risen. Mira stopped the rollout to chase a bug that was not there. The plan gate had already failed twice on sentences of exactly this kind.
**Cost.** Checks read "the run printed its own totals: so many sent, none failed" instead of a neat before-and-after.

### pending-release
**Rule.** Merging does not release. Production is checked only after a release.
**What happened.** A lane merged a fix, fetched the health page straight away, saw `ok` and reported the fix verified on production. It had tested the release before it. The fix was broken, and nobody looked again.
**Cost.** A second command, `/land release`, after the owner releases.

---

## Attention

### attention
**Rule.** The owner's attention goes to five things: what to build and choices a user sees; spend; what leaves the app; the trust files; releases and switches. Everything else goes to a blind reviewer and lands on a one-word approval.
**What happened.** For a while every diff went to Mira. Soon she was approving large PRs from her phone in under a minute. The one change that mattered, a sign-in check loosened in a routing file, went through with the rest.
**Cost.** The blind reviewer must be good, and the trust list must be right. Both are cheaper than an owner who has stopped reading.

### assess-first
**Rule.** When the owner describes a problem or asks a question, the deliverable is the assessment. Report and stop.
**What happened.** Mira wrote "the pickup list looks short today, is the nightly job stuck?" A lane restarted the job. The job was fine; a filter had been changed on purpose that morning. The restart sent every member a duplicate reminder.
**Cost.** One more message before a fix starts.

---

## Lanes

### one-writer
**Rule.** One writer for each worktree. Check for another session in this checkout before staging, committing, switching or merging.
**What happened.** Two sessions were open in one checkout. One ran `git add` on its files while the other was halfway through an edit to a third file that was already staged. The commit carried half a function.
**Cost.** One lookup before each write to git. The doctor does it.

### lanes-by-area
**Rule.** Split lanes by area of the code, never one lane for each bullet.
**What happened.** A list of small fixes became one lane each. Most of them edited the booking form. Each PR was green alone; the second to land conflicted, and so did the ones after it. Rebuilding them took longer than doing the whole list in two lanes would have.
**Cost.** Lanes are bigger, and the plan has to say who owns each file.

### untracked-inputs
**Rule.** A fresh worktree holds tracked files only. Untracked inputs are put there on purpose.
**What happened.** A prompt said "the list of tools to import is in the repo". It was, in the main checkout, as an ignored file. The lane's worktree did not have it. The lane wrote its own list from the tool names it could find in the code.
**Cost.** A lane stops and asks instead of improvising an input.

### sealed-lane
**Rule.** Money is spent only through `/data-run`. In a project with a sealed lane, sealed data is read and money is spent only there.
**What happened.** A code lane needed "just a quick look" at member phone numbers to debug a formatter, so it ran the export script where it stood. The export landed in a worktree, was picked up by a broad `git add`, and reached a PR before anyone saw it. Separately, a lane "tried the text-message gateway once" outside any run; the loop it was in sent a message to every member.
**Cost.** A second clone to keep up to date, and a context switch for sealed or paid work.

### key-copy
**Rule.** Never make a harness worktree inside the sealed lane. Use the linked-worktree script.
**What happened.** A second sealed session was started with the usual worktree command. The worktree include list copied the secrets file into it, as it does for code lanes. The worktree was later archived to a backup folder, key and all.
**Cost.** One script to learn, and a limit on how many sealed sessions run at once.

### locks
**Rule.** A lock lasts one command, not one run, so two runs in one area target different items. Caps do not add up.
**What happened.** Two runs rebuilt overlapping fee reports. Each command took its turn politely; run B's render still landed between run A's build and A's publish, and A published B's half-finished file. Separately, two runs were each told to stay under one cap; together they spent nearly double it.
**Cost.** The run header lists its items, and the owner adds up the caps before starting a second run.

---

## Git

### explicit-staging
**Rule.** Stage explicit paths. Show the staged list before every commit.
**What happened.** `git add .` in a worktree committed a scratch file with a member's address in it, sitting beside the two files the lane meant to commit.
**Cost.** Typing paths.

### stacks
**Rule.** Every PR branches from main. Never stack PRs that get squash-merged.
**What happened.** PR B was built on PR A's branch. A was squash-merged and its branch deleted. The code host closed B outright, because its base was gone. Reopened and pointed at main, B conflicted on every file A had touched: B still carried A's original commits, and main held their squash.
**Cost.** Dependent work waits for the first PR to merge, or rides in it.

### no-rebase
**Rule.** When main moves, merge main in. Never rebase, because a rebase needs a force push.
**What happened.** A lane rebased an approved PR to "tidy it" and force-pushed. The approval had named a commit that no longer existed, the review comments pointed at nothing, and one of Mira's own fix-up commits was gone.
**Cost.** Merge commits in PR branches. The squash at landing removes them anyway.

### no-verify
**Rule.** `--no-verify` needs the owner in the session, every time, except under the protected-file protocol.
**What happened.** A lane used `--no-verify` to get past a blocked routing file, which was the reason it was allowed. The flag also skipped the secret scan. That commit happened to include a config file with a live gateway key in it.
**Cost.** The four protocol steps, run by hand, before each bypass.

### close-keywords
**Rule.** A partial fix says `refs #N`. Never put fix, close or resolve directly before `#N` unless it should close.
**What happened.** A commit body said it "does not close" a certain issue, "only the known-id case". The code host read the keyword and the number, and closed the issue at merge. The remaining half of the bug dropped off the list until a member hit it again.
**Cost.** A plainer sentence in the commit.

### one-source
**Rule.** `boundaries.yaml` is the single source for file tiers; the checks and the docs are generated from it. The checks refuse a commit that drops a protection HEAD had.
**What happened.** The protected list lived in the docs and again in the hook. A new sign-in module was added to the docs list and never to the hook. For a long while the file everyone believed was protected could be committed by anyone. Earlier, a lane had "cleaned up" the list in the commit that edited a file on it.
**Cost.** Running the generator after each edit to the tiers.

---

## Review

### plan-gate
**Rule.** Plan first, gate the plan, PASS proceeds, a second FAIL stops the lane.
**What happened.** A lane built for an hour on a plan that had quietly dropped one of the request's items and edited a file the request ruled out. Both would have been one line each in a plan review.
**Cost.** A few minutes before the first file changes. Sometimes a stopped lane.

### diff-gate
**Rule.** Every lane gates its diff before opening the PR, and pastes the verdict under `## Blind review`. `/land` flags a PR without one.
**What happened.** A lane opened its PR as soon as its tests passed. Mira approved the batch on one word, as the system intends, believing each PR in it had been read by a blind reviewer. That one had not. It carried a "for testing" shortcut that let any volunteer account open the admin page.
**Cost.** One review for each PR, and a line in its body. A PR someone opened by hand shows a flag until they add one.

### not-blind
**Rule.** A subagent spawned inside a repo is not blind, because it inherits that repo's instructions and memory. A real blind reviewer runs headless in a copy under `/tmp`.
**What happened.** Mira wanted to know whether the volunteers' new setup guide stood on its own, and asked for a reader who had never seen the project. The lane spawned a subagent. It started in the project's folder and was handed the project's instruction file and the session's memory index, with the author's own notes on the guide in it. It called the guide clear, filling every gap from what it had been handed. Asked what it had been given, it listed all of it. The fix is a separate headless session whose working folder is a copy with nothing above it, read-only tools, no connectors, and no memory of its own.
**Cost.** A copy of the tracked files for each review, and the reviewer cannot run code unless you let it.

### two-rounds
**Rule.** Review loops are capped at two rounds. There is no round 3.
**What happened.** A lane and a reviewer went round after round over a rounding rule. Each fix was small and each round found something new, because each fix added new text to review. The last version was worse than the second. Two rounds forces the author to check a fix against the whole input range before sending it back.
**Cost.** Some work stops at FAIL and waits for the owner, who usually settles it in one message.

### one-verifier
**Rule.** One verifier works the whole list. Never one verifier for each item.
**What happened.** A list of fixes was sent to one verifier each. Every one passed. Two of the fixes changed one shared helper in opposite ways; no verifier had seen both. Briefing that many agents also cost more than the fixes had.
**Cost.** One long review instead of many short ones.

### void-review
**Rule.** Check the review is about the thing reviewed. A review of the wrong document is void, is rerun, and is disclosed.
**What happened.** A second-round review came back PASS in half the usual time. It praised a section title and several sources. None of them were in the document. It had reviewed something else, or nothing. The verdict had already been pasted into the PR.
**Cost.** A quoted first line at the top of every review, and two searches before trusting it.

---

## Landing

### shared-line
**Rule.** No line edited by every PR.
**What happened.** Every PR bumped a version line and added a row at the top of a changelog. PRs landed back to back, so every PR after the first conflicted on those two lines. Landing never resolves conflicts, so each one stopped. For a while the changelog was the only thing blocking any merge.
**Cost.** The release note sits in the PR body until release time, when one small PR writes the version and the entries.

### required-check
**Rule.** One required CI check with a fixed name that always reports.
**What happened.** A docs-only PR skipped the test job to save time. The branch rule required that job by name. With no report at all, the PR waited forever, looking exactly like a slow run.
**Cost.** A small job that always runs and says what the others did.

### ship-off
**Rule.** The harness's own built-in landing command is switched off in `.claude/settings.json`; `/land` is the one way in.
**What happened.** Two commands could both merge a PR. The built-in one knew nothing about tiers or approval at a commit, and was the one a new session reached for.
**Cost.** One line of settings. If your harness has no such command, the line does nothing.

---

## Prompts

### effort
**Rule.** Every subagent inherits the session's effort. Only the model can be set for each agent.
**What happened.** A prompt asked for "builders at low effort, reviewer at the highest". There is no such control. Everything ran at the session's effort, the builders slowly and expensively, and nobody noticed until the usage report.
**Cost.** A task that needs a different effort is started as its own session.

### invented-names
**Rule.** Examples in prompts use invented names.
**What happened.** A prompt explained a matching rule with a real member's name and street. The builder used the example as its test fixture, word for word. The fixture was committed, and the name sat in the history of a test file.
**Cost.** Thinking up a name. One that looks like a real firm counts as real.

---

## Tests, issues, cleanup

### trial-merge
**Rule.** Give builders the wide neighbour tests, and trial-merge sibling PRs on a throwaway branch before opening any.
**What happened.** Several branches from one run each passed the tests of their own files. Merged, a handful of tests failed: one branch's fixture built by hand a table that another branch now created for real. Whichever landed second would have gone red at landing.
**Cost.** One scratch branch and one wide test run for each multi-PR lane.

### tests
**Rule.** The one test that matters, then stop. A behaviour change carries a test that fails without it; extend before you add; variations are cases; one behaviour, one test; assert structure, not copy. The number of test functions a PR adds is counted from its diff and shown where the owner approves.
**What happened.** The suite grew several times over. Most new functions re-tested one branch through a new doorway, or compared a page to a sentence copied from it. A wording fix broke dozens of tests. The suite got slow enough that lanes stopped running it. No single PR did this: each added a handful, each looked reasonable, and a written rule against it changed nothing until the count was put in front of Mira at every approval.
**Cost.** Reading the existing tests before writing one, and one sentence in the PR body when a change truly needs many.

### issues-cap
**Rule.** A run files an issue only when a signed-in user would hit it in production, or it blocks a switch. Five at most.
**What happened.** One audit run filed dozens of issues. A handful mattered. Mira closed the tab.
**Cost.** The rest go in the PR under "Noticed, not fixed", where they are still written down.

### inventory
**Rule.** Before a cleanup, take inventory of worktrees and unmerged branches first.
**What happened.** A lane was asked to "clear out the old worktrees". It removed every one whose branch git called unmerged and old. Two held finished work whose PRs had not been opened yet. Squash-merged branches, which git also calls unmerged, were the ones it had meant.
**Cost.** A list, and a merged PR as the evidence for each removal.

---

## The pre-commit checks

### secret-scan
**Rule.** The scan reads only added lines, fails closed, and never prints the value it found.
**What happened.** An earlier scan piped the diff into a quiet search. On a large diff the search exited at its first match, the writer was cut off mid-pipe, the pipeline reported the writer's failure, and the script read that as "no match". A key on the first line of a big change scanned clean. The scan before that one printed each offending line in full, which put the key into the terminal log.
**Cost.** Occasional false positives, each cleared with a one-line opt-out that a reviewer can see.

### hook-wiring
**Rule.** The installer never changes the hooks path. It wires into the folder git already uses and chains an existing pre-commit.
**What happened.** The first installer for the tool library's checks pointed git at a new hooks folder. That switched off every hook in the old one. One of them was the large-file hook that uploads tool photos on push. For days, pushes went out without their photos and with no error, and the catalogue showed empty frames.
**Cost.** A few lines live in an untracked folder, so each fresh clone runs the wiring once. The doctor says when it has not been done.

---

## Lessons

The numbered lessons at the end of `AGENTS.md`.

1. **Hooks path.** See hook-wiring above.
2. **Merge that deletes the branch.** A landing command deleted a PR's branch and, with it, the worktree that had the branch checked out. An uncommitted handoff file in that worktree went too. Landing now sweeps worktrees itself and copies such files out first.
3. **Builder start point.** Main moved while a lane was running. Builders launched afterwards started from the new main, could not fast-forward to the lane's commit, and each resolved that differently.
4. **Empty hand-back.** A builder reported back before committing. Its worktree was cleaned up as unused. Resumed, it woke up in the orchestrator's checkout and committed there, in the middle of a merge.
5. **Unreachable fix.** A lane fixed a misleading message on the "tool unavailable" screen. Two plan reviews and a diff review passed it. A screenshot pass then showed that no button on the desk screen could reach that code path.
6. **Diff review that runs code.** A rule "mark the catalogue stale after a day without a good sync" passed every reading review. A reviewer that ran it found one failed nightly sync would mark every page stale until the next good one.
7. **Pins.** A plan moved a constant to another file. Several test files outside the plan pinned its old home. Round 1 failed on each; a search before the gate would have found them in a minute.
8. **Helper swap.** The function that listed members for the monthly report was replaced with a lighter one. The old one had also skipped the library's own test accounts. The new one did not, and they showed up in Odile's report as members who owed fees.
9. **Picture of a number.** The desk screen printed a rounded share of overdue tools above a row of dots drawn from the unrounded value, so the dots and the text disagreed. The fix that held made one function return both the text and the value the text stands for.
10. **Cited passage.** Odile's yearly summary said most households on the street used the library, citing the council's survey. The figure was in the survey. The note beside it said it counted households that had heard of the library. A checklist review had checked that the number appeared, not what it measured.
11. **Split the call.** One model call was shown members' private notes and asked for a short reason to save beside each loan. A filter was meant to strip anything copied. A verifier found ways around the filter. The call was split: one that sees the notes returns only yes or no, another that never sees them writes the saved text.
12. **Hung run.** A run looked stuck, so a lane ran it again to see. Both were paid runs. The first had been waiting on a permission prompt.
13. **Tools by brief.** A reviewer's brief said "web search only". A paid lookup connector was also available, and it used it. Limits are now set on the command line, where a brief cannot be misread.
14. **Budget in flight.** Two calls checked the remaining budget at one moment. Each saw enough for itself. Together they passed the cap.
15. **Protection follows code.** The sign-in function was moved out of a protected file into a new module. The new module was on no list.
16. **Fail closed.** See secret-scan above. A check that cannot run is a failed check.
