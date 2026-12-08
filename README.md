# claude-ops-kit

A portable way of running a software project with Claude Code: how work is split into lanes, who reviews what, how a change gets from an open PR to "checked on production", and which files an agent may never touch. It is the system, with nothing of any product in it.

It is for one person running many Claude Code sessions on one project. At that pace you cannot read every diff, and an agent's "done" can mean anything from an open PR to a change that is live in production. The kit decides in advance which few changes need your eyes, sends the rest to a reviewer that saw none of the work, and makes every status report name the stage a change has really reached. Each rule comes from a failure, and `WHY.md` tells it.

Version: see `VERSION`. What changed: `CHANGELOG.md`. Why each rule exists: `WHY.md`.

## Install

One command, from this folder:

```
python3 adopt.py <path to your project's repo> --answers <your answers.json>
```

`answers.example.json` shows the shape, for an invented project. To be interviewed instead of writing the file by hand, open Claude Code in this folder and type `/adopt <path to your project's repo>`.

The installer needs Python 3.11 or later and git. It needs nothing else, and neither does anything it installs. `--dry-run` shows what would happen and writes nothing.

It will not write over a file that exists and differs without printing the diff and asking. Without a terminal it refuses that file and exits 3; `--overwrite <path>` is how a person who has seen the diff says yes. It never changes `core.hooksPath`: the checks are wired into the hooks folder git already uses, and an existing pre-commit is chained (the kit's checks run, then it). It never commits, pushes or calls the code host.

## What gets installed

| In the project | What it is |
|---|---|
| `AGENTS.md` | The portable core: the six stages of done, where the owner's attention goes, lanes, git rules, boundaries, review, landing, the prompt grammar, the rules about code and tests, the lessons. Identical in every project. |
| `PROJECT.md` | Everything that differs: names, models, commands, release steps, paid APIs, the generated boundaries section. Rendered from `PROJECT.template.md` and your answers. |
| `CLAUDE.md` | Two lines: it imports the two files above, and holds nothing else. |
| `boundaries.yaml` | The single source for the file tiers: frozen, human_applies, trust, approval. |
| `opskit/` | `gen_boundaries.py` (writes the checks and the docs section from `boundaries.yaml`), `pre_commit.py` (the generated checks: secret scan, protected files, lint, targeted tests), `install_hook.py` (wires them into a clone), `doctor.py` (read-only health check), `pr_tests.py` (counts the test functions a change adds), and two small readers. |
| `.claude/skills/` | `land`, `review-gate`, `shipped`, `doctor`, `data-run`. |
| `.claude/settings.json` | Denies: push to the default branch, force push, and the commands you listed. Merged into what is there. |
| `docs/opskit/WHY.md` | The failure behind each rule. |
| `docs/opskit/ci/` | A starting CI workflow for GitHub Actions and a page on how to make it yours. A document only: nothing is written under `.github/`. |
| `docs/opskit/CHAT_INSTRUCTIONS.md` | The chat half, with the project's name and stakeholders filled in. You add the section about you and paste it into your chat project. |
| `opskit/sealed/` | Only when your answers say the project has a sealed lane: locks, linked worktrees, a spend ledger. See `optional/sealed-lane/README.md`. |

After installing: read `PROJECT.md` and `boundaries.yaml`, commit, create the labels (`go-live`, `hold`, `feature`, `chore`, `debt`), protect the default branch (a ruleset is best: pull request required, your CI check required), fill in the section about you in `docs/opskit/CHAT_INSTRUCTIONS.md` and paste that file into your chat project, then run `python3 opskit/doctor.py`. Each fresh clone runs `python3 opskit/install_hook.py` once.

## The shape of it, in one screen

- **Six stages of done:** Built, Merged, Released, Switched on, Data synced, Checked on production. A merged PR is not live and a finished run is not published. Status names the stage and the next hand step.
- **The owner's attention goes to five things:** what to build and choices a user sees; spend; what leaves the app; the trust files; releases and switches. Everything else goes to a blind reviewer and lands on a one-word approval.
- **Four file tiers** in one file, enforced by generated checks.
- **A blind reviewer is a separate headless session** in a copy under `/tmp`, never a subagent. Two rounds at most.
- **Lanes** in worktrees, split by area of the code. One PR for each lane, from main. Merge main in; never rebase, never stack.
- **Landing by tier:** Tier 1 in a batch, Tier 2 alone, at approved commits. Merging does not release.
- **Prompts** have four parts: Outcome, Proof, Boundaries, Hand-off.
- **Code rules that hold in any language**, each one a way of adding less: build what was asked and stop, search before you write, replace instead of layering, fail loudly, change the code and not the test. Style belongs to one lint command, run before every commit and in CI.
- **Tests: the one that matters, then stop.** A behaviour change carries a test that fails without it. The test functions a PR adds are counted from its diff and shown at approval, with a flag when the count is over the budget and the PR does not say why.
- **A new dependency lands alone**, with the owner reading the line: the installer puts each dependency manifest it knows by name in the trust tier, and the doctor notes one that is in no tier.

## What the kit needs from your project

- A code host with pull requests, branch rules and the `gh` command line. The skills are written for GitHub.
- One required CI check with a fixed name that always reports, on every PR and every push to the default branch. `AGENTS.md` section 18 says what your CI must do, and `optional/ci/` has a starting workflow for GitHub Actions that does it. The installer copies it into the project as a document, under `docs/opskit/ci/`, and never under `.github/`: its setup steps are yours to write. A project with no CI adds it first, because `/land` can only wait until the required check exists.
- A team's own rules are kept. An existing pre-commit is chained, a review the branch rule requires is waited for, and no rule on the code host is ever changed.
- For `/land release` and `/shipped`: a read-only command that prints the commit live in production. Without it, the owner is asked.
- For blind reviews: the `claude` command line on the machine, signed in.

## What is and is not tested

`python3 -m unittest discover -s tests` runs the kit's own tests: the boundaries parser and matcher, the generator and the generated checks in a throwaway repo, the installer's refusal rules, hook chaining and upgrade, the doctor, the lint step, the test counter, the `/land` and `/shipped` helpers against a fake `gh`, and the sealed-lane module.

Not tested against a live code host: every `gh` call, and the workflow under `optional/ci/`, which was parsed once by hand and read, and which no test here parses or runs. Not tested at all: Windows, and Linux beyond what is portable Python (the kit was built and run on macOS).

## Upgrading a project

Pull the kit, then:

```
python3 adopt.py <path to your project's repo> --upgrade
```

It needs no answers file. By now the project's own `PROJECT.md` and `boundaries.yaml` are the truth, so they are read and never re-rendered; only the generated boundaries section and the checks are rebuilt from them. The files the kit owns are refreshed. Each one that differs comes back as a diff to accept or refuse (`--overwrite` takes a path or a pattern such as `"opskit/**"`), and a file you changed on purpose can stay refused. If this version's template has a fact your project lacks, the upgrade names it and its question.

Land the upgrade as one PR. It touches trust files (`AGENTS.md`, `opskit/**`, the skills), so it is Tier 2 and lands alone, and its `## Protected file review` is one blind pass over the whole upgrade diff, listing every changed file. That is deliberate: an upgrade changes the rules, and the owner reads rule changes.

## How a lesson flows back into the kit

A project teaches something whenever a rule fails, is missing, or costs more than the failure it prevents. That lesson belongs here, not only in the project where it happened.

1. **Notice it in the project.** The lane that hit it writes it in its handoff under a heading `Kit lesson`: what happened, which rule was involved, what would have prevented it.
2. **Decide where it lives.** If it is true of one project (a file, a command, a limit), it goes in that project's `PROJECT.md` and stops there. If it would be true in the next project too, it comes to the kit.
3. **Generalize it.** Strip every name, number, date and reference. Retell the failure on the invented project in `WHY.md`. If you cannot retell it without the real details, it is not general yet.
4. **Change the kit in one PR:** the entry in `WHY.md` (rule, what happened, cost), the rule itself in `AGENTS.md` or a skill, a test if a script changed, and a `## Release note` line in the PR body. `CHANGELOG.md` and `VERSION` are not touched by that PR: they are written once, when a version is cut, in one small PR (patch for wording, minor for a new or changed rule, major for anything that changes what an installed project must do). The kit follows its own rule about lines every PR would edit.
5. **Run the two kit checks** before committing: `python3 -m unittest discover -s tests`, and the name sweep, which must print nothing:
   `grep -rniE "<the real names of your projects, people and vendors>" . --exclude-dir=.git`
6. **Carry it to the projects** by upgrading each one (above). The diff each owner sees is the lesson arriving.

A rule that turned out wrong is removed the way it was added: in one PR, with its entry in `WHY.md` rewritten to say what replaced it and why.

## What a landing looks like

The shape is from a real run. Every detail is invented, on the tool library project that `WHY.md` uses.

```
> /land 212 214 215

Waiting on you: 2 go-live issues are open (#198, #207), plus old PR #190
(9 days, on hold). None of this blocks the landing.

All three can merge as they are. Main's CI is green, each PR's check is
green, and all are Tier 1. There are no protected-file diffs.

 PR     Head SHA   Docs-only   Tests      Land
 #212   4c1e9a07   no          +2 / -0    merge
 #214   b83f02d1   yes         +0 / -0    merge
 #215   e7a5c660   no          +3 / -4    merge

What changes and what could break
- #212: the pickup list sorts by pickup time, with unconfirmed bookings
  last. Volunteers will see this. Could break: the pickup list sort.
- #214: adds the handoff for the fee report run. Could break: nothing.
- #215: loan reminders skip members who returned the tool that morning.
  Could break: the nightly reminder job (still switched off).

Choices the lanes made without you (NEEDS-ME taken)
- #212 (1): a booking with no pickup time counts as unconfirmed.
- #214, #215: none listed.

Go live: #215 links #207 (step 2).

Approve merging these three at these SHAs?
- A. Yes, all three (recommended).
- B. All except the ones you name.
- C. None.

> A

 PR     Tier   Landed   Squash sha   Deploy                Page to check
 #212   1      yes      9d20b7e4     pending release       /pickups
 #214   1      yes      1f6ac3b9     skipped (docs-only)   none
 #215   1      yes      c05e81aa     pending release       /api/health

- Main CI: green for all three.
- Release: pending. Nothing is deployed yet. Run /land release after you deploy.
- Go live: #207, step 2 (from #215).
```

## Layout of this repo

`CLAUDE.md` here is the file a project receives. Its second import, `PROJECT.md`, exists only after an install; in this repo it resolves to nothing.

```
AGENTS.md  CLAUDE.md  PROJECT.template.md  boundaries.yaml    what a project receives
adopt.py  answers.example.json                                the installer and an example
opskit/                                                       machinery copied into the project
.claude/skills/                                               the five skills, plus adopt (kit only)
.claude/settings.json                                         the deny template
chat/PROJECT_INSTRUCTIONS.template.md                         the chat half
optional/sealed-lane/                                         locks, linked worktrees, ledger
optional/ci/                                                  a starting CI workflow, installed as a document
tests/                                                        the kit's own tests
WHY.md  CHANGELOG.md  VERSION
```
