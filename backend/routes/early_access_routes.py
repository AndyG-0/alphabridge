from flask import Blueprint, jsonify, request

from routes._helpers import get_profile
from services import early_access as ea
from services.errors import UserError

bp = Blueprint("early_access", __name__, url_prefix="/api")


@bp.get("/early-access")
def early_access():
    accounts = ea.accounts_report(get_profile())
    return jsonify(accounts=accounts, exceptions=ea.exceptions(), penalty_rate=0.10, retrieved_on=ea.retrieved_on().isoformat())


@bp.get("/early-access/sepp")
def sepp():
    try:
        out = ea.sepp_payment(
            float(request.args["balance"]),
            int(request.args["age"]),
            float(request.args.get("rate", 0.05)),
            request.args.get("method", "amortization"),
            request.args.get("table", "single"),
            request.args.get("mid_term_rate", type=float),
        )
    except KeyError as e:
        raise UserError("balance and age are required") from e
    except ValueError as e:
        raise UserError(str(e)) from e
    return jsonify(out)


@bp.post("/early-access/roth-order")
def roth_order():
    b = request.get_json(silent=True) or {}
    try:
        return jsonify(
            ea.roth_ordering(
                float(b.get("contributions", 0)),
                [{"year": int(c["year"]), "amount": float(c["amount"])} for c in b.get("conversions", [])],
                float(b.get("earnings", 0)),
                float(b["withdraw"]),
                float(b["age"]),
                int(b["year"]),
                int(b["roth_open_year"]),
            )
        )
    except (KeyError, ValueError, TypeError) as e:
        raise UserError("withdraw, age, year and roth_open_year are required valid values") from e
