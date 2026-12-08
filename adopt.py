#!/usr/bin/env python3
"""Install the kit into a project, from one answers file.

    python3 adopt.py <target repo> --answers <answers.json>
    python3 adopt.py <target repo> --answers <answers.json> --dry-run
    python3 adopt.py <target repo> --answers <answers.json> --overwrite CLAUDE.md --overwrite hook
    python3 adopt.py <target repo> --upgrade
    python3 adopt.py --questions

What it installs
----------------
AGENTS.md and CLAUDE.md as they are; PROJECT.md rendered from
PROJECT.template.md and the answers; boundaries.yaml (the kit's starter tiers,
the answers' own, the secrets file, and each dependency manifest the repo
already tracks under a name the kit knows); the machinery under opskit/, with the pre-commit
checks generated for this project; the five skills; a starting CI workflow,
as a document under docs/opskit/ci/; the shared agent settings
with the push denies; an ignore line for status reports; the optional
sealed-lane module when the answers say the project has a sealed lane. Then it
wires the checks into the hooks folder the repo already uses.

What it will not do
-------------------
- **Write over a file that exists and differs, silently.** One guarded writer
  handles every file. A missing file is written. A file with identical content
  is left alone. A file that differs gets its unified diff printed, and then a
  question on the terminal. With no terminal it writes nothing for that file
  and exits 3, unless that exact path was passed with `--overwrite`, which
  means a person was shown the diff and agreed. Before an approved overwrite
  the old file is copied beside itself as `<name>.before-kit`.
- **Change `core.hooksPath`.** The checks are wired into whatever hooks folder
  git already uses. An existing pre-commit is kept and chained: the kit's
  checks run first, then it. That change is shown as a diff and asked about
  like any other; its `--overwrite` name is `hook`.
- **Commit, push or call the code host.** It ends by printing the next steps
  for the owner.

`--questions` prints every slot of PROJECT.template.md with its question as
JSON, so an interview and the template can never disagree about what to ask.

`--upgrade` brings a project that already has the kit up to this version. It
takes no answers file: the project's own PROJECT.md and boundaries.yaml are
the truth by now, so they are read, never re-rendered. It refreshes the files
the kit owns, regenerates the checks from the project's own two files, and
names any slot this version's template has that the project's facts lack.
Every changed file still goes through the guarded writer. `--overwrite` takes
a path or a pattern (`"opskit/**"`), so a person who has read the diffs can
agree to a folder at once.

Exit codes: 0 = installed; 2 = refused before writing anything (bad target,
bad answers); 3 = installed except the files listed as refused.

Standard library only.
"""
from __future__ import annotations

import argparse
import difflib
import json
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

KIT = Path(__file__).resolve().parent
sys.path.insert(0, str(KIT / "opskit"))

import boundaries as boundaries_mod  # noqa: E402
import gen_boundaries  # noqa: E402
import install_hook  # noqa: E402
import project as project_mod  # noqa: E402

TEMPLATE = KIT / "PROJECT.template.md"
SKILLS = ("land", "review-gate", "shipped", "doctor", "data-run")
SEALED_SOURCE = KIT / "optional" / "sealed-lane"
SEALED_TARGET = "opskit/sealed"
BACKUP_SUFFIX = ".before-kit"
IGNORE_LINES = ("docs/status/*-shipped.md", "*" + BACKUP_SUFFIX, "__pycache__/", ".runs/")
WHY_TARGET = "docs/opskit/WHY.md"
CHAT_TEMPLATE = KIT / "chat" / "PROJECT_INSTRUCTIONS.template.md"
CHAT_TARGET = "docs/opskit/CHAT_INSTRUCTIONS.md"
#: The starting CI workflow travels as a document. Nothing is written under .github/: its setup steps are the owner's.
CI_SOURCE = KIT / "optional" / "ci"
CI_TARGET = "docs/opskit/ci"
FACT_LINE = re.compile(r"^([a-z][a-z0-9_]*): \{\{\1\}\}$", re.MULTILINE)
HOOK_NAME = "hook"

Q_LINE = re.compile(r"^\s*(?:#|<!--)\s*Q\s+([a-z_]+)(?:\s*\[([^\]]*)\])?:\s*(.+?)(?:\s*-->)?\s*$")
SLOT = re.compile(r"\{\{([a-z_]+)\}\}")
KINDS = ("list", "bullets", "steps", "yesno", "tiers")

