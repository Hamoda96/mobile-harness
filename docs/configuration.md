# Configuration

Settings live in two TOML files. Project settings override global ones, key by key.

| File | Scope | Written by |
|---|---|---|
| `~/.mobile-harness/config.toml` | Every project on this machine | `mobile-harness setup global` |
| `.mobile-harness/project.toml` | One project | `mobile-harness setup project` |

Change a value without editing files:

```bash
mobile-harness config show                       # the effective settings
mobile-harness config get budget.M
mobile-harness config set budget.M 600000 --scope project
mobile-harness config set git.allow_commit true  # global by default
```

Invalid values are refused with the reason. When an agent asks to change a setting, the
guard asks you first.

## Global settings

```toml
[lead]
provider = "claude"     # who you talk to: claude | codex | agy
name = "Lead"           # how it introduces itself
language = "en"         # the language of its replies, in your words

[roles.planner]
providers = ["claude", "codex", "agy"]   # tried in this order
[roles.implementer]
providers = ["agy", "claude", "codex"]
[roles.qa]
providers = ["codex", "claude", "agy"]   # a different vendor than the implementer is tried first

# models.<provider>.<role>.<size>; empty means the CLI's default model.
# "We pick" in setup fills these for Claude; Codex and agy keep their own default.
[models.claude.planner]
S = "sonnet"
M = "opus"
L = "opus"

[allowed_models]        # the models the Lead may pick for one task, with a reason
claude = ["haiku", "sonnet", "opus"]
codex = ["gpt-6.2-sol", "gpt-6.1-terra"]   # see `mobile-harness models` for each CLI's list
agy = []                # empty: the Lead keeps the defaults

[router]
step_up = true          # after a failed fix or QA: a stronger allowed model, or more effort
[router.ladder]         # weakest first; Claude Code's is haiku, sonnet, opus, fable
codex = []              # empty: Codex steps up in effort only

[budget]                # tokens per task (input + output + cache writes)
S = 60000
M = 400000
L = 1200000

[limits]
question_rounds = 3     # rounds of Planner questions before it must assume
build_fix_attempts = 3  # fixes after failed checks
qa_rounds = 2           # fixes after a failed review
agent_timeout_min = 30  # one agent turn
build_timeout_min = 20  # one build check

[device]
tester = "user"         # who tries a finished change on a device: user | agent | both
                        # | checks_only (see device-testing.md)
smoke_launch = false    # install, open the app and look for a crash after the checks
                        # (Android: your device or emulator; iOS: the checks' simulator)
smoke_seconds = 8       # how long the app runs in the smoke launch
crash_capture = false   # read the app's crashes while you test (Android: the device;
                        # iOS: crash reports of the simulators on this Mac)
serial = ""             # Android: which device, when more than one is connected
session_minutes = 30    # how long an agent's device test may use the device (1 to 120)

[git]
allow_commit = false    # may a finished task be committed when you ask?
allow_push = false      # may it be pushed when you ask?
account = ""            # set per project: the GitHub account it uses (see accounts.md)

[connections.zoho]      # your own MCP servers (see connections.md)
transport = "http"      # http (remote) or stdio (local)
url = "secret:zoho/url" # secret:<name> lives in your credential store; env:<VAR> also works

[accounts.work]         # your GitHub accounts; no tokens, gh keeps them
login = "me-at-acme"    # the GitHub user
name = "My Name"        # the name on commits
email = "me@acme.example"
host = "github.com"
ssh_key = ""            # the private key for SSH remotes, if any

[debug]
enabled = true          # a local log, secrets removed
retention_days = 14

[privacy]
allowed_providers = ["claude", "codex", "agy"]
```

## Project settings

```toml
[project]
platforms = ["android"]   # detected by setup; empty means detect each time
variant = "debug"         # the build variant checks use, for example "stagingDebug"
app_module = ""           # the app module to install, when there is more than one (":app")
backend_env = "staging"   # agents never point the app at production

[paths]
secrets = ["**/local.properties", "**/google-services.json", "**/.env", "..."]
protected = ["**/build.gradle.kts", "gradle/libs.versions.toml", "..."]  # edits ask you
generated = ["**/build/**", "**/generated/**", "..."]                     # never edited

[architecture]            # what new code follows, per platform; see architecture-profiles.md
android = "mvvm-udf"      # a profile id, or "existing" for the project's own pattern

[locales]
supported = ["en", "ar"]  # new strings must exist in each

[ios]                     # see platforms/ios.md
scheme = ""               # the scheme checks build and test; "" = the app's scheme
simulator = ""            # a simulator name or UDID; "" = an iPhone on the newest iOS

[checks]                  # remove a value to skip that check
definition_of_done = ["compile", "lint", "impacted_tests", "style", "screenshots", "detectors"]

[privacy]
allowed_providers = ["claude"]   # only these vendors may see this project's code

[git]
account = "work"          # set by `mobile-harness account use work`

[tickets]                 # see tickets.md
tool = "jira"             # linear, jira, zoho-sprints, github, youtrack, other; "" = none
server = "atlassian"      # the MCP server the Lead reads them with ("" = gh, or you paste)
key = "SR"                # the ticket key prefix
language = "mixed"        # english, mixed (title in English), native, custom
native = "Arabic"         # the other language, for mixed and native
custom = ""               # your own rule, for custom
style = ""                # how your team writes tickets, saved with your OK

[map]                     # see code-map.md
enabled = false           # the code map: Graphify, on this computer, code only, no AI

[eval]                    # only for eval runs; see evals.md. Never set it in a real project
off = []                  # parts a task runs without: planner, qa, checks, skills, code_map
```

Any global key can also be set per project, for example `[budget]` or `[git]`.

## Environment variables

| Variable | Meaning |
|---|---|
| `MOBILE_HARNESS_HOME` | Use another folder instead of `~/.mobile-harness` |
| `MOBILE_HARNESS_ROLE` | Set by mobile-harness for team agents; tells the guard who is acting |
| `MOBILE_HARNESS_TASK` | Set by mobile-harness for team agents; the task id |
