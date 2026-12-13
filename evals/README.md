# Evals

Golden tasks on small fixture apps. See [docs/evals.md](../docs/evals.md).

```bash
mobile-harness eval list
mobile-harness eval gates            # the zero-token checks against known bad changes
mobile-harness eval run              # the real team; spends tokens, asks first
mobile-harness eval report
```

- `fixtures/`: the apps (Android, Flutter, React Native). Each README names its planted bug.
- `tasks/<id>/task.toml`: the request, the scripted answers and the checks.
- `tasks/<id>/hidden/`: acceptance tests copied in after the team finished.
- `tasks/<id>/defects/`, `solution.patch`: bad and good changes for `eval gates`.
- `results/`: what `eval run` writes, one JSON line per run.
