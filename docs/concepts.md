# Concepts

This page explains the ideas behind mobile-harness in the order you meet them.

## The Lead and the team

You talk to one agent, the **Lead**, in the CLI you already use: Claude Code, Codex or
Antigravity. The Lead does not write the app's code. It starts tasks, shows you questions
and plans, runs the team and reports back.

The **team** has three roles. Each role has an ordered list of providers, and each
provider can have a model per role and task size.

| Role | What it does | Can edit files? |
|---|---|---|
| Planner | Reads the code, asks questions, writes the plan and its acceptance criteria | No |
| Implementer | Changes the code to follow the approved plan | Yes |
| QA | Reviews the change against the plan, blind to your chat | No |

When you ask for a [device test](device-testing.md), QA's providers and models also run
the **tester**: it tries the finished change on a device and saves screenshots as proof.
It edits no file either.

Read-only roles are read-only because the CLI itself is started in a read-only mode, not
because a prompt asks them nicely.

## Tasks

Every request that changes code becomes a **task**. A project has at most one active
task at a time. A task has a **type** and a **size**:

| Type | Meaning |
|---|---|
| `feature` | New behaviour |
| `bugfix` | A fix; the Planner looks for the root cause |
| `upgrade` | A dependency, SDK or tool upgrade; always at least size M |
| `review` | Review a diff or a pull request; no code changes |
| `question` | Answered by the Lead directly; no task is kept |

| Size | Flow |
|---|---|
| S | Implementer, then the zero-token gates, then the review report |
| M, L | Planner (questions and plan), your approval, Implementer, gates, QA, review report |

A small task grows to M on its own when a change hits a risk, for example a new
permission, a database change or a dependency, or when it touches more than six files.
The task then needs QA before review.

The size you or the Lead give a task is a guess, so the harness checks it against what
the change really did. Two rules hold in every efficiency mode:

- A medium or large task always stops with a plan for you to approve.
- A risk always gets QA. In `fast` mode the zero-token gates may stand in for QA on a
  small or medium task, but only while no risk was found.

## States

The core enforces every move between states. An agent cannot skip a step.

```mermaid
stateDiagram-v2
    [*] --> created
    created --> planning: size M or L
    created --> implementing: size S
    created --> qa: review task
    planning --> awaiting_answers: questions
    awaiting_answers --> planning: your answers
    planning --> plan_ready
    plan_ready --> approved: you approve
    plan_ready --> planning: you ask for changes
    approved --> implementing
    implementing --> checking
    checking --> implementing: checks failed (max 3 fixes)
    checking --> qa: checks passed (M, L)
    checking --> review_ready: checks passed (S)
    qa --> qa_failed: FAIL
    qa_failed --> implementing: fix (max 2 rounds)
    qa --> review_ready: PASS or CONCERNS
    review_ready --> device_test: you ask an agent to try it
    device_test --> review_ready: the result, whatever it is
    review_ready --> change_requested: you want a change
    change_requested --> implementing
    review_ready --> closed: you close it
    closed --> [*]
```

Any working state can move to **blocked** when the team needs you: a limit was reached,
no provider could run, the budget ran out, or files changed outside the team. You decide
what happens next: try again, change the plan, waive a finding, roll back or cancel.

### Your own edits during a task

You can keep working while the team works. Before each step that builds on the files
(implement, check, review), the harness compares the working tree with the team's last
snapshot. If something else changed, the team stops and the Lead asks you:

- **Keep them in the task** (`mobile-harness task include-edits`). The checks and QA cover
  your edits too, a commit includes them, and a rollback never undoes them. Edits made
  before the Implementer's first change simply become the starting point.
- **Undo them**, then `mobile-harness task retry`.

Edits made after the review show up in the review pack. Keeping them runs the checks and
QA again, and asks you to test once more.

## Snapshots and receipts

The harness never commits while agents work. Instead it takes a **snapshot**: the hash of
your working tree, written with a temporary git index. Your branch, your index and your
stash are never touched.

Every check and every review produces a **receipt** bound to the snapshot it saw. If a
single file changes after a check, that receipt no longer counts and the check runs again.
An agent saying "all tests pass" counts for nothing; only receipts do.

## Gates

**Zero-token gates** run outside any model, so they cost no tokens:

- the build checks of the platform (on Android: compile, lint and impacted unit tests),
- the **detectors**, which read the diff: test tampering, store impact, data migrations,
  the stack lock (a second library for the same job), secrets, hardcoded UI text, design
  system colours, right-to-left layout, and missing translations,
