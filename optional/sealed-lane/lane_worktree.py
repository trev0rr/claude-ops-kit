#!/usr/bin/env python3
"""Start another sealed-lane session on its own branch, sharing the store and never copying the key.

Why this exists
---------------
The sealed lane is one git checkout, and a checkout holds one branch. A second
session needs its own checkout, but an ordinary worktree has no stores, and a
harness-made worktree may hold a real copy of the secrets file when the harness
copies untracked files into new worktrees. This makes the safe version:

    <lane parent>/<lane name>-worktrees/<slug>/
        <store>         -> <lane>/<store>          a link: one store, no copy
        <secrets file>  -> <lane>/<secrets file>   a link: no copy of the key

git is told not to expect the tracked store files in this checkout (a sparse
checkout that keeps its skip bits) and to ignore the links (a per-worktree
exclude file), so ``git status`` stays clean. The first time this runs, ``git
sparse-checkout`` sets extensions.worktreeConfig=true in the lane's shared git
config; nothing else in the lane changes.

Usage, always from the lane's primary checkout (the path below is where
adopt.py installs this script):

    python3 opskit/sealed/lane_worktree.py add <slug>
    python3 opskit/sealed/lane_worktree.py list
    python3 opskit/sealed/lane_worktree.py remove <slug> [--discard-artifacts]

``remove`` runs after that session has exited. It never uses --force, and
removing a worktree only ever removes the links: the store and the key stay in
the lane.

The lane path, the store folder and the secrets file name come from the
project's PROJECT.md facts, through sealed_guard.config(). Standard library only.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import sealed_guard  # noqa: E402 (needs this folder on sys.path first)

#: Worktrees beside the primary checkout, so 3 live sessions in all. A starting
#: number, not a measured one: raise it only when the provider's rate limits and
#: the logs show room.
MAX_WORKTREES = 2
EXCLUDE_FILE_NAME = ".lane-exclude"
SETTINGS_RELPATH = Path(".claude") / "settings.local.json"
_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,40}$")


def _stop(message: str) -> SystemExit:
    """One plain STOP line, no traceback."""
    return SystemExit(f"STOP: {message}")


def _git(cwd: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    """Run git in ``cwd``. GIT_* is dropped so a hook's environment cannot redirect it."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    done = subprocess.run(["git", *args], cwd=cwd, env=env, capture_output=True, text=True, check=False)
    if check and done.returncode != 0:
        raise _stop(f"git {' '.join(args)} failed in {cwd}: {done.stderr.strip()}")
    return done


def _self_command() -> str:
    """How a person runs this script from the lane: its path relative to the current folder when below it."""
    try:
        return f"python3 {Path(__file__).resolve().relative_to(Path.cwd().resolve())}"
    except ValueError:
        return f"python3 {Path(__file__).resolve()}"


def _primary_lane() -> tuple[Path, sealed_guard.Config]:
    """The lane path and its settings, refusing unless this command runs from its primary checkout."""
    cfg = sealed_guard.config()
    lane = cfg.lane.resolve()
    done = _git(Path.cwd(), "rev-parse", "--show-toplevel", check=False)
    top = Path(done.stdout.strip()).resolve() if done.returncode == 0 and done.stdout.strip() else None
    if top != lane:
        raise _stop(f"run this from the sealed lane's primary checkout ({lane}); this is {top or Path.cwd()}.")
    return lane, cfg


def _worktrees_root(lane: Path) -> Path:
    """The folder lane worktrees live in, beside the lane."""
    return lane.parent / f"{lane.name}-worktrees"


def _listed_worktrees(lane: Path) -> list[tuple[Path, str]]:
    """Every worktree of the lane except the primary checkout, as (path, branch or "")."""
    rows: list[tuple[Path, str]] = []
    path: Path | None = None
    branch = ""
    lines = _git(lane, "worktree", "list", "--porcelain").stdout.splitlines()
    for line in [*lines, ""]:
        if line.startswith("worktree "):
            path = Path(line[len("worktree "):]).resolve()
            branch = ""
        elif line.startswith("branch refs/heads/"):
            branch = line[len("branch refs/heads/"):]
        elif not line and path is not None:
            if path != lane:
                rows.append((path, branch))
            path = None
    return rows


