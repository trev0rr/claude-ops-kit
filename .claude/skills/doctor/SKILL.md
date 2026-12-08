---
name: doctor
description: Use for "/doctor", "health check", "what lane am I in", "is this checkout set up right". Read-only check of this checkout - lane, kit files, pre-commit wiring, generated checks in step with boundaries.yaml, unanswered slots, secrets and sealed stores where they belong, worktrees and merged branches, branch protection, borrowed virtualenv, other agent sessions, settings denies, lint, the test budget, unprotected dependency files, sealed locks. Never changes anything; ends with fix commands for the owner.
---

# Doctor

A read-only health check of the checkout this session runs in. It changes nothing: no file write, no git command that writes, no config edit. Every fix is printed for the owner, never run. Why: a health check that also repairs will one day repair the wrong thing, and after that nobody runs it.

## Run it

One command, from inside the repo:

`python3 opskit/doctor.py`

Print its output as it is. Exit 0 means nothing is flagged; exit 1 means at least one FLAG.

## Reading the lines

Each line ends in one of four words.

| Word | Meaning |
|---|---|
| `ok` | Looked, and it is right. |
| `FLAG` | Looked, and it is wrong. A fix is printed under "Fixes (not run)". |
| `note` | Worth knowing, not wrong: a merged branch to delete, builder worktrees left behind. |
| `not checked` | Could not look: no remote, no `gh`, no way to read another process's folder. **Never read this as ok.** Say what was not checked. |

What it looks at:

1. **Lane.** Main checkout, worktree lane, sealed lane or sealed-lane worktree, and the branch.
2. **Kit files.** Every file the kit installs is present.
3. **CLAUDE.md.** It imports `AGENTS.md` and `PROJECT.md` and holds nothing else.
4. **Pre-commit.** This clone's hooks folder calls the kit's checks. A fresh clone is flagged until `python3 opskit/install_hook.py` has run there.
5. **Boundaries.** `opskit/pre_commit.py` and the boundaries section of `PROJECT.md` match `boundaries.yaml`.
6. **Slots.** No unanswered `{{slot}}` is left in `PROJECT.md`.
7. **Secrets file.** Not tracked by git.
8. **Sealed things** (projects with a sealed lane). The sealed key and stores are present in the sealed lane and nowhere else; a sealed-lane worktree links to them and holds no copy. Keys are checked by name and counted, never printed.
9. **Default branch.** The branch `PROJECT.md` names exists.
10. **Worktrees.** A listed worktree whose folder is gone is flagged. More than three builder worktrees left behind is a note.
11. **Branches.** Merged branches (safe to delete with `-d`), and squash-merged ones found through their merged PR (delete with `-D`; git cannot see a squash merge). A branch with no merged PR is unmerged work: named, never called stale.
12. **Branch protection.** Main requires a PR and the project's CI check, by a ruleset or by classic protection (which only an admin can read back).
13. **Virtualenv.** None borrowed from another checkout.
14. **Other sessions.** No other agent session has exactly this checkout as its working folder. One writer for each worktree.
15. **Settings denies.** Push to main and force push are denied in `.claude/settings.json`.
16. **Lint.** `PROJECT.md` names a `lint_command`. A project with none gets a note: no machine is checking style or types.
17. **Test count.** The budget a PR may add before it owes a reason, and a flag when `test_budget` is not a whole number or `test_name_pattern` is not a regular expression.
18. **Dependency files.** Every tracked file that goes by a known manifest name is in a tier, so a new package lands alone with the owner reading the line. One in no tier is a note. When no tracked file goes by a known name the line reads `not checked`: the doctor cannot tell a project with no dependencies from one that lists them in a file it does not know.
19. **Sealed locks** (when the module is installed). Live and stale holders.

## What you add

- If a FLAG's fix is a command, repeat it under **Fixes (not run)** exactly as printed. Do not run it.
- A command that is denied to agents in `.claude/settings.json` (anything that reads secrets or changes production) is printed for the owner with a leading `!`, so its output lands in the session when they run it. Never ask for, or print, a secret's value: the session's transcript is a copy of everything printed.
- Before any cleanup the fixes suggest, the inventory comes first: `git worktree list`, `git branch --no-merged`, the open PRs. Remove only what a merged PR vouches for.

## Never

- Delete, edit or empty a lock file or label: it may be the only sign that a killed run left half-written output.
- Remove a worktree or a branch yourself: it may hold the only copy of finished work, and the inventory comes first.
- Edit `PROJECT.md`, `boundaries.yaml` or settings to make a FLAG go away: the flag is the finding, and those are trust files.
- Report a `not checked` line as healthy: nobody looked.
