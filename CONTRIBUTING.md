# Contributing

## Setup
```sh
cd backend && uv venv && source .venv/bin/activate && uv pip install -r requirements-dev.txt && cd ..
cd frontend && npm install && cd ..
make hooks      # pre-commit (lint, secrets, private data) and pre-push (types, tests)
./dev.sh        # Flask on :5001 + Vite on :5419 with hot reload
```

Demo data: `cd backend && python -m seed`. Build the container stack from source with `podman compose up --build`.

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
