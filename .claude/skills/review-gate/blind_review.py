#!/usr/bin/env python3
"""Run one blind review as a separate headless session in a copy under /tmp.

Why this exists
---------------
A subagent spawned inside a repo is not blind. It starts in the repo's folder
and is handed the repo's instruction file and the session's memory, the
author's own notes on the work among them. A reviewer that must judge a change
on its merits, or a document on whether it stands alone, cannot have those.

So the reviewer here is a separate session of the agent command line, started
with its working folder set to a throwaway copy:

    archive[:<ref>]   the tracked files at a commit (default HEAD). No untracked
                      file, so no secrets file and no sealed store, and no git
                      history above it. The project's own rules come along,
                      because they are tracked. For a diff or a plan review.
    folder:<path>     a plain copy of a folder, without `.git`. For "can a
                      stranger use this alone".
    empty             nothing but the review files. For a protected-file
                      review, which may see only the diff and one line.

The files to review are copied into `_review/` inside the copy, and the brief
is the prompt. The session gets read-only tools (Read, Grep, Glob), no
connectors, project settings only, and nothing is kept afterwards. Limits are
set on the command line, where a brief cannot be misread.

What this does and does not keep out: the copy's folder has no instruction
file above it and no memory of its own, so nothing the author wrote about the
work reaches the reviewer. A user-level instruction file, if you keep one on
this machine, is still read by every session. Keep project facts out of it.
The read-only tools can open paths outside the copy, so the brief forbids it
and asks the reviewer to list every file it opened; check that list.

    blind_review.py --brief brief.md --file review-diff.patch
    blind_review.py --brief brief.md --file request.md --file plan.md
    blind_review.py --brief brief.md --file protected-auth.patch --source empty
    blind_review.py --brief brief.md --source folder:/path/to/thing --model opus

The reply is printed as it came. The copy is deleted afterwards unless
`--keep` is given. The model is the `reviewer_model` fact in PROJECT.md unless
`--model` names one; the effort is the command line's own default unless
`--effort` names one.

Exit codes: the session's own; 2 = a usage or setup problem, in one line;
127 = the agent command line is not installed here (the exact command is
printed for the owner to run).

Standard library only.
"""
from __future__ import annotations

import argparse
import io
import shlex
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

AGENT_COMMAND = "claude"
REVIEW_DIR = "_review"
TOOLS = "Read,Grep,Glob"
TIMEOUT_SECONDS = 1800
SKIP_NAMES = shutil.ignore_patterns(".git", "__pycache__", "*.pyc", "node_modules", ".venv", "venv")

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "opskit"))


def stop(message: str) -> SystemExit:
    """One plain line, no traceback."""
    print(f"STOP: {message}", file=sys.stderr)
    return SystemExit(2)


def reviewer_model() -> str:
    """The `reviewer_model` fact of the repo this command runs in, or empty when there is none."""
    try:
        import project  # the kit's opskit/project.py
        return project.load_facts(project.repo_root()).get("reviewer_model")
    except Exception:  # noqa: BLE001 - no PROJECT.md here is a normal case, not an error
        return ""


def fill_from_archive(ref: str, copy: Path) -> None:
    """Unpack the tracked files at ``ref`` into the copy."""
    done = subprocess.run(["git", "archive", "--format=tar", ref], capture_output=True, check=False)
    if done.returncode != 0:
        raise stop(f"git archive {ref} failed: {done.stderr.decode(errors='replace').strip()}")
    with tarfile.open(fileobj=io.BytesIO(done.stdout)) as archive:
        try:
            archive.extractall(copy, filter="data")
        except TypeError:  # an older Python without extraction filters
            archive.extractall(copy)


def make_copy(source: str) -> Path:
    """Build the throwaway folder the reviewer will run in."""
    copy = Path(tempfile.mkdtemp(prefix="blind-review-", dir="/tmp"))
    kind, _, value = source.partition(":")
    if kind == "archive":
        fill_from_archive(value or "HEAD", copy)
    elif kind == "folder":
        origin = Path(value).expanduser()
        if not origin.is_dir():
            shutil.rmtree(copy, ignore_errors=True)
            raise stop(f"{origin} is not a folder")
        shutil.copytree(origin, copy, dirs_exist_ok=True, ignore=SKIP_NAMES)
    elif kind != "empty":
        shutil.rmtree(copy, ignore_errors=True)
        raise stop("--source is archive[:<ref>], folder:<path> or empty")
    return copy


def command_for(brief_text: str, model: str, effort: str) -> list[str]:
    """The headless session's command line."""
    cmd = [AGENT_COMMAND, "-p", brief_text, "--tools", TOOLS, "--strict-mcp-config",
           "--setting-sources", "project", "--no-session-persistence"]
    if model:
        cmd += ["--model", model]
    if effort:
        cmd += ["--effort", effort]
    return cmd


def main(argv: list[str] | None = None) -> int:
    """Copy, review, print, clean up."""
    parser = argparse.ArgumentParser(description="Run one blind review headless in a copy under /tmp.")
    parser.add_argument("--brief", required=True, help="file holding the reviewer's whole brief")
    parser.add_argument("--file", action="append", default=[], metavar="PATH",
                        help=f"a file to review; copied into {REVIEW_DIR}/ in the copy. Repeatable.")
    parser.add_argument("--source", default="archive:HEAD", help="archive[:<ref>] (default), folder:<path> or empty")
    parser.add_argument("--model", default="", help="override the reviewer_model fact")
    parser.add_argument("--effort", default="", help="effort for the review session")
    parser.add_argument("--keep", action="store_true", help="leave the copy in place and print its path")
    args = parser.parse_args(argv)

    try:
        brief_text = Path(args.brief).expanduser().read_text(encoding="utf-8")
    except OSError as exc:
        raise stop(f"the brief could not be read ({type(exc).__name__})") from None
    inputs = [Path(p).expanduser() for p in args.file]
    absent = [str(p) for p in inputs if not p.is_file()]
    if absent:
        raise stop("no such file: " + ", ".join(absent))

    copy = make_copy(args.source)
    try:
        if inputs:
            (copy / REVIEW_DIR).mkdir(exist_ok=True)
            for path in inputs:
                shutil.copy2(path, copy / REVIEW_DIR / path.name)
        cmd = command_for(brief_text, args.model or reviewer_model(), args.effort)
        if not shutil.which(AGENT_COMMAND):
            shown = [*cmd[:2], "<the brief>", *cmd[3:]]
            print(f"`{AGENT_COMMAND}` is not on PATH, so no blind review ran. From {copy}, the owner can run:")
            print("  " + " ".join(shlex.quote(part) for part in shown))
            args.keep = True
            return 127
        print(f"blind review: {args.source}, files {[p.name for p in inputs]}, in {copy}", file=sys.stderr)
        try:
            done = subprocess.run(cmd, cwd=copy, text=True, capture_output=True,
                                  timeout=TIMEOUT_SECONDS, check=False)
        except subprocess.TimeoutExpired:
            raise stop(f"the review session passed {TIMEOUT_SECONDS}s and was stopped") from None
        print(done.stdout.rstrip())
        if done.returncode != 0:
            print(done.stderr.strip()[-2000:], file=sys.stderr)
        return done.returncode
    finally:
        if args.keep:
            print(f"copy kept at {copy}", file=sys.stderr)
        else:
            shutil.rmtree(copy, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