def _holds_key_copy(tree: Path, secrets_name: str) -> bool:
    """Whether a worktree holds a real secrets file: a copy of the key, not a link to it."""
    secrets = tree / secrets_name
    return secrets.exists() and not secrets.is_symlink()


def _write_exclude_file(root: Path, lane: Path, cfg: sealed_guard.Config) -> Path:
    """The file naming what this script puts in a worktree, plus any global excludes it replaces."""
    lines = [f"/{cfg.store_name}", f"/{cfg.secrets_name}", f"/{SETTINGS_RELPATH.as_posix()}"]
    done = _git(lane, "config", "--global", "core.excludesFile", check=False)
    configured = done.stdout.strip()
    global_file = Path(configured).expanduser() if configured else Path.home() / ".config" / "git" / "ignore"
    try:
        lines.extend(global_file.read_text(encoding="utf-8").splitlines())
    except (OSError, UnicodeDecodeError):
        pass  # no global excludes file is the common case
    path = root / EXCLUDE_FILE_NAME
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def _write_settings(lane: Path, tree: Path, store_name: str) -> None:
    """The worktree's local agent settings: the lane's, plus the store as an allowed folder.

    The agent harness treats a symlink's target as outside the working folder.
    This is local on purpose: the shared settings file is read by code lanes
    too, and must not name the store.
    """
    settings: dict = {}
    source = lane / SETTINGS_RELPATH
    if source.exists():
        try:
            settings = json.loads(source.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise _stop(f"{source} could not be read as JSON ({type(exc).__name__}).") from None
    permissions = settings.setdefault("permissions", {})
    folders = permissions.setdefault("additionalDirectories", [])
    if str(lane / store_name) not in folders:
        folders.append(str(lane / store_name))
    target = tree / SETTINGS_RELPATH
    target.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        json.dump(settings, handle, indent=2)


def _venv_hint(lane: Path) -> str:
    """How to activate the lane's venv in the new terminal."""
    for name in (".venv", "venv"):
        if (lane / name / "bin" / "activate").exists():
            return f"source {lane / name / 'bin' / 'activate'}"
    return "activate the lane's own environment, the one the primary checkout uses"


def cmd_add(slug: str, base: str | None = None, fetch: bool = True) -> int:
    """Make a worktree on a new run branch, with links to the store and the key.

    Args:
        slug: short name for the worktree and its branch.
        base: what the run branch starts from; defaults to origin/<default branch>.
        fetch: whether to ``git fetch origin`` first.
    """
    if not _SLUG_RE.match(slug):
        raise _stop(f"slug {slug!r} must be lowercase letters, digits and '-' (at most 41 characters).")
    lane, cfg = _primary_lane()
    existing = _listed_worktrees(lane)
    copies = [str(path) for path, _ in existing if _holds_key_copy(path, cfg.secrets_name)]
    if copies:
        raise _stop(f"a copy of the key sits in {', '.join(copies)}. Delete it first; a worktree of the "
                    f"sealed lane links to {cfg.secrets_name}, and a harness-made worktree must never "
                    f"be started in the lane.")
    if len(existing) >= MAX_WORKTREES:
        raise _stop(f"the lane already has {len(existing)} worktree(s), the limit is {MAX_WORKTREES}: "
                    f"{', '.join(str(p) for p, _ in existing)}.")
    root = _worktrees_root(lane)
    tree = root / slug
    if tree.exists():
        raise _stop(f"{tree} already exists.")
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    if fetch:
        _git(lane, "fetch", "origin")
    start = base or f"origin/{cfg.default_branch}"
    branch = f"run/{date.today().isoformat()}-{slug}"
    exclude = _write_exclude_file(root, lane, cfg)
    _git(lane, "worktree", "add", "--no-checkout", "-b", branch, str(tree), start)
    try:
        _git(tree, "sparse-checkout", "set", "--no-cone", "/*", f"!/{cfg.store_name}/")
        _git(tree, "config", "--worktree", "sparse.expectFilesOutsideOfPatterns", "true")
        _git(tree, "config", "--worktree", "core.excludesFile", str(exclude))
        _git(tree, "checkout", "-q", branch)
        (tree / cfg.store_name).symlink_to(lane / cfg.store_name)
        (tree / cfg.secrets_name).symlink_to(lane / cfg.secrets_name)
        _write_settings(lane, tree, cfg.store_name)
        dirty = _git(tree, "status", "--porcelain").stdout.strip()
        if dirty:
            raise _stop(f"{tree} is not clean straight after setup: {dirty}")
    except (SystemExit, OSError) as exc:
        raise _stop(f"setup of {tree} did not finish ({exc}). Nothing in the lane changed except the new "
                    f"branch {branch}. Remove it with: git worktree remove --force {tree}; "
                    f"git branch -D {branch}") from None
    print(f"Made {tree} on branch {branch}. Start a session in a new terminal:")
    print(f"  cd {tree}")
    print(f"  {_venv_hint(lane)}")
    print("  start the agent session there, then /data-run")
    print("When the run has ended and that session has exited, from this checkout:")
    print(f"  {_self_command()} remove {slug}")
    return 0


def cmd_list() -> int:
    """Print the lane's worktrees, flagging a copied key or one in an unexpected folder."""
    lane, cfg = _primary_lane()
    rows = _listed_worktrees(lane)
    if not rows:
        print("No worktrees of the sealed lane.")
    root = _worktrees_root(lane)
    for path, branch in rows:
        flags = []
        if _holds_key_copy(path, cfg.secrets_name):
            flags.append(f"KEY COPY: delete this {cfg.secrets_name}")
        if path.parent != root:
            flags.append("outside the expected folder")
        suffix = f"  [{'; '.join(flags)}]" if flags else ""
        print(f"{path}  {branch or '(detached)'}{suffix}")
    return 0


def cmd_remove(slug: str, discard_artifacts: bool = False) -> int:
    """Remove a worktree's links and the worktree itself. The store and the key stay put."""
    lane, cfg = _primary_lane()
    tree = (_worktrees_root(lane) / slug).resolve()
    rows = dict(_listed_worktrees(lane))
    if tree not in rows:
        raise _stop(f"{tree} is not a worktree of the lane. {_self_command()} list")
    if not tree.is_dir():
        raise _stop(f"{tree} is gone but git still lists it. Run: git worktree prune")
    if _holds_key_copy(tree, cfg.secrets_name):
        raise _stop(f"{tree / cfg.secrets_name} is a copy of the key, not a link. Delete it by hand first.")
    dirty = _git(tree, "status", "--porcelain").stdout.strip()
    if dirty:
        raise _stop(f"{tree} has uncommitted changes:\n{dirty}")
    artifacts = tree / "artifacts"
    if not discard_artifacts and artifacts.is_dir() and any(artifacts.iterdir()):
        raise _stop(f"{artifacts} is not empty and would vanish with the worktree. Move what you need, "
                    f"or pass --discard-artifacts.")
    names = (cfg.store_name, cfg.secrets_name)
    links = [(tree / name, (tree / name).readlink()) for name in names if (tree / name).is_symlink()]
    for path, _ in links:
        path.unlink()
    done = _git(lane, "worktree", "remove", str(tree), check=False)
    if done.returncode != 0:
        for path, target in links:
            path.symlink_to(target)
        raise _stop(f"git worktree remove refused {tree}: {done.stderr.strip()}")
    print(f"Removed {tree}. The store and the key are untouched.")
    branch = rows[tree]
    if branch:
        deleted = _git(lane, "branch", "-d", branch, check=False)
        if deleted.returncode == 0:
            print(f"Deleted merged branch {branch}.")
        else:
            print(f"Branch {branch} stays: git counts it as not merged (a squash merge also reads this way). "
                  f"The owner decides.")
    return 0


def main(argv: list[str] | None = None) -> int:
    """Parse the command line and run add, list or remove."""
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)
    add = commands.add_parser("add", help="make a worktree on a new run branch")
    add.add_argument("slug")
    add.add_argument("--base", default=None,
                     help="what the run branch starts from (default: origin/<default branch>)")
    add.add_argument("--no-fetch", action="store_true", help="skip git fetch origin")
    commands.add_parser("list", help="list the lane's worktrees")
    remove = commands.add_parser("remove", help="remove a worktree after its session has exited")
    remove.add_argument("slug")
    remove.add_argument("--discard-artifacts", action="store_true",
                        help="allow removal when artifacts/ holds files")
    args = parser.parse_args(argv)
    if args.command == "add":
        return cmd_add(args.slug, args.base, not args.no_fetch)
    if args.command == "list":
        return cmd_list()
    return cmd_remove(args.slug, args.discard_artifacts)


if __name__ == "__main__":
    sys.exit(main())
