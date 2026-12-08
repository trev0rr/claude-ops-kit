# Sealed lane (optional module)

Three small scripts for a project that has a **sealed lane**: one clone of the repo that is the only place holding the secrets file and the data stores. Most projects do not need this. Install it when two things are true:

- a copy of the secrets or the stores in the wrong checkout would be a real loss, and
- more than one run at a time may read or write those stores.

A project with one store and one run at a time needs only the rule ("sealed work runs in the sealed lane, through `/data-run`"), not this code.

## What is in it

| File | What it does |
|---|---|
| `sealed_guard.py` | The gate. A script calls `acquire()` first: it refuses to run outside the lane, takes a lock, and opens a run folder. Also a command line: `status`, `clear-stale`, `hold`. |
| `lane_worktree.py` | Makes a second checkout of the lane for a second session. The store and the secrets file are linked into it, never copied. |
| `ledger.py` | One append-only file of paid calls for a run, with a stop line that refuses the next call before the cap is passed. |

Standard library only. Nothing is hard-coded: the lane's path, the store folder, the secrets file name and the lock areas come from the facts in `PROJECT.md` (`sealed_lane_path`, `sealed_stores`, `secrets_file`, `lock_areas`).

## Install

`adopt.py` copies the three scripts to `<project>/opskit/sealed/` when the answers file says `sealed_lane: yes`. They run from there:

```
python3 opskit/sealed/sealed_guard.py status
python3 opskit/sealed/lane_worktree.py add <slug>
```

To add the module to a project that was adopted without it, set the sealed-lane facts in `PROJECT.md` and copy the three files by hand.

## Using the guard in a script

```python
import sealed_guard

def main():
    args = parse_args()
    run = sealed_guard.acquire(mode="scoped", area="reports")   # first line after parse_args()
    ...                                                         # run.run_dir is <store>/runs/<timestamp>/
```

A script with no `acquire()` of its own runs under one from the outside:

```
python3 opskit/sealed/sealed_guard.py hold --mode scoped --area reports -- python3 scripts/render_reports.py
```

Never `hold` a script that calls `acquire()` itself: it would wait on its own parent, and stops at once saying so.

## The three lock modes

| Mode | For a script that | Runs beside |
|---|---|---|
| `shared` | only reads | other shared runs and scoped runs |
| `scoped` (with an area) | writes one output area | shared runs and scoped runs in other areas |
| `exclusive` | writes the whole store, or has not been classified | nothing: it runs alone |

`exclusive` is the default, so a call nobody classified is safe. The areas are the fixed list in `lock_areas`; an area outside that list is refused, so a typo cannot quietly create a second lock.

A run that cannot get its lock waits (30 minutes unless `OPSKIT_LOCK_WAIT_S` says otherwise; `0` refuses at once), logs who it is waiting on each minute, then stops and names them. A waiting exclusive run holds new readers back, so it cannot starve.

## What a lock does and does not promise

- **A lock lasts one command, not one run.** A run is many commands, and another run can land between two of yours.
- **So two runs in one area must target different items.** Each run names its items before it starts.
- **Each run keeps its own temp folder and its own run folder.** No lock protects a temp path between commands, and one run's cleanup must not be able to delete another's input.
- **Caps do not add up.** Each run's spend cap is its own, so what is at risk is the sum of the live runs' caps.
- **Readers can see a mix of old and new files** in an area that is being written. Anything that needs a consistent view of an area takes that area's scoped lock.

## Stale locks

Every lock is a kernel lock, so it is dropped the moment its process dies. What a killed run leaves behind is its label, a small file saying what it was. The next run reads the labels:

- A dead **reader** wrote nothing. Its label is cleared with a warning and the run carries on.
- A dead **writer** in the next run's way may have left partial output. The run stops and names it. Look at what that run wrote, then clear it by hand:

  ```
  python3 opskit/sealed/sealed_guard.py status
  python3 opskit/sealed/sealed_guard.py clear-stale <holder-id>
  ```

- A dead writer in another area is logged and left for whoever works there next.

Never delete a lock file or a label by hand, and never clear a live holder. `clear-stale` refuses a live one.

## Worktrees of the lane

A second session in the lane needs its own checkout. Make it only this way, from the lane's primary checkout:

```
python3 opskit/sealed/lane_worktree.py add <slug>
python3 opskit/sealed/lane_worktree.py list
python3 opskit/sealed/lane_worktree.py remove <slug>
```

- The worktree's store folder and secrets file are **links** back to the lane. There is one store and one key.
- **Never start a harness-made worktree in the lane.** A harness that copies untracked files into new worktrees would leave a real copy of the secrets file. The guard, `lane_worktree.py` and the doctor each name such a copy; none of them deletes it.
- At most two worktrees beside the primary checkout. That is a starting number, not a measured one.
- A worktree reads the lane's tracked store files through the link, not its own branch's copies. So the primary checkout does not switch branches or pull while a worktree run is live.
- `remove` runs after that session has exited. It never forces: it refuses a worktree with uncommitted changes, a non-empty `artifacts/` folder (unless `--discard-artifacts`), or a copied secrets file. A branch git does not count as merged stays for the owner to decide.

## The ledger

```python
from ledger import SpendLedger

book = SpendLedger(run_dir / "spend.jsonl", stop_line_usd=9.00)   # a little under the owner's cap
book.check("model_api", estimate_usd)      # raises SpendCapReached before the call
...                                        # the paid call
book.record("model_api", actual_usd, {"input_tokens": 1200, "output_tokens": 300})
```

One line per paid call, appended and never rewritten. `meta` takes numbers only, so no text from a sealed store can land in the ledger. A line that cannot be read stops paid calls instead of counting as zero. Subagent and harness spend is not in the ledger; a run's report says so.

## Tests

`tests/test_sealed_guard.py`, `tests/test_lane_worktree.py` and `tests/test_ledger.py` in the kit cover: refusal outside the lane, which modes run side by side, a dead writer stopping the next run until it is cleared, a dead reader being cleared, `hold`, the installed layout, worktree links and clean status, the worktree limit, removal, a copied secrets file, and the ledger's stop line. Not covered: the 30-minute wait path and its once-a-minute log line, a writer killed while running under `hold`, and two machines sharing one store over a network drive (kernel locks are not reliable there; do not do it).
