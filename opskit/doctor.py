#!/usr/bin/env python3
"""Read-only health check of the checkout a session runs in.

Why this exists
---------------
Most process failures start as a setup failure nobody noticed: the checks were
never wired into this clone, a secret landed in a code lane, two sessions are
writing one checkout, a branch protection rule was edited away. The doctor
looks at each of those and says what it found. It changes nothing: no file
write, no git command that writes, no config edit. Every fix is printed for
the owner, never run.

    python3 opskit/doctor.py

Each line ends in one of four words:

    ok            looked, and it is right
    FLAG          looked, and it is wrong; a fix is printed below
    note          worth knowing, not wrong (a merged branch to delete)
    not checked   could not look (no remote, no `gh`, no `lsof`); never read as ok

Exit code 0 when nothing is flagged, 1 otherwise. Secrets are checked by name
and counted, never printed.

Standard library only.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import boundaries as boundaries_mod  # noqa: E402
import gen_boundaries  # noqa: E402
import install_hook  # noqa: E402
import pr_tests  # noqa: E402
import project as project_mod  # noqa: E402

OK, FLAG, NOTE, SKIP = "ok", "FLAG", "note", "not checked"
AGENT_PROCESS_NAMES = ("claude",)
AGENT_WORKTREE_MARK = "/.claude/worktrees/agent-"
AGENT_WORKTREES_WARN_ABOVE = 3
BRANCH_LOOKUP_LIMIT = 30
SKILLS = ("land", "review-gate", "shipped", "doctor", "data-run")
KIT_FILES = (
    "AGENTS.md", "CLAUDE.md", "PROJECT.md", "boundaries.yaml", ".claude/settings.json", "docs/opskit/WHY.md",
    "opskit/boundaries.py", "opskit/project.py", "opskit/gen_boundaries.py", "opskit/hook_template.py",
    "opskit/install_hook.py", "opskit/doctor.py", "opskit/pr_tests.py", "opskit/pre_commit.py",
) + tuple(f".claude/skills/{name}/SKILL.md" for name in SKILLS)


@dataclass
class Result:
    """One line of the report."""

    name: str
    state: str
    detail: str
    fix: str = ""


def run(cmd: list[str], cwd: Path | None = None, timeout: int = 30) -> tuple[int, str]:
    """Run one read-only command; never raises. Returns (exit code, stripped stdout)."""
    try:
        done = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout, check=False)
    except (OSError, subprocess.SubprocessError):
        return 127, ""
    return done.returncode, done.stdout.strip()


def git(root: Path, *args: str) -> tuple[int, str]:
    """One read-only git command in ``root``."""
    return run(["git", *args], cwd=root)


def lane_of(root: Path, facts: project_mod.Facts) -> tuple[str, str]:
    """`(kind, description)`: main checkout, worktree lane, sealed lane or sealed-lane worktree."""
    _, git_dir = git(root, "rev-parse", "--absolute-git-dir")
    _, common = git(root, "rev-parse", "--git-common-dir")
    common_dir = (root / common).resolve() if common else Path(git_dir)
    _, branch = git(root, "branch", "--show-current")
    where = f"branch {branch or '(detached)'}"
    sealed_path = facts.get("sealed_lane_path")
    if facts.flag("sealed_lane") and sealed_path:
        lane = Path(sealed_path).expanduser().resolve()
        if root.resolve() == lane:
            return "sealed", f"sealed lane, {where}"
        if common_dir.parent == lane:
            return "sealed-worktree", f"sealed-lane worktree {root.name}, {where}"
    if Path(git_dir).resolve() != common_dir:
        return "worktree", f"worktree lane {root.name}, {where}"
    return "main", f"main checkout, {where}"


def check_kit_files(root: Path) -> Result:
    """Every file the kit installs is present."""
    missing = [rel for rel in KIT_FILES if not (root / rel).is_file()]
    if missing:
        return Result("kit files", FLAG, "missing: " + ", ".join(missing),
                      "restore the kit's files: python3 <kit>/adopt.py <this repo> --upgrade")
    return Result("kit files", OK, f"all {len(KIT_FILES)} present (kit {gen_boundaries.kit_version()})")


def check_claude_md(root: Path) -> Result:
    """CLAUDE.md imports AGENTS.md and PROJECT.md and holds nothing else."""
    try:
        lines = [x.strip() for x in (root / "CLAUDE.md").read_text(encoding="utf-8").splitlines() if x.strip()]
    except OSError:
        return Result("CLAUDE.md", FLAG, "could not be read", "restore CLAUDE.md from the kit")
    if lines == ["@AGENTS.md", "@PROJECT.md"]:
        return Result("CLAUDE.md", OK, "imports AGENTS.md and PROJECT.md, nothing else")
    return Result("CLAUDE.md", FLAG, "holds more than the two import lines",
                  "move project rules into PROJECT.md; CLAUDE.md is `@AGENTS.md` and `@PROJECT.md` only")


def check_hook(root: Path) -> Result:
    """This clone's pre-commit runs the kit's checks."""
    wired, detail = install_hook.status(root)
    if wired:
        return Result("pre-commit", OK, f"wired in {detail}")
    return Result("pre-commit", FLAG, detail, "python3 opskit/install_hook.py")


def check_generated(root: Path) -> Result:
    """The generated checks and the PROJECT.md section match boundaries.yaml."""
    try:
        problems = gen_boundaries.check(root)
    except (gen_boundaries.GenerateError, boundaries_mod.BoundariesError, project_mod.ProjectError) as exc:
        return Result("boundaries", FLAG, str(exc), "fix boundaries.yaml or PROJECT.md as the message says")
    if problems:
        return Result("boundaries", FLAG, "; ".join(problems), "python3 opskit/gen_boundaries.py")
    return Result("boundaries", OK, "checks and PROJECT.md section are in step with boundaries.yaml")


def check_slots(root: Path) -> Result:
    """No unanswered `{{slot}}` is left in PROJECT.md."""
    try:
        text = (root / "PROJECT.md").read_text(encoding="utf-8")
    except OSError:
        return Result("PROJECT.md slots", FLAG, "PROJECT.md could not be read", "restore PROJECT.md")
    left = sorted(set(re.findall(r"\{\{\s*([a-z_]+)\s*\}\}", text)))
    if left:
        return Result("PROJECT.md slots", FLAG, "unanswered: " + ", ".join(left),
                      "answer each in PROJECT.md, then python3 opskit/gen_boundaries.py")
    return Result("PROJECT.md slots", OK, "every slot is answered")


def _key_count(path: Path, name: str) -> int | None:
    """How many lines of a secrets file assign ``name``. The value is never read out. None = no file."""
    try:
        with path.open(encoding="utf-8", errors="replace") as handle:
            return sum(1 for line in handle if line.startswith(name + "="))
    except OSError:
        return None


def check_secrets(root: Path, facts: project_mod.Facts, kind: str) -> list[Result]:
    """The secrets file is untracked, and sealed things are only where they belong."""
    out = []
    secrets_name = facts.get("secrets_file")
    code, _ = git(root, "ls-files", "--error-unmatch", "--", secrets_name)
    if code == 0:
        out.append(Result("secrets file", FLAG, f"{secrets_name} is tracked by git",
                          f"git rm --cached {secrets_name} (the owner), add it to .gitignore, and rotate what it held"))
    else:
        out.append(Result("secrets file", OK, f"{secrets_name} is not tracked"))
    if not facts.flag("sealed_lane"):
        return out
    secrets_path = root / secrets_name
    key = facts.get("sealed_key_name")
    stores = facts.list("sealed_stores")
    problems, fixes = [], []
    if kind == "sealed-worktree":
        if secrets_path.exists() and not secrets_path.is_symlink():
            problems.append(f"{secrets_name} here is a real file: a copy of the key")
            fixes.append(f"delete this worktree's {secrets_name} and make sealed-lane worktrees with "
                         "opskit/sealed/lane_worktree.py")
        for store in stores[:1]:
            if not (root / store).is_symlink():
                problems.append(f"{store} is not a link back to the sealed lane")
                fixes.append("make sealed-lane worktrees with opskit/sealed/lane_worktree.py")
    elif kind == "sealed":
        if key and not _key_count(secrets_path, key):
            problems.append(f"{key} is not in {secrets_name}")
            fixes.append(f"the owner adds {key} to the sealed lane's {secrets_name}")
        for store in stores:
            if (root / store).is_symlink():
                problems.append(f"{store} is a symlink: two checkouts would share one store")
                fixes.append(f"look at `ls -la {store}`, remove the link, restore the real folder")
            elif not (root / store).is_dir():
                problems.append(f"{store} is missing")
                fixes.append(f"the sealed lane has no {store} yet: build it through /data-run")
    else:
        if key and _key_count(secrets_path, key):
            problems.append(f"{key} is present in a code lane's {secrets_name}")
            fixes.append(f"the owner removes {key} from this checkout's {secrets_name}")
        for store in stores:
            if (root / store).is_symlink():
                problems.append(f"{store} is a symlink into another checkout")
                fixes.append(f"`rm {store}` removes only the link (check with `ls -la {store}` first)")
                continue
            code, listing = git(root, "status", "--porcelain", "--ignored", "--", store)
            if code == 0 and any(line[:2] in ("??", "!!") for line in listing.splitlines()):
                problems.append(f"{store} holds untracked content in a code lane")
                fixes.append(f"the owner checks what is under {store}; sealed data lives only in the sealed lane")
    if problems:
        out.append(Result("sealed things", FLAG, "; ".join(problems), "; ".join(dict.fromkeys(fixes))))
    else:
        out.append(Result("sealed things", OK, "only where they belong"))
    return out


def check_default_branch(root: Path, facts: project_mod.Facts) -> Result:
    """The branch PROJECT.md names as the default exists."""
    branch = facts.get("default_branch")
    for ref in (f"refs/heads/{branch}", f"refs/remotes/origin/{branch}"):
        if git(root, "rev-parse", "--verify", "--quiet", ref)[0] == 0:
            return Result("default branch", OK, branch)
    return Result("default branch", FLAG, f"PROJECT.md says `{branch}`, and no such branch exists here",
                  "correct default_branch in PROJECT.md, then python3 opskit/gen_boundaries.py")


def check_worktrees(root: Path) -> list[Result]:
    """Worktrees whose folder is gone, and agent worktrees left behind."""
    _, listing = git(root, "worktree", "list", "--porcelain")
    paths = [line[len("worktree "):] for line in listing.splitlines() if line.startswith("worktree ")]
    gone = [p for p in paths if not Path(p).is_dir()]
    agents = [p for p in paths if AGENT_WORKTREE_MARK in p]
    out = []
    if gone:
        out.append(Result("worktrees", FLAG, f"{len(paths)} listed, folder gone for: " + ", ".join(gone),
                          "git worktree prune"))
    else:
        out.append(Result("worktrees", OK, f"{len(paths)} listed, every folder exists"))
    if len(agents) > AGENT_WORKTREES_WARN_ABOVE:
        out.append(Result("agent worktrees", NOTE, f"{len(agents)} left behind by builders: " + ", ".join(agents),
                          "take inventory first (git worktree list; git branch --no-merged), then remove "
                          "only the ones whose PR merged"))
    return out


def check_branches(root: Path, facts: project_mod.Facts, has_gh: bool) -> list[Result]:
    """Branches that are merged, by git's own count and by their PR."""
    default = facts.get("default_branch")
    _, current = git(root, "branch", "--show-current")
    keep = {default, current}
    _, merged_out = git(root, "branch", "--merged", default, "--format=%(refname:short)")
    merged = [b for b in merged_out.splitlines() if b and b not in keep]
    out = []
    if merged:
        out.append(Result("merged branches", NOTE, ", ".join(merged), "git branch -d <branch> for each"))
    else:
        out.append(Result("merged branches", OK, "none waiting to be deleted"))
    _, all_out = git(root, "branch", "--format=%(refname:short)")
    others = [b for b in all_out.splitlines() if b and b not in keep and b not in merged]
    if not others:
        out.append(Result("squash-merged branches", OK, "no other local branches"))
    elif not has_gh:
        out.append(Result("squash-merged branches", SKIP,
                          f"{len(others)} unmerged-looking local branch(es); no remote or no `gh` to ask about their PRs"))
    else:
        done, unknown = [], False
        for branch in others[:BRANCH_LOOKUP_LIMIT]:
            code, count = run(["gh", "pr", "list", "--head", branch, "--state", "merged",
                               "--json", "number", "--jq", "length"], cwd=root)
            if code != 0:
                unknown = True
                break
            if count.strip() not in ("", "0"):
                done.append(branch)
        if unknown:
            out.append(Result("squash-merged branches", SKIP, "`gh pr list` failed"))
        elif done:
            out.append(Result("squash-merged branches", NOTE, ", ".join(done),
                              "git branch -D <branch> for each (git cannot see a squash merge; the merged PR is the evidence)"))
        else:
            out.append(Result("squash-merged branches", OK,
                              f"{len(others)} local branch(es) with no merged PR: unmerged work, left alone"))
    return out


