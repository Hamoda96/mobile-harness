# The task board

Every project has its own board: **Backlog**, **To do**, **In progress** and **Done**. Open
the project in the virtual office and choose **Board** at the top.

- **Add card** under a column adds one. Drag a card to move it, or open it to change its
  title, details, column and type.
- **Ask your Lead** in the box below the columns, by typing or by voice: "add a bug about the
  login crash", "move B3 to done", "bring my Zoho tasks". Adding a card does not start work.
- **Start** gives a card to the team. The card moves to In progress, then to Done when you
  close the task, or back to To do when you cancel it or roll it back.

## Importing from a tracker

**Import tasks** asks where from (Zoho Sprints, Linear, Jira, GitHub Issues, YouTrack or
another tracker), which project there, and what to bring. The Lead reads the tickets with the
tracker's MCP server and saves them on the board, so an import uses some of its tokens.

- Nothing changes in the tracker. Moving a card here does not move the ticket there.
- Import again to update: a ticket is matched by its key. A card moves only when its status
  in the tracker changed since the last import, so your own moves stay. Cards are never
  removed, and a card the team is working on is not moved.
- The board picks the column from the status. "Solved" and "Ready to retest" count as done,
  "Reopened" as to do, a review as in progress, and an unknown status as to do. The card
  shows the tracker's own status.

The Lead needs the tracker's server. Add it as in [Tickets](tickets.md); for Zoho Sprints:

```bash
mobile-harness connections import     # brings in the servers your CLIs already have
mobile-harness mcp add zoho-sprints   # in the project; use your server's name
```

In the office, a Claude Code Lead may call the tools of tracker servers without Claude
Code's own prompt. The guard still checks each call: reading is free, and every tool that
changes a ticket waits for your approval.

## Commands

The Lead uses these, and so can you:

```bash
mobile-harness board                                # the board; --column todo, --json
mobile-harness board add "Dark mode" --column backlog --type feature --notes -
mobile-harness board show B3
mobile-harness board move B3 B4 --to done
mobile-harness board edit B3 --title "Dark mode for charts"
mobile-harness board remove B3
mobile-harness board import - --from zoho-sprints   # tickets as JSON on stdin
mobile-harness task new "Dark mode" --card B3       # the card follows this task
```

The board is `.mobile-harness/board.json`: on this computer only, never in git, with secrets
masked. In a project you set up before the board existed, run `mobile-harness rules sync`
once so the Lead learns these commands.
