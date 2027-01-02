from flask import Blueprint, jsonify, request
from pydantic import ValidationError

import db
from models import SpendingGoal
from routes._helpers import get_profile
from schemas import SpendingGoalIn
from services import planner
from services import spending_goals as goals_svc

bp = Blueprint("spending_goals", __name__, url_prefix="/api")


def _payload():
    try:
        return SpendingGoalIn.model_validate(request.get_json(force=True)).model_dump(), None
    except ValidationError as e:
        return None, (jsonify(error=e.errors(include_url=False, include_context=False)), 422)


@bp.get("/spending-goals")
def goals_list():
    return jsonify(goals_svc.goals_summary(get_profile()))


@bp.get("/spending-goals/presets")
def goals_presets():
    return jsonify(goals_svc.presets())


@bp.get("/spending-goals/impact")
def goals_impact():
    return jsonify(planner.spending_goals_impact(get_profile(), n_sims=int(request.args.get("n_sims", 2000))))


@bp.post("/spending-goals")
def goals_create():
    data, err = _payload()
    if err:
        return err
    s = db.session()
    g = SpendingGoal(**data)
    s.add(g)
    s.commit()
    return jsonify(g.to_dict()), 201


@bp.put("/spending-goals/<int:gid>")
def goals_update(gid):
    data, err = _payload()
    if err:
        return err
    s = db.session()
    g = s.get(SpendingGoal, gid)
    if g is None:
        return jsonify(error="not found"), 404
    for k, v in data.items():
        setattr(g, k, v)
    s.commit()
    return jsonify(g.to_dict())


@bp.delete("/spending-goals/<int:gid>")
def goals_delete(gid):
    s = db.session()
    g = s.get(SpendingGoal, gid)
    if g is None:
        return jsonify(error="not found"), 404
    s.delete(g)
    s.commit()
    return "", 204
