# Mobile Harness desktop

The Python wheel and Tauri 2 shell share a React, TypeScript and Tailwind
interface. See the [office guide](../docs/ui.md) for setup.

From this directory, use Node 22.12+ and npm.

```sh
npm ci
npm run typecheck
npm test
npm run build
```

Vite replaces `../src/mobile_harness/ui/static/`. Include generated assets and
notices with frontend changes so Python installs work offline. Run
`uv build --wheel` from the repository root to package them. To preview the
checkout on macOS or Linux use `PYTHONPATH=src python3 -m mobile_harness ui`
from the root.

For native development install Rust stable and the
[Tauri platform prerequisites](https://v2.tauri.app/start/prerequisites/).
Install the current CLI on PATH, then run these commands from this directory.

```sh
npm run tauri dev
cd src-tauri
cargo check --locked
cargo test --locked
```

Use `npm run tauri build` from `desktop/` for installers in
`src-tauri/target/release/bundle/`. The release workflow builds on macOS,
Windows and Linux for `v*` tags. Manual runs upload artifacts only. The tag job
attaches installers to the matching release or creates a draft. Signing and
notarization credentials are not configured.

The webview loads packaged assets and requests the bearer token through the
main window's IPC command. A private stdin pipe ties server lifetime to desktop.
The frontend uses streaming fetch so SSE and evidence requests carry the same
Authorization header as other API calls.
