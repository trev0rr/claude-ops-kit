---
name: data-run
description: Explicit-only. Runs ONLY when the owner types /data-run by name. Never start it because a request mentions data, a batch, spend or a paid API - spending is the owner's decision, made by typing the command and giving a cap. The one way to run anything that reads sealed data or spends money, under a cap the owner gave in this session.
disable-model-invocation: true
---

# Data run

The one way to run work that reads sealed data or spends money on a paid API. One door means one place where the cap, the canary, the ledger and the cleanup happen. `PROJECT.md` says what is sealed ("Sealed lane"), which APIs cost money and their default caps ("Paid APIs"), and which checks every item must pass ("Checks"). Where this file and `PROJECT.md` disagree, `PROJECT.md` wins.

A finished run is not published. The stages after a run are the ones in `AGENTS.md`: its output still has to be synced, switched on where that applies, and checked on production.

## Where it runs

| `PROJECT.md` says | The lane for this run | Run folder | Locks |
|---|---|---|---|
| `sealed_lane: yes` | The sealed lane's clone, or one of its linked worktrees. Nowhere else. | `<first sealed store>/runs/<UTC stamp>-<slug>/` | `opskit/sealed/sealed_guard.py` |
| `sealed_lane: no` | An ordinary worktree lane, like any other lane. Never the main checkout. | `.runs/<UTC stamp>-<slug>/` at the top of that worktree (git-ignored) | None. One paid run at a time. |

With no sealed lane there is no sealed key, no store and no linked worktree, so steps 2.4 to 2.6 and the lock parts of section 3 do not apply. Everything about the cap, the canary, the ledger and the report does.

## 1. First lines of every run

Run `git rev-parse --show-toplevel` (the only command before this header, so the header is the first thing in the transcript, ahead of anything that could read or spend), then print these lines as the run's first output:

```
Task: <what this run does, one sentence>
Spend cap: <amount> (given by the owner in this session)
Publish to production: yes | no (the owner's answer in this session)
Lane: <output of git rev-parse --show-toplevel>
Lock: <shared | scoped:<area> | exclusive | none>
Items: <the ids this run writes, or "none">
Run folder: <from the table above>
```

- **No cap given: ask for one and do nothing else until answered.** A default in `PROJECT.md` is a suggestion to offer, never a cap to assume: a cap is a decision about this run, today.
- **Publish not stated by the owner in this session: ask.** Never infer it from the task's wording, because "rebuild the report" and "rebuild and publish the report" differ by a write to production. Their "yes" is the I-RUN approval for section 9's production steps, and nothing else.
- `Lane` must match the table above. With a sealed lane, anything other than the sealed lane or its linked worktrees: print `STOP: not the sealed lane` and end the run. With none, the main checkout: print `STOP: start a worktree lane for this run`.
- Two runs in one area must have different `Items`. If they overlap, STOP: a lock lasts one command, so only different items keep two runs apart.

## 2. Lane checks (each its own plain command)

1. `python3 opskit/doctor.py`. Any FLAG: STOP, because a paid run should not start in a checkout the doctor says is set up wrong. Another session in this checkout: STOP.
2. `git status --porcelain` is empty, so everything this run commits is the run's own.
3. A run branch from fresh main: `git fetch origin`, then `git switch -c run/YYYY-MM-DD-<slug> origin/main`. In a linked worktree the script that made it already did this.
4. The sealed key is present, by name only: count the lines that assign it. Never print the secrets file or any value from it; the session's transcript is a copy.
5. In a linked worktree, the store and the secrets file are links. A real secrets file in a worktree is a copy of the key: STOP and tell the owner.
6. Never start a harness-made worktree in the sealed lane, and never an isolated subagent: each would copy the secrets file. A second session uses `python3 opskit/sealed/lane_worktree.py add <slug>`.

## 3. The run folder and the lock

- **One run folder for each run**, made now and private (`mkdir -m 700`, so no other account on the machine can read it). It holds the whole run: the ledger, results, the pre-run copies, a manifest. Its name goes in the header.
- With the lock module installed (`opskit/sealed/`): a script that calls `sealed_guard.acquire()` takes its own lock. Run anything else under one:
  `python3 opskit/sealed/sealed_guard.py hold --mode scoped --area <area> -- <command>`
  Use `exclusive` for anything that writes the whole store or that nobody has classified. Never `hold` a script that acquires for itself: it would wait on its own parent.
- **A lock lasts one command, not the run.** Another run can land between two of your commands. That is why `Items` must not overlap and why each run has its own temp folder.
- **Waiting is normal.** A run that may wait for a lock is started in the background, because the harness stops a foreground command that sits waiting past its time limit.
- **"A writer died without releasing its lock" is a STOP.** A killed run may have left partial output. Tell the owner what it names. They check what it wrote, then clear it. Never delete a lock file or a label, and never clear a live holder: the lock is the only thing telling the next run that output may be half-written.

## 4. Spend: a ledger line for each paid call, hard stop at the cap

