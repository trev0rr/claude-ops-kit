"""One gate every sealed-lane script passes through before it starts.

Why this exists
---------------
Some projects keep secrets or data stores that only one checkout may hold: the
sealed lane, a separate clone of the repo. Code checkouts and their worktrees
have no stores and no sealed key. A script that reads the stores or spends
money, started anywhere else, either finds nothing or, worse, writes a
half-built store into the wrong folder. And two runs that write the store at
once can overwrite each other.

acquire() refuses the first case and makes the second wait its turn:

    run = sealed_guard.acquire(mode="shared")   # first line of main(), after parse_args()
    ... the run ...                             # run.run_dir is <store>/runs/<timestamp>/

Where a script may run
----------------------
  1. the sealed lane's primary checkout, where the store folder is a real folder;
  2. a worktree of the lane made by lane_worktree.py, where the store folder and
     the secrets file are symlinks back to the lane. A worktree of the lane that
     holds a real secrets file holds a copy of the key, and is refused by name.
     A harness-made worktree is exactly that when the harness copies untracked
     files into new worktrees.

Locks and run folders always live in the lane's real store folder.

Configuration
-------------
Nothing is hard-coded. config() reads the project's PROJECT.md facts from the
checkout the command runs in (asked of git, never guessed from where this file
sits):

    sealed_lane_path   where the lane's clone is (OPSKIT_SEALED_LANE overrides it)
    sealed_stores      the first entry is the store folder (default: data)
    secrets_file       the untracked file that holds secrets (default: .env)
    lock_areas         the output areas scoped runs may name

The three modes
---------------
    shared      the script only reads. Runs alongside other readers.
    scoped      the script writes one output area. Runs alongside readers and
                other areas; one at a time per area.
    exclusive   the script writes the whole store, or nobody has said what it
                writes. Runs alone. This is the default, so an unclassified
                call is safe.

A lock lasts one process, not one run. A run is many commands, and two runs can
interleave between them, so each run keeps its own temp folder and run folder,
and two runs in one area must target different items.

How the locks work
------------------
Every lock is a kernel flock, which the kernel drops the moment its process
dies, however it dies. All of them live in <store>/.locks/.

  - main.lock is the main lock: shared for the shared and scoped modes,
    exclusive for exclusive.
  - area-<name>.lock is one area's lock, always exclusive.
  - gate.lock stops a writer starving. A waiting exclusive run holds the gate
    exclusively; everyone else must pass it (shared) before touching the main
    lock, so new readers queue behind the writer and running readers finish.
    It is released once the main lock is held.

Order is always area, then gate, then main. Exclusive runs take no area lock and
a run waiting on its area holds nothing else, so the order has no cycle.

acquire() waits up to wait_s seconds (OPSKIT_LOCK_WAIT_S, default 30 minutes;
0 means refuse at once), logging who it waits on, then raises a STOP naming
them. It never takes a lock from a live process.

Holder labels and stale handling
--------------------------------
Each run writes <store>/.locks/holders/<pid>-<id>.json saying what it is: mode,
area, pid, run folder, script, checkout. It holds an exclusive flock on that
file for life, so another process that can flock the label knows from the
kernel, not from the pid, that the holder is gone. A pid can be reused; a flock
cannot outlive its process. A clean exit removes the label. Only a run killed
by a signal leaves one behind.

Once a run holds its locks it reads the labels:

    dead shared holder             warn, clear the label, carry on
    dead exclusive holder          STOP
    dead scoped holder, this area  STOP (an exclusive run counts as every area)
    dead scoped holder, other area warn, keep the label, carry on
    unreadable dead label          STOP, treated as exclusive
    live holder that conflicts     STOP: the kernel granted a lock a live run
                                   should be holding, so someone deleted a lock file

A killed writer may have left partial output, so the next run in its way stops
and says so. Look at what it wrote, then clear it by hand:

    python3 sealed_guard.py status
    python3 sealed_guard.py clear-stale <holder-id>

Never delete a lock file or a label by hand.

Command line
------------
    python3 sealed_guard.py status [--store]
    python3 sealed_guard.py clear-stale <holder-id>
    python3 sealed_guard.py hold --mode M [--area A] [--wait-s N] -- <command...>

``hold`` runs a script that has no acquire() of its own under a lock.

Nothing happens at import time: no git call, no lock, no folder. Standard
library only. Every refusal is one plain ``STOP:`` line with no traceback.
"""
from __future__ import annotations

