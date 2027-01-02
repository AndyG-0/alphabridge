"""Layering rules and route/chat-tool parity checks (#127)."""

import ast
import json
from datetime import date
from pathlib import Path

from services import chat_tools


def test_services_never_import_routes():
    services_dir = Path(__file__).resolve().parents[1] / "services"
    violations: list[str] = []
    for path in sorted(services_dir.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module and (node.module == "routes" or node.module.startswith("routes.")):
                violations.append(f"{path.name}:{node.lineno}: from {node.module} import ...")
            elif isinstance(node, ast.Import):
                violations.extend(
                    f"{path.name}:{node.lineno}: import {alias.name}" for alias in node.names if alias.name == "routes" or alias.name.startswith("routes.")
                )
    assert violations == [], "services/ must not import routes/:\n" + "\n".join(violations)


def _seed_parity_data(client):
    import db
    from models import AllowedPlanMenu, CoverageOption, Holding, Pension, PlannedEvent, Scenario, SpendingGoal

    client.put(
        "/api/profile",
        json={
            "birth_date": "1981-03-01",
            "target_retirement_age": 55,
            "annual_income": 150000,
            "monthly_expenses_current": 5000,
            "monthly_expenses_retirement": 4500,
            "monthly_contribution": 2000,
            "social_security_monthly": 2500,
            "state": "AZ",
        },
    )
    a_tax = client.post("/api/accounts", json={"name": "Brokerage", "tax_bucket": "TAXABLE_BROKERAGE"}).get_json()
    a_401 = client.post("/api/accounts", json={"name": "401k", "tax_bucket": "PRE_TAX_401K", "is_current_employer_plan": True}).get_json()
    with client.application.app_context():
        s = db.session()
        s.add(Holding(account_id=a_tax["id"], symbol="VTI", shares=2000, cost_basis_total=400_000, market_value=600_000))
        s.add(Holding(account_id=a_401["id"], symbol="EXP", name="Expensive Fund", shares=1000, cost_basis_total=300_000, market_value=400_000))
        s.add(AllowedPlanMenu(account_id=a_401["id"], ticker_or_cusip="EXP", fund_name="Expensive Fund", asset_class="US_EQUITY", expense_ratio=0.006))
        s.add(AllowedPlanMenu(account_id=a_401["id"], ticker_or_cusip="IDX", fund_name="Index Fund", asset_class="US_EQUITY", expense_ratio=0.0003))
        s.add(
            Pension(
                owner="SELF",
                name="Cash Balance",
                plan_balance=150_000,
                as_of=date(2026, 1, 1),
                interest_credit_rate=0.045,
                pay_credit_pct=0.05,
                covered_pay_annual=150_000,
                start_age=65,
            )
        )
        s.add(PlannedEvent(name="Car", kind="PURCHASE", amount=35_000, start_year=2030))
        s.add(Scenario(name="Retire 58", overrides={"target_retirement_age": 58}, shock=0.0))
        s.add(CoverageOption(name="Retiree Plan", category="PRE_MEDICARE", premium_by_year={"2027": 400}))
        s.add(SpendingGoal(name="Travel", category="travel", annual_amount=10_000, end_value=10))
        s.commit()
    return a_401["id"]


def test_route_and_chat_tool_parity(client, monkeypatch):
    from services import cash_optimizer, market_data

    aid = _seed_parity_data(client)
    monkeypatch.setattr(
        market_data,
        "market_inputs",
        lambda _fred_key: (cash_optimizer.MarketInputs(0.045, 0.042, 0.028, 22.0, 18.0, 0.02), ["stub"]),
    )

    with client.application.app_context():
        # FIRE default (with pension) and clamped what-if overrides
        route_fire = client.get("/api/planner/fire?sims=5000").get_json()
        tool_fire = json.loads(chat_tools.dispatch("run_fire_scenario", {}))
        assert tool_fire["success_rate"] == route_fire["success_rate"]
        assert tool_fire["bridge_success_rate"] == route_fire["bridge_success_rate"]

        route_clamped = client.get("/api/planner/fire?retire_age=200&ss_claim_age=10&spend=-500&sims=5000").get_json()
        tool_clamped = json.loads(chat_tools.dispatch("run_fire_scenario", {"retire_age": 200, "ss_claim_age": 10, "monthly_expenses_retirement": -500}))
        assert tool_clamped["assumptions_used"]["retire_age"] == 75
        assert tool_clamped["assumptions_used"]["ss_claim_age"] == 62
        assert tool_clamped["assumptions_used"]["monthly_expenses_retirement"] == 0
        assert tool_clamped["success_rate"] == route_clamped["success_rate"]

        # Null rule_of_55 from chat/MCP tool calls defaults to False instead of failing validation
        tool_null_r55 = json.loads(chat_tools.dispatch("run_fire_scenario", {"rule_of_55": None}))
        assert "error" not in tool_null_r55
        assert tool_null_r55["success_rate"] == route_fire["success_rate"]

        # Events
        assert json.loads(chat_tools.dispatch("get_planned_events", {})) == client.get("/api/planner/events").get_json()

        # Scenarios & compare
        assert json.loads(chat_tools.dispatch("list_scenarios", {})) == client.get("/api/planner/scenarios").get_json()
        route_cmp = client.get("/api/planner/scenarios/compare?ids=1&presets=spend_up_10&sims=1500").get_json()
        tool_cmp = json.loads(chat_tools.dispatch("compare_scenarios", {"ids": [1], "presets": ["spend_up_10"]}))
        assert tool_cmp == route_cmp

        # Cash signal
        route_cash = client.get("/api/planner/cash").get_json()
        tool_cash = json.loads(chat_tools.dispatch("get_cash_signal", {}))
        assert tool_cash["score"] == route_cash["score"]
        assert tool_cash["signal"] == route_cash["signal"]
        assert tool_cash["deploy_now"] == route_cash["deploy_now"]

        # Coverage options
        assert json.loads(chat_tools.dispatch("get_coverage_options", {})) == client.get("/api/coverage-options").get_json()

        # Spending goals
        route_goals = client.get("/api/spending-goals").get_json()
        tool_goals = json.loads(chat_tools.dispatch("get_spending_goals", {}))
        assert {k: tool_goals[k] for k in route_goals} == route_goals

        # RMD
        route_rmd = client.get("/api/rmd?qcd=5000").get_json()
        tool_rmd = json.loads(chat_tools.dispatch("get_rmd_projection", {"qcd_annual": 5000}))
        assert tool_rmd == route_rmd

        # Early access
        route_ea = client.get("/api/early-access").get_json()
        tool_ea = json.loads(chat_tools.dispatch("get_early_access", {}))
        assert tool_ea["accounts"] == route_ea["accounts"]

        # Tax estimate
        route_tax = client.get("/api/tax/estimate?ordinary=120000&qualified=10000").get_json()
        tool_tax = json.loads(chat_tools.dispatch("get_tax_estimate", {"ordinary": 120000, "qualified": 10000}))
        assert tool_tax == route_tax

        # 401(k) menu grade
        route_menu = client.get(f"/api/planner/menu-grade/{aid}").get_json()
        tool_menu = json.loads(chat_tools.dispatch("grade_401k_menu", {"account_id": aid}))
        assert tool_menu == route_menu