- Every paid call lands in `<run folder>/spend.jsonl`: provider, amount, counts. Never text, so nothing sealed can end up in the ledger. With the sealed module installed that is `SpendLedger` in `opskit/sealed/ledger.py`: `check()` before the call, `record()` after. Without it, append one JSON line for each call yourself and add them up before the next one.
- Set the stop line a little under the cap. The gap absorbs a call that costs more than its estimate.
- Spent plus the next estimate would pass the cap: STOP. Before each paid step, compare what is left with the latest real cost of a comparable item, never with an old estimate.
- **Caps do not add up.** Each live run's cap is its own, so what is at risk is their sum. Say so when a second paid run starts.
- A check that holds its estimate only at the moment it looks lets two calls in flight pass on one remaining amount. Run paid calls one at a time.
- Subagent and harness usage is not in the ledger. The report says so.

## 5. Canary before every batch

1. Dry run first, for the ceiling, where the script has one.
2. A canary slice: a handful of items, enough to show each kind of input.
3. Section 7's checks pass on every canary item.
4. **STOP after the canary.** The owner reads it and says go before the batch starts. No exceptions: the canary is the last point at which a wrong run costs a handful of items.
5. **A suspiciously perfect canary fails.** Zero corrections on messy real input means the checker is not working. A high correction rate stops the run outright.

## 6. Prefer the cheaper path

Where a provider sells an asynchronous or batch price for identical work, use it, and use the path that takes a cap: a path with no cap cannot be stopped at one. Never pipe sealed output through a command that could cut it short or echo it into the session.

## 7. Checks on every item

The item checks in `PROJECT.md` run on every item, canary and batch alike. A script decides each one, not a reading, so the hundredth item is held to the standard of the first. Any script you write for them reads sealed text from the private temp folder only.

- An item that fails is section 8's problem, not a reason to adjust the check. A check loosened mid-run has stopped checking.
- One error three times in a row: STOP. It is no longer bad luck.
- A count that does not match the selection it came from: STOP. Something was dropped or doubled.

## 8. Quarantine: the old version stays live

- Before writing over any published item, copy its current file into `<run folder>/pre-run/`.
- A failed item: restore it with `cp` (never `mv`, which leaves no second copy if the restore itself goes wrong), confirm with `cmp`, list it as quarantined, and leave it out of publishing. Production keeps serving the old version.
- An item the script refused to write at all is a failed item with nothing to restore. List it, take its spend from the ledger, go on to the next.

## 9. Publish each passing item as it lands (only if "yes" in section 1)

Publishing as you go keeps progress live if the run stops early. For each item that passed section 7 after an approved canary, run the commands under "Data step" in `PROJECT.md` for that item: dry run, the real step, then a dry run again that must report nothing left to change. Delete any plain-text preview afterwards.

If the run depends on code that is not released yet, that code is merged and released first. Otherwise production is handed data its running code cannot read.

## 10. Sealed text, reviewers, commits

- Sealed text lives only in one private temp folder for this run: never the repo, the scratchpad, a report or a commit. Every plain-text path passed as an argument sits under it.
- A model call that is shown sealed text saves nothing it writes in its own words. Split the work: one call sees the text and returns only verdicts; another, which never sees it, writes what is kept. A filter on wording does not hold.
- A reviewer of a sealed run sees counts and structure, not sealed text.
- Before every commit show the store's status (it must be empty) and `git diff --cached --name-only`. Explicit-path `git add`.
- **Do not push.** When the run is over, the owner types `/land` in this lane with no number: that pushes the run branch, opens its PR and lands it. Why: a push from a sealed lane goes through the one command that sorts the tier and asks the owner before anything merges.

## 11. Stop conditions

STOP on: the cap; the wrong lane; a lock wait that ran out; a writer that died holding a lock; a copy of the key in a worktree; a failed gate (it stops that phase and every later one); one error three times; any unexpected error, empty output or count mismatch. Never improvise a fix mid-run: a fix written under a running meter has had no plan and no review. A hung step is stopped first, its existing output quoted, and its cause found in the source before any rerun. A stop still runs section 12.

## 12. End of every run, in this order

1. **Report:** `docs/handoffs/YYYY-MM-DD-<slug>.md`, counts only. Items attempted, passed, quarantined, skipped, published; spend from the ledger against the cap; the run folder; each temp path and what it held. No names from the sealed data, no sealed text, no quotes: the report is committed and read by people the data was never meant for. Every figure traces to a file in the run folder. Name the stage the output reached and the next hand step.
2. Commit the report on the run branch. Run `/review-gate` on the branch's diff, which is the report: the reviewer checks it holds counts only and nothing sealed. Keep the verdict for the PR body's `## Blind review`. Then tell the owner to type `/land` here (section 10).
3. **Cleanup, then prove it:** remove the run's temp folder and this session's scratchpad files, then `ls` each path and paste the output, the "No such file" lines included. A stop that can resume keeps what the next attempt needs, and the report names it.
4. The run's last lines are the commands for the owner to run after exit: the one that removes this session's transcript if it could hold sealed text, and, for a linked worktree, `python3 opskit/sealed/lane_worktree.py remove <slug>`.
