from flask import Blueprint, jsonify, request

from routes._helpers import get_profile
from services import rmd as rmd_svc
from services.errors import UserError

bp = Blueprint("rmd", __name__, url_prefix="/api")


@bp.get("/rmd")
def rmd_report():
    return jsonify(rmd_svc.report(get_profile(), request.args.get("qcd", 0.0, type=float), request.args.get("return", 0.03, type=float)))


@bp.get("/rmd/inherited")
def rmd_inherited():
    try:
        out = rmd_svc.inherited_schedule(
            float(request.args["balance"]),
            int(request.args["beneficiary_age"]),
            int(request.args["death_year"]),
            request.args.get("owner_after_rbd") == "1",
            real_return=request.args.get("return", 0.03, type=float),
            eligible_designated=request.args.get("eligible") == "1",
        )
    except (KeyError, ValueError) as e:
        raise UserError("balance, beneficiary_age and death_year are required valid values") from e
    return jsonify(out)
