<!-- Title: a Conventional Commit, e.g. `feat(planner): add Roth ladder look-ahead` or `fix(ingest): handle Chase CSV footer`.
     Squash-merge uses it as the commit message, and `make release` reads it: feat -> minor, anything else -> patch, `!` or a
     "BREAKING CHANGE:" footer -> major (minor while on 0.x). Release notes list feat/fix/perf/revert/build/docs; ci/test/chore/refactor are left out. -->

## What / why

## Checklist
- [ ] `make check` passes locally
- [ ] Tests added/updated (property/golden tests for numeric code)
- [ ] No arithmetic delegated to the LLM; tax/IRS/SSA constants live in versioned data files with a source
- [ ] Migration added if models changed (downgrade path works; the entrypoint backs up SQLite before upgrading)
- [ ] Breaking change for self-hosters (env vars, volumes, ports, removed endpoints)? Say so in the title (`!`) and describe the upgrade step
- [ ] `TODO.md` item ticked
