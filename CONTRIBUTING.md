# Contributing to NetPilot

Small changes with a reproducible observation are easiest to review. Start with the [network design](docs/NETWORK_DESIGN.md) and [test plan](docs/TEST_PLAN.md).

## Before opening a pull request

1. Use a branch for one issue. Include the current behavior, expected behavior and the smallest example that shows the difference.
2. For a controller change, show the sequence of monitoring rounds, which WAN was selected, and the route you expected. Cover threshold boundaries and stale samples with deterministic tests.
3. For a dashboard change, check both narrow and wide layouts. Use synthetic measurements in examples.
4. Update the affected guide or API reference. Explain any dependency or privilege changes.

## Local checks

After the [environment build](docs/INSTALL.md#build-the-dashboard-and-python-environment), run these from the repository root.

```bash
.venv/bin/python -m pytest -q tests
(cd frontend && npm run lint && npm test && npm run build)
git diff --check
```

GitHub Actions runs the application checks without starting a privileged lab. Use the [reproduction checklist](docs/REPRODUCTION.md) on a designated test system for live networking changes. Report separately what passed in fixtures and what you observed with real namespaces. If a test was skipped, say why.

## Protect the lab

Keep management services on loopback. Preserve path allowlists, ownership checks, revision validation and privilege separation. Stop through the launcher after live tests. If ownership is uncertain, stop and follow the runbook.

Keep credentials, installation paths, raw logs, packet captures, database files, recordings and academic records out of issues and commits. Use the [security guide](SECURITY.md) for sensitive findings.
