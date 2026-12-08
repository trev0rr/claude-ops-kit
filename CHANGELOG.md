# Changelog

One entry for each version. Patch for wording, minor for a new or changed rule, major for anything that changes what an installed project must do.

## 0.2.0

Rules about the code itself, and machines to back them. Minor: new rules, three new optional facts, nothing an installed project must change to keep working.

- `AGENTS.md` section 14 is now "Code and tests". **Code**: build what was asked and stop; the simplest thing that passes the proof; search before you write; copy once, extract on the third use; one way to do each thing; replace, do not layer; fail loudly; change the code, not the test; comments say why; what comes from outside is checked where it comes in; nothing secret in a log; style is a machine's job; a new dependency is a decision; a change to stored data works with the code on both sides of it. **Tests**: a behaviour change carries a test that fails without it, a bug fix starts with the test that reproduces it, a change that alters no behaviour adds none, never test what cannot break here, and the count is watched.
- `opskit/pr_tests.py` (new): counts the test functions a change adds and removes, outside the project's docs. `/land` counts from the PR's real diff, shows `+N / -M` in a new `tests` column, and flags a PR over `test_budget` (default 10, net) whose body has no `## Test count` section saying why. The reason is also written in the plan, where the blind reviewer reads it. The default pattern knows Python, JavaScript and TypeScript, Ruby, Go, Rust, Java, Kotlin, PHP and C#, and leaves out grouping and setup calls; another language sets `test_name_pattern`. A `test_budget` that is not a whole number is an error everywhere it is read, never a quiet 10.
- Lint: a new optional `lint_command` fact. The pre-commit checks run it through the shell, the way CI does, as a step of its own (skipped for a docs-only commit; `--lint-only` runs it alone; stopped at the time cap together with every tool it started), and the protected-file protocol runs it by hand before a bypass.
- Dependencies: the installer puts each dependency manifest the repo already tracks under a known name in the trust tier, by its exact path (vendored and fixture folders left out), so a new package lands alone with the owner reading the line. The doctor notes a manifest that is in no tier, and reads `not checked` when no tracked file goes by a known name. Lockfiles are left out on purpose.
- Review rubric: four new items for the diff (scope, a test for the change, no weakened test or hidden failure, reuse and leftovers) and two for the plan (nothing beyond the request; each behaviour change names its test, and a new dependency, a stored-data change, a test to be changed or removed and a count over budget are called out). The plan carries these because it is what the diff reviewer reads.
- On a team: `/land` reads the code host's review decision and leaves a PR that still owes a required review, or has changes requested. `AGENTS.md` section 1 says how the kit sits beside a team's own rules.
- `optional/ci/` (new): a starting workflow for GitHub Actions with one required check that always reports. Installed into a project as a document under `docs/opskit/ci/`, never under `.github/`. Not run against a live host.
- The doctor has three new lines: lint, test count, dependency files.
- The chat instructions ask for the smallest thing that meets the outcome, and for the one test that would fail without the change.
- `PROJECT.template.md`: 47 slots (new: `lint_command`, `test_budget`, `test_name_pattern`).

Upgrading from 0.1.0: `python3 adopt.py <repo> --upgrade` names the three new facts. Add them under `## Facts` in `PROJECT.md` (each may be `none`), then run `python3 opskit/gen_boundaries.py`. The upgrade does not edit `boundaries.yaml`; the doctor's "dependency files" line says which manifests to add to the trust tier.

## 0.1.0

First version. Extracted from one working project and stripped of everything that belonged to it.

- `AGENTS.md`: the six stages of done and go-live issues; where the owner's attention goes, by kind of change; lanes and the sealed lane; git rules; the four file tiers and the protected-file protocol; blind review capped at two rounds; landing by tier; no line edited by every PR; escalation flags; the prompt grammar; tests; issues; reports; cleanup; what CI must provide; sixteen lessons.
- `PROJECT.template.md`: 44 slots, one question each. `adopt.py --questions` prints them.
- `boundaries.yaml` and `opskit/gen_boundaries.py`: one source for the tiers; the pre-commit checks and the boundaries section of `PROJECT.md` are generated from it.
- `opskit/install_hook.py`: wires the checks into the hooks folder git already uses, chains an existing pre-commit, never changes the hooks path.
- `opskit/doctor.py`: read-only health check with four line endings: ok, FLAG, note, not checked.
- Skills: `land` (with `land_plan.py`), `review-gate` (with `blind_review.py`, a headless reviewer in a copy under `/tmp`), `shipped` (with `shipped.py`), `doctor`, `data-run`, and `adopt` for the kit itself.
- `adopt.py`: installs from an answers file; one guarded writer; refuses to write over a differing file without showing the diff and asking; `--upgrade` refreshes the kit's own files and reads the project's `PROJECT.md` and `boundaries.yaml` as they stand.
- `chat/PROJECT_INSTRUCTIONS.template.md`: the chat half.
- `optional/sealed-lane/`: locks, linked worktrees and a spend ledger, for projects with a sealed lane.
- `WHY.md`: each rule with the failure that created it, on an invented project.
