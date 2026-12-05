"""Physical assets (P19): homes, rentals, vehicles, land, a business stake."""

from flask import Blueprint, jsonify, request

import db
from models import Asset, Liability
from routes._helpers import get_profile
from schemas import AssetIn
from services import ingestion, planner

bp = Blueprint("assets", __name__, url_prefix="/api")


def _check_loan(s, data: dict):
    lid = data.get("liability_id")
    if lid is not None and s.get(Liability, lid) is None:
        return jsonify(error="linked loan not found"), 400
    return None


@bp.get("/assets")
def asset_list():
    return jsonify(planner.assets_overview(get_profile()))


@bp.post("/assets")
def asset_create():
    data = AssetIn.model_validate(request.get_json(force=True)).with_defaults()
    s = db.session()
    if bad := _check_loan(s, data):
        return bad
    x = Asset(**data)
    s.add(x)
    s.flush()
    ingestion.snapshot_net_worth(s)
    s.commit()
    return jsonify(x.to_dict()), 201


@bp.put("/assets/<int:aid>")
def asset_update(aid):
    data = AssetIn.model_validate(request.get_json(force=True)).with_defaults()
    s = db.session()
    x = s.get(Asset, aid)
    if x is None:
        return jsonify(error="not found"), 404
    if bad := _check_loan(s, data):
        return bad
    for k, v in data.items():
        setattr(x, k, v)
    s.flush()
    ingestion.snapshot_net_worth(s)
    s.commit()
    return jsonify(x.to_dict())


@bp.delete("/assets/<int:aid>")
def asset_delete(aid):
    s = db.session()
    x = s.get(Asset, aid)
    if x:
        s.delete(x)
        s.flush()
        ingestion.snapshot_net_worth(s)
        s.commit()
    return "", 204


@bp.get("/assets/<int:aid>/sale-preview")
def asset_sale_preview(aid):
    x = db.session().get(Asset, aid)
    if x is None:
        return jsonify(error="not found"), 404
    year = request.args.get("year", type=int)
    other = request.args.get("other_income", default=0.0, type=float)
    return jsonify(planner.asset_sale_preview(get_profile(), x, sale_year=year, other_income=max(other or 0.0, 0.0)))
