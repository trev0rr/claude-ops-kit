"""Read boundaries.yaml, the one place the project's file tiers are written down.

Why this exists
---------------
A protected-file list that lives in two places drifts: the docs say a file is
frozen, the hook has never heard of it. So the tiers live in one file,
``boundaries.yaml`` at the repo root, and everything else is either generated
from it (the pre-commit checks, the boundaries section of PROJECT.md) or reads
it through this module (/land's tier sort, the doctor).

The four tiers, strongest first:

    frozen          only the owner edits these, by hand
    human_applies   nobody else edits; a lane writes the exact change and the
                    owner applies it by hand (the secrets file, a crypto module)
    trust           not blocked at commit, but a PR that touches one lands alone
                    and the owner reads its diff (auth, deploy config, CI, hooks)
    approval        blocked at commit; edited on a PR branch under the
                    protected-file protocol, lands in a batch (wiring files)

``flag_in_plan`` is a fifth, optional map: named regions a plan must call out
before any write. Nothing enforces it; it is printed in the docs.

The file format is a small strict subset of YAML, parsed here with the standard
library so a project needs nothing installed:

    version: 1
    frozen:
      data/answer_key.csv: The eval's answer key. A changed row moves every score.
    trust:
      ".github/**": CI decides what merges.

Top-level keys start in column 0. Entries are indented by two or more spaces,
``pattern: reason``. A pattern that holds ``: `` or starts with a quote
character, ``*``, ``[`` or ``{`` is wrapped in double quotes. A reason is
required: a rule with no reason gets argued with, then ignored. Full-line
``#`` comments and blank lines are skipped. Anything else is an error that
names its line.

Patterns are repo-relative POSIX paths. ``*`` matches inside one path segment,
``**`` matches across segments, a trailing ``/`` means everything under that
folder. No wildcard means an exact path.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path

FILE_NAME = "boundaries.yaml"

FROZEN = "frozen"
HUMAN_APPLIES = "human_applies"
TRUST = "trust"
APPROVAL = "approval"

#: Strongest first: a path in two tiers takes the first one listed here.
TIERS = (FROZEN, HUMAN_APPLIES, TRUST, APPROVAL)
#: Tiers the pre-commit checks refuse to commit.
BLOCKED_AT_COMMIT = (FROZEN, HUMAN_APPLIES, APPROVAL)
#: Tiers whose diff gets a blind pass that is pasted into the PR body.
BLIND_PASS = (TRUST, APPROVAL)
#: Tiers that make a PR land alone, with the owner reading the diff.
LANDS_ALONE = (HUMAN_APPLIES, TRUST)
FLAG_IN_PLAN = "flag_in_plan"

#: What each tier means, in one line, for the docs and for the hook's message.
TIER_MEANING = {
    FROZEN: "Only the owner edits these, by hand. A PR that touches one is never landed.",
    HUMAN_APPLIES: ("Nobody else edits these, even on a branch. A lane writes the exact change as a "
                    "patch file and stops; the owner applies it by hand."),
    TRUST: ("Not blocked at commit. The diff gets a blind pass that is pasted into the PR, the owner "
            "reads it, and the PR lands alone: one PR per approval."),
    APPROVAL: ("Blocked at commit. Edited only on a PR branch under the protected-file protocol: a "
               "blind pass on the exact diff, pasted into the PR. Lands in a batch."),
}

_TOP_KEY = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*):\s*(.*)$")


class BoundariesError(ValueError):
    """boundaries.yaml is missing, malformed, or has an entry with no reason."""


def pattern_regex(pattern: str) -> re.Pattern[str]:
    """Compile one path pattern (module docstring) into an anchored regex."""
    if pattern.endswith("/"):
        pattern += "**"
    out = []
    i = 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
        elif pattern.startswith("**", i):
            out.append(".*")
            i += 2
        elif pattern[i] == "*":
            out.append("[^/]*")
            i += 1
        elif pattern[i] == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(pattern[i]))
            i += 1
    return re.compile("^" + "".join(out) + "$")


def matches(pattern: str, path: str) -> bool:
    """Whether a repo-relative path falls under a pattern."""
    return pattern_regex(pattern).match(path) is not None


#: Where a project says what it installs, by the usual names, in any folder.
#: The list is short on purpose and is not every ecosystem: a project that
#: lists its dependencies elsewhere puts that file in a tier by hand. Lockfiles
#: are left out: their diffs are long, and the line a person reads is in the
#: manifest.
DEPENDENCY_MANIFESTS = (
    "requirements*.txt", "requirements*.in", "requirements/*.txt", "requirements/*.in", "pyproject.toml",
    "Pipfile", "setup.py", "setup.cfg", "environment.yml", "package.json", "go.mod", "Cargo.toml", "Gemfile",
    "pom.xml", "build.gradle", "build.gradle.kts", "composer.json", "*.csproj",
)
MANIFEST_REASON = "Names what gets installed and runs with the app's access. A new package is the owner's to read."
#: Folders whose manifests are someone else's code or a test's input, not what this project installs.
_NOT_OURS = {"vendor", "node_modules", "third_party", "fixtures", "testdata"}


def dependency_manifests(paths: list[str]) -> list[str]:
    """The paths that are this project's dependency manifests by one of the known names, in the order given."""
    return [p for p in paths
            if not _NOT_OURS.intersection(p.split("/")[:-1])
            and any(matches("**/" + name, p) for name in DEPENDENCY_MANIFESTS)]


