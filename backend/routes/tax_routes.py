from flask import Blueprint, jsonify, request

from routes._helpers import get_profile
from services import tax

bp = Blueprint("tax", __name__, url_prefix="/api")


@bp.get("/tax/estimate")
def tax_estimate():
    try:
        return jsonify(tax.estimate(request.args.to_dict(), get_profile()))
    except ValueError:
        return jsonify(error="numeric query parameters expected"), 400
