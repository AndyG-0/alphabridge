# Architecture

This describes the code as it is today. The rules and product intent are in `CLAUDE.md` and `SPEC.md`; the backlog
is `TODO.md`. Known problems are listed at the end rather than hidden in the description.

## Components

```
browser (React SPA, PWA) ──/api──> nginx (frontend image) ──> gunicorn + Flask (backend image, 1 worker)
                                                                │  ├─ APScheduler jobs (same process)
                                                                │  ├─ SQLite (WAL) or Postgres via SQLAlchemy
                                                                │  └─ outbound: Yahoo, FRED, SEC EDGAR, LLM, Discord/SMTP, SimpleFIN
MCP client ──stdio / HTTP──> mcp_server.py ─────────────────────┘  (same Flask app, read-only chat tools)
```

| Component | Where | Role |
|---|---|---|
| Web UI | `frontend/src` | React 19 + TypeScript + Vite + Tailwind + Recharts. One URL per left-nav page via react-router (`App.tsx`). All HTTP goes through `src/api/client.ts`. |
| Frontend image | `frontend/Dockerfile`, `frontend/nginx.conf` | nginx serves the built SPA, sets the CSP and security headers, and proxies `/api/` to `backend:5000`. `public/sw.js` precaches the app shell (offline PWA); it is versioned per build by `vite.config.ts`. |
| API | `backend/app.py`, `backend/routes/*.py` | `create_app()` loads `config.py`, runs migrations, installs auth, and registers one blueprint per feature area. Routes validate input with Pydantic (`schemas.py`) and return JSON. |
| Engines | `backend/services/*.py` | Deterministic math and integrations: planner (Monte Carlo), cash optimizer, quant screener, tax, Roth, RMD, withdrawals, risk, ingestion and importers, market data, research pipeline, LLM router, notifier, scheduler. |
| Data model | `backend/models.py`, `backend/alembic/` | SQLAlchemy 2 ORM models and Alembic migrations. |
| Entrypoint | `backend/scripts/start.py` | Container PID 1: secret guard, refuses a database newer than the image, writes a pre-upgrade SQLite copy, migrates, then execs gunicorn. Also `backup`, `restore`, `seed`, `mcp`, `health`, `version`. |
| MCP server | `backend/mcp_server.py` | Exposes every `services.chat_tools` tool to MCP clients over stdio or bearer-protected HTTP. Same database, same app. |
| Reference data | `backend/data/` | Versioned tax/IRS/SSA/ACA tables with source URLs, bundled into the image at `/app/data` (never a volume). |

## How a request flows

1. nginx forwards `/api/...` to gunicorn (one worker, see below).
2. `app._auth` checks `Authorization: Bearer <ACCESS_TOKEN>` with a constant-time compare. `/api/health`, `/api/ready`
   and signed share links (`/api/share/<token>/report.*`) skip it. Failures are counted per client by
   `security.AuthRateLimiter`, which returns 429 after `AUTH_MAX_FAILURES` per window.
3. `app._user` reads the optional `X-AlphaBridge-User` header into `g.user_id` (ignored on bearer-exempt paths;
   share links carry the user id in the signed token). `userctx.current_user_id()` returns it, or user 1
   (single-user installs).
4. The route validates the body with Pydantic (a `ValidationError` becomes a 400), calls services, and returns JSON.
   Unhandled exceptions are logged and returned as `{"error": ...}` with status 500.
5. `teardown_appcontext` removes the scoped session.

## Where state lives

- **Database:** `DATABASE_URL`. The default is SQLite at `/data/alphabridge.db` (WAL and foreign keys turned on per
  connection in `db.init_db`); Postgres works through the same URL (CI runs the full suite on both). The schema is
  owned by Alembic: every start runs `alembic upgrade head`. Tests use `create_all` instead.
- **Tenant scoping:** `db._scope_to_user` hooks every ORM SELECT, bulk UPDATE and bulk DELETE and adds
  `user_id = current_user_id()` (models in `models.USER_SCOPED`), or "account belongs to the user" (models in
  `models.ACCOUNT_CHILDREN`). Tables in `models.SHARED_TABLES` are household-wide on purpose.
- **Market-data cache:** the `MarketCache` table (`services/market_data.cache_get/cache_set`), keyed by request, with a
  per-call TTL. With `MARKET_DATA_SOURCE=synthetic`, `services/synthetic_market.py` returns deterministic fake prices,
  fundamentals, macro data and filings, and nothing calls Yahoo, FRED or EDGAR (previews and tests).
- **Secrets:** `ACCESS_TOKEN` and `APP_SECRET` come from the environment. API keys entered in Settings are stored
  Fernet-encrypted with a key derived from `APP_SECRET` (`services/crypto.py`). Exports never include credentials.
- **Backups:** the entrypoint's pre-upgrade copies go to `/data/backups/pre-upgrade/` (newest 5 kept). On-demand
  copies go to `/data/backups/`. The nightly encrypted JSON export (`services/export.py`, `scripts/backup.py`) goes to
  local disk, WebDAV or S3 (`BACKUP_DEST`).