@dataclass(frozen=True)
class Boundaries:
    """The parsed file: each tier's ``{pattern: reason}`` map, plus the plan flags."""

    tiers: dict[str, dict[str, str]] = field(default_factory=dict)
    flag_in_plan: dict[str, str] = field(default_factory=dict)

    def hit(self, path: str) -> tuple[str, str, str] | None:
        """The strongest ``(tier, pattern, reason)`` a path falls under, or None."""
        for tier in TIERS:
            for pattern, reason in self.tiers.get(tier, {}).items():
                if matches(pattern, path):
                    return tier, pattern, reason
        return None

    def tier_of(self, path: str) -> str | None:
        """The strongest tier a path falls under, or None when it is unprotected."""
        found = self.hit(path)
        return found[0] if found else None

    def in_tiers(self, paths: list[str], tiers: tuple[str, ...]) -> list[str]:
        """The paths whose strongest tier is one of ``tiers``, in the order given."""
        return [p for p in paths if self.tier_of(p) in tiers]

    def blocked(self, paths: list[str]) -> list[tuple[str, str, str]]:
        """``(path, tier, reason)`` for each path the pre-commit checks refuse."""
        rows = []
        for path in paths:
            found = self.hit(path)
            if found and found[0] in BLOCKED_AT_COMMIT:
                rows.append((path, found[0], found[2]))
        return rows

    def landing_tier(self, paths: list[str]) -> str:
        """How /land sorts a PR by its files: "frozen", "tier2" or "tier1".

        A PR's tier is the highest any of its files puts it in. A frozen file
        means the PR is never landed. A trust or human_applies file makes it
        Tier 2: it lands alone and the owner reads the diff. Everything else,
        approval-tier wiring included, is Tier 1 and lands in a batch.
        """
        found = {self.tier_of(p) for p in paths}
        if FROZEN in found:
            return "frozen"
        if found & set(LANDS_ALONE):
            return "tier2"
        return "tier1"

    def needs_blind_pass(self, paths: list[str]) -> list[str]:
        """Paths whose diff must show in the PR's "Protected file review" section, with a PASS."""
        return self.in_tiers(paths, BLIND_PASS)

    def owner_reads(self, paths: list[str]) -> list[str]:
        """Paths whose diff the owner reads in full before approving."""
        return self.in_tiers(paths, LANDS_ALONE)

    def protected(self, paths: list[str]) -> list[str]:
        """The paths in any tier."""
        return [p for p in paths if self.tier_of(p)]

    def blocked_patterns(self) -> set[tuple[str, str]]:
        """Every ``(tier, pattern)`` blocked at commit; used to refuse a dropped protection."""
        return {(tier, pattern) for tier in BLOCKED_AT_COMMIT for pattern in self.tiers.get(tier, {})}


def _split_entry(line: str, number: int) -> tuple[str, str]:
    """Split one indented ``pattern: reason`` line; the pattern may be double-quoted."""
    text = line.strip()
    if text.startswith('"'):
        end = text.find('"', 1)
        if end == -1 or not text[end + 1:].startswith(":"):
            raise BoundariesError(f"{FILE_NAME} line {number}: a quoted pattern needs a closing quote and a colon")
        key, rest = text[1:end], text[end + 2:]
    else:
        key, sep, rest = text.partition(": ")
        if not sep:
            if not text.endswith(":"):
                raise BoundariesError(f"{FILE_NAME} line {number}: expected `pattern: reason`")
            key, rest = text[:-1], ""
    value = rest.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        value = value[1:-1]
    if not key.strip():
        raise BoundariesError(f"{FILE_NAME} line {number}: empty pattern")
    return key.strip(), value.strip()


