# Evals

Evals answer one question with numbers: is the team, with its checks, better than one
agent alone, and what is each part worth? They run golden tasks on small fixture apps that
live in this repository.

There are two kinds:

| | `mobile-harness eval gates` | `mobile-harness eval run` |
|---|---|---|
| What runs | the zero-token checks only | the real agent CLIs |
| Tokens | none | real tokens on your accounts |
| Question | do the checks catch known bad changes, and pass good ones? | does the team finish the task, at what cost? |
| Needs | the platform's tools (Flutter, Node, Gradle and the Android SDK) | the tools, plus the agent CLIs set up with `mobile-harness setup global` |

And for your own project, `mobile-harness metrics` shows what each finished task cost.

## The golden tasks

```
evals/
  fixtures/
    android-shopping/     Jetpack Compose, English and Arabic strings
    flutter-todo/         flutter create, gen-l10n with English and Arabic ARB files
    rn-notes/             the React Native 0.89 template, JSON translations in English and Arabic
  tasks/<id>/
    task.toml             the request, the user's answers, and how to judge the result
    hidden/               acceptance tests copied in after the team finished
    defects/*.patch       known bad changes the checks must catch
    solution.patch        a good change the checks must pass
```

| Task | Platform | Kind | What it tests |
|---|---|---|---|
| `android-shopping-remove-bought` | Android | feature, M | logic, ViewModel, Compose screen and two languages |
| `android-shopping-merge-bug` | Android | bugfix, S | a bug described by its symptom; the cause is one comparison |
| `flutter-todo-clear-done` | Flutter | feature, M | logic, widget, app bar and ARB translations |
| `flutter-todo-remaining-bug` | Flutter | bugfix, S | a wrong counter; the cause is one line |
| `rn-notes-search` | React Native | feature, M | a pure function, the screen and JSON translations |
| `rn-notes-sort-bug` | React Native | bugfix, S | a wrong order; the fix belongs in the function, not the screen |

Each fixture has a planted bug for its bugfix task, named in the fixture's README.
The agents never see the `hidden/` tests or the patches: they are copied in after the run.

### task.toml

```toml
fixture = "rn-notes"
platform = "react-native"
type = "feature"            # feature, bugfix, upgrade
size = "M"                  # S: one agent then checks; M: plan, code, checks, QA
title = "Search notes"
request = """The user's request, in their words."""
answers = "What the user says if the Planner asks questions."
prepare = [["npm", "ci", "--no-audit", "--no-fund"]]   # run once, before any agent
locales = ["en", "ar"]
timeout_min = 45

[[verify]]                  # every check must pass for the run to pass
about = "the hidden acceptance test passes"
run = ["npx", "jest", "--ci", "__tests__/eval_search.test.ts"]

[[verify]]
about = "no package was added"
file = "package.json"
unchanged = true            # or: contains, not_contains, matches (regex), exists, absent

[[defect]]
patch = "defects/type-error.patch"
expect = "TS2345"           # text that must be in a problem the checks report
about = "a number passed where text is expected"

[[defect]]
patch = "defects/missing-arabic.patch"
level = "flag"              # a warning shown in the review pack, not a failed check
expect = "Missing translations: notes.noMatch"
about = "new texts in English only"
```

`prepare` is the eval's own setup, like a developer running `npm ci` after a clone. The
agents and the checks still never install anything.

## Gate evals: `mobile-harness eval gates`

For each defect, a fresh copy of the fixture gets the patch as if an agent wrote it, and the
task's check step runs exactly as in a real task. A defect is caught when the checks fail
with a problem that says the expected text. A `flag` defect is caught when a finding says
it and the good change does not show the same finding (otherwise it would not tell them
apart). The good change must pass.

```bash
git clone https://github.com/Hamoda96/mobile-harness && cd mobile-harness
mobile-harness eval gates                      # every task
mobile-harness eval gates --task rn-notes-search --json
```

A case is skipped, not failed, when its checks cannot run on that computer (no Flutter,
no Android SDK, or no network to download Gradle plugins).

## Agent evals: `mobile-harness eval run`

