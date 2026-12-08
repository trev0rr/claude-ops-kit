# A starting CI workflow

`github-actions.yml`, beside this page, is a workflow for GitHub Actions that gives a project what `AGENTS.md` section 18 asks of CI. The installer copies this folder into a project as `docs/opskit/ci/`. It never writes the workflow under `.github/` itself, because the two steps that matter most are yours to write: how your project is set up, and the commands that lint and test it.

**It has not been run against a live code host as part of the kit.** It was parsed once by hand when it was written, and its logic has been read. No test in the kit parses or runs it. Treat its first run as the test.

## What it does

| Job | Runs | What it is for |
|---|---|---|
| `changes` | Always | Sorts the change into docs-only or code, inside the workflow. |
| `kit checks` | Always | `python3 opskit/gen_boundaries.py --check`: the generated checks still match `boundaries.yaml`. |
| `lint` | Code changes | Your `lint_command`, on the whole tree. |
| `test suite` | Code changes | Your `test_command`: the full suite. |
| `ci` | Always, last | The one required check. Passes only when every job before it succeeded or was skipped on purpose. |

Why the last job exists: a branch rule waits forever on a check that never appears, and that looks exactly like a slow run. So the required check is a job that always runs and always reports, and the slow jobs are free to skip.

Why CI repeats what the pre-commit checks ran: a commit made with `--no-verify`, or from a clone where the checks were never wired, meets them here for the first time.

## Using it

1. Copy `github-actions.yml` to `.github/workflows/ci.yml` on a branch.
2. Make each line marked `EDIT` yours. There are eight such lines, in six places:
   - the workflow's `name`, which must equal `ci_workflow` in `PROJECT.md`;
   - the default branch under `push`;
   - the docs pattern, kept in step with `docs_only_globs`;
   - the setup and the command in `lint`;
   - the setup and the command in `tests`;
   - the last job's `name`, which must equal `ci_check_name`.
3. Open the PR. `.github/**` is a trust path, so this PR lands alone and the owner reads the diff.
4. Read the first run. Then open a second, docs-only PR and confirm that `lint` and `test suite` are skipped and `ci` still reports green.
5. Only then make `ci` the required check in the ruleset on the default branch, and run `python3 opskit/doctor.py`: its "branch protection" line should read `ok`.

The two `EDIT` commands exit 1 until they are replaced, so a copy nobody finished goes red on any code change. A docs-only change skips both jobs and would still go green, which is why step 4 reads a code run first.

A cancelled run reports the last job as red, on purpose. The other choice, skipping the last job when a run is cancelled, would let the code host count a skipped required check as passed.

## Not covered

- Other code hosts. The shape carries over (a sorting job, the real jobs, one last job that always reports); the syntax does not.
- A test suite split across several jobs. Add each one to the last job's `needs` list, or the required check will pass without it.
- Caching and the setup of any one language.