WRITTEN, UNCHANGED, OVERWRITTEN, REFUSED = "written", "unchanged", "overwritten", "REFUSED"


class AdoptError(ValueError):
    """A reason to stop before writing anything."""


@dataclass(frozen=True)
class Slot:
    """One project-specific slot of the template: its name, kind and question."""

    name: str
    kind: str
    optional: bool
    question: str


@dataclass
class Session:
    """How this run may answer the overwrite question."""

    approved: set[str]
    interactive: bool
    dry_run: bool
    outcomes: list[tuple[str, str]] = field(default_factory=list)
    backups: list[str] = field(default_factory=list)


def parse_slots(template_text: str) -> list[Slot]:
    """Every slot the template declares with a `Q` line, in the order it asks them."""
    slots, seen = [], set()
    for line in template_text.splitlines():
        found = Q_LINE.match(line)
        if not found or found.group(1) in seen:
            continue
        flags = {part.strip() for part in (found.group(2) or "").split(",") if part.strip()}
        kind = next((k for k in KINDS if k in flags), "text")
        slots.append(Slot(found.group(1), kind, "optional" in flags, found.group(3)))
        seen.add(found.group(1))
    return slots


def _as_list(value: object, name: str) -> list[str]:
    """An answer that should be a list of short strings."""
    if isinstance(value, str):
        value = [part.strip() for part in value.split(",")]
    if not isinstance(value, list) or not all(isinstance(x, str) for x in value):
        raise AdoptError(f"answer `{name}` must be a list of strings")
    return [" ".join(x.split()) for x in value if x.strip()]


def format_answer(slot: Slot, answers: dict) -> str:
    """One slot's answer as the text that replaces its `{{name}}` in the template."""
    value = answers.get(slot.name)
    missing = value is None or value == "" or value == []
    if slot.kind == "yesno":
        if isinstance(value, bool):
            return "yes" if value else "no"
        if isinstance(value, str) and value.lower() in ("yes", "no"):
            return value.lower()
        if missing and slot.optional:
            return "no"
        raise AdoptError(f"answer `{slot.name}` must be yes or no")
    if slot.kind == "list":
        return "none" if missing else ", ".join(_as_list(value, slot.name))
    if slot.kind == "bullets":
        return "- none" if missing else "\n".join(f"- {x}" for x in _as_list(value, slot.name))
    if slot.kind == "steps":
        return "- none" if missing else "\n".join(f"{i}. {x}" for i, x in enumerate(_as_list(value, slot.name), 1))
    if missing:
        return "none"
    if not isinstance(value, (str, int, float)):
        raise AdoptError(f"answer `{slot.name}` must be one line of text")
    return " ".join(str(value).split())


def check_answers(slots: list[Slot], answers: dict) -> None:
    """Refuse answers that leave a required slot empty or name a slot the template does not have."""
    if not isinstance(answers, dict):
        raise AdoptError("the answers file must hold one JSON object")
    known = {slot.name for slot in slots}
    unknown = sorted(set(answers) - known)
    if unknown:
        raise AdoptError("answers the template has no slot for: " + ", ".join(unknown))
    lacking = [s for s in slots if not s.optional and s.kind != "tiers"
               and answers.get(s.name) in (None, "", [])]
    if lacking:
        raise AdoptError("answers missing:\n" + "\n".join(f"  {s.name}: {s.question}" for s in lacking))


def render_project(template_text: str, slots: list[Slot], answers: dict) -> str:
    """PROJECT.md's text: the template with its question lines dropped and every slot filled."""
    values = {slot.name: format_answer(slot, answers) for slot in slots if slot.kind != "tiers"}
    body = "\n".join(line for line in template_text.splitlines() if not Q_LINE.match(line)) + "\n"
    text = SLOT.sub(lambda m: values.get(m.group(1), m.group(0)), body)
    left = sorted(set(SLOT.findall(text)))
    if left:
        raise AdoptError("the template has slots with no `Q` line: " + ", ".join(left))
    return text


def tracked_files(target: Path) -> list[str]:
    """Every path git tracks in the target; empty in a repo with no commit yet. A git failure stops the install."""
    done = subprocess.run(["git", "ls-files", "-z"], cwd=target, capture_output=True, text=True, check=False)
    if done.returncode != 0:
        raise AdoptError(f"could not list the files git tracks in {target} "
                         f"({(done.stderr.strip().splitlines() or ['no output'])[-1]})")
    return [p for p in done.stdout.split("\0") if p]


