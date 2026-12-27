#!/usr/bin/env bash
# Foreground, one operator terminal. No changes to sudoers or persistent refresh jobs.
set -euo pipefail
cd -- "$(dirname -- "$0")/.."
if (( EUID == 0 )); then
    echo "Run as the ordinary WSL operator." >&2
    exit 1
fi
umask 077
mkdir -p var/phase6
helper=/usr/local/lib/netpilot/netpilot-lab
.venv/bin/python tests/phase6_live.py --preflight
sudo -v
if [[ $(sudo -- "$helper" status) != '{"phase": "absent"}' ]]; then
    echo "Clean lab required. Existing resources left intact." >&2
    exit 1
fi
if ! cmp -s lab/netpilot_lab.py "$helper"; then
    if [[ $(sha256sum "$helper" | cut -d' ' -f1) != 1cc497d31a40b928068cec46d94de45a95b0944bb73b3b966fca483976d8e718 ]]; then
        echo "Installed helper differs from both the approved 5E version and this checkout. Stopping." >&2
        exit 1
    fi
    sudo install -o root -g root -m 0755 lab/netpilot_lab.py "$helper"
fi
log=$(mktemp var/phase6/validation-XXXXXX.log)
echo "Phase 6 live log: $log"
# Keep the log pipe open during the driver's Ctrl+C cleanup.
.venv/bin/python -u tests/phase6_live.py --live 2>&1 | (trap '' INT; exec tee "$log")