def parse(text: str) -> Boundaries:
    """Parse the file's text. Raises BoundariesError naming the line on any problem."""
    tiers: dict[str, dict[str, str]] = {tier: {} for tier in TIERS}
    flags: dict[str, str] = {}
    section: str | None = None
    for number, raw in enumerate(text.splitlines(), 1):
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        if "\t" in raw[: len(raw) - len(raw.lstrip())]:
            raise BoundariesError(f"{FILE_NAME} line {number}: indent with spaces, not tabs")
        if not raw.startswith(" "):
            top = _TOP_KEY.match(raw.rstrip())
            if not top:
                raise BoundariesError(f"{FILE_NAME} line {number}: expected a top-level `key:`")
            key, value = top.group(1), top.group(2).strip()
            if key == "version":
                if value != "1":
                    raise BoundariesError(f"{FILE_NAME} line {number}: this kit reads version 1 only")
                section = None
            elif key in TIERS or key == FLAG_IN_PLAN:
                if value not in ("", "{}"):
                    raise BoundariesError(f"{FILE_NAME} line {number}: `{key}:` takes indented entries, not a value")
                section = key
            else:
                raise BoundariesError(f"{FILE_NAME} line {number}: unknown key `{key}` "
                                      f"(known: version, {', '.join(TIERS)}, {FLAG_IN_PLAN})")
            continue
        if section is None:
            raise BoundariesError(f"{FILE_NAME} line {number}: an entry before any tier key")
        key, reason = _split_entry(raw, number)
        if not reason:
            raise BoundariesError(f"{FILE_NAME} line {number}: `{key}` has no reason. Every boundary says why.")
        target = flags if section == FLAG_IN_PLAN else tiers[section]
        if key in target:
            raise BoundariesError(f"{FILE_NAME} line {number}: `{key}` is listed twice under {section}")
        target[key] = reason
    return Boundaries(tiers=tiers, flag_in_plan=flags)


def load(root: Path) -> Boundaries:
    """Read and parse ``<root>/boundaries.yaml``."""
    path = Path(root) / FILE_NAME
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise BoundariesError(f"{path} could not be read ({type(exc).__name__})") from None
    return parse(text)


def digest(text: str) -> str:
    """The fingerprint the generated checks store, so they can tell when the file has moved on."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _quote(pattern: str) -> str:
    """Quote a pattern for the file when YAML or this parser would misread it bare."""
    needs = pattern[:1] in "\"'*[{&!|>%@`#" or ": " in pattern or pattern.endswith(":")
    return f'"{pattern}"' if needs else pattern


def _quote_reason(reason: str) -> str:
    """Quote a reason when plain YAML would misread its first character or an inner ` #` or `: `."""
    risky = reason[:1] in "\"'*[{&!|>%@`#-?" or " #" in reason or ": " in reason
    if not risky:
        return reason
    if '"' not in reason:
        return f'"{reason}"'
    if "'" not in reason:
        return f"'{reason}'"
    return reason


def dump(tiers: dict[str, dict[str, str]], flag_in_plan: dict[str, str] | None = None,
         header: str = "") -> str:
    """Write the file's text from maps; the installer uses this for a new project."""
    lines = [header.rstrip(), ""] if header.strip() else []
    lines.append("version: 1")
    for tier in TIERS:
        lines += ["", f"# {TIER_MEANING[tier]}", f"{tier}:" + ("" if tiers.get(tier) else " {}")]
        for pattern, reason in tiers.get(tier, {}).items():
            lines.append(f"  {_quote(pattern)}: {_quote_reason(reason)}")
    lines += ["", "# Regions a plan must name before any write. Printed in the docs; nothing enforces it.",
              f"{FLAG_IN_PLAN}:" + ("" if flag_in_plan else " {}")]
    for name, what in (flag_in_plan or {}).items():
        lines.append(f"  {_quote(name)}: {_quote_reason(what)}")
    return "\n".join(lines) + "\n"