def build_boundaries(answers: dict, secrets_file: str, tracked: list[str] | None = None) -> str:
    """boundaries.yaml's text: the kit's starter tiers plus the project's own.

    Two things are protected without being asked for: the secrets file
    (human_applies), and each dependency manifest among the ``tracked`` files
    that goes by a known name (trust, by its exact path), so a new package
    lands alone with the owner reading the line. A file that an answer already
    puts in a tier is left where the owner put it. An owner who wants one out
    removes its line from boundaries.yaml after the install.
    """
    starter_text = (KIT / boundaries_mod.FILE_NAME).read_text(encoding="utf-8")
    starter = boundaries_mod.parse(starter_text)
    tiers = {tier: dict(starter.tiers.get(tier, {})) for tier in boundaries_mod.TIERS}
    flags = dict(starter.flag_in_plan)
    given = answers.get("boundaries") or {}
    if not isinstance(given, dict):
        raise AdoptError("answer `boundaries` must map each tier to its `pattern: reason` entries")
    for key, entries in given.items():
        if key not in boundaries_mod.TIERS and key != boundaries_mod.FLAG_IN_PLAN:
            raise AdoptError(f"answer `boundaries` has an unknown tier `{key}` "
                             f"(known: {', '.join(boundaries_mod.TIERS)}, {boundaries_mod.FLAG_IN_PLAN})")
        if not isinstance(entries, dict) or not all(isinstance(v, str) and v.strip() for v in entries.values()):
            raise AdoptError(f"answer `boundaries.{key}` must map each pattern to its reason; every boundary says why")
        (flags if key == boundaries_mod.FLAG_IN_PLAN else tiers[key]).update(
            {pattern: " ".join(reason.split()) for pattern, reason in entries.items()})
    if secrets_file and not any(secrets_file in tiers[tier] for tier in boundaries_mod.TIERS):
        tiers[boundaries_mod.HUMAN_APPLIES][secrets_file] = (
            "Live secrets. An agent that can edit it can read it.")
    given_tiers = boundaries_mod.Boundaries(tiers=tiers, flag_in_plan=flags)
    for path in boundaries_mod.dependency_manifests(tracked or []):
        if given_tiers.tier_of(path) is None:
            tiers[boundaries_mod.TRUST][path] = boundaries_mod.MANIFEST_REASON
    header = []
    for line in starter_text.splitlines():
        if not line.startswith("#"):
            break
        header.append(line)
    return boundaries_mod.dump(tiers, flags, "\n".join(header))


def build_settings(existing_text: str | None, default_branch: str, deny_commands: list[str]) -> str:
    """The shared agent settings: the kit's denies merged into whatever the project already has."""
    kit = json.loads((KIT / ".claude" / "settings.json").read_text(encoding="utf-8"))
    kit_deny = [d.replace(" main", " " + default_branch).replace(":main", ":" + default_branch)
                for d in kit["permissions"]["deny"]] + deny_commands
    try:
        merged = json.loads(existing_text) if existing_text else {}
    except ValueError:
        merged = {}
    if not isinstance(merged, dict):
        merged = {}
    env = merged.setdefault("env", {})
    for key, value in kit.get("env", {}).items():
        env.setdefault(key, value)
    permissions = merged.setdefault("permissions", {})
    deny = permissions.setdefault("deny", [])
    deny += [d for d in kit_deny if d not in deny]
    return json.dumps(merged, indent=2) + "\n"


def build_ignore(existing_text: str | None, secrets_file: str) -> str:
    """The ignore file with the kit's lines added when they are absent."""
    lines = existing_text.splitlines() if existing_text else []
    wanted = list(IGNORE_LINES) + ([secrets_file] if secrets_file else [])
    extra = [line for line in wanted if line not in lines]
    if not extra:
        return existing_text or ""
    return "\n".join(lines + extra) + "\n"


def _read(path: Path) -> str | None:
    """A file's text, or None when it is not there."""
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return None


