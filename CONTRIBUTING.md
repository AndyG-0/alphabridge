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
SimpleFIN or notification keys are configured. The access token is a fixed demo value printed on the PR; never
put real keys, accounts or statements into a preview.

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

PRs are squash-merged, so the title becomes the commit and decides the next version (see `docs/releasing.md`). Mark breaking changes for self-hosters with `!`, and give the upgrade step in a `BREAKING CHANGE:` footer.

## Work items
The backlog lives in `TODO.md`. Pick the lowest unblocked item, add tests, and tick the box.
