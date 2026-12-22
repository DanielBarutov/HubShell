## graphify

- For `/graphify`, use the installed graphify skill/instructions before anything else.
- For codebase questions, when `graphify-out/graph.json` exists, run `graphify query "<question>"` first; for relationships use `graphify path "<A>" "<B>"`, for a concept use `graphify explain "<concept>"`. Read `GRAPH_REPORT.md` only for architecture overview or when query/path/explain lack context.
- Dirty `graphify-out/` after hooks/update is expected and not a reason to skip graphify; exception: the task is about stale/incorrect graph output or the user explicitly forbids it.
- If `graphify-out/wiki/index.md` exists, use it for broad navigation instead of raw search.
- After code changes, run `graphify update .` (AST-only, no API cost).

Use the ponytail plugin for all work, without exception.

## Environment and replies

- All development, app launch, and manual checks happen on Linux; do not assume a Windows machine for smoke tests — use the Linux dev/test host for the client (native Windows verification remains separate).
- Reply briefly and dryly: result, important reasons, concrete next steps; at the end — what changed, what was actually verified, and what remains to verify, with the reason why current checks do not prove it. Avoid unnecessary jargon.

## YouGile task tracker

- Any new task is first recorded in YouGile via MCP `yougile` (HubShell project/board, project prefix `TASK`): create the card and move it to `В работе`, then start changes. All work must be reflected in YouGile.
- YouGile task IDs look like `TASK-66`. For a known ID call `get_task_data({id: "TASK-66", cursor: null})` directly: do not use `PRI-`, `taskId`, or `search_tasks` for it. YouGile schemas are strict — pass all required parameters, using `null` for unused ones (including `cursor` on the first page).
- At grooming, title new YouGile tasks as `<type>(<scope>): <description>`: write `type` and the required `scope` in lowercase English and the description in Russian, e.g. `fix(updater): объяснить откат`.
- Use `<type>(<scope>): <description>` for new GitHub issue titles (scope required), e.g. `fix(updater): explain rollback`. Do not rename existing cards or issues.
- Board columns: `Backlog → В работе → На проверку на Windows → Выполнено`. Keep status current and move the task across the board: start — `В работе`; ready for verification — `На проверку на Windows` (if no Windows check is required and the result is already verified — `Выполнено`); after acceptance/completion — `Выполнено`. Never leave a task in a stale status.
- If a task sent to `На проверку на Windows` is taken back into work, move it back to `В работе` first, then continue working on it.
- Keep the card current: subtasks, checklists, GitHub issue links, verification results, and blockers. Split large tasks (>~500 lines or multiple PRs) into an epic and subtasks. At the end, status and checklists must match reality.
- Updating statuses, checklists, and subtasks for the current task is part of the work and needs no separate confirmation. Deleting or overwriting others' data requires explicit consent.

## Requirement sources

- Before a task, check `plans/README.md`, `plans/SUMMARY.md`, the relevant plan, and working tree state.
- Feature details, statuses, and checks live in `plans/<module>/`, `backend/PLAN.md`, `frontend/PLAN.md`, `win-client/PLAN.md`, `plans/VERIFICATION.md`; do not duplicate them here. Read only task-relevant documents.
- Before changing product behavior, check `backend/PRODUCT-CONTRACT.md`, `frontend/PRODUCT-CONTRACT.md`, `win-client/PRODUCT-CONTRACT.md`. Do not invent missing business rules: clarify the decision and update the contract.
- If a decision conflicts with requirements/plan, agree and fix the contract/plan first, then code. Never present intent or description as implementation.
- In a brief delegated to a subagent, Lead checks `plans/README.md`, `plans/SUMMARY.md`, contracts, and `graphify-out`. The subagent does not repeat this check or search the whole repository: it works only with files/excerpts from the brief; if data is missing, it returns a question or blocker. Lead owns brief completeness.

## Repository work

- Run all commands from the HubShell root: Python — `uv run --directory ./backend ...`, web — `npm --prefix ./frontend ...`, Windows scripts — `./win-client/scripts/...` (PowerShell: build paths from `$PSScriptRoot`).
- Write Git commit messages in English, including squash commits. Use Conventional Commits `<type>(<scope>): <description>` with a lowercase English type and a required lowercase English scope, e.g. `fix(updater): handle rollback`. Check outgoing commit titles before pushing.
- First study existing code, interfaces, and Git changes. Do not overwrite others' work or refactor neighboring modules without a task.
- Make small, verifiable changes. Do not add "for future" services, dependencies, abstraction layers, or screens.
- Accompany behavior changes with contracts, plans, migrations, and tests. Keep shared protobuf schemas in one place.

## Backend and architecture