- the **architecture gate**: a new import that crosses a layer the wrong way, such as a
  ViewModel that calls Retrofit or a domain file that imports SwiftUI. It is critical when
  you picked an architecture profile and a warning otherwise. See
  [Architecture profiles](architecture-profiles.md#the-architecture-gate).

A **critical** finding fails the gate. The Implementer gets the problems and fixes them,
up to three times. You can also **waive** a finding, with a reason that is kept.

## QA

QA reads the plan's acceptance criteria, the gate results and the diff. It does not see
your conversation, so it judges the change on its own. Its verdict is one of:

| Verdict | Meaning |
|---|---|
| PASS | Every criterion has evidence |
| CONCERNS | Acceptable, with notes you should read |
| FAIL | Something is wrong; it goes back to the Implementer, up to two rounds |
| WAIVED | You accepted a failed review, with a reason |

If QA says PASS but lists a critical or major finding without a file and steps to
reproduce, the verdict is lowered to CONCERNS so that you read it. QA runs on a different
vendor than the Implementer whenever one is allowed. When it cannot, the report says so.

## The review pack

When a task is ready, `mobile-harness task report` prints the **review pack**: what you
asked, what changed, each acceptance criterion with its evidence (✓ verified,
⚠ unverified, ✗ failed), findings, waivers, tokens spent, and what to test on your
device. You test the change, or ask an agent to try it on a device and show you
screenshots, then decide: close, commit, push, ask for a change, or roll back.

## Scenarios and problems

When a task ends, closed or cancelled, the harness writes down what happened, for no
tokens, from what the task already kept:

- **The scenario** (`.mobile-harness/scenarios/<task>.md`): what you asked, the
  questions and your answers, the plan you approved, every agent run with its CLI, model,
  result and tokens, each check and review, the problems, a timeline, and one outcome
  line: *done first time*, *done after rework* (with what came back), or *stopped* (with
  why). `mobile-harness scenarios` lists them; `mobile-harness scenarios <task>` shows one,
  the open task included.
- **The problems** (`.mobile-harness/problems.jsonl`, summed up in `PROBLEMS.md`): one
  line per failed check, failed review, change you asked for after review, plan change,
  stop, failed agent run, waiver or same-vendor review, each with the role, CLI and model
  involved and where the fix belongs (`agent`, `intent`, `plan`, `provider`,
  `environment`, `harness`, `process`, `accepted`). `mobile-harness problems` shows the
  totals and the latest ones.

Both stay after a push deletes the task folder, and secrets are masked in both. They are
how you judge whether the team did what you wanted, and where the harness needs work.

### Lessons

A problem that comes back is a missing rule. When a task closes, the harness reads the
last 20 finished tasks for the same problem in two of them or more: a gate that failed
for the same reason (`[secrets]`, `[i18n]`, `[rtl]`, `[architecture]`, `[test]`...),
plans that missed acceptance criteria, reviews that failed, or changes you asked for
after review. Then the Lead suggests the one rule that prevents it, for example "Put
every user-facing text in the string resources, in every supported language."

Nothing is saved by itself. If you agree, `mobile-harness lessons add <key>` adds the
rule to the project rules that every agent reads, with how many tasks it came from, the
date and a review date 90 days later. `mobile-harness lessons` lists the suggestions,
and for each saved lesson the tasks since it was added and whether its problem came back.
When a review date passes, the Lead asks whether the rule is still true: `mobile-harness
lessons keep <key>` keeps it for 90 more days, or you delete its line. A rule that is no
longer true costs tokens on every run and misleads the team.

Problems that a rule cannot fix (a CLI that keeps failing, a build environment, a review
by the author's own vendor) are shown as advice, never saved as rules.

## Budgets, limits and fallback

- Each task has a **token budget** by size. When it runs out the task stops and asks you.
- **Limits** cap question rounds (3), fix attempts after failed checks (3) and QA rounds (2).
- When a provider hits a usage limit, a rate limit, an outage or a sign-in problem, the
  role moves to the next provider you allowed. The failing provider rests until its reset
  time. Other errors stop the task instead of being hidden.
- Antigravity reports its quota (`agy usage --json`, agy 1.5.22 and later), so the harness
  checks it before each agy run. When the model's group is used up, the role moves on
  without spending a turn, and agy rests until the window resets. A rate-limit error while
  quota is left counts as a short rate limit, not a used-up quota. `mobile-harness doctor`
  shows the quota. Claude Code and Codex report limits only through their errors.

## Models

Each role has a default model per provider and task size (`models.*` in the config). In
`mobile-harness setup global` you choose "we pick" (recommended defaults) or pick them
yourself from what each CLI offers:

- **Claude Code**: its aliases `haiku`, `sonnet`, `opus` and `fable`, which always point to
  the current version.
- **Codex**: its catalog, from `codex debug models`.
- **Antigravity**: `agy models`.

You also choose an **allowed list** per provider. For one task, the Lead may switch a
role to another model from that list when the task needs it, with a one-line reason:
`mobile-harness task model implementer opus --reason "a race condition across modules"`.
The reason is saved with the task and shown in the review pack. A model outside the list
needs you: the Lead adds `--user-choice` and the guard asks you to confirm. The rule that
QA comes from another vendor than the author still applies.

**Stepping up.** Rework costs the most tokens, so the harness does not keep retrying
with the same setup. When a fix fails the checks again, or QA fails the change, the
Implementer moves one step up for the next try: to the next stronger model on the
provider's ladder that your allowed list has (for Claude Code: haiku, sonnet, opus,
fable), or, when there is none, to more effort (low, medium, high). The first fix after
failed checks keeps the model, since most of those are small. A model you chose for the
task is kept. Each step is saved with its reason and shown in the review pack and the
scenario. Codex and Antigravity rename their models often, so they only step up in effort
until you give them a ladder (`router.ladder.codex = ["weakest", "...", "strongest"]`).
Turn it off with `router.step_up = false`.

`mobile-harness models` shows the defaults, the allowed lists and the step-up ladder;
`mobile-harness models refresh` asks each CLI again and shows new models that are not allowed yet.

## Approvals

Some actions are yours alone: pushing, committing, rolling back, waiving, raising a
budget, changing settings, and anything that leaves your machine (store uploads, deploys,
sending messages). The guard asks you first. In Claude Code you answer the usual
permission prompt. For Codex and Antigravity the action is blocked with an approval id,
and you run `mobile-harness approve <id>` in your own terminal. Each approval works once.

## Lessons become rules

When you correct the team, the Lead proposes one short rule. If you agree, it is saved in
`.mobile-harness/rules.md`, and every agent reads it in every later task.