def kit_files() -> dict[str, str]:
    """The files the kit owns in every project: identical everywhere, replaced on upgrade."""
    files: dict[str, str] = {
        "AGENTS.md": (KIT / "AGENTS.md").read_text(encoding="utf-8"),
        "CLAUDE.md": (KIT / "CLAUDE.md").read_text(encoding="utf-8"),
        WHY_TARGET: (KIT / "WHY.md").read_text(encoding="utf-8"),
        "opskit/KIT_VERSION": (KIT / "VERSION").read_text(encoding="utf-8").strip() + "\n",
    }
    for source in sorted((KIT / "opskit").glob("*.py")):
        if source.name != Path(gen_boundaries.CHECKS_REL).name:
            files[f"opskit/{source.name}"] = source.read_text(encoding="utf-8")
    for source in sorted(CI_SOURCE.iterdir()):
        if source.is_file():
            files[f"{CI_TARGET}/{source.name}"] = source.read_text(encoding="utf-8")
    for skill in SKILLS:
        for source in sorted((KIT / ".claude" / "skills" / skill).rglob("*")):
            if source.is_file() and "__pycache__" not in source.parts:
                files[source.relative_to(KIT).as_posix()] = source.read_text(encoding="utf-8")
    return files


def project_files(target: Path, facts: project_mod.Facts, deny: list[str]) -> dict[str, str]:
    """Files built from the project's facts and merged into what the target already has."""
    files = {".claude/settings.json": build_settings(
        _read(target / ".claude" / "settings.json"), facts.get("default_branch"), deny)}
    include = facts.list("worktree_include")
    if include:
        files[".worktreeinclude"] = "\n".join(include) + "\n"
    files[".gitignore"] = build_ignore(_read(target / ".gitignore"), facts.get("secrets_file"))
    if facts.flag("sealed_lane"):
        for source in sorted(SEALED_SOURCE.glob("*.py")):
            files[f"{SEALED_TARGET}/{source.name}"] = source.read_text(encoding="utf-8")
    return files


def render_chat(slots: list[Slot], answers: dict) -> str:
    """The chat instructions with the project's name and stakeholders filled in; the rest is the owner's."""
    by_name = {slot.name: slot for slot in slots}
    values = {name: format_answer(by_name[name], answers) for name in ("project_name", "stakeholders")}
    return SLOT.sub(lambda m: values.get(m.group(1), m.group(0)), CHAT_TEMPLATE.read_text(encoding="utf-8"))


def planned_files(target: Path, answers: dict) -> dict[str, str]:
    """Every file a first install would write, keyed by path inside the target. Writes nothing."""
    template_text = TEMPLATE.read_text(encoding="utf-8")
    slots = parse_slots(template_text)
    check_answers(slots, answers)
    project_text = render_project(template_text, slots, answers)
    facts = project_mod.parse_facts(project_text)
    boundaries_text = build_boundaries(answers, facts.get("secrets_file"), tracked_files(target))
    files = kit_files()
    files[boundaries_mod.FILE_NAME] = boundaries_text
    files.update(gen_boundaries.generate_from_text(boundaries_text, project_text))
    files[CHAT_TARGET] = render_chat(slots, answers)
    files.update(project_files(target, facts, _as_list(answers.get("deny_commands") or [], "deny_commands")))
    return files


def planned_upgrade(target: Path) -> tuple[dict[str, str], list[str]]:
    """Every file an upgrade would write, plus notes for the owner. Writes nothing.

    The project's PROJECT.md and boundaries.yaml are read as they stand. Only
    PROJECT.md's generated boundaries section is rewritten.
    """
    project_text = _read(target / project_mod.FILE_NAME)
    boundaries_text = _read(target / boundaries_mod.FILE_NAME)
    if project_text is None or boundaries_text is None:
        raise AdoptError(f"{target} has no PROJECT.md or no boundaries.yaml, so there is nothing to upgrade. "
                         "Install first, with --answers.")
    facts = project_mod.parse_facts(project_text)
    files = kit_files()
    files.update(gen_boundaries.generate_from_text(boundaries_text, project_text))
    files.update(project_files(target, facts, []))
    template_text = TEMPLATE.read_text(encoding="utf-8")
    questions = {slot.name: slot.question for slot in parse_slots(template_text)}
    new = [name for name in FACT_LINE.findall(template_text) if name not in facts.as_dict()]
    notes = [f"new fact since your install, add it under `## Facts` in PROJECT.md: `{name}:` ({questions.get(name, '')})"
             for name in new]
    return files, notes


def _backup(path: Path) -> Path:
    """Copy a file beside itself before it is replaced; never write over an earlier copy."""
    candidate = path.with_name(path.name + BACKUP_SUFFIX)
    n = 2
    while candidate.exists():
        candidate = path.with_name(f"{path.name}{BACKUP_SUFFIX}.{n}")
        n += 1
    shutil.copy2(path, candidate)
    return candidate