import argparse
import fcntl
import importlib.util
import json
import logging
import os
import subprocess
import sys
import time
import uuid
import weakref
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import IO, Any

LANE_ENV = "OPSKIT_SEALED_LANE"
WAIT_ENV = "OPSKIT_LOCK_WAIT_S"
DEFAULT_STORE = "data"
DEFAULT_SECRETS = ".env"
LOCK_DIR_NAME = ".locks"
MAIN_LOCK_NAME = "main.lock"
GATE_NAME = "gate.lock"
HOLDERS_DIR_NAME = "holders"
CLEARED_LOG_NAME = "cleared.log"
RUNS_DIR_NAME = "runs"

SHARED = "shared"
SCOPED = "scoped"
EXCLUSIVE = "exclusive"
MODES = (SHARED, SCOPED, EXCLUSIVE)

DEFAULT_WAIT_S = 1800.0
POLL_S = 0.2
WAIT_LOG_EVERY_S = 60.0

logger = logging.getLogger("sealed_guard")

#: Stores this process holds a lock on, so a second acquire() refuses instead
#: of waiting on itself. Maps store path to the owning pid: a forked child
#: inherits this dict but not the right to the lock.
_held_here: dict[str, int] = {}


def _stop(message: str) -> SystemExit:
    """Build the refusal every check raises: one plain line, no traceback."""
    return SystemExit(f"STOP: {message}")


# --- configuration ---

@dataclass(frozen=True)
class Config:
    """Everything a project decides: where the lane is and what it holds."""

    lane: Path
    store_name: str = DEFAULT_STORE
    secrets_name: str = DEFAULT_SECRETS
    areas: frozenset[str] = frozenset()
    default_branch: str = "main"


class _NoFacts:
    """Stands in when PROJECT.md cannot be read: every fact is not set."""

    def get(self, key: str, default: str = "") -> str:
        """Nothing is set, so every fact reads as ``default``."""
        return default

    def list(self, key: str) -> list[str]:
        """Nothing is set, so every list is empty."""
        return []


def _project_module() -> Any:
    """Load the kit's project.py, from the installed layout or from the kit; None if neither is there."""
    here = Path(__file__).resolve().parent
    for folder in (here.parent, here.parent.parent / "opskit"):
        candidate = folder / "project.py"
        if not candidate.is_file():
            continue
        spec = importlib.util.spec_from_file_location("opskit_project", candidate)
        if spec is None or spec.loader is None:
            continue
        module = importlib.util.module_from_spec(spec)
        try:
            spec.loader.exec_module(module)
        except Exception:  # a broken helper must not hide the STOP the caller is about to print
            continue
        return module
    return None


