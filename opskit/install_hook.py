#!/usr/bin/env python3
"""Wire the kit's pre-commit checks into the hooks folder this repo already uses.

Why this exists
---------------
The checks themselves are a tracked file, opskit/pre_commit.py. Git only runs
what sits in its hooks folder, so a few lines there have to call them. This
script writes those lines and nothing else:

  - It never changes `core.hooksPath`. Whatever folder git already uses for
    hooks stays the folder. Pointing git at a new folder would turn off every
    hook in the old one (a large-file pre-push, a commit-msg check), not only
    pre-commit.
  - If a pre-commit is already there, it is kept and chained: the kit's checks
    run first, then the existing hook. A shell hook gets a marked block
    inserted after its first line, so it keeps its name and its place. A hook
    in another language is moved to `pre-commit.chained` beside it and called
    from a small new `pre-commit`.
  - The change is shown as a diff before anything is written. On a terminal it
    asks. Without one it refuses, unless `--yes` says the diff was already
    shown to a person who agreed.

    python3 opskit/install_hook.py            show the diff, ask, write
    python3 opskit/install_hook.py --check    exit 0 when wired, 1 when not; writes nothing
    python3 opskit/install_hook.py --yes      write without asking

The hooks folder is per clone and usually untracked, so every fresh clone runs
this once. `opskit/doctor.py` flags a clone where the checks are not wired.

Standard library only. POSIX shells only.
"""
from __future__ import annotations

import difflib
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

BEGIN = "# >>> ops-kit pre-commit >>>"
END = "# <<< ops-kit pre-commit <<<"
BLOCK = f"""{BEGIN}
# Runs the checks generated from boundaries.yaml, then whatever follows this block.
# Written by opskit/install_hook.py. Remove the block to uninstall.
kit_checks="$(git rev-parse --show-toplevel)/opskit/pre_commit.py"
if [ -f "$kit_checks" ]; then
  python3 "$kit_checks" || exit $?
else
  echo "pre-commit: opskit/pre_commit.py is not in this checkout, so the kit's checks did not run" >&2
fi
{END}"""
CHAINED_NAME = "pre-commit.chained"
SHELLS = {"sh", "bash", "zsh", "dash", "ksh", "ash"}

NEW = "new"
UNCHANGED = "unchanged"
UPDATED = "updated"
CHAINED_INLINE = "chained-inline"
CHAINED_FILE = "chained-file"


class HookError(ValueError):
    """The hooks folder is in a state this script will not guess about."""


@dataclass
class HookPlan:
    """What installing would do: one file to write, and at most one file to move aside first."""

    path: Path
    action: str
    old_text: str
    new_text: str
    move_to: Path | None = None

    def diff(self) -> str:
        """The change to the pre-commit file as a unified diff, plus a line about the move."""
        lines = list(difflib.unified_diff(
            self.old_text.splitlines(), self.new_text.splitlines(),
            fromfile=f"{self.path} (now)", tofile=f"{self.path} (after)", lineterm=""))
        if self.move_to is not None:
            lines.append(f"(the existing hook is moved, unchanged, to {self.move_to} and runs after the kit's checks)")
        return "\n".join(lines)

    def describe(self) -> str:
        """One line for a person."""
        return {
            NEW: f"no pre-commit in {self.path.parent}: a new one is written",
            UNCHANGED: f"{self.path} already runs the kit's checks",
            UPDATED: f"{self.path} carries an older copy of the kit's block: it is refreshed",
            CHAINED_INLINE: (f"{self.path} exists: the kit's block goes in after its first line, "
                             "so the kit's checks run first and the existing hook carries on after them"),
            CHAINED_FILE: (f"{self.path} exists and is not a shell script: it moves to {CHAINED_NAME} "
                           "and a new pre-commit runs the kit's checks, then it"),
        }[self.action]


def hooks_dir(root: Path) -> Path:
    """The folder git runs hooks from for this repo, `core.hooksPath` respected."""
    done = subprocess.run(["git", "rev-parse", "--git-path", "hooks"], cwd=root, capture_output=True,
                          text=True, check=False)
    if done.returncode != 0 or not done.stdout.strip():
        raise HookError(f"git could not say where the hooks folder is ({done.stderr.strip()})")
    path = Path(done.stdout.strip())
    return path if path.is_absolute() else (Path(root) / path)


def _is_shell(text: str) -> bool:
    """Whether a hook's text is a shell script: no shebang at all, or a shebang naming a shell."""
    first = text.splitlines()[0] if text else ""
    if not first.startswith("#!"):
        return True
    words = first[2:].split()
    if not words:
        return False
    name = os.path.basename(words[0])
    if name == "env" and len(words) > 1:
        name = os.path.basename(words[1])
    return name in SHELLS


