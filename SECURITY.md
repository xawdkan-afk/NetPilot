# Security

NetPilot is a local networking lab. Keep its dashboard and API on loopback and use an isolated test system you control. The lab helper performs privileged operations. Read the [network design](docs/NETWORK_DESIGN.md) and [installation guide](docs/INSTALL.md) before granting sudo access.

## Report a vulnerability privately

Use **Security → Report a vulnerability** on GitHub if available. If that option is unavailable, request a private contact channel from the maintainer without posting sensitive details. Avoid public issues and pull requests for vulnerability details.

Include the affected commit, platform, expected security boundary, observed behavior and a minimal example using synthetic data. Remove tokens, user names, hostnames, personal paths and private addresses from any example. Keep raw logs, captures and database files private.

## Operating boundaries

- Run the application as an ordinary user. Review only the specific helper installation and lab actions that request sudo.
- Keep the operator token private. If exposed, stop the lab and invalidate the affected credential before resuming.
- If the helper cannot confirm resource ownership, preserve the diagnostic information locally and follow the [runbook](docs/LAB_RUNBOOK.md). Never delete an interface solely because its name resembles a lab interface.
