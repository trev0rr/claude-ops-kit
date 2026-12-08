# {{project_name}}

<!-- Q project_description: In one or two sentences, what is this project and who uses it? -->
{{project_description}}

This file holds everything about this project that differs from the next one. `AGENTS.md` holds the rules that do not differ. Where the two disagree, this file wins, and the disagreement is a bug to fix in one of them.

## Facts

Scripts read this block (`opskit/project.py`). One `key: value` per line. A list is comma-separated. `none` means not set.

```yaml
# Q project_name: What is this project called?
project_name: {{project_name}}
# Q owner: Who is the owner, the one person who approves merges, spend and releases?
owner: {{owner}}
# Q default_branch [optional]: Which branch does every PR merge into? (default: main)
default_branch: {{default_branch}}
# Q orchestrator_model: Which model runs a session that plans the work and directs builders?
orchestrator_model: {{orchestrator_model}}
# Q builder_model: Which model do builders run on unless a prompt names another?
builder_model: {{builder_model}}
# Q reviewer_model: Which model does the blind reviewer run on?
reviewer_model: {{reviewer_model}}
# Q session_effort: What effort does a session run at unless the prompt's heading line says otherwise?
session_effort: {{session_effort}}
# Q test_command: What one command runs the whole test suite, the way CI runs it?
test_command: {{test_command}}
# Q targeted_test_command [optional]: What command runs only the test files named after it? The pre-commit checks add the files.
targeted_test_command: {{targeted_test_command}}
# Q test_file_pattern [optional]: Where does the test file for a source file live? Write {stem} for the file name without its ending, {dir} for its folder.
test_file_pattern: {{test_file_pattern}}
# Q hook_test_timeout_s [optional]: How many seconds may the lint command, and then the pre-commit tests, each run before the commit goes ahead and CI decides? (default: 60)
hook_test_timeout_s: {{hook_test_timeout_s}}
# Q lint_command [optional]: What one command checks style, formatting and types, and exits non-zero when it finds something? The shell runs it before every commit and CI runs it too, so it may join several tools with `&&`.
lint_command: {{lint_command}}
# Q test_budget [optional]: How many test functions may one PR add, net, before its body must say why? (default: 10)
test_budget: {{test_budget}}
# Q test_name_pattern [optional]: Which regular expression matches the start of a line that begins one test function? Leave it unset for Python, JavaScript, TypeScript, Ruby, Go, Rust, Java, Kotlin, PHP and C#. In any other language set it, or every count reads zero.
test_name_pattern: {{test_name_pattern}}
# Q ci_check_name: What is the exact name of the one CI check a PR must pass to merge?
ci_check_name: {{ci_check_name}}
# Q ci_workflow [optional]: What is the name of the CI workflow that holds that check and runs on every push to the default branch?
ci_workflow: {{ci_workflow}}
# Q docs_only_globs [list, optional]: Which paths are docs, so that a change to only those needs no tests and no release? (default: docs/**, **/*.md)
docs_only_globs: {{docs_only_globs}}
# Q stale_after_merges [optional]: How many merges behind the default branch may a green PR be before it gets one refresh? (default: 20)
stale_after_merges: {{stale_after_merges}}
# Q waiting_pr_days [optional]: After how many days does an open PR show under "Waiting on you"? (default: 3)
waiting_pr_days: {{waiting_pr_days}}
# Q merge_deploys [yesno]: Does a merge to the default branch deploy by itself?
merge_deploys: {{merge_deploys}}
# Q live_sha_command [optional]: What read-only command prints the commit that is live in production? No pipes; wrap them in a script.
live_sha_command: {{live_sha_command}}
# Q release_file [optional]: Which file holds the version and the release entries?
release_file: {{release_file}}
# Q switch_registry [optional]: Which file lists every feature switch?
switch_registry: {{switch_registry}}
# Q has_data_step [yesno]: Does anything this project ships need data built or synced to production before users see it?
has_data_step: {{has_data_step}}
# Q sealed_lane [yesno]: Does this project have secrets or data stores that only one checkout may hold?
sealed_lane: {{sealed_lane}}
# Q sealed_lane_path [optional]: Where is the sealed lane's clone on disk?
sealed_lane_path: {{sealed_lane_path}}
# Q secrets_file [optional]: Which untracked file holds secrets locally? (default: .env)
secrets_file: {{secrets_file}}
# Q sealed_key_name [optional]: Which variable in the secrets file exists only in the sealed lane? The name only, never its value.
sealed_key_name: {{sealed_key_name}}
# Q sealed_stores [list, optional]: Which folders hold sealed data? The first one also holds the run folders and the locks.
sealed_stores: {{sealed_stores}}
# Q lock_areas [list, optional]: Which output areas can sealed runs write side by side, one run per area?
lock_areas: {{lock_areas}}
# Q secret_names [list, optional]: Which variable names hold secrets? Names only. The secret scan blocks a value assigned to one.
secret_names: {{secret_names}}
# Q internal_words [list, optional]: Which words must never appear in text written for stakeholders?
internal_words: {{internal_words}}
# Q worktree_include [list, optional]: Which untracked files does a new code worktree get a copy of?
worktree_include: {{worktree_include}}
# Q code_rules_file [optional]: Which file holds this project's code rules, each tagged with its impact?
code_rules_file: {{code_rules_file}}
```

