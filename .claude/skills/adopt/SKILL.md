---
name: adopt
description: Explicit-only. Runs ONLY when the owner types /adopt <path to a project repo> in the kit's own folder. Interviews the owner for the project's answers, writes the answers file, runs adopt.py against the target, shows any diff it refused on, and finishes with the doctor. Never start it because someone mentions a new project - installing changes how a repo is run, and that is the owner's call. On a repo that already has the kit, it upgrades instead.
disable-model-invocation: true
---

# Adopt: install the kit into a project

This skill lives in the kit and is never installed into a target. It is run from the kit's folder, with the target repo's path as its argument. It writes two kinds of file: an answers file in the session scratchpad, and, through `adopt.py`, the kit's files in the target. It never commits, pushes or touches the code host.

## 0. Before the interview

1. The target must be the top of a git repository. If it is not, say so and stop; the owner runs `git init` there themselves.
2. `git -C <target> status --porcelain`. If it is not empty, say what is uncommitted and ask whether to go on. An install is easier to review on a clean tree.
3. Look, read-only, at what is already there: `CLAUDE.md`, `AGENTS.md`, `.claude/settings.json`, and the hooks folder (`git -C <target> rev-parse --git-path hooks`, then list it). Tell the owner what you found before asking anything, because each one will come back as a diff later.
4. Never open the target's secrets file. Its name is all you need.

## 1. The questions

`python3 adopt.py --questions` prints every slot of `PROJECT.template.md` with its kind, whether it is optional, and its question. Those are the questions; do not invent others and do not skip a required one. The template is the single list of what a project has to decide, and the installer refuses answers that do not match it.

- Ask in small groups by subject: the project and its people; models and effort; tests, lint and CI; release; data and the sealed lane; paid APIs and denied commands; checks; boundaries.
- Offer what you can see in the repo as a suggestion ("the tests folder suggests `python3 -m unittest`: is that the CI command?"). The owner's answer is the answer.
- An optional slot the owner skips is left out of the file.
- **Boundaries** is the last and longest question. Go tier by tier, and get a reason for every path: a boundary with no reason is refused by the installer.
  - frozen: files only the owner edits.
  - human_applies: the secrets file and anything like a crypto module.
  - trust: auth, sessions, the decision core, the main pipeline, batch drivers, deploy config, and the files that change the shape of stored data (schema, migrations). The kit adds its own rule files and CI. The installer also adds each dependency manifest the repo already tracks under a name it knows, by its exact path, unless an answer already puts that file in a tier; say which files those will be. No answer leaves one out: an owner who wants one out removes its line from `boundaries.yaml` after the install and runs the generator. Why: a manifest left out by a slip in an interview is a new package nobody reads, and taking one out on purpose is a one-line edit made with the file open.
  - approval: wiring files that most features touch.
  - flag_in_plan: regions a plan must call out.
- Use invented names in any example you give. Never suggest a real company or person as a stand-in: examples get copied into files.

## 2. The answers file

Write the answers as one JSON object to `<scratchpad>/answers.json`. `answers.example.json` in the kit shows the shape. Lists are JSON lists, yes/no slots are `true` or `false`, and `boundaries` maps each tier to its `pattern: reason` entries. Read the file back to the owner in plain words and ask for a go before installing: these answers become the project's rulebook, and the owner should hear them once before they are written.

## 3. Install

1. Dry run first: `python3 adopt.py <target> --answers <scratchpad>/answers.json --dry-run`. Show its table. It names every file that would be touched while nothing has been.
2. The real run: `python3 adopt.py <target> --answers <scratchpad>/answers.json`.
3. **Exit 3 means it refused to write over something.** This session has no terminal for it to ask on, so it printed each diff and wrote nothing for those files. For each refused file:
   - Show the owner the diff as printed.
   - Ask whether to replace it. For a `CLAUDE.md` or `AGENTS.md` the owner wrote, say what will be lost from the loaded instructions and that the old file is kept beside it as `<name>.before-kit`.
   - Only on a yes for that file, rerun with `--overwrite <that path>`. One flag for each approved file. Never pass `--overwrite` for a file the owner has not seen the diff of.
4. **The hook.** The installer never changes `core.hooksPath`. If a pre-commit was already there, its diff shows the kit's block being chained in front of it; the approval name is `--overwrite hook`. Tell the owner that the existing hook still runs, after the kit's checks, and that every other hook in that folder is untouched.
5. Exit 2 means the target or the answers were refused before anything was written. Fix what the one line says and run again.

## 4. Finish

1. In the target: `python3 opskit/doctor.py`. Print it. On a new repo with no remote, branch protection reads `not checked`; say so, do not call it healthy.
2. Print the installer's "Next steps" for the owner: read `PROJECT.md` and `boundaries.yaml`, stage by explicit path and commit, create the labels, protect the default branch with the required check, fill in the chat instructions.
3. If any `.before-kit` file was made, list it and say what to move into `PROJECT.md`.
4. Delete the scratchpad answers file unless the owner wants it kept; if they do, tell them the full path. It is not needed again: from here on `PROJECT.md` and `boundaries.yaml` in the project are the truth, and an upgrade reads those.

## Upgrading a project that already has the kit

If the target already holds `PROJECT.md` and `boundaries.yaml`, skip the interview.

1. `python3 adopt.py <target> --upgrade --dry-run`, and show the table and any "new fact" notes.
2. `python3 adopt.py <target> --upgrade`. Each changed file is printed as a diff and refused, as in section 3. Show the diffs. `--overwrite` takes a path or a pattern, so after the owner has read them a yes can cover `"opskit/**"` or `".claude/skills/**"` at once.
3. A file the owner changed on purpose (their own edit to a skill, say) is theirs to keep: leave it refused and say so.
4. Tell the owner the upgrade is one PR, that it touches trust files and so lands alone, and that its protected file review is one blind pass over the whole upgrade diff.

## Never

- Commit, push, open a PR or create labels for the owner: the first commit of a new rulebook is theirs to read and make.
- Open the secrets file, or copy a value from it into the answers: the answers end up in `PROJECT.md`, which is committed.
- Pass `--overwrite` without a yes for that exact file or pattern: the flag means a person saw the diff and agreed.
- Edit the target's files by hand to make the installer's diff smaller: the diff is what the owner is deciding on.
