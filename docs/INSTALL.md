# Install NetPilot on Windows 11 and Ubuntu 24.04

Use a dedicated WSL 2 Ubuntu account with ordinary interactive sudo access, a current Edge or Chrome browser and a trusted copy of this project. Internet access is needed to obtain WSL, Ubuntu and dependencies. Once installed, the demo uses local services. No Docker, paid service, router hardware or cloud account is needed.

**Installing from GitHub?** Complete steps 1 and 2 first. Then [clone the repository](#git-checkout) and continue with the environment build. The portable archive is a separate distribution for independent tests.

**Portable kit.** Obtain only `NetPilot-7B.tar.gz`, `NetPilot-7B.sha256` and `INSTALL.md` from the project team. Get the expected SHA-256 of the archive through a trusted separate channel. Keep the filenames unchanged. The loose guide is a copy of `docs/INSTALL.md` inside the archive. Its project links resolve there. The kit includes source and dependency lists. You install the dependencies locally.

Run one block at a time. Stop on any error. Use PowerShell only in step 1. In Ubuntu paste with Ctrl+Shift+V. Commands beginning with `sudo` may ask for your Linux password. Do not run the entire terminal as root. Use a fresh Ubuntu installation for an independent installation test.

**Already have a working installation?** Open Ubuntu, run `cd ~/projects/NetPilot && ./netpilot check` and continue to the [demo](DEMO.md) if it passes. Skip the fresh installation. Stop any earlier lab, API or Vite session using its own operator before rehearsing.

## 1. Prepare Windows

In Windows Terminal open **PowerShell as administrator**. Check existing distributions with `wsl --list --verbose`. If Ubuntu 24.04 already shows version 2, keep it. On a new machine with hardware virtualization enabled, follow [Microsoft's WSL installation instructions](https://learn.microsoft.com/en-us/windows/wsl/install).

```powershell
wsl --install -d Ubuntu-24.04
```

Restart if prompted. On first Ubuntu launch create a Linux username and password. No characters appear as you type the password. Enter it only at a trusted Ubuntu sudo prompt. From PowerShell verify and open the distribution.

```powershell
wsl --list --verbose
wsl -d Ubuntu-24.04
```

Expect **VERSION 2**. Use the installed name if different. If Ubuntu-24.04 isn't listed, check `wsl --list --online`. For a kernel or virtualization error, check Windows virtualization support and the WSL version with your administrator before continuing. Leave other distributions and network settings alone.

## 2. Install Ubuntu tools

**Everything below runs inside Ubuntu as your ordinary user.** Use the Linux filesystem under your home directory. Check for Ubuntu 24.04, a WSL 2 kernel and a nonzero UID.

```bash
grep PRETTY_NAME /etc/os-release
uname -r
id -u
```

If the user ID is 0, reopen Ubuntu as your normal account. Stop if the distribution or WSL version is wrong. Then run the following.

```bash
sudo apt-get update
sudo apt-get install --no-install-recommends ca-certificates git curl python3 python3-venv python3-pip \
  coreutils diffutils tar gzip xz-utils procps util-linux iproute2 iputils-ping dnsutils dnsmasq-base tcpdump
```

Review the package transaction. Stop if it would remove an existing service. The helper needs ip and tc (iproute2), ping, dig (dnsutils), curl, tcpdump, timeout, sysctl, nsenter and setpriv. The standalone dnsmasq-base binary serves DNS only inside the lab. Do not install or enable a system DNS service. SQLite comes with Ubuntu Python.

Use Linux Node 24 with npm. If `node -v` already reports v24 and `command -v node` points inside Linux, skip installation. If nvm already exists, load it and use `nvm install 24`. For a fresh account without an existing nvm directory use the [nvm Git installation method](https://github.com/nvm-sh/nvm#git-install).

```bash
git clone --depth 1 --branch v0.42.0 https://github.com/nvm-sh/nvm.git "$HOME/.nvm"
export NVM_DIR="$HOME/.nvm"
. "$NVM_DIR/nvm.sh"
nvm install 24
nvm alias default 24
```

For a new terminal, load nvm again with `. "$HOME/.nvm/nvm.sh" && nvm use 24`. To load it automatically, add these lines once to the end of `~/.bashrc` if missing.

```bash
export NVM_DIR="$HOME/.nvm"
[ -s "$NVM_DIR/nvm.sh" ] && . "$NVM_DIR/nvm.sh"
```

## 3. Verify and extract the package

### Git checkout

After the system prerequisites, clone into an unused directory on the Linux filesystem.

```bash
mkdir -p "$HOME/projects"
git clone https://github.com/xawdkan-afk/NetPilot.git "$HOME/projects/NetPilot"
```

Stop if cloning fails or the target directory already exists. Review the source and run `git -C "$HOME/projects/NetPilot" rev-parse HEAD` to record the exact revision. Skip directly to [building the environment](#build-the-dashboard-and-python-environment).

### Portable archive

Open a new transfer folder from Ubuntu.

```bash
mkdir -p "$HOME/netpilot-incoming" && cd "$HOME/netpilot-incoming" && explorer.exe .
```

In the Explorer window, copy the three files into that folder. Do not unpack or edit them on Windows. If Explorer does not open, enter `\\wsl.localhost\Ubuntu-24.04\home` in its address bar, open your Linux account folder and then `netpilot-incoming`.

```bash
cd "$HOME/netpilot-incoming" && sha256sum NetPilot-7B.tar.gz
```

**Stop unless the full 64-character hash matches the trusted value.** A checksum supplied alongside the archive detects copying errors but cannot establish who supplied it. The next block checks both transfer files, refuses an existing project directory, then verifies the extracted files. Use the Linux filesystem to preserve permissions.

```bash
(
  set -eu
  cd "$HOME/netpilot-incoming"
  sha256sum --check --strict NetPilot-7B.sha256
  mkdir -p "$HOME/projects"
  mkdir -m 700 "$HOME/projects/NetPilot"
  tar -xzf NetPilot-7B.tar.gz --no-same-owner --same-permissions --keep-old-files \
    --strip-components=1 -C "$HOME/projects/NetPilot"
  cd "$HOME/projects/NetPilot"
  sha256sum --check --strict --quiet SHA256SUMS
  cmp docs/INSTALL.md "$HOME/netpilot-incoming/INSTALL.md"
  test -x netpilot && test -x lab/install.sh || exit 1
  echo "Verified NetPilot source and launchers"
)
```

Expect two **OK** lines followed by **Verified NetPilot source and launchers**. If the directory exists, leave it alone. Use a fresh environment for this test. If verification failed, stop and obtain a trusted copy before running any code. There is no project Git history in the kit. Record the archive hash instead of a Git commit.

### Build the dashboard and Python environment

Review the extracted files. In the same Ubuntu terminal check for Python 3.12, Linux Node v24 and npm. Paths should point inside Ubuntu. If a path starts with `/mnt/c/`, load Linux nvm from step 2.

```bash
cd ~/projects/NetPilot
python3 --version
command -v node npm
node -v
npm -v
```

```bash
(
  set -eu
  cd ~/projects/NetPilot
  python3 -m venv .venv
  .venv/bin/python -m pip install -r backend/requirements.lock
  .venv/bin/python -m pip check
  .venv/bin/python -c 'import sqlite3, fastapi, uvicorn; print(sqlite3.sqlite_version)'
  cd frontend
  npm ci
  npm run build
)
```

Expect no broken Python requirements and a successful Vite build. If a download fails, check internet access and retry the build block. Keep both dependency lockfiles unchanged. Never run pip, npm, the launcher, API or dashboard with sudo.

## 4. Install the reviewed helper once

Read [the privilege boundary](NETWORK_DESIGN.md), [installer](../lab/install.sh), [launcher](../lab/demo.py) and [helper](../lab/netpilot_lab.py). Run only on a dedicated machine with trusted root-owned system paths and no lab or conflicting namespaces. Check `ip netns list` for np-client, np-router, np-wan1 and np-wan2. A matching name alone never grants ownership.

```bash
cd ~/projects/NetPilot
ip netns list
ss -H -ltn '( sport = :8000 or sport = :5173 )'
for path in /usr/local/lib/netpilot /run/netpilot-lab "/run/netpilot-api-$UID.sock"; do
  if [[ -e "$path" || -L "$path" ]]; then echo "STOP. Existing resource $path"; fi
done
```

For a fresh installation expect no NetPilot namespaces, no listeners on either port and no existing NetPilot directories or operator socket. If any are present, stop and ask the owner. Otherwise run the installer once as your ordinary user. Approve only the specific installation commands after reviewing them.

```bash
cd ~/projects/NetPilot && ./lab/install.sh
```

This packages the two Python archives as your user. Sudo creates a new directory and installs only fixed files under `/usr/local/lib/netpilot`. The helper and a capability-free ping copy use mode 0755. The archives use 0644. The helper runs from that root-owned location and drops privilege before running the worker. Keep the normal sudo prompt and timestamp policy. No passwords or sudo rules are saved by NetPilot.

**Existing or interrupted installations** are protected against overwrite. Inspect `ls -ld /usr/local/lib/netpilot` and `ls -l /usr/local/lib/netpilot`. Run `./netpilot check`. An optional monitor warning affects the standalone monitoring CLI only. The demo requires the controller archive, which includes its own monitoring code. If the helper, ping or controller differs, stop. Have the operator verify the installed version, ownership and absent lab before refreshing only reviewed files. See the [operator runbook](LAB_RUNBOOK.md#install-the-reviewed-helper) for helper and ping updates. To stage current archives without installing them, use `stage=$(mktemp -d) && ./netpilot package "$stage"`. Never replace a file of uncertain origin or execute a writable project script as root.

## 5. Check readiness

```bash
./netpilot check
.venv/bin/python -m pytest -q tests
(cd frontend && npm run lint && npm test)
```

Expect a successful file check and passing local tests. If the check reports missing packages, verify the Ubuntu terminal, loaded nvm environment and build above. These checks leave the namespace lab stopped. To optionally exercise the built site in headless Chromium on a test workstation, install the project browser with `(cd frontend && npx playwright install chromium)` if needed, then run `.venv/bin/python -m tests.phase7a_browser` with the lab and servers stopped. Missing browser system libraries require separate operator review. Browser automation is optional for presenters.

## 6. Start, verify and shut down

For an independent run, open [the checklist](REPRODUCTION.md) **before startup** and follow it through shutdown. It adds private evidence collection to the [demonstration walkthrough](DEMO.md). An ordinary rehearsal uses the same launcher.

1. In Ubuntu run `cd ~/projects/NetPilot && ./netpilot start`. Leave the terminal open for commands and interactive sudo.
2. After **Open**, browse to [the dashboard](http://127.0.0.1:5173/) in Windows. Expect both WANs to become healthy. Type `status` and then `capture` in the launcher, pressing Enter after each. Confirm primary HTTP 200 and packets on primary only.
3. Follow [unlock and demonstration](DEMO.md#start-and-unlock) from step 3. If anything fails, save the error and use [troubleshooting](DEMO.md#troubleshooting-and-recovery). Never bypass ownership checks.
4. [Restore and stop](DEMO.md#restore-and-stop) even after a failed demonstration. Type `stop` in the launcher, respond to any sudo prompt and check both shutdown messages. Closing the browser is insufficient.

Only a real run verifies the WSL kernel's namespaces, veth, ping permissions, forwarding, netem, capture, interactive sudo and Windows browser access. A colleague should use the [independent checklist](REPRODUCTION.md).