def protection_verdict(rules: object, classic: object, wanted: str) -> tuple[bool, str]:
    """`(protected, how or what is lacking)` from the code host's two ways of protecting a branch.

    ``rules`` is the reply of the rules endpoint (rulesets); ``classic`` is the
    reply of the older branch-protection endpoint. Either may be None when it
    could not be read. A branch counts as protected when one of them requires
    both a pull request and the project's CI check.
    """
    if isinstance(rules, list):
        kinds = {rule.get("type") for rule in rules if isinstance(rule, dict)}
        checks = [c.get("context") for rule in rules if isinstance(rule, dict)
                  and rule.get("type") == "required_status_checks"
                  for c in (rule.get("parameters") or {}).get("required_status_checks", [])]
        if "pull_request" in kinds and wanted in checks:
            return True, "a ruleset"
    if isinstance(classic, dict):
        status = classic.get("required_status_checks") or {}
        checks = list(status.get("contexts") or []) + [c.get("context") for c in status.get("checks") or []]
        if classic.get("required_pull_request_reviews") is not None and wanted in checks:
            return True, "classic branch protection"
    return False, f"nothing requires both a pull request and the check `{wanted}`"


def check_protection(root: Path, facts: project_mod.Facts, has_gh: bool) -> Result:
    """The default branch requires a PR and the project's CI check."""
    default, wanted = facts.get("default_branch"), facts.get("ci_check_name")
    if not has_gh:
        return Result("branch protection", SKIP, "no remote or no `gh`")
    replies, classic_absent = [], False
    for endpoint in (f"repos/{{owner}}/{{repo}}/rules/branches/{default}",
                     f"repos/{{owner}}/{{repo}}/branches/{default}/protection"):
        code, raw = run(["gh", "api", endpoint], cwd=root)
        try:
            reply = json.loads(raw)
        except ValueError:
            reply = None
        if code != 0:
            # The code host answers "Branch not protected" when there is none; anything else is "could not read".
            classic_absent = isinstance(reply, dict) and "not protected" in str(reply.get("message", "")).lower()
            reply = None
        replies.append(reply)
    protected, detail = protection_verdict(replies[0], replies[1], wanted)
    if protected:
        return Result("branch protection", OK, f"{default}: PR required, required check `{wanted}`, by {detail}")
    if replies[0] is None or (replies[1] is None and not classic_absent):
        return Result("branch protection", SKIP, "no ruleset requires it, and classic protection could not be "
                      "read (only an admin can read it)" if replies[0] is not None else "`gh api` could not read the rules")
    return Result("branch protection", FLAG, f"{default}: {detail}",
                  f"the owner sets a ruleset on {default}: pull request required, required check `{wanted}`. "
                  "(Classic protection can be read only by an admin; a ruleset can be read by anyone.)")


