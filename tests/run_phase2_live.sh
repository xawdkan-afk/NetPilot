#!/usr/bin/env bash
# One WSL operator session for installation, acceptance and evidence collection.
set -euo pipefail
cd -- "$(dirname -- "$0")/.."
if (( EUID == 0 )); then
    echo 'Run as your ordinary WSL account.' >&2
    exit 1
fi
lab=/usr/local/lib/netpilot/netpilot-lab
if [[ -t 0 ]]; then
    sudo -v
else
    sudo -n -v
fi
if [[ $(sudo -- "$lab" status) != '{"phase": "absent"}' ]]; then
    echo 'Phase 2 acceptance requires an absent Phase 1 lab.' >&2
    exit 1
fi
mkdir -p var
python3 - <<'PY'
import zipapp
zipapp.create_archive("backend", target="var/monitor.pyz", main="monitoring.cli:main",
                      filter=lambda p: p.parts[0] == "monitoring" and (p.suffix == ".py" or len(p.parts) == 1))
PY
sudo install -o root -g root -m 0644 var/monitor.pyz /usr/local/lib/netpilot/monitor.pyz
sudo install -o root -g root -m 0755 lab/netpilot_lab.py "$lab"
python3 tests/phase2_live.py 2>&1 | tee var/phase2-live.log