def _agreed(name: str, session: Session) -> bool:
    """Whether a differing file may be replaced: named with --overwrite, or a yes on the terminal."""
    if any(name == given or boundaries_mod.matches(given, name) for given in session.approved):
        return True
    if not session.interactive:
        print(f"REFUSED {name}: not a terminal, so nothing was written for it. "
              f"Show the diff above to the owner, then rerun with --overwrite {name}")
        return False
    return input(f"Replace {name}? [y/N] ").strip().lower() in ("y", "yes")


def guarded_write(target: Path, rel: str, content: str, session: Session) -> None:
    """The one way a file reaches the target: never silently over something different."""
    path = target / rel
    old = _read(path)
    if old is None and not path.exists():
        if not session.dry_run:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
        session.outcomes.append((rel, WRITTEN))
        return
    if old == content:
        session.outcomes.append((rel, UNCHANGED))
        return
    print(f"\n--- {rel} exists and differs ---")
    print("\n".join(difflib.unified_diff((old or "").splitlines(), content.splitlines(),
                                         fromfile=f"{rel} (now)", tofile=f"{rel} (kit)", lineterm="")))
    if session.dry_run:
        session.outcomes.append((rel, "differs (would ask)"))
        return
    if not _agreed(rel, session):
        session.outcomes.append((rel, REFUSED))
        return
    session.backups.append(_backup(path).relative_to(target).as_posix())
    path.write_text(content, encoding="utf-8")
    session.outcomes.append((rel, OVERWRITTEN))


def wire_hook(target: Path, session: Session) -> str:
    """Wire the checks into the hooks folder git already uses; an existing hook is chained, after asking."""
    try:
        hook_plan = install_hook.plan(target)
    except install_hook.HookError as exc:
        print(f"REFUSED {HOOK_NAME}: {exc}")
        session.outcomes.append((HOOK_NAME, REFUSED))
        return ""
    print(f"\npre-commit: {hook_plan.describe()}")
    if hook_plan.action in (install_hook.NEW, install_hook.UNCHANGED):
        if not session.dry_run:
            install_hook.apply(hook_plan)
        session.outcomes.append((HOOK_NAME, WRITTEN if hook_plan.action == install_hook.NEW else UNCHANGED))
        return ""
    print(hook_plan.diff())
    if session.dry_run:
        session.outcomes.append((HOOK_NAME, "existing hook (would ask)"))
        return ""
    if not _agreed(HOOK_NAME, session):
        session.outcomes.append((HOOK_NAME, REFUSED))
        return ""
    install_hook.apply(hook_plan)
    session.outcomes.append((HOOK_NAME, "chained"))
    return (f"The hook that was already in {hook_plan.path.parent} still runs, after the kit's checks. "
            "Every other hook in that folder is untouched.")


def check_target(target: Path) -> Path:
    """The target as a resolved path, refused unless it is the top of a git repo that is not the kit."""
    if not target.is_dir():
        raise AdoptError(f"{target} is not a folder")
    target = target.resolve()
    if target == KIT.resolve():
        raise AdoptError("the target is the kit itself")
    done = subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=target, capture_output=True,
                          text=True, check=False)
    if done.returncode != 0 or Path(done.stdout.strip()).resolve() != target:
        raise AdoptError(f"{target} is not the top of a git repository (run `git init` there first, yourself)")
    return target


def upgrade_steps(session: Session, notes: list[str], hook_note: str) -> list[str]:
    """What the owner does after an upgrade. Printed, never run."""
    steps = [
        "python3 opskit/gen_boundaries.py --check, then python3 opskit/doctor.py",
        "Commit on a branch and open one PR. It touches trust files, so it is Tier 2: it lands alone. Its "
        "protected file review is one blind pass over the whole upgrade diff; list every changed file in "
        "that section (the table above is the list).",
        f"The chat instructions are yours and are never rewritten. Compare {CHAT_TARGET} with the kit's "
        "chat/PROJECT_INSTRUCTIONS.template.md and carry over anything new.",
        "python3 opskit/doctor.py also says which dependency manifests are in no tier; an upgrade never edits "
        "boundaries.yaml.",
    ] + notes
    if session.backups:
        steps.append("The copies that were replaced are kept beside the new ones (git-ignored); delete them once "
                     "the upgrade has landed: " + ", ".join(session.backups) + ".")
    if hook_note:
        steps.append(hook_note)
    return steps


