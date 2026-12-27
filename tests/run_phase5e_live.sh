#!/usr/bin/env bash
# Reuse the verified 5D installation and exercise the final dashboard in a disposable lab.
set -euo pipefail
cd -- "$(dirname -- "$0")/.."
if (( EUID == 0 )); then
    echo 'Run as your ordinary WSL account.' >&2
    exit 1
fi
test -x .venv/bin/python
test -d frontend/node_modules/playwright
mkdir -p var
sudo -v
.venv/bin/python -u tests/phase5d_browser.py --phase5e --live 2>&1 | tee var/phase5e-live.log