def _with_block(text: str) -> str:
    """A shell hook's text with the kit's block placed after the shebang, or refreshed in place."""
    if BEGIN in text and END in text:
        head, _, rest = text.partition(BEGIN)
        _, _, tail = rest.partition(END)
        return head + BLOCK + tail
    lines = text.splitlines()
    if lines and lines[0].startswith("#!"):
        return "\n".join([lines[0], BLOCK, *lines[1:]]) + "\n"
    return "\n".join([BLOCK, *lines]) + "\n"


def plan(root: Path) -> HookPlan:
    """Work out what installing would do in this repo. Writes nothing."""
    folder = hooks_dir(root)
    target = folder / "pre-commit"
    fresh = f"#!/bin/sh\n{BLOCK}\n"
    if not target.exists():
        return HookPlan(target, NEW, "", fresh)
    try:
        old = target.read_text(encoding="utf-8")
        readable = True
    except (OSError, UnicodeDecodeError):
        old, readable = "", False
    if readable and BEGIN in old and END in old:
        new = _with_block(old)
        return HookPlan(target, UNCHANGED if new == old else UPDATED, old, new)
    if readable and _is_shell(old):
        return HookPlan(target, CHAINED_INLINE, old, _with_block(old))
    chained = folder / CHAINED_NAME
    if chained.exists():
        raise HookError(f"{chained} already exists and {target} does not carry the kit's block. "
                        "Look at both files and settle which one is the real hook before installing.")
    wrapper = f'{fresh}exec "$(dirname "$0")/{CHAINED_NAME}" "$@"\n'
    return HookPlan(target, CHAINED_FILE, old if readable else "(not text)", wrapper, move_to=chained)


def apply(hook_plan: HookPlan) -> None:
    """Carry out a plan: move the old hook aside when it says so, write the file, make it executable."""
    if hook_plan.action == UNCHANGED:
        if not os.access(hook_plan.path, os.X_OK):
            os.chmod(hook_plan.path, 0o755)
        return
    hook_plan.path.parent.mkdir(parents=True, exist_ok=True)
    if hook_plan.move_to is not None:
        os.replace(hook_plan.path, hook_plan.move_to)
    hook_plan.path.write_text(hook_plan.new_text, encoding="utf-8")
    os.chmod(hook_plan.path, 0o755)


def status(root: Path) -> tuple[bool, str]:
    """`(wired, detail)`: whether this clone's pre-commit runs the kit's checks."""
    try:
        target = hooks_dir(root) / "pre-commit"
    except HookError as exc:
        return False, str(exc)
    if not target.is_file():
        return False, f"no pre-commit in {target.parent}"
    try:
        text = target.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return False, f"{target} is not readable text"
    if BEGIN not in text or END not in text:
        return False, f"{target} does not call the kit's checks"
    if not os.access(target, os.X_OK):
        return False, f"{target} is not executable"
    return True, str(target)


def main(argv: list[str] | None = None) -> int:
    """`install_hook.py [--check | --yes]`, run from anywhere inside the repo."""
    args = sys.argv[1:] if argv is None else argv
    if args not in ([], ["--check"], ["--yes"]):
        print("usage: install_hook.py [--check | --yes]")
        return 2
    done = subprocess.run(["git", "rev-parse", "--show-toplevel"], capture_output=True, text=True, check=False)
    if done.returncode != 0:
        print("STOP: not inside a git checkout")
        return 2
    root = Path(done.stdout.strip())
    if args == ["--check"]:
        wired, detail = status(root)
        print(("wired: " if wired else "not wired: ") + detail)
        return 0 if wired else 1
    try:
        hook_plan = plan(root)
    except HookError as exc:
        print(f"STOP: {exc}")
        return 2
    print(hook_plan.describe())
    if hook_plan.action in (CHAINED_INLINE, CHAINED_FILE, UPDATED):
        print(hook_plan.diff())
        if args != ["--yes"]:
            if not sys.stdin.isatty():
                print("STOP: not a terminal, so nothing was written. Show this diff to the owner, "
                      "then rerun with --yes.")
                return 3
            if input("Write this change? [y/N] ").strip().lower() not in ("y", "yes"):
                print("nothing written")
                return 3
    apply(hook_plan)
    print("done" if hook_plan.action != UNCHANGED else "nothing to write")
    return 0


if __name__ == "__main__":
    sys.exit(main())
