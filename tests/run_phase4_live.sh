#!/usr/bin/env bash
# One WSL operator session for installation, acceptance and evidence collection.
set -euo pipefail
cd -- "$(dirname -- "$0")/.."
if (( EUID == 0 )); then
    echo 'Run as your ordinary WSL account.' >&2
    exit 1
fi
lab=/usr/local/lib/netpilot/netpilot-lab
if [[ ! -x .venv/bin/python ]]; then
    python3 -m venv .venv
fi
.venv/bin/python -m pip install --disable-pip-version-check -q -r backend/requirements.lock
if [[ -t 0 ]]; then
    sudo -v
else
    sudo -n -v
fi
if [[ $(sudo -- "$lab" status) != '{"phase": "absent"}' ]]; then
    echo 'Phase 4 acceptance requires an absent Phase 1 lab.' >&2
    exit 1
fi
mkdir -p var
python3 - <<'PY'
import zipapp
zipapp.create_archive("backend", target="var/controller.pyz", main="controller.cli:main",
                      filter=lambda p: p.parts[0] in ("monitoring", "controller") and (p.suffix == ".py" or len(p.parts) == 1))
PY
sudo install -o root -g root -m 0644 var/controller.pyz /usr/local/lib/netpilot/controller.pyz
sudo install -o root -g root -m 0755 lab/netpilot_lab.py "$lab"
.venv/bin/python tests/phase4_live.py 2>&1 | tee var/phase4-live.log