def next_steps(target: Path, facts: project_mod.Facts, session: Session, hook_note: str) -> list[str]:
    """What the owner does after the install. Printed, never run."""
    branch, check = facts.get("default_branch"), facts.get("ci_check_name")
    steps = [
        "Read PROJECT.md and boundaries.yaml: they are yours now. The installer protected the secrets file and "
        "each dependency manifest it knows by name without being asked; move or remove those entries if that "
        "is wrong here. After any edit to boundaries.yaml: python3 opskit/gen_boundaries.py",
        "Stage the new files by explicit path, look at `git diff --cached --name-only`, and commit. "
        "The checks run on that commit.",
        "On the code host, create the labels the skills use: go-live, hold, feature, chore, debt.",
        f"If this project has no CI yet, that comes first: {CI_TARGET}/README.md says how to start from the "
        f"workflow beside it. Until a check named `{check}` reports, /land can only wait.",
        f"Protect `{branch}` with a ruleset: pull request required, required check `{check}`, no force "
        "push, no deletion.",
        "python3 opskit/doctor.py   (and again in every new clone, after python3 opskit/install_hook.py)",
        f"Fill in the section about you in {CHAT_TARGET} and paste the file into the chat project.",
        "To move to a later version of the kit: python3 <kit>/adopt.py <this repo> --upgrade",
    ]
    if session.backups:
        steps.append("Old files were kept as " + ", ".join(session.backups) + ". Move what still applies "
                     "into PROJECT.md, then delete them (they are git-ignored).")
    if hook_note:
        steps.append(hook_note)
    return steps


def main(argv: list[str] | None = None) -> int:
    """Parse the command line and install."""
    parser = argparse.ArgumentParser(description="Install the kit into a project from an answers file.")
    parser.add_argument("target", nargs="?", help="the project's repo folder")
    parser.add_argument("--answers", help="JSON file with one answer per slot of PROJECT.template.md")
    parser.add_argument("--overwrite", action="append", default=[], metavar="PATH",
                        help="a differing file, or a pattern such as \"opskit/**\", that the owner has seen the "
                             f"diff of and agreed to replace; `{HOOK_NAME}` for an existing pre-commit. Repeatable.")
    parser.add_argument("--upgrade", action="store_true",
                        help="refresh the kit's own files in a project that already has it; takes no answers")
    parser.add_argument("--dry-run", action="store_true", help="say what would happen; write nothing")
    parser.add_argument("--questions", action="store_true", help="print every slot and its question as JSON")
    args = parser.parse_args(argv)

    if args.questions:
        slots = parse_slots(TEMPLATE.read_text(encoding="utf-8"))
        print(json.dumps([{"slot": s.name, "kind": s.kind, "optional": s.optional, "question": s.question}
                          for s in slots], indent=2))
        return 0
    if not args.target or bool(args.answers) == args.upgrade:
        parser.error("give a target repo and either --answers <file> or --upgrade (or --questions alone)")
    notes: list[str] = []
    try:
        target = check_target(Path(args.target).expanduser())
        if args.upgrade:
            files, notes = planned_upgrade(target)
        else:
            try:
                answers = json.loads(Path(args.answers).expanduser().read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                raise AdoptError(f"the answers file could not be read as JSON ({type(exc).__name__})") from None
            files = planned_files(target, answers)
    except (AdoptError, boundaries_mod.BoundariesError, project_mod.ProjectError,
            gen_boundaries.GenerateError) as exc:
        print(f"STOP: {exc}")
        return 2

    session = Session(approved=set(args.overwrite), dry_run=args.dry_run,
                      interactive=sys.stdin.isatty() and sys.stdout.isatty())
    for rel, content in files.items():
        guarded_write(target, rel, content, session)
    hook_note = wire_hook(target, session)

    done = "Upgraded" if args.upgrade else "Installed into"
    print(f"\n{'Dry run for' if args.dry_run else done} {target}:")
    width = max(len(rel) for rel, _ in session.outcomes)
    for rel, state in session.outcomes:
        print(f"  {rel.ljust(width)}  {state}")
    refused = [rel for rel, state in session.outcomes if state == REFUSED]
    if args.dry_run:
        for note in notes:
            print(f"  note: {note}")
        return 0
    facts = project_mod.parse_facts(files[project_mod.FILE_NAME])
    steps = upgrade_steps(session, notes, hook_note) if args.upgrade else next_steps(target, facts, session, hook_note)
    print("\nNext steps (not run):")
    for number, step in enumerate(steps, 1):
        print(f"  {number}. {step}")
    if refused:
        print("\nNot installed: " + ", ".join(refused) + ". Nothing was written for those.")
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