- Backend is a modular monolith; microservices only with justified need and a separate plan.
- Module boundaries are mandatory: never access neighbors' internal tables/classes, import their implementation, or pass ORM models across public boundaries. Interact only via explicit ports, DTOs, commands, and events.
- Clean Architecture: Presentation (HTTP/gRPC), Application (use cases and transactions), Domain (rules without infrastructure), Infrastructure (DB, brokers, adapters); dependencies point inward, ports prefer `typing.Protocol`. Business rules and price calculation live in Domain/Application, not React, SQL, or transport. SOLID/DRY/KISS without extra factories or inheritance.
- Async I/O must not block the event loop; isolate blocking code. Background jobs — Dramatiq with retries, timeouts, and idempotency.
- Money — integer kopecks, never float. Financial operations go to a journal with reason, author, and unique key; protect against duplicates/races with transactions and DB constraints.

Data ownership:
- Workstations — PCs, device identity, zones, heartbeat, state, and safe commands.
- Clients/Guests — profiles, balance and bonuses, money journal; guest profile is not a client account.
- Catalog — products/stock, tariffs, prices, discounts, and package-time entitlements.
- Reservations — bookings, conflicts, entry rules, and server-side EntryDecision.
- Sessions — actual game lifecycle; at most one active session per PC and client.
- Billing — single charge per session, immutable charge snapshot, crash recovery; balance belongs to Clients.
- Cash Shifts — cash shifts and cash movements; does not change client balance. Integrations via `plans/09-cash-shifts/PRODUCER-CONTRACT.md`.
- Product Sales — completed sales and price/cost snapshots; stock reserve via Catalog, payment via owners of corresponding accounts.
- Analytics — read-only confirmed historical facts (Sessions, Billing, Product Sales), no changes to business entities.
- Exact states, fields, constraints, and new modules — in the relevant plan/contract.

## API and Windows V2

- Protocol Buffers is the source of truth for gRPC. Version contracts, preserve compatibility, define errors, timeouts, and operation IDs; never transmit secrets.
- Web UI talks to backend only through the agreed gateway/BFF, not directly to PostgreSQL, Redis, or internal services.
- Target shipped Windows client is V2-only. Session events go through Kafka; V1 gRPC runtime, fallback, and mode switching are forbidden. Legacy V1 code is not an active contract.
- Kafka is at-least-once: use durable inbox/outbox, operation_id, ordering, and payload checks. Duplicate events must not repeat financial effects.
- A signed server snapshot may let the client locally account for known entitlements/packages and store facts for later server confirmation. Server remains owner of the session, balance, and final decision; heartbeat is not financial confirmation.
- Commands to a device go through an allowlist and device identity check; arbitrary shell commands from the network are forbidden.

## Security

- For protected actions, verify JWT (signature, expiry, issuer, audience), identity, and permissions at use-case level, not only UI/handler.
- Keep secrets and keys outside Git only (env/secret storage); never expose them in logs, errors, schemas, web bundle, or client files. Refresh tokens — hashing, rotation, revocation per contract.
- Audit author, time, request/correlation ID, and result of mutating/money operations; risky cash corrections and closing with discrepancy require separate confirmation and audit.
- In a closed trusted LAN, HTTP/insecure gRPC on loopback/private IP is allowed per approved contour; external access requires TLS and a protected entry point.
- Never mix dev fallback with production guarantees. Window restrictions are not OS security.

## Frontend and Windows client

- Frontend: React/Tailwind, Lucide icons, compact operator workspace. Main scenario — PC map and right context panel; handle loading/empty/error/disabled/success explicitly, confirm destructive actions, support keyboard. Business logic stays on server.
- Windows: Avalonia only, target OS Windows. Before server auth — fullscreen Topmost access-gate; after login — normal desktop and compact borderless widget with tray minimize.
- Manager maintenance — separate password and permission check without starting a game session. Global keyboard hooks are forbidden except the agreed 2026-10-11 exception for Win/Win+D/Win+R only in Locked access-gate (must be removed in User/Maintenance); BlockInput and Ctrl+Alt+Del interception are forbidden. App-level lock does not replace Assigned Access/Shell Launcher.
- Config and themes come from backend; client survives brief connection loss, shows status, and stores prescribed V2 events. Never store plaintext passwords or extra personal data.
- Linux is suitable for builds and some tests; window behavior, tray, DPAPI, autostart, and restrictions must be verified on a real Windows PC.

## Quality and checks

- Python: Ruff (format/lint/imports), explicit types for public methods, clear domain errors, boundary validation, UTC/timezone clarity, structured logs without secrets; comments explain "why", not repeat code.
- Test the changed layer: Domain — unit, Application — scenarios, DB/brokers — integration, API/gRPC — contracts, frontend — scenarios and production build, Windows — build, unit, and target-OS check.
- Base backend commands from root: `uv run --directory ./backend ruff check .`, `uv run --directory ./backend ruff format --check .`, `uv run --directory ./backend pytest` (confirm actual commands in README/Makefile).
- Import checks, Linux builds, or mock tests do not prove correct operation of the system, PostgreSQL, browser, or Windows.

## Priorities

On conflict: security and money → explicit user requirement → contract compatibility → module boundaries → maintainability → implementation convenience. Do not implement an ambiguous requirement as an established rule: record the question and a minimal safe temporary solution in the plan.
