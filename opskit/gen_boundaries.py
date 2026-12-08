#!/usr/bin/env python3
"""Generate the pre-commit checks and the boundaries section of PROJECT.md from boundaries.yaml.

Why this exists
---------------
The tiers are written once, in boundaries.yaml. The checks that enforce them
and the paragraph that explains them are both generated here, so the two can
never say different things. Edit boundaries.yaml (or the facts in PROJECT.md
the checks use), then run:

    python3 opskit/gen_boundaries.py            write both
    python3 opskit/gen_boundaries.py --check    exit 1 and say what is out of date; write nothing

It writes only what it owns: `opskit/pre_commit.py` (refused when a file of
that name exists and is not one this generator wrote), and the part of
PROJECT.md between the two boundaries markers (refused when they are missing).

The checks file is one self-contained Python file: the template in
hook_template.py with a single configuration line filled in. It carries the
fingerprint of boundaries.yaml, so the checks notice when that file has moved
on. Wiring the checks into git's hooks folder is a separate, one-time step per
clone: `python3 opskit/install_hook.py`.

Standard library only.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import boundaries as boundaries_mod  # noqa: E402
import project as project_mod  # noqa: E402

CHECKS_REL = "opskit/pre_commit.py"
TEMPLATE_NAME = "hook_template.py"
CONFIG_TOKEN = "'__OPSKIT_CONFIG__'"
GENERATED_MARK = "CONFIG_JSON = "
MARK_BEGIN = "<!-- boundaries:begin"
MARK_END = "<!-- boundaries:end -->"
BEGIN_LINE = (MARK_BEGIN + " (generated from boundaries.yaml by opskit/gen_boundaries.py; "
              "edit that file, then run the generator) -->")

TIER_TITLE = {
    boundaries_mod.FROZEN: "Frozen",
    boundaries_mod.HUMAN_APPLIES: "Human applies",
    boundaries_mod.TRUST: "Trust",
    boundaries_mod.APPROVAL: "Approval",
}


class GenerateError(ValueError):
    """Something the generator will not write over, or cannot read."""


def kit_version() -> str:
    """The kit version this copy of the machinery came from."""
    for candidate in (HERE / "KIT_VERSION", HERE.parent / "VERSION"):
        try:
            return candidate.read_text(encoding="utf-8").strip()
        except OSError:
            continue
    return "unknown"


def hook_config(bounds: boundaries_mod.Boundaries, facts: project_mod.Facts, boundaries_text: str) -> dict:
    """Everything the checks need, as plain data."""
    secrets_file = facts.get("secrets_file")
    return {
        "kit_version": kit_version(),
        "boundaries_sha256": boundaries_mod.digest(boundaries_text),
        "blocked": [[tier, pattern, reason]
                    for tier in boundaries_mod.BLOCKED_AT_COMMIT
                    for pattern, reason in bounds.tiers.get(tier, {}).items()],
        "docs_only_globs": facts.list("docs_only_globs"),
        "test_file_pattern": facts.get("test_file_pattern"),
        "targeted_test_command": facts.get("targeted_test_command"),
        "hook_test_timeout_s": facts.number("hook_test_timeout_s", 60),
        "lint_command": facts.get("lint_command"),
        "secret_names": facts.list("secret_names"),
        "scan_exclude": [CHECKS_REL, "opskit/" + TEMPLATE_NAME]
                        + ([secrets_file + ".example"] if secrets_file else []),
    }


def render_checks(config: dict, template_text: str | None = None) -> str:
    """The checks file's text: the template with its one configuration line filled in."""
    if template_text is None:
        template_text = (HERE / TEMPLATE_NAME).read_text(encoding="utf-8")
    if template_text.count(CONFIG_TOKEN) != 1:
        raise GenerateError(f"{TEMPLATE_NAME} must hold the configuration token exactly once")
    return template_text.replace(CONFIG_TOKEN, repr(json.dumps(config, sort_keys=True)))


