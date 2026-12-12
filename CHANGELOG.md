# Changelog

All notable changes to this project are documented here.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and the project uses [Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added
- Project foundation: README, license, security policy and contribution guide.
- The task flow: one active task per project, sizes S/M/L, types feature, bugfix,
  upgrade, review and question, enforced by a state machine with receipts bound to
  snapshot hashes.
- Snapshots with a temporary git index; rollback that only touches the agents' files.
- Providers for Claude Code, Codex and Antigravity with strict JSON answers, error
  classification, cooldowns and fallback to the next allowed vendor.
- The background runner, `task status --wait`, retries, budgets and limits.
- Blind, cross-vendor QA with PASS, CONCERNS, FAIL and WAIVED verdicts, and the review pack.
- The guard: one allow/ask/deny policy behind native hooks in all three CLIs, with
  one-time approvals given in your own terminal.
- Zero-token detectors: test tampering, secrets, store impact, data migrations, stack
  lock, hardcoded text, theme colours, RTL and translations.
- Android: project model, impacted-module Gradle checks, output parsing, doctor checks.
- Setup (global and per project), doctor, scan, project rules, config and debug commands.
- Docs: concepts, architecture, safety, configuration and the Android guide.
