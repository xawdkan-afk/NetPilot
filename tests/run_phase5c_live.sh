#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "$0")/.."
if (( EUID == 0 )); then
    echo 'Run as your ordinary WSL account.' >&2
    exit 1
fi
mkdir -p var
sudo -v
.venv/bin/python tests/phase5c_browser.py --live 2>&1 | tee var/phase5c-live.log
