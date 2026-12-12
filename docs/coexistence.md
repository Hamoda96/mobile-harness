# Working next to other agent setups

Many apps already have some AI setup: rules for Cursor or Copilot, Claude Code hooks, or a
whole agent harness. `mobile-harness setup project` looks for them, tells you what it
found, and asks only when something would get in the team's way. Run
`mobile-harness coexist` at any time to see the list again.

## What is detected

| Found | What it means for the team |
|---|---|
| The older android-agent-harness kit (`.agents/VERSION` and its scripts) | See the next section |
| Rules from another harness in AGENTS.md, CLAUDE.md or GEMINI.md | They stay. The Lead's block says to follow the mobile-harness flow for tasks |
| Rules for Cursor, Copilot, Windsurf, Cline, Roo Code, Junie, Continue, Amazon Q, Kilo Code, Goose | Listed only: they do not reach Claude Code, Codex or Antigravity |
| `.claude/settings.json` hooks, `.mcp.json`, `.codex/config.toml`, `.gemini/settings.json`, `.agents/hooks.json` | Listed: they apply to the team's agents in this project too |

## The older android-agent-harness kit

Two things matter when the kit is installed in the same app:

1. **Its Antigravity hooks block agy.** The kit's hooks in `.agents/hooks.json` let agy
   edit files only inside the kit's own approved tasks. An agy Planner, Implementer or QA
   started by mobile-harness is not one of them, so its edits are refused.
2. **Its updates can remove our block.** When the kit created AGENTS.md or GEMINI.md
   itself, an update of the kit rewrites the whole file. Run `mobile-harness rules sync`
   after each kit update. `mobile-harness doctor` reminds you.

Setup asks what to do:

| Choice | What happens |
|---|---|
| Keep the kit and leave agy out (recommended) | Nothing of the kit changes. This project's `privacy.allowed_providers` drops agy, so Claude Code and Codex do the work. |
| Pause the kit's agy hooks | Each of the kit's hook groups gets `"enabled": false`. A copy of the file is kept in `.mobile-harness/backups/`, and git is told to ignore this local change, so it never shows up in `git status`, a commit or a snapshot. Offered only when the mobile-harness guard is installed in agy, so agy always has a guard. |
| Leave everything as it is | Nothing changes. `mobile-harness doctor` shows that agy is blocked here. |

Change your mind later:

```bash
mobile-harness coexist           # what is here, and whether the kit's hooks are paused
mobile-harness coexist pause     # pause the kit's agy hooks (your own terminal only)
mobile-harness coexist resume    # turn back on exactly the groups mobile-harness paused
```

`mobile-harness uninstall` resumes them too. Agents cannot run `pause` or `resume`: the
guard refuses, because it would switch off another tool's safety.

While the hooks are paused, a `git pull` that changes `.agents/hooks.json` stops with
"Your local changes would be overwritten". Run `mobile-harness coexist resume`, pull, then
`mobile-harness coexist pause` again.

With either harness, the kit's rules about code, architecture and Android still apply.
Its task workflow does not: the Lead and the team start, approve and close tasks only
through `mobile-harness`.

## Antigravity's terms

Antigravity's terms (section 6) allow calling the unmodified agy CLI headless, or as a
tool or subagent from another harness. They forbid using agy's credentials outside its
own runtime, using it as a raw model proxy, and sharing one subscription between people.
mobile-harness only starts the official `agy` program, with your own sign-in, on your
own machine.
