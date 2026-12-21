# Virtual office

Open the office from a trusted Git checkout with Python 3.11 or later. The Python
package includes the browser app. Browser users need neither Node nor Rust.

```sh
pipx install git+https://github.com/Hamoda96/mobile-harness
harness setup global
harness ui
```

Use a package version that includes the UI. For an unreleased checkout, run
`uv tool install .` from its root in place of the first command. Run setup once
to choose your installed CLIs and install Guard hooks. Sign in through Claude
Code, Codex or Antigravity. Trust the hook in Codex with `/hooks` if prompted.

The office runs on your computer without a hosted control server or separate API
key. Lead messages and resumed pipelines use your CLI subscriptions. Those CLIs
and enabled services can send project context to their respective providers.

## Browser and desktop

- `harness ui` opens the default browser on a fresh loopback port. The `mh`
  and `mobile-harness` aliases work too.
- `harness ui --no-browser` prints the private link. Use `--port 8123` for a
  fixed port. Stop the server with Ctrl+C.
- Install the macOS DMG, Windows MSI or EXE, or Linux AppImage or DEB from a
  [desktop release](https://github.com/Hamoda96/mobile-harness/releases).
  The desktop app retries automatically while you install the CLI. It adds
  a native folder picker and notifications for the open project.
- `mobile-harness ui --serve --port 0` is the private desktop handshake. Its
  first stdout line contains the server URL and token. Keep this output private.

## Work in a project

1. The current Git repository is added automatically. Use **Add project** for
   another root. Setup detects platforms and lets you choose a non-production
   backend, allowed providers, architecture, GitHub identity and connections.
   Finishing setup scans the project and syncs Lead instructions. Forgetting a
   project removes only its registry entry.
2. **Connections** switches profiles, the Lead, Git author and paired GitHub
   MCP, or individual MCP services. Follow the sign-in instructions for each CLI.
   Add public HTTPS endpoints in the office. For secrets, private URLs, imports or
   local commands use `harness connect` in your own terminal. New profile
   directories need hooks installed with `mobile-harness rules sync --hooks`.
3. Send the Lead a request. Enter sends and Shift+Enter inserts a newline. The
   language icon reverses the layout. Messages and plans detect text direction
   independently. Select a desk to filter activity and spend. Collapse the floor
   or drag its lower corner to resize it.
4. Answer questions, revise or approve plans, and inspect what Guard stopped.
   **Allow once** grants a single matching retry. The agent must retry the
   operation. Decisions use the Python core directly. Starting or resuming work
   can trigger billable agent runs.
5. Review checks, acceptance criteria, findings and screenshots. Record who
   tested the change. Clear the commit message to close without committing.
   Project commit and push permissions still apply. **Push** sends existing
   commits only. Rollback uses the core's conflict protection.
6. The inspector shows live logs, the current diff, usage history and doctor
   results. Spend shows billable tokens and reported costs. A dash means a cost
   was not reported. Diff previews omit configured secret files and truncate
   at 500,000 characters.

## Task board

**Board**, next to the project's name, shows its tasks in four columns. See
[the task board](board.md) for importing tickets and starting a card with the team.

## Voice input (optional)

Click the **microphone** button in the Lead chat composer to dictate requests in
Arabic, English, or both mixed together. Voice transcription is decoupled from
your Lead provider (so dictated text works with Claude, Codex, or Antigravity).

The office tries engines in this order:

1. **Gemini Flash API (recommended, ~1s, free tier)**:
   Create a free API key at <https://aistudio.google.com/apikey>, then either
   click the **Voice settings** icon next to the mic button in the office (stored
   encrypted in macOS Keychain / Windows Credential Manager / Linux Keyring —
   never in project files) or export `GEMINI_API_KEY` in your shell.
2. **OpenAI Audio API (optional fallback)**:
   Save an `OPENAI_API_KEY` in Voice settings or export it in your shell.
3. **100% offline local Whisper (optional, no API key)**:
   Install `whisper-cpp` (for example `brew install whisper-cpp`) and place a
   `ggml-*.bin` model (such as `ggml-large-v3-turbo-q5_0.bin`) inside
   `~/.mobile-harness/models/`.
4. **Browser Web Speech API**:
   Used automatically in Chrome/Safari when none of the engines above is configured.

## Local data and access

The registry lives in `~/.mobile-harness/projects.json`. Chat and per-profile
session IDs live in `.mobile-harness/ui-chat.json`, excluded via Git's local
exclude file. Tasks, metrics and approvals are shared with the CLI. Chat
history is local plaintext. Avoid entering credentials or sharing screenshots
containing private data.

Each launch creates a fresh bearer token kept out of agent environments. The
browser reads it from the URL fragment, clears the fragment and keeps it in tab
session storage. Desktop receives it over local IPC. API requests including
the event stream use an Authorization header. The server checks Host and Origin
and binds only to 127.0.0.1. Never forward this port or share a launch link.
Restart and open a fresh link if access fails. Guard cannot isolate the office
from arbitrary programs running as your OS user.

Closing a browser tab leaves its CLI server running. Quitting desktop or stopping
the server ends active Lead processes and runners started by office actions.
Independently launched runners remain under CLI control.

See [desktop development](../desktop/README.md) for build and verification commands.
