"""One append-only ledger for every paid call in a run.

Why this exists
---------------
A run has one hard spend cap across every paid provider. A separate tally per
script lets each one stay "under budget" while the run as a whole goes over.
So every paid call goes through ONE ledger file:

    ledger = SpendLedger(path, stop_line_usd=9.00)
    ledger.check("model_api", estimate_usd)     # before the call; raises if it would pass the stop line
    ... make the call ...
    ledger.record("model_api", actual_usd, {"input_tokens": 1200, "output_tokens": 300})

The file is JSON Lines, one line per paid call, only ever appended to:

    {"ts": "...", "provider": "model_api", "usd": 0.0081, "meta": {"input_tokens": 1200}}

Set the stop line a little under the owner's cap: the gap absorbs a call that
costs more than its estimate.

It fails closed. A line that cannot be read raises LedgerUnreadable, a kind of
SpendCapReached, so a damaged ledger stops paid calls instead of counting as
zero. ``meta`` holds numbers only, under short lowercase keys; text is refused,
so nothing from a sealed store can ever land in the ledger.

check() and record() each take an exclusive flock on a sidecar file,
``<ledger path>.lock``, for the length of their read or append, so two
processes sharing one ledger never interleave. The ledger's folder must already
exist; keep it outside every tracked path (the run folder is the usual place).

Standard library only.
"""
from __future__ import annotations

import fcntl
import json
import math
import os
import re
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

_NAME = re.compile(r"^[a-z][a-z0-9_]{0,30}$")


class SpendCapReached(RuntimeError):
    """The next paid call would pass the stop line, or no stop line was set."""


class LedgerUnreadable(SpendCapReached):
    """A ledger line could not be read, so the total is unknown and paid calls stop."""


def _amount(value: object, what: str) -> float:
    """A dollar amount as a float; refuses anything that is not a finite number at or above zero."""
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
        raise ValueError(f"{what} must be a number of dollars, zero or more; got {value!r}")
    return float(value)


class SpendLedger:
    """The ledger file plus the stop line that guards it."""

    def __init__(self, path: str | os.PathLike, stop_line_usd: float | None = None):
        """Point at a ledger file. ``stop_line_usd`` may be left out for a reader that only totals."""
        self.path = Path(path)
        self.stop_line_usd = None if stop_line_usd is None else _amount(stop_line_usd, "stop_line_usd")

    @contextmanager
    def _locked(self) -> Iterator[None]:
        """Hold the sidecar lock for one read or append."""
        with open(f"{self.path}.lock", "a", encoding="utf-8") as lock:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(lock.fileno(), fcntl.LOCK_UN)

    def _rows(self) -> list[dict]:
        """Every recorded call. A missing file is an empty ledger; a bad line raises."""
        try:
            lines = self.path.read_text(encoding="utf-8").splitlines()
        except FileNotFoundError:
            return []
        except (OSError, UnicodeDecodeError) as exc:
            raise LedgerUnreadable(f"{self.path} could not be read ({type(exc).__name__})") from None
        rows = []
        for number, line in enumerate(lines, 1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
                _amount(row["usd"], "usd")
                if not _NAME.match(row["provider"]):
                    raise ValueError("provider")
            except (ValueError, KeyError, TypeError):
                raise LedgerUnreadable(f"{self.path} line {number} is not a ledger entry; "
                                       "the total is unknown, so paid calls stop") from None
            rows.append(row)
        return rows

    def totals(self) -> dict:
        """What has been spent: ``{"total": usd, "calls": n, "providers": {name: usd}}``."""
        with self._locked():
            rows = self._rows()
        providers: dict[str, float] = {}
        for row in rows:
            providers[row["provider"]] = providers.get(row["provider"], 0.0) + float(row["usd"])
        return {"total": sum(providers.values()), "calls": len(rows), "providers": providers}

    def check(self, provider: str, estimate_usd: float) -> float:
        """Refuse a call that would pass the stop line; return what would be left after it.

        Raises:
            SpendCapReached: no stop line is set, or the total plus the estimate passes it.
        """
        estimate = _amount(estimate_usd, "estimate_usd")
        if not _NAME.match(provider):
            raise ValueError(f"provider {provider!r} must be a short lowercase name")
        if self.stop_line_usd is None:
            raise SpendCapReached("no stop line is set; a paid call needs a cap")
        with self._locked():
            spent = sum(float(row["usd"]) for row in self._rows())
        if spent + estimate > self.stop_line_usd:
            raise SpendCapReached(f"STOP: {provider} call estimated at ${estimate:.4f} would pass the stop "
                                  f"line (${spent:.4f} spent of ${self.stop_line_usd:.2f})")
        return self.stop_line_usd - spent - estimate

    def record(self, provider: str, usd: float, meta: dict | None = None) -> float:
        """Append one paid call and return the new total. ``meta`` holds numbers only."""
        amount = _amount(usd, "usd")
        if not _NAME.match(provider):
            raise ValueError(f"provider {provider!r} must be a short lowercase name")
        clean = {}
        for key, value in (meta or {}).items():
            if not isinstance(key, str) or not _NAME.match(key):
                raise ValueError(f"meta key {key!r} must be a short lowercase name")
            if type(value) not in (int, float) or not math.isfinite(value):
                raise ValueError(f"meta[{key!r}] must be a number; text never goes in the ledger")
            clean[key] = value
        entry = {"ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                 "provider": provider, "usd": amount, "meta": clean}
        with self._locked():
            spent = sum(float(row["usd"]) for row in self._rows())
            with open(self.path, "a", encoding="utf-8") as handle:
                handle.write(json.dumps(entry) + "\n")
                handle.flush()
                os.fsync(handle.fileno())
        return spent + amount
