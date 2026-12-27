#!/usr/bin/env bash
# One interactive operator session. Installs reviewed artifacts only, then runs the unprivileged trial.
set -euo pipefail
cd -- "$(dirname -- "$0")/.."
if (( EUID == 0 )); then
    echo 'Run as your ordinary WSL account.' >&2
    exit 1
fi
lab=/usr/local/lib/netpilot/netpilot-lab
test -x .venv/bin/python
test -d frontend/node_modules/playwright
mkdir -p var
.venv/bin/python - <<'PY'
import zipapp
zipapp.create_archive("backend", target="var/controller.pyz", main="controller.cli:main",
                      filter=lambda p: p.parts[0] in ("monitoring", "controller") and (p.suffix == ".py" or len(p.parts) == 1))
PY
sudo -v
if [[ $(sudo -- "$lab" status) != '{"phase": "absent"}' ]]; then
    echo 'Start with an absent NetPilot lab.' >&2
    exit 1
fi
sudo install -o root -g root -m 0644 var/controller.pyz /usr/local/lib/netpilot/controller.pyz
sudo install -o root -g root -m 0755 lab/netpilot_lab.py "$lab"
.venv/bin/python -u tests/phase5d_browser.py --live 2>&1 | tee var/phase5d-live.log
