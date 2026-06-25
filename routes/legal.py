"""Public legal pages: Terms of Service and Privacy Policy.

These are static, publicly reachable pages (no login required). The effective
date is centralised here so both pages and any references stay in sync.
"""

from typing import Any

from flask import Blueprint, render_template

from services.auth import public


bp = Blueprint("legal", __name__)

# Update whenever the substance of either document changes.
EFFECTIVE_DATE = "June 25, 2026"


@bp.route("/terms")
@public
def terms() -> Any:
    return render_template("legal/terms.html", effective_date=EFFECTIVE_DATE)


@bp.route("/privacy")
@public
def privacy() -> Any:
    return render_template("legal/privacy.html", effective_date=EFFECTIVE_DATE)
