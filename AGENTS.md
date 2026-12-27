# Working on NetPilot

- Read [progress](docs/PROGRESS.md), the [phase gates](docs/MASTER_PLAN.md) and the design relevant to the task. Implement only the authorized phase. Wait for explicit approval before beginning each new phase.
- Keep lab operations in `lab/`, application logic in `backend/`, dashboard code in `frontend/`, and cross-component verification in `tests/`. Keep policy decisions independent of clocks, shell execution, HTTP handlers and presentation.
- Demonstrate forwarding with real packets and kernel routes. Restrict synthetic readings and time to clearly identified tests. A probe error, an unreachable target and a missing measurement have different meanings. Show unavailable or stale data explicitly.
- Use only the resources in the [network design](docs/NETWORK_DESIGN.md). Never change Windows networking, WSL's initial routing table, interfaces, resolver, forwarding settings or unrelated namespaces. Create veth endpoints inside owned namespaces. Scope every mutation to an explicit verified target.
- Follow the ownership, locking and partial-cleanup protocol in the network design. A familiar name alone never authorizes adoption or deletion. Supply timeouts and reap owned child processes on failure.
- Run the API, dashboard, probes and service processes as ordinary users. Limit privilege to reviewed lab operations with fixed inputs. Never grant unrestricted sudo, expose a shell over an API, run writable project code as root, or grant networking capabilities to general-purpose interpreters. Keep secrets, local databases and raw captures out of Git.
- Use a project Python virtual environment and local npm dependencies. Keep lockfiles under version control when dependencies are introduced. Keep tests that need a running namespace lab explicitly opt-in.
- Record the commands or checks actually run, results and outstanding gaps in the progress log. Label user-reported observations and future acceptance targets. Update decisions and phase criteria together when an approved design changes.
- Do not publish, push or deploy without explicit instructions. Keep source edits inside NetPilot and preserve unrelated changes.
