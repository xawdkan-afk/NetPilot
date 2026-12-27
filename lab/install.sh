#!/bin/bash
# Fresh installation only. Run the packaging steps as the ordinary operator.
set -euo pipefail
cd -- "$(dirname -- "$0")/.."
target=/usr/local/lib/netpilot
if (( EUID == 0 )) || [[ -e "$target" || -L "$target" || -e /run/netpilot-lab ]]; then
    echo "Requires an ordinary account, an absent lab and a new installation. See docs/INSTALL.md." >&2
    exit 1
fi
umask 077
stage=$(mktemp -d)
trap 'rm -f -- "$stage/monitor.pyz" "$stage/controller.pyz"; rmdir -- "$stage"' EXIT
.venv/bin/python -I lab/demo.py package "$stage"
# mkdir without -p also refuses collisions between the preflight and installation.
sudo -- /usr/bin/mkdir -m 0755 "$target"
sudo -- /usr/bin/install -o root -g root -m 0755 lab/netpilot_lab.py "$target/netpilot-lab"
sudo -- /usr/bin/install -o root -g root -m 0755 /usr/bin/ping "$target/ping"
sudo -- /usr/bin/install -o root -g root -m 0644 "$stage/monitor.pyz" "$stage/controller.pyz" "$target/"
./netpilot check