def check_venv(root: Path, facts: project_mod.Facts, kind: str) -> Result:
    """No virtualenv borrowed from another checkout."""
    venv = os.environ.get("VIRTUAL_ENV", "")
    if not venv:
        return Result("virtualenv", OK, "none active")
    inside = Path(venv).resolve().is_relative_to(root.resolve())
    lane = facts.get("sealed_lane_path")
    in_lane = bool(lane) and Path(venv).resolve().is_relative_to(Path(lane).expanduser().resolve())
    if inside or (kind == "sealed-worktree" and in_lane):
        return Result("virtualenv", OK, venv)
    return Result("virtualenv", FLAG, f"{venv} belongs to another checkout", "deactivate")


def _cwd_of(pid: int) -> str | None:
    """A process's working folder, from /proc when there is one, else from lsof."""
    try:
        return os.readlink(f"/proc/{pid}/cwd")
    except OSError:
        pass
    if not shutil.which("lsof"):
        return None
    _, out = run(["lsof", "-a", "-p", str(pid), "-d", "cwd", "-Fn"])
    for line in out.splitlines():
        if line.startswith("n"):
            return line[1:]
    return None


def check_sessions(root: Path) -> Result:
    """No other agent session has exactly this checkout as its working folder."""
    code, table = run(["ps", "-axo", "pid=,ppid=,comm="])
    if code != 0 or not table:
        return Result("other sessions", SKIP, "`ps` is not available")
    parent, names = {}, {}
    for line in table.splitlines():
        parts = line.split(None, 2)
        if len(parts) == 3 and parts[0].isdigit() and parts[1].isdigit():
            parent[int(parts[0])] = int(parts[1])
            names[int(parts[0])] = os.path.basename(parts[2].strip())
    mine, pid = set(), os.getpid()
    while pid and pid not in mine:
        mine.add(pid)
        pid = parent.get(pid, 0)
    others = [p for p, name in names.items() if name in AGENT_PROCESS_NAMES and p not in mine]
    here, unknown = [], 0
    for other in others:
        cwd = _cwd_of(other)
        if cwd is None:
            unknown += 1
        elif Path(cwd).resolve() == root.resolve():
            here.append(str(other))
    if here:
        return Result("other sessions", FLAG, f"pid {', '.join(here)} is also working in this checkout",
                      "one writer per worktree: stop, and ask the owner which session carries on")
    if unknown:
        return Result("other sessions", SKIP, f"{unknown} agent session(s) whose folder could not be read")
    return Result("other sessions", OK, f"{len(others)} other session(s), none in this checkout")


