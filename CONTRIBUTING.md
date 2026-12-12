# Contributing to mobile-harness

Thanks for helping make AI agents safe and useful for mobile teams.

## Ground rules

- **Standard library only** at runtime. New runtime dependencies need a very good reason.
- **Python 3.11+**, and it must work on macOS, Linux and Windows.
- **Every behavior has a test.** Run `python -m unittest discover -s tests -t . -v` before you open a pull request.
- **No telemetry.** Ever.
- **Small, focused pull requests.** One topic per pull request.

## Development setup

```bash
git clone https://github.com/Hamoda96/mobile-harness.git
cd mobile-harness
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -e .
python -m unittest discover -s tests -t . -v
```

Optional linting:

```bash
pip install ruff
ruff check src tests
```

## Adding a platform rule or detector

Detectors live in `src/mobile_harness/detectors/`. Each one takes a parsed diff and
returns findings with a severity (`CRITICAL`, `WARNING`, `INFO`), a stable code, a file,
a line when known, and a one-line hint. Please add:

1. a failing test with a tiny diff fixture,
2. the detector change,
3. a line in `CHANGELOG.md`.

## Adding a skill or MCP server to the catalog

The catalog (`src/mobile_harness/catalog/catalog.toml`) is an allowlist. To propose an entry:

- it must come from an official vendor or a well-known author,
- it must use a permissive license (MIT, Apache-2.0, BSD, ISC),
- pin it to an exact commit or version, and note its telemetry opt-out if it has telemetry.

## Commit messages

Use the imperative mood ("Add Room migration detector"). Reference issues when relevant.

## Code of conduct

This project follows our [Code of Conduct](CODE_OF_CONDUCT.md).