def _git_output(root: Path, *args: str) -> tuple[int, str]:
    """Run one read-only git command in ``root``; return (exit code, stripped stdout).

    GIT_* variables are dropped for the call, so a git hook's GIT_DIR or
    GIT_INDEX_FILE cannot steer which repository git reports.
    """
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    try:
        proc = subprocess.run(
            ["git", "-C", str(root), *args],
            capture_output=True, text=True, env=env, timeout=30, check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise _stop(f"git could not be run to find this checkout ({type(exc).__name__}).") from None
    return proc.returncode, proc.stdout.strip()


def _read_facts(root: Path) -> Any:
    """The PROJECT.md facts of the checkout ``root`` is in, or a stand-in when they cannot be read."""
    module = _project_module()
    if module is None:
        return _NoFacts()
    code, top = _git_output(root, "rev-parse", "--show-toplevel")
    if code != 0 or not top:
        return _NoFacts()
    try:
        return module.load_facts(Path(top))
    except ValueError:
        return _NoFacts()


def config(root: Path | None = None) -> Config:
    """The project's sealed-lane settings, read from the checkout ``root`` is in.

    Args:
        root: any folder inside the checkout; defaults to the current folder.

    Raises:
        SystemExit: a STOP when no lane path is set in PROJECT.md or the environment.
    """
    facts = _read_facts(Path(root) if root is not None else Path.cwd())
    raw = os.environ.get(LANE_ENV, "").strip() or facts.get("sealed_lane_path")
    if not raw:
        raise _stop("this project has no sealed lane configured. Set sealed_lane_path in PROJECT.md "
                    f"(tests point {LANE_ENV} at a temp folder).")
    stores = facts.list("sealed_stores")
    return Config(
        lane=Path(raw).expanduser(),
        store_name=stores[0].strip("/") if stores and stores[0].strip("/") else DEFAULT_STORE,
        secrets_name=facts.get("secrets_file") or DEFAULT_SECRETS,
        areas=frozenset(facts.list("lock_areas")),
        default_branch=facts.get("default_branch") or "main",
    )


# --- held locks ---

@dataclass
class _Held:
    """The open files behind one acquire(), released together."""

    store: Path
    locks: list[IO[str]]
    label_file: IO[str]
    label_path: Path
    keep_label: bool = False


def _close_quietly(handle: IO[str]) -> None:
    """Unlock and close one lock file. Never raises: this runs at interpreter exit."""
    if handle.closed:
        return
    try:
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    except (OSError, ValueError):
        pass  # closing below drops the flock anyway
    try:
        handle.close()
    except OSError:
        pass


def _release_held(held: _Held | None, owner_pid: int) -> None:
    """Remove the label, then drop the locks; safe to call any number of times.

    The label goes first, so a run that gets the lock next never reads a label
    for a holder that already let go. ``owner_pid`` is the process that took the
    locks: a forked child shares the parent's open files, and unlocking from the
    child would free the parent's lock, so it does nothing there. Never raises:
    this runs from release(), from garbage collection and at interpreter exit.
    """
    if held is None or os.getpid() != owner_pid:
        return
    if not held.keep_label:
        try:
            held.label_path.unlink(missing_ok=True)
        except OSError:
            pass  # a label we could not remove reads as stale; the lock still drops
    _close_quietly(held.label_file)
    for handle in held.locks:
        _close_quietly(handle)
    _held_here.pop(str(held.store), None)


@dataclass
class SealedRun:
    """Held locks plus the run folder that goes with them."""

    lane: Path
    run_dir: Path
    mode: str = EXCLUSIVE
    area: str | None = None
    _held: _Held | None = field(default=None, repr=False, compare=False)
    _finalizer: weakref.finalize | None = field(default=None, repr=False, compare=False)

    def release(self) -> None:
        """Release the locks and remove the label now instead of at process exit.

        Idempotent: a second call does nothing.
        """
        if self._finalizer is not None:
            self._finalizer()  # a finalizer runs at most once

    def keep_label(self) -> None:
        """Leave the label behind on release, so the next run treats this one as dead.

        For ``hold``, when the writer it ran was killed by a signal: the wrapper
        survives and would otherwise exit cleanly, hiding the partial output.
        """
        if self._held is not None:
            self._held.keep_label = True

    def lock_fds(self) -> tuple[int, ...]:
        """The open lock descriptors, so ``hold`` can keep them alive in its child."""
        if self._held is None:
            return ()
        return tuple(h.fileno() for h in [*self._held.locks, self._held.label_file] if not h.closed)

    def __enter__(self) -> "SealedRun":
        """Use the run as a context manager; the locks are released on exit."""
        return self

    def __exit__(self, *exc: Any) -> None:
        """Release the locks when the with-block ends."""
        self.release()


# --- where a script may run ---

def _git_toplevel(root: Path, lane: Path) -> Path:
    """Return the git top level containing ``root``, or refuse when there is none."""
    code, top = _git_output(root, "rev-parse", "--show-toplevel")
    if code != 0 or not top:
        raise _stop(f"{root} is not inside a git checkout, so it cannot be the sealed lane ({lane}).")
    return Path(top).resolve()


def _resolve_store(root: Path, cfg: Config) -> tuple[Path, Path, Path]:
    """Refuse a checkout that may not run sealed scripts; return (lane, top level, store).

    The store is always the lane's real store folder. In a worktree of the lane
    the secrets-file check runs before the store check, so a harness-made
    worktree (a real store folder and a copied secrets file) is refused by the
    message that names the copied key.
    """
    lane = cfg.lane.resolve()
    top = _git_toplevel(root, lane)
    if top != lane:
        code, common = _git_output(top, "rev-parse", "--git-common-dir")
        common_dir = (top / common).resolve() if code == 0 and common else None
        if common_dir != lane / ".git":
            raise _stop(f"sealed scripts run only in the sealed lane ({lane}); this checkout is {top}. "
                        f"Open a session in the sealed lane and use /data-run "
                        f"(tests point {LANE_ENV} at a temp folder).")
        secrets = top / cfg.secrets_name
        if secrets.is_symlink():
            if secrets.resolve() != lane / cfg.secrets_name:
                raise _stop(f"{secrets} links somewhere other than {lane / cfg.secrets_name}. "
                            f"Fix it with lane_worktree.py.")
        elif secrets.exists():
            raise _stop(f"{secrets} is a copy of the key in a worktree of the sealed lane. Delete that "
                        f"file, and make worktrees of the lane with lane_worktree.py, never as a "
                        f"harness-made worktree.")
        link = top / cfg.store_name
        if not link.is_symlink() or link.resolve() != lane / cfg.store_name:
            raise _stop(f"{link} must be a symlink to {lane / cfg.store_name} in a worktree of the sealed "
                        f"lane. Make worktrees of the lane with lane_worktree.py.")

    store = lane / cfg.store_name
    if store.is_symlink():
        raise _stop(f"{store} is a symlink. The sealed lane keeps its own store folder; "
                    f"a symlinked one means two checkouts share one store.")
    if not store.is_dir():
        raise _stop(f"{store} does not exist or is not a folder; the sealed lane has no stores yet.")
    return lane, top, store


def _new_run_dir(runs: Path) -> Path:
    """Create and return <store>/runs/<UTC timestamp>/, adding -2, -3... on a clash."""
    runs.mkdir(mode=0o700, parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    candidate = runs / stamp
    n = 2
    while True:
        try:
            candidate.mkdir(mode=0o700)
            return candidate
        except FileExistsError:
            candidate = runs / f"{stamp}-{n}"
            n += 1


def _pid_alive(pid: int) -> bool:
    """Whether a process with this pid exists (signal 0 checks without sending anything).

    PermissionError means it exists but belongs to another user, so alive.
    """
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


# --- holder labels ---

@dataclass
class _Holder:
    """One label on disk, as a probe found it."""

    path: Path
    live: bool
    label: dict[str, Any] | None

    @property
    def holder_id(self) -> str:
        """The name clear-stale takes: the label file name without .json."""
        return self.path.stem

    @property
    def mode(self) -> str:
        """The holder's mode. An unreadable label counts as exclusive, the safe reading."""
        mode = (self.label or {}).get("mode")
        return mode if mode in MODES else EXCLUSIVE

    @property
    def area(self) -> str | None:
        """The holder's area, for a scoped holder."""
        return (self.label or {}).get("area")

    def describe(self) -> str:
        """One line for a person: who this is and what it holds."""
        if self.label is None:
            return f"{self.holder_id} (unreadable label)"
        scope = f"{self.mode}:{self.area}" if self.area else self.mode
        return (f"{self.holder_id} ({scope}, pid {self.label.get('pid')}, "
                f"run {self.label.get('run_dir')}, script {self.label.get('script')}, "
                f"checkout {self.label.get('checkout')}, started {self.label.get('started')})")


def _scan_holders(lock_dir: Path) -> list[_Holder]:
    """Read every label and ask the kernel whether its holder is still there.

    The probe is a shared flock, so two probes never read each other as a live
    holder. A label whose flock we can take has no holder, unless it was
    unlinked in between: a clean release unlinks before it unlocks, so a label
    that has gone by then was a clean exit, not a stale one.
    """
    holders_dir = lock_dir / HOLDERS_DIR_NAME
    if not holders_dir.is_dir():
        return []
    found = []
    for path in sorted(holders_dir.glob("*.json")):
        try:
            handle = open(path, encoding="utf-8")
        except FileNotFoundError:
            continue
        with handle:
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_SH | fcntl.LOCK_NB)
                live = False
            except BlockingIOError:
                live = True
            try:
                label = json.loads(handle.read())
                if not isinstance(label, dict):
                    label = None
            except (OSError, ValueError):
                label = None
        if not live and not path.exists():
            continue
        found.append(_Holder(path=path, live=live, label=label))
    return found


def _describe_live(lock_dir: Path) -> str:
    """Name the live holders for a waiting or refused run."""
    live = [h.describe() for h in _scan_holders(lock_dir) if h.live]
    return "; ".join(live) if live else "a run with no label yet"


def _conflicts(mode: str, area: str | None, other_mode: str, other_area: str | None) -> bool:
    """Whether two runs may not run together."""
    if EXCLUSIVE in (mode, other_mode):
        return True
    return mode == SCOPED and other_mode == SCOPED and area == other_area


def _check_holders(lock_dir: Path, mode: str, area: str | None) -> None:
    """Apply the stale rules (module docstring). Called with this run's locks held."""
    for holder in _scan_holders(lock_dir):
        clash = _conflicts(mode, area, holder.mode, holder.area)
        if holder.live:
            if clash:
                raise _stop(f"{holder.describe()} is live and conflicts with this run, but the lock was "
                            f"free. Someone deleted a lock file under a live run. Wait for that run to "
                            f"finish before starting anything; never delete lock files.")
            continue
        if holder.mode == SHARED and holder.label is not None:
            logger.warning("stale lock from dead pid %s cleared (%s, a reader: it wrote nothing)",
                           holder.label.get("pid"), holder.holder_id)
            holder.path.unlink(missing_ok=True)
        elif clash:
            raise _stop(f"a writer died without releasing its lock: {holder.describe()}. Its output may "
                        f"be partial. Check what it wrote, then run: python3 {_self_path()} "
                        f"clear-stale {holder.holder_id}")
        else:
            logger.warning("a writer died in another area and may have left partial output: %s. "
                           "This run does not write there, so it carries on; the label stays until "
                           "clear-stale.", holder.describe())


def _self_path() -> str:
    """This script's path as a person would type it: relative to the current folder when it is below it."""
    here = Path(__file__).resolve()
    try:
        return str(here.relative_to(Path.cwd().resolve()))
    except ValueError:
        return str(here)


# --- taking the locks ---

def _wait_limit(wait_s: float | None) -> float:
    """Seconds this acquire() may wait: the argument, else the environment, else the default."""
    if wait_s is not None:
        return max(0.0, wait_s)
    raw = os.environ.get(WAIT_ENV, "").strip()
    if not raw:
        return DEFAULT_WAIT_S
    try:
        return max(0.0, float(raw))
    except ValueError:
        raise _stop(f"{WAIT_ENV}={raw!r} is not a number of seconds.") from None


def _take_lock(path: Path, *, shared: bool, deadline: float, limit: float, lock_dir: Path,
               scope: str) -> IO[str]:
    """Open ``path`` and flock it, polling until ``deadline``; raise a STOP past it.

    A live holder that is this process's parent can never let go while we wait
    for it, so that refuses at once instead of waiting the whole limit: a guarded
    script started under ``hold``.
    """
    handle = os.fdopen(os.open(path, os.O_RDWR | os.O_CREAT, 0o600), "r+", encoding="utf-8")
    operation = (fcntl.LOCK_SH if shared else fcntl.LOCK_EX) | fcntl.LOCK_NB
    next_log = time.monotonic() + WAIT_LOG_EVERY_S
    first_miss = True
    try:
        while True:
            try:
                fcntl.flock(handle.fileno(), operation)
                return handle
            except BlockingIOError:
                pass
            if first_miss:
                first_miss = False
                parent = os.getppid()
                for holder in _scan_holders(lock_dir):
                    if holder.live and (holder.label or {}).get("pid") == parent:
                        raise _stop(f"this script's parent holds the lock it needs ({holder.describe()}). "
                                    f"A script with its own acquire() must not run under hold.")
            now = time.monotonic()
            if now >= deadline:
                raise _stop(f"{path} is held by {_describe_live(lock_dir)}; another sealed run is active "
                            f"in the lane (a live process holds the lock). Waited {limit:.0f}s for "
                            f"{scope}. Run python3 {_self_path()} status. Never delete a lock file.")
            if now >= next_log:
                logger.warning("waiting for %s: held by %s", scope, _describe_live(lock_dir))
                next_log = now + WAIT_LOG_EVERY_S
            time.sleep(min(POLL_S, max(0.0, deadline - now)))
    except BaseException:
        handle.close()
        raise


def _publish_label(lock_dir: Path, label: dict[str, Any]) -> tuple[IO[str], Path]:
    """Write this run's label already flocked, so it is never visible unlocked."""
    holders_dir = lock_dir / HOLDERS_DIR_NAME
    holders_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    holder_id = f"{os.getpid()}-{uuid.uuid4().hex[:8]}"
    temp = holders_dir / f".tmp-{holder_id}"
    handle = os.fdopen(os.open(temp, os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o600), "r+", encoding="utf-8")
    try:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        handle.write(json.dumps(label) + "\n")
        handle.flush()
        path = holders_dir / f"{holder_id}.json"
        os.replace(temp, path)
    except BaseException:
        handle.close()
        temp.unlink(missing_ok=True)
        raise
    return handle, path


def _checked_mode(mode: str, area: str | None, areas: frozenset[str]) -> None:
    """Refuse a mode or area nobody defined, before anything is touched."""
    if mode not in MODES:
        raise _stop(f"unknown lock mode {mode!r}; use one of {', '.join(MODES)}.")
    if mode == SCOPED and area not in areas:
        known = ", ".join(sorted(areas)) or "none are listed"
        raise _stop(f"scoped mode needs an area from lock_areas in PROJECT.md ({known}); got {area!r}.")
    if mode != SCOPED and area is not None:
        raise _stop(f"area {area!r} only makes sense with scoped mode, not {mode}.")


def acquire(root: Path | None = None, *, mode: str = EXCLUSIVE, area: str | None = None,
            wait_s: float | None = None, script: str | None = None) -> SealedRun:
    """Check this checkout may run sealed scripts, take the locks, open a run folder.

    Args:
        root: any folder inside the checkout to check; defaults to the current folder.
        mode: shared, scoped or exclusive (module docstring). Exclusive is the
            default, so a call nobody classified stays safe.
        area: the output area, for scoped mode only.
        wait_s: how long to wait for a holder; None reads OPSKIT_LOCK_WAIT_S,
            then 30 minutes; 0 refuses at once.
        script: the name to put on the label; defaults to this process's script.
            ``hold`` passes the command it runs.

    Returns:
        The run. Keep it referenced for the whole run: the locks are held until
        release(), until the run is dropped, or until process exit.

    Raises:
        SystemExit: every refusal, as a one-line STOP message.
    """
    where = Path(root) if root is not None else Path.cwd()
    cfg = config(where)
    _checked_mode(mode, area, cfg.areas)
    lane, top, store = _resolve_store(where, cfg)
    if _held_here.get(str(store)) == os.getpid():
        raise _stop(f"this process already holds the lock on {store}; another sealed run is "
                    f"active in the lane. Waiting on itself would never finish.")

    lock_dir = store / LOCK_DIR_NAME
    limit = _wait_limit(wait_s)
    deadline = time.monotonic() + limit
    shared_main = mode != EXCLUSIVE
    scope = f"{mode}:{area}" if area else mode
    locks: list[IO[str]] = []
    try:
        lock_dir.mkdir(mode=0o700, exist_ok=True)
        if mode == SCOPED:
            locks.append(_take_lock(lock_dir / f"area-{area}.lock", shared=False, deadline=deadline,
                                    limit=limit, lock_dir=lock_dir, scope=scope))
        gate = _take_lock(lock_dir / GATE_NAME, shared=shared_main, deadline=deadline, limit=limit,
                          lock_dir=lock_dir, scope=scope)
        try:
            main_lock = _take_lock(lock_dir / MAIN_LOCK_NAME, shared=shared_main, deadline=deadline,
                                   limit=limit, lock_dir=lock_dir, scope=scope)
        finally:
            _close_quietly(gate)
        locks.append(main_lock)
        _check_holders(lock_dir, mode, area)
        run_dir = _new_run_dir(store / RUNS_DIR_NAME)
        label_file, label_path = _publish_label(lock_dir, {
            "mode": mode,
            "area": area,
            "pid": os.getpid(),
            "run_dir": f"{cfg.store_name}/{RUNS_DIR_NAME}/{run_dir.name}",
            "script": script or (Path(sys.argv[0]).name if sys.argv and sys.argv[0] else ""),
            "checkout": str(top),
            "started": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        })
    except OSError as exc:
        for handle in locks:
            _close_quietly(handle)
        raise _stop(f"could not take the lock or open a run folder under {store} "
                    f"({type(exc).__name__}).") from None
    except BaseException:
        for handle in locks:
            _close_quietly(handle)
        raise

    held = _Held(store=store, locks=locks, label_file=label_file, label_path=label_path)
    _held_here[str(store)] = os.getpid()
    run = SealedRun(lane=lane, run_dir=run_dir, mode=mode, area=area, _held=held)
    # weakref.finalize runs once: on release(), when the run is collected (the
    # callers bind it as a local of main()), or at interpreter exit through
    # atexit. It holds the files, not the run, so collection still fires it.
    run._finalizer = weakref.finalize(run, _release_held, held, os.getpid())
    return run


# --- command line ---

def _cmd_status(store_too: bool) -> int:
    """Print the holders as live or STALE. Read-only apart from a momentary shared probe."""
    try:
        cfg = config()
    except SystemExit:
        print("Locks: none (no sealed lane is configured for this checkout)")
        return 0
    lane = cfg.lane.resolve()
    lock_dir = lane / cfg.store_name / LOCK_DIR_NAME
    holders = _scan_holders(lock_dir)
    if not holders:
        print("Locks: none")
    for holder in holders:
        state = "live " if holder.live else "STALE"
        pid = (holder.label or {}).get("pid")
        orphan = " [pid dead, lock still held: a child of that run is alive]" \
            if holder.live and isinstance(pid, int) and not _pid_alive(pid) else ""
        print(f"{state} {holder.describe()}{orphan}")
    if store_too:
        code, output = _git_output(lane, "status", "--short", f"{cfg.store_name}/")
        print(f"git status --short {cfg.store_name}/ in {lane} (exit {code}):")
        print(output or "(empty)")
    return 0


def _cmd_clear_stale(holder_id: str) -> int:
    """Clear one dead holder's label, refusing a live one, and log what was cleared."""
    _, _, store = _resolve_store(Path.cwd(), config())
    lock_dir = store / LOCK_DIR_NAME
    for holder in _scan_holders(lock_dir):
        if holder.holder_id != holder_id:
            continue
        if holder.live:
            raise _stop(f"{holder.describe()} is alive. Wait for it to finish; a live run's lock is "
                        f"never cleared.")
        entry = {"cleared": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                 "holder": holder_id, "label": holder.label}
        with (lock_dir / CLEARED_LOG_NAME).open("a", encoding="utf-8") as log:
            log.write(json.dumps(entry) + "\n")
        holder.path.unlink(missing_ok=True)
        print(f"cleared {holder.describe()}")
        return 0
    raise _stop(f"no label named {holder_id}. Run python3 {_self_path()} status to list them.")


def _cmd_hold(mode: str, area: str | None, wait_s: float | None, command: list[str]) -> int:
    """Run ``command`` under a lock and return its exit code.

    The lock descriptors pass to the child, so a killed wrapper does not silently
    free the lock while the child is still writing. A writer killed by a signal
    leaves its label, just as a guarded script would, so the next run in its
    way stops. The command is run directly, never through a shell of ours.
    """
    if command and command[0] == "--":
        command = command[1:]
    if not command:
        raise _stop("hold needs a command after --.")
    script = next((Path(arg).name for arg in command if arg.endswith(".py")), Path(command[0]).name)
    with acquire(mode=mode, area=area, wait_s=wait_s, script=script) as run:
        try:
            code = subprocess.run(command, pass_fds=run.lock_fds(), check=False).returncode
        except OSError as exc:
            raise _stop(f"could not run {command[0]} ({type(exc).__name__}).") from None
        if code < 0 and mode != SHARED:
            run.keep_label()
    return code if code >= 0 else 128 - code


def _cli(argv: list[str] | None = None) -> int:
    """The status, clear-stale and hold commands (module docstring)."""
    parser = argparse.ArgumentParser(description="Sealed-lane locks.")
    commands = parser.add_subparsers(dest="command", required=True)
    status = commands.add_parser("status", help="list holders as live or STALE")
    status.add_argument("--store", action="store_true", help="also show the lane's git status for the store")
    clear = commands.add_parser("clear-stale", help="clear one dead holder's label")
    clear.add_argument("holder_id")
    hold = commands.add_parser("hold", help="run a command under a lock")
    hold.add_argument("--mode", choices=MODES, required=True)
    hold.add_argument("--area", help="one of lock_areas in PROJECT.md, for scoped mode")
    hold.add_argument("--wait-s", type=float, default=None)
    hold.add_argument("hold_command", nargs=argparse.REMAINDER)
    args = parser.parse_args(argv)
    if args.command == "status":
        return _cmd_status(args.store)
    if args.command == "clear-stale":
        return _cmd_clear_stale(args.holder_id)
    return _cmd_hold(args.mode, args.area, args.wait_s, args.hold_command)


if __name__ == "__main__":
    sys.exit(_cli())