Each run copies a fixture, sets it up as a person pressing Enter through
`mobile-harness setup project` would (skills, MCP servers, code map; `--setup minimal`
writes the settings only), commits that, and starts the golden task. The user's part is
scripted: the golden task's `answers` to questions, and the plan approved as written. When
the change is ready for review, or the task is blocked or out of time, the hidden checks
run and the task's numbers are read from its ledger.

```bash
mobile-harness eval run --variant team,solo,bare --repeat 3
mobile-harness eval run --task flutter-todo-clear-done --variant team,no-qa --yes
mobile-harness eval report                     # tables from evals/results/*.jsonl
```

It asks before starting, because it spends tokens. Results go to `evals/results/` as JSON
lines: one per run, with the outcome, the hidden checks, tokens in total and by provider
and role, agent runs, QA and check failures, question rounds and minutes.

### Variants: what each part is worth

| Variant | Turned off | One provider |
|---|---|---|
| `team` | nothing | no |
| `solo` | Planner, QA | yes |
| `bare` | Planner, QA, checks, skills, code map: the baseline | yes |
| `no-planner` | the Planner | no |
| `no-qa` | QA | no |
| `no-checks` | the zero-token checks | no |
| `no-skills` | the agent skills in prompts | no |
| `no-map` | the code map | no |

A variant sets `eval.off` in the copy's project settings. The core fixes it on the task
when the task starts, and the state machine allows exactly those shortcuts: a task can skip
its plan or QA, or its checks are recorded as `SKIPPED`, only when that part was turned off.
The review pack says so. Never set `eval.off` in a real project.

`--provider` picks the provider of the single-provider variants (default: your Lead's).

## Results

Gate evals, run on 2026-12-13 on Linux with Flutter 3.50.3 (stable, Dart 3.14.3) and Node 22 (TypeScript
6.0.3, ESLint 8.57.1, Prettier 2.8.8 and Jest 29.7.0, from the React Native 0.89 template):

| Task | Known bad changes caught | Good change passed |
|---|---|---|
| `flutter-todo-clear-done` | 5 of 5 | yes |
| `flutter-todo-remaining-bug` | 1 of 1 | yes |
| `rn-notes-search` | 5 of 5 | yes |
| `rn-notes-sort-bug` | 1 of 1 | yes |
| `android-shopping-*` | not run: that machine could not download the Android Gradle plugin | |

The bad changes: a type or analyzer error, a failing test, a new unused variable, a new
unformatted file, a new text without its Arabic translation, and a removed test assertion.

Writing these evals found and fixed two gaps: a test that lost one assertion and gained
another was only reported as "changed" (it now names the removed assertion), and an
Android build that could not download its Gradle plugin failed as if the code were wrong
(it is now an environment problem, unless the change edited the build).

Agent evals have not been run yet. Their numbers will be published here after the first
runs on a Mac with all three CLIs.

## Your own numbers: `mobile-harness metrics`

Every finished task (closed or cancelled) adds one line to `.mobile-harness/metrics.jsonl`,
kept after the task's files are deleted:

```
$ mobile-harness metrics --last 5
task | size | state | tokens | QA fails | check fails | sent back | minutes
003-search | M | closed | 182.4k | 1 | 0 | 0 | 41.2
...
5 tasks (5 closed): 610.0k tokens (median 120.3k a task; agy 300.1k, claude 210.2k, codex 99.7k).
QA failed 2 times, checks failed 3 times, the work was sent back after it was ready 1 times.
```

"Sent back" counts the times you asked for a change after the work was ready for review:
the number that says most about quality. `--json` gives every field.

The tokens column is the team's: every agent run the harness made. The Lead runs in your
own session, which the harness does not run, so it is counted apart. With Claude Code as
the Lead, the harness reads the token counts of this project's Claude Code sessions
(`~/.claude/projects/<project>/*.jsonl`, and the folders of your Claude profiles) for the
time the task was open, leaves out the team's own sessions, and saves the sum as
`lead_tokens`. It reads only the counts and times, never the conversation. The total line
then says what the Lead spent on top. Codex and Antigravity keep no such record, so a
Lead there is not counted.