def render_section(bounds: boundaries_mod.Boundaries) -> str:
    """The boundaries section of PROJECT.md, markers included."""
    lines = [BEGIN_LINE, "",
             "The pre-commit checks block frozen, human-applies and approval files. `git commit --no-verify`",
             "silences every protection in that commit, so reading the staged list before any bypass is the",
             "real guard.", ""]
    for tier in boundaries_mod.TIERS:
        lines.append(f"**{TIER_TITLE[tier]}.** {boundaries_mod.TIER_MEANING[tier]}")
        entries = bounds.tiers.get(tier, {})
        lines += [f"- `{pattern}`: {reason}" for pattern, reason in entries.items()] or ["- none"]
        lines.append("")
    lines.append("**Flag in plan.** Regions, wherever they live. A change that touches one is named in the "
                 "plan as NEEDS-ME before any write. Nothing enforces this but the plan gate.")
    lines += [f"- **{name}**: {what}" for name, what in bounds.flag_in_plan.items()] or ["- none"]
    lines += ["", MARK_END]
    return "\n".join(lines)


def replace_section(project_text: str, section: str) -> str:
    """PROJECT.md's text with the part between the markers replaced."""
    begin = project_text.find(MARK_BEGIN)
    end = project_text.find(MARK_END)
    if begin == -1 or end == -1 or end < begin:
        raise GenerateError("PROJECT.md has no boundaries markers "
                            f"(`{MARK_BEGIN} ... -->` and `{MARK_END}`); add them where the section belongs")
    return project_text[:begin] + section + project_text[end + len(MARK_END):]


def generate_from_text(boundaries_text: str, project_text: str) -> dict[str, str]:
    """What the two generated files should hold, keyed by repo-relative path, from the two sources' text."""
    bounds = boundaries_mod.parse(boundaries_text)
    new_project = replace_section(project_text, render_section(bounds))
    facts = project_mod.parse_facts(new_project)
    return {
        CHECKS_REL: render_checks(hook_config(bounds, facts, boundaries_text)),
        project_mod.FILE_NAME: new_project,
    }


def generate(root: Path) -> dict[str, str]:
    """What the two generated files should hold for the repo at ``root``. Writes nothing."""
    root = Path(root)
    try:
        boundaries_text = (root / boundaries_mod.FILE_NAME).read_text(encoding="utf-8")
        project_text = (root / project_mod.FILE_NAME).read_text(encoding="utf-8")
    except OSError as exc:
        raise GenerateError(f"could not read {exc.filename} ({type(exc).__name__})") from None
    return generate_from_text(boundaries_text, project_text)


def is_generated_checks(text: str) -> bool:
    """Whether a checks file's text is one this generator wrote."""
    return any(line.startswith(GENERATED_MARK) for line in text.splitlines())


def check(root: Path) -> list[str]:
    """One line per generated file that is missing or out of date. Empty means in step."""
    root = Path(root)
    problems = []
    for rel, wanted in generate(root).items():
        try:
            have = (root / rel).read_text(encoding="utf-8")
        except OSError:
            problems.append(f"{rel} is missing")
            continue
        if have != wanted:
            problems.append(f"{rel} is out of date with {boundaries_mod.FILE_NAME} or the facts in PROJECT.md")
    return problems


def write(root: Path) -> list[str]:
    """Write both generated files; return the paths that changed."""
    root = Path(root)
    wanted = generate(root)
    checks = root / CHECKS_REL
    if checks.is_file() and not is_generated_checks(checks.read_text(encoding="utf-8")):
        raise GenerateError(f"{CHECKS_REL} exists and was not written by this generator. "
                            "Move it aside yourself, or install through adopt.py, which shows the diff and asks.")
    changed = []
    for rel, text in wanted.items():
        path = root / rel
        if path.is_file() and path.read_text(encoding="utf-8") == text:
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        changed.append(rel)
    return changed


def main(argv: list[str] | None = None) -> int:
    """`gen_boundaries.py [--check]`, run from anywhere inside the repo."""
    args = sys.argv[1:] if argv is None else argv
    if args not in ([], ["--check"]):
        print("usage: gen_boundaries.py [--check]")
        return 2
    try:
        root = project_mod.repo_root()
        if args:
            problems = check(root)
            for line in problems:
                print(line)
            if problems:
                print("Run: python3 opskit/gen_boundaries.py")
                return 1
            print("generated files are in step with boundaries.yaml")
            return 0
        changed = write(root)
    except (GenerateError, boundaries_mod.BoundariesError, project_mod.ProjectError) as exc:
        print(f"STOP: {exc}")
        return 2
    print("wrote " + ", ".join(changed) if changed else "nothing to write: both files were already in step")
    return 0


if __name__ == "__main__":
    sys.exit(main())