- **Browser:** the access token is kept in `localStorage`, per origin (`src/api/client.ts`). Chat conversations are
  stored server-side (`ChatSession`, `ChatMessage`), not in the browser.

## Background work

`services/scheduler.py` runs APScheduler inside the web process when `ENABLE_SCHEDULER=1`. Its jobs are the weekly
screen, weekday market checks and alerts, morning action alerts, the nightly net-worth snapshot, SimpleFIN sync and
the nightly backup. Each job runs in an app context. Because the scheduler lives in the worker, gunicorn is pinned to
`-w 1`. More workers would run every job once per worker.

## LLM use

`services/llm_router.py` is the only module that calls LiteLLM (`complete`, `complete_structured`, `chat`,
`chat_with_tools`). The LLM gets results the Python engines have already computed, as JSON, and writes narrative or
extracts structured fields from documents. Extracted numbers are checked by `services/validate_parse.py` and shown to
the user to confirm before they are saved. The chat agent can only call the read-only tools in
`services/chat_tools.py`. Each tool returns engine output (truncated to `MAX_RESULT_CHARS`), and none of them writes.

## Boundaries

- **The LLM never does arithmetic.** Numbers come from `services/`, and the LLM only narrates them (core law 1).
- **Tax and benefit constants live in `backend/data/` files with a source URL**, never inline in code.
- **Chat and MCP tools are read-only.** Every read route family needs a chat tool;
  `tests/test_chat.py::test_every_read_route_family_has_a_chat_tool` enforces it.
- **Only `db.session()` / `db.session_scope()` open database sessions**, so tenant scoping always applies. Raw
  connections would bypass `_scope_to_user`.
- **Only `services/llm_router.py` talks to LLM providers, and only `services/market_data.py` (with
  `synthetic_market.py`) talks to market and SEC data sources**, so previews and tests can run fully offline.
- **The frontend only calls the backend through `src/api/client.ts`**, and navigates with react-router (`<Link>`,
  `useNavigate`), never window events.
- **`/app/data` is image content.** The database volume is `/data`, and the entrypoint refuses a database under
  `/app/data`.

## Delivery

- CI (`.github/workflows/ci.yml`) runs on pull requests and is called by the edge workflow: pre-commit hooks,
  backend lint, types and tests, migrations on SQLite and Postgres, the full suite on Postgres, frontend lint, types,
  unit tests and build, Playwright e2e, and a container smoke test of `deploy/install.sh`.
- **Edge:** `.github/workflows/edge.yml` runs CI on every push to `main`. Then it builds both images (amd64 and arm64,
  Trivy-gated, SBOM and provenance) as `:sha-<12 hex>`, moves `:edge` on both, and moves the git tag `edge`.
- **Stable:** `.github/workflows/promote.yml` runs `scripts/release.sh stable`. It retags the images of the commit
  tagged `edge` (no rebuild), creates `vX.Y.Z` with release notes generated from the merged PRs' labels
  (`.github/release.yml`), and attaches the install files. There is no test channel. See `docs/releasing.md`.
- **Previews:** `.preview/` (claude-queue contract). The `[edge]` table names the published images for the server's
  edge copy.

## Non-obvious choices

- **Flask, not FastAPI, and one gunicorn worker:** the scheduler and the in-memory auth limiter are process-local, and
  one household doesn't need more.
- **Migrations run at start-up, behind a backup:** self-hosters upgrade by pulling an image, so the image must bring
  the schema forward itself, and must refuse to run on a schema it doesn't know.
- **The market-data cache is in the database:** it survives restarts and backups without another volume, and the
  synthetic source can replace it for previews.
- **Edge builds are promoted, not rebuilt:** stable runs the exact bytes that ran on edge.

## Known issues

- **Some routes read and write the database directly.** Most `routes/*.py` call `db.session()` and query models
  themselves instead of going through a service. Tenant scoping still applies, but business logic is split between
  routes and services.
- **Services import from routes.** `services/chat_tools.py` imports serializers and report builders from
  `routes.portfolio_routes`, `spending_goals_routes`, `rmd_routes`, `early_access_routes` and `tax_routes`. It also
  imports `routes._helpers.get_profile`, as do `xray.py`, `research_pipeline.py` and `scheduler.py`. These helpers
  belong in `services/`.
- **Large modules:** `frontend/src/api/client.ts` (about 1,600 lines, every endpoint and type) and
  `services/chat_tools.py` (about 1,000 lines).
- **Promoted images report their edge build identity.** Images bake `APP_VERSION` (`<last tag>+edge.<sha>`) and
  `RELEASE_CHANNEL=edge` at build time. A stable install therefore shows the edge version string and channel in
  Settings → About and in `/api/health`. The commit is still exact.
- **`init_db` calls `create_all` after migrating.** A table missing from the migrations is created silently in
  production instead of failing.
