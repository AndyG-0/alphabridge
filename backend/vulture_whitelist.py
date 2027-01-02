"""Reviewed vulture false positives. `make deadcode` scans this file with the code, so each name here counts as used.

Each entry is something vulture can't see being used: Flask config keys read via `app.config[...]`, ORM
columns and pydantic fields that are filled by keyword or read via `to_dict`/`model_dump`, and test fakes whose
signatures mirror a real API. Before adding a name, check it really is used. Delete entries that go stale.
Regenerate candidates with `cd backend && .venv/bin/vulture --make-whitelist`.
"""

from typing import Any

_: Any = None

# config.py: Flask settings, read as app.config["NAME"]
_.FRED_API_KEY
_.EDGAR_IDENTITY
_.ENABLE_SCHEDULER
_.MAX_CONTENT_LENGTH
_.LOG_LEVEL
_.LOG_FORMAT
_.CORS_ORIGINS
_.AUTH_MAX_FAILURES
_.AUTH_WINDOW_SECONDS
_.TRUST_PROXY

# models.py / schemas.py: DB columns, relationships and request fields, set by keyword and serialized generically
_.plan_menu
_.benchmark_proxy_ticker
_.ytd_interest
_.ytd_pay_credits
_.carrier
_.plan_code
_.oop_max
_.requires_medicare_parts
_.cost_sharing_note
_.source_note
_.trigger_source
_.sec_filing_citations_json
_.added_at
_.SELF  # CoverageChoiceIn keys
_.SPOUSE
_.spouse_retire_age  # FireQuery field read via getattr in profile_overrides()

# services: fields filled from parsed documents or LLM output
_.excess_credits  # ingestion.ParsedPension: kept on the parsed record next to the other credits; nothing reads it yet
_.quote  # research_pipeline.Citation: stored via model_dump
_.from_age  # spending.Phase: read as p["from_age"] after model_dump

# observability.py: logging.Logger.handlers assignment
_.handlers

# tests: pytest hooks and fakes whose signatures mirror the real API
_.pytest_sessionfinish
_.exitstatus
_.exclude_none
_.auto_adjust
_.demo_env
_.ident
_.do_GET
_.log_message
