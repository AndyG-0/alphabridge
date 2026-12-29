# Contributing

## Setup
```sh
cd backend && uv venv && source .venv/bin/activate && uv pip install -r requirements-dev.txt && cd ..
cd frontend && npm install && cd ..
make hooks      # pre-commit (lint, secrets, private data) and pre-push (types, tests)
./dev.sh        # Flask on :5001 + Vite on :5419 with hot reload
```

Demo data: `cd backend && python -m seed`. Build the container stack from source with `podman compose up --build`.

## Preview copies
Each PR can be started as a throwaway preview by the owner's homelab runner (claude-queue). How it starts lives in
`.preview/`: `compose.yaml` (the production stack minus published ports, `.env`, host paths, the scheduler and the
Postgres/MCP profiles) and `preview.toml` (the exposed frontend on 8080, health check `/api/health`, the seed and
the demo login). If a PR changes how the app starts (services, env vars, Dockerfiles), update `.preview/` in the
same PR and check it with `python3 <claude-queue>/scripts/preview-lint.py .`.

Previews use the `demo` profile only: the fictional household from `seed.py`, loaded by `python -m preview_seed`
(it refuses to run without `PREVIEW_PROFILE`, and only seeds an unused database, so re-running it never overwrites
changes made in the app), and `MARKET_DATA_SOURCE=synthetic`, which makes `services/market_data.py` return
deterministic fake prices, fundamentals and macro data instead of calling Yahoo, FRED or SEC EDGAR. No LLM,
SimpleFIN or notification keys are configured. The demo access token is a fixed value printed on the PR; never
put real keys, accounts or statements into a demo preview. `ACCESS_TOKEN` and `APP_SECRET` are `[generated]` in
`preview.toml`: the runner writes fresh values to `/run/secrets/`, and `scripts/start.py` loads them (the demo keeps
its public token). A `live` preview refuses to start or seed with the public demo token or the predictable
fallback `APP_SECRET`, and only the demo raises the failed-auth limit (`PREVIEW_DEMO_AUTH_MAX_FAILURES`).

After the seed, the runner runs the smoke suite in `preview-e2e/` (Playwright, Chromium only) on demo previews:
`compose run --rm --no-deps e2e npx playwright test`, with `BASE_URL` set to the preview URL. A preview keeps its
data across commits, so the tests read the seeded household by name, create what they change under unique names
and clean up; never make them count rows or expect a fresh database. The `@playwright/test` version in
`preview-e2e/package.json` must match the `mcr.microsoft.com/playwright` tag in `preview-e2e/Dockerfile`.

Run it against a local demo copy:

```sh
export PREVIEW_ID=local PREVIEW_PROFILE=demo PREVIEW_URL_FRONTEND=http://frontend:8080
printf 'services:\n  frontend:\n    ports: ["127.0.0.1:18100:8080"]\n' > /tmp/preview-ports.yaml
docker compose -p ab-preview -f .preview/compose.yaml -f /tmp/preview-ports.yaml up -d --build --wait
docker compose -p ab-preview -f .preview/compose.yaml exec backend python -m preview_seed
docker compose -p ab-preview -f .preview/compose.yaml run --rm --no-deps --build e2e npx playwright test
# or with Playwright on the host: cd preview-e2e && npm ci && npx playwright install chromium && BASE_URL=http://127.0.0.1:18100 npx playwright test
docker compose -p ab-preview -f .preview/compose.yaml down -v
```

## Before opening a PR
- `make check` runs exactly what CI runs.
- Follow the core laws in `CLAUDE.md`:
  - Python does the math; the LLM only narrates.
  - Tax, IRS, SSA and ACA constants go in versioned data files with a source URL.
- Every new read endpoint needs a chat tool (`backend/services/chat_tools.py`). A test fails until it has one.
- Dependencies: edit `backend/requirements*.in`, then run `make lock`. The lockfiles are hash-pinned, and CI fails when they are stale.
- Model changes need an Alembic migration with a working downgrade.

## PR titles
Titles must be [Conventional Commits](https://www.conventionalcommits.org/): `type(scope): subject`, with the subject in lowercase. Allowed types are `feat`, `fix`, `perf`, `refactor`, `docs`, `build`, `ci`, `test`, `chore` and `revert`.

PRs are squash-merged, so the title becomes the commit and the line in the release notes. The PR's labels decide the next version and the release-note section (see `docs/releasing.md`). Mark breaking changes for self-hosters with the `breaking` label and `!` in the title, and give the upgrade step in the PR body.

## Work items
The backlog lives in `TODO.md`. Pick the lowest unblocked item, add tests, and tick the box.
