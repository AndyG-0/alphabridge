# Single entry point for local dev and CI. `make check` is exactly what CI runs.
SHELL := /bin/bash
VENV  := backend/.venv
PY    := $(VENV)/bin/python
BE    := cd backend && . .venv/bin/activate &&
FE    := cd frontend &&

.DEFAULT_GOAL := help
.PHONY: help setup lock lock-check dev test test-be test-fe cov lint fmt typecheck audit deadcode e2e check ci hooks release release-plan clean

help: ## list targets
	@grep -E '^[a-z-]+:.*##' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  %-10s %s\n", $$1, $$2}'

setup: ## create venv, install backend + frontend deps
	cd backend && (test -d .venv || uv venv --python 3.12) && . .venv/bin/activate && uv pip install -r requirements-dev.txt
	$(FE) npm ci

LOCK  := uv pip compile --universal --python-version 3.12 --generate-hashes --quiet --custom-compile-command "make lock"

lock: ## re-resolve backend/requirements*.txt from the .in files (UPGRADE=1 to take newer versions)
	cd backend && $(LOCK) $(if $(UPGRADE),--upgrade) requirements.in -o requirements.txt
	cd backend && $(LOCK) $(if $(UPGRADE),--upgrade) requirements-dev.in -o requirements-dev.txt

lock-check: lock ## fail if the lockfiles are stale relative to the .in files
	git diff --exit-code -- backend/requirements.txt backend/requirements-dev.txt

dev: ## hot-reload Flask + Vite
	./dev.sh

test-be:
	$(BE) pytest -q -n auto
test-fe:
	$(FE) npm run test --silent
test: test-be test-fe ## run all tests

cov: ## tests with coverage thresholds
	$(BE) pytest -q -n auto --cov --cov-report=term:skip-covered --cov-report=xml
	$(FE) npm run test:cov --silent

lint: ## ruff + eslint + format checks
	$(BE) ruff check . && ruff format --check .
	$(FE) npm run lint --silent && npm run format:check --silent

fmt: ## auto-format everything
	$(BE) ruff check . --fix && ruff format .
	$(FE) npm run format --silent

typecheck: ## mypy + tsc
	$(BE) mypy .
	$(FE) npm run typecheck --silent

audit: ## security scans (bandit, pip-audit, npm audit; hadolint/gitleaks/trivy when installed)
	$(BE) bandit -q -r . -c pyproject.toml --severity-level medium
	$(BE) python ../scripts/pip_audit.py  # timeboxed ignores: backend/pip-audit-ignore.toml
	$(FE) npm run audit --silent
	@command -v hadolint >/dev/null && hadolint backend/Dockerfile frontend/Dockerfile || echo 'hadolint not installed: skipped (brew install hadolint)'
	@command -v gitleaks >/dev/null && gitleaks detect --no-banner --redact || echo 'gitleaks not installed: skipped (brew install gitleaks)'
	@command -v trivy >/dev/null && trivy fs --scanners vuln,secret,misconfig --severity HIGH,CRITICAL --exit-code 1 --skip-dirs backend/.venv,frontend/node_modules . || echo 'trivy not installed: skipped (brew install trivy)'

# vulture settings: backend/pyproject.toml [tool.vulture]; reviewed false positives: backend/vulture_whitelist.py
deadcode: ## vulture (fails on dead Python code) + knip (advisory)
	$(BE) vulture
	-$(FE) npm run deadcode --silent

e2e: ## Playwright smoke + axe on seeded data (desktop + mobile)
	$(FE) npx playwright test

check: lock-check lint typecheck cov audit deadcode ## what CI runs
	$(FE) npm run build --silent

ci: check

release: ## promote the commit tagged edge to stable (VERSION=X.Y.Z overrides the bump from PR labels)
	gh workflow run promote.yml --ref main -f channel=stable $(if $(VERSION),-f version=$(VERSION))

release-plan: ## dry run: the next stable version and what would be tagged (needs gh)
	RELEASE_TEST_CHANNEL=false scripts/release.sh stable --dry-run $(if $(VERSION),--version $(VERSION))

hooks: ## install git pre-commit hooks
	$(VENV)/bin/pre-commit install --install-hooks
	$(VENV)/bin/pre-commit install --hook-type pre-push

clean:
	rm -rf backend/.pytest_cache backend/.mypy_cache backend/.ruff_cache backend/htmlcov backend/.coverage frontend/dist frontend/coverage
