"""Read the facts block of PROJECT.md: the project's own names, commands and limits.

Why this exists
---------------
AGENTS.md is identical in every project. Everything that differs (the test
command, the name of the required CI check, which model reviews, where the
sealed lane lives) is written once in PROJECT.md. People and agents read the
whole file. Scripts read only the first fenced block under its ``## Facts``
heading, one ``key: value`` per line:

    ## Facts

    ```yaml
    project_name: Tool Library
    default_branch: main
    docs_only_globs: docs/**, **/*.md
    ```

A value is plain text to the end of the line. A list is comma-separated.
``yes`` and ``no`` are the only booleans. An empty value, ``none`` or ``-``
means "not set", and a fact that is not set reads as its default below.
Full-line ``#`` comments are skipped. Standard library only.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

FILE_NAME = "PROJECT.md"
FACTS_HEADING = "## Facts"
_UNSET = {"", "none", "-", "n/a"}
_LINE = re.compile(r"^([a-z][a-z0-9_]*):\s*(.*)$")

#: What a script assumes when PROJECT.md does not say.
DEFAULTS = {
    "default_branch": "main",
    "docs_only_globs": "docs/**, **/*.md",
    "stale_after_merges": "20",
    "waiting_pr_days": "3",
    "hook_test_timeout_s": "60",
    "test_budget": "10",
    "secrets_file": ".env",
    "merge_deploys": "no",
    "has_data_step": "no",
    "sealed_lane": "no",
    "owner": "the owner",
}


class ProjectError(ValueError):
    """PROJECT.md is missing or its facts block cannot be read."""


class Facts:
    """The facts as strings, with typed readers."""

    def __init__(self, values: dict[str, str]):
        self._values = dict(values)

    def get(self, key: str, default: str = "") -> str:
        """One fact as text. Not set reads as the kit's default for that key, then ``default``."""
        value = self._values.get(key, "").strip()
        if value.lower() in _UNSET:
            value = DEFAULTS.get(key, "")
        return value or default

    def list(self, key: str) -> list[str]:
        """A comma-separated fact as a list, empty when not set."""
        return [part.strip() for part in self.get(key).split(",") if part.strip()]

    def flag(self, key: str) -> bool:
        """A yes/no fact."""
        return self.get(key).lower() == "yes"

    def number(self, key: str, default: int) -> int:
        """A whole-number fact; ``default`` when not set or not a number."""
        try:
            return int(self.get(key))
        except ValueError:
            return default

    def as_dict(self) -> dict[str, str]:
        """Every fact that was written down, as it was written."""
        return dict(self._values)


def parse_facts(text: str) -> Facts:
    """Pull the facts out of PROJECT.md's text. Raises ProjectError when there is no block."""
    lines = text.splitlines()
    try:
        start = next(i for i, line in enumerate(lines) if line.strip() == FACTS_HEADING)
    except StopIteration:
        raise ProjectError(f"{FILE_NAME} has no `{FACTS_HEADING}` heading") from None
    values: dict[str, str] = {}
    inside = False
    for number, line in enumerate(lines[start + 1:], start + 2):
        if line.strip().startswith("```"):
            if inside:
                return Facts(values)
            inside = True
            continue
        if not inside:
            if line.startswith("## "):
                break
            continue
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        found = _LINE.match(line.strip())
        if not found:
            raise ProjectError(f"{FILE_NAME} line {number}: expected `key: value` in the facts block")
        values[found.group(1)] = found.group(2).strip()
    raise ProjectError(f"{FILE_NAME} has no fenced block under `{FACTS_HEADING}`")


def load_facts(root: Path) -> Facts:
    """Read ``<root>/PROJECT.md`` and return its facts."""
    path = Path(root) / FILE_NAME
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ProjectError(f"{path} could not be read ({type(exc).__name__})") from None
    return parse_facts(text)


def repo_root(start: Path | None = None) -> Path:
    """The top of the working tree a command runs in, asked of git.

    Scripts under ``opskit/`` and ``.claude/skills/`` are reached from hooks and
    from other checkouts, so the tree being worked on is never guessed from
    where the script file sits.
    """
    done = subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=start, capture_output=True,
                          text=True, check=False)
    if done.returncode != 0 or not done.stdout.strip():
        raise ProjectError("not inside a git checkout")
    return Path(done.stdout.strip())