## People

<!-- Q stakeholders [bullets]: Who are the stakeholders, and what does each one need from this project? -->
{{owner}} is the owner: every approval, every spend decision and every release is theirs.

{{stakeholders}}

## Models and effort

A session's model and effort are set on the heading line of its prompt. A subagent inherits the session's effort; only its model can be set, so a prompt that uses builders names each builder's model in its body. Unless a prompt says otherwise: sessions that plan and direct run on `{{orchestrator_model}}` at `{{session_effort}}` effort, builders on `{{builder_model}}`, and the blind reviewer on `{{reviewer_model}}`.

## Release

Does a merge deploy by itself: **{{merge_deploys}}**. A merged PR is not live until a release carries it.

<!-- Q release_steps [steps]: What are the exact steps to deploy and release, in order, and who does each? -->
Steps to release, in order:

{{release_steps}}

<!-- Q prod_checks [steps]: Which read-only commands prove production is healthy after a release, and what does each print when it is? -->
Checks after a release (read-only; each must print what is written beside it):

{{prod_checks}}

<!-- Q rollback [optional]: How is a bad release rolled back, and who does it? -->
Rollback: {{rollback}}

<!-- Q version_rule [optional]: When is a release a patch, a minor or a major? -->
Version rule: {{version_rule}}

## Data step

<!-- Q data_steps [steps, optional]: If shipping can need data built or synced, what are the commands, where does each run, and what does a dry run print? -->
Has a data step: **{{has_data_step}}**. When it is `no`, the stage "Data synced" is skipped in every status report.

{{data_steps}}

## Sealed lane

<!-- Q sealed_what [optional]: What is sealed, and what would it cost if a copy got out? -->
Has a sealed lane: **{{sealed_lane}}**. When it is `yes`, its clone is at `{{sealed_lane_path}}`, and sealed work runs only there, through `/data-run`.

What is sealed, and what a copy in the wrong place would cost: {{sealed_what}}

## Paid APIs

<!-- Q paid_apis [bullets]: Which paid APIs can this project call, and what is the default cap for one run of each? -->
Anything here is spend: it runs only through `/data-run`, under a cap the owner gave in that session.

{{paid_apis}}

## Commands agents never run

<!-- Q deny_commands [bullets, optional]: Which commands read secrets or change production? Write each as a permission pattern; adopt.py adds them to the denies in .claude/settings.json. -->
Each of these is denied in `.claude/settings.json`. An agent prints the command for the owner instead of looking for another route.

{{deny_commands}}

## Checks

<!-- Q ui_checks [bullets, optional]: What must a change to a page be measured against before review? -->
Before a UI change goes to review, the author measures:

{{ui_checks}}

<!-- Q item_checks [bullets, optional]: Which checks must every item of a data run pass before it is published? -->
Every item of a data run passes these before it is published:

{{item_checks}}

## Code rules

The rules about code that hold in every project are in `AGENTS.md` section 14. This project's own (naming, layout, the habits of its framework) are in `{{code_rules_file}}`, and where the two disagree this project's file wins. Each rule there carries its own impact tag. An agent that sees a rule of the highest impact broken names the rule; it fixes it only in code it is already editing, and otherwise lists it in the PR under "Noticed, not fixed". Why: a fix nobody asked for makes the diff longer to review, and a broken rule that is only noticed and never written down is found again by the next lane.

Style, formatting and types are checked by `{{lint_command}}`, before every commit and in CI. When that reads `none`, nothing checks them.

## Boundaries

<!-- Q boundaries [tiers]: Which files are frozen, which does the owner apply by hand, which are trust files, which need the protected-file protocol, and why each? -->
<!-- boundaries:begin (generated from boundaries.yaml by opskit/gen_boundaries.py; edit that file, then run the generator) -->
<!-- boundaries:end -->