def check_settings(root: Path, facts: project_mod.Facts) -> Result:
    """The shared settings deny a push to the default branch and a force push."""
    try:
        settings = json.loads((root / ".claude/settings.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return Result("settings denies", FLAG, ".claude/settings.json is missing or not JSON",
                      "restore .claude/settings.json from the kit")
    deny = [d for d in (settings.get("permissions") or {}).get("deny", []) if isinstance(d, str)]
    default = facts.get("default_branch")
    push = any(d.startswith("Bash(git push") and default in d for d in deny)
    force = any("--force" in d for d in deny)
    if push and force:
        return Result("settings denies", OK, f"push to {default} and force push are denied")
    lacking = [what for what, have in ((f"push to {default}", push), ("force push", force)) if not have]
    return Result("settings denies", FLAG, "not denied: " + ", ".join(lacking),
                  "restore the push denies in .claude/settings.json from the kit's copy")


def check_code_guards(root: Path, facts: project_mod.Facts) -> list[Result]:
    """The three mechanical guards on the code itself: lint, the test count, and who reads a new dependency."""
    out = []
    command = facts.get("lint_command")
    if command:
        out.append(Result("lint", OK, f"runs before every commit: {command}"))
    else:
        out.append(Result("lint", NOTE, "PROJECT.md names no lint_command, so no machine checks style or types",
                          "set lint_command under `## Facts` in PROJECT.md, then python3 opskit/gen_boundaries.py"))
    try:
        pr_tests.compile_pattern(facts.get("test_name_pattern"))
        budget = pr_tests.budget(facts)
        out.append(Result("test count", OK, f"a PR may add {budget} test functions, net, before it owes a reason"))
    except pr_tests.PrTestsError as exc:
        out.append(Result("test count", FLAG, str(exc),
                          "correct it under `## Facts` in PROJECT.md, or write `none` there to use the default"))
    code, listing = git(root, "ls-files", "-z")
    try:
        bounds = boundaries_mod.load(root)
    except boundaries_mod.BoundariesError:
        bounds = None
    if code != 0 or bounds is None:
        out.append(Result("dependency files", SKIP, "the tracked files or boundaries.yaml could not be read"))
        return out
    found = boundaries_mod.dependency_manifests([p for p in listing.split("\0") if p])
    loose = [p for p in found if bounds.tier_of(p) is None]
    if loose:
        out.append(Result("dependency files", NOTE,
                          "in no tier, so a new package can land in a batch unread: " + ", ".join(loose),
                          "add each under `trust:` in boundaries.yaml with its reason, then "
                          "python3 opskit/gen_boundaries.py"))
    elif found:
        out.append(Result("dependency files", OK, f"{len(found)} manifest(s), each in a tier"))
    else:
        # Nothing by a known name is not the news that there is nothing: the list of names is short.
        out.append(Result("dependency files", SKIP,
                          "no tracked file goes by a known manifest name; if this project lists its dependencies "
                          "somewhere, put that file under `trust:` in boundaries.yaml by hand"))
    return out


def check_locks(root: Path) -> Result | None:
    """The sealed lane's locks, when the optional module is installed."""
    guard = root / "opskit/sealed/sealed_guard.py"
    if not guard.is_file():
        return None
    code, out = run([sys.executable, str(guard), "status"], cwd=root)
    if code != 0:
        return Result("sealed locks", SKIP, "the guard's status command did not run here")
    if "STALE" in out:
        return Result("sealed locks", FLAG, out.replace("\n", "; "),
                      "check what that run wrote, then: python3 opskit/sealed/sealed_guard.py clear-stale <holder-id>")
    return Result("sealed locks", OK, out.replace("\n", "; ") or "none held")


def examine(root: Path) -> list[Result]:
    """Run every check for the checkout at ``root``."""
    results = [check_kit_files(root)]
    try:
        facts = project_mod.load_facts(root)
    except project_mod.ProjectError as exc:
        return results + [Result("PROJECT.md", FLAG, str(exc), "restore PROJECT.md, or reinstall the kit")]
    kind, where = lane_of(root, facts)
    results.insert(0, Result("lane", OK, where))
    has_gh = bool(shutil.which("gh")) and git(root, "remote", "get-url", "origin")[0] == 0
    results += [check_claude_md(root), check_hook(root), check_generated(root), check_slots(root)]
    results += check_secrets(root, facts, kind)
    results.append(check_default_branch(root, facts))
    results += check_worktrees(root)
    results += check_branches(root, facts, has_gh)
    results += [check_protection(root, facts, has_gh), check_venv(root, facts, kind),
                check_sessions(root), check_settings(root, facts)]
    results += check_code_guards(root, facts)
    locks = check_locks(root)
    if locks:
        results.append(locks)
    return results


def report(root: Path, results: list[Result]) -> str:
    """The printed report: one line per check, the counts, then fixes that are never run."""
    width = max(len(r.name) for r in results)
    lines = [f"Doctor for {root}"]
    lines += [f"  {r.name.ljust(width)}  {r.state.ljust(11)}  {r.detail}" for r in results]
    count = {state: sum(1 for r in results if r.state == state) for state in (FLAG, NOTE, SKIP)}
    lines.append(f"Flags: {count[FLAG]}. Notes: {count[NOTE]}. Not checked: {count[SKIP]}.")
    fixes = [f"  - {r.name}: {r.fix}" for r in results if r.fix and r.state in (FLAG, NOTE)]
    lines.append("Fixes (not run):" + ("" if fixes else " none"))
    return "\n".join(lines + fixes)


def main() -> int:
    """Print the report for the checkout this command runs in."""
    try:
        root = project_mod.repo_root()
    except project_mod.ProjectError as exc:
        print(f"STOP: {exc}")
        return 2
    results = examine(root)
    print(report(root, results))
    return 1 if any(r.state == FLAG for r in results) else 0


if __name__ == "__main__":
    sys.exit(main())
