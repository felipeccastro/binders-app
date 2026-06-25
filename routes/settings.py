"""User settings. Scoped to a workspace via /w/<slug>/settings.

Two settings for now: appearance (Dark/Light mode — a purely client-side
preference stored in localStorage and applied to <html> before first paint,
see base.html) and changing the account password.
"""

from typing import Any

from flask import (
    Blueprint,
    abort,
    flash,
    g,
    redirect,
    render_template,
    request,
    url_for,
)
from werkzeug.security import check_password_hash, generate_password_hash

from services.auth import current_user, load_workspace


bp = Blueprint("settings", __name__, url_prefix="/w/<slug>/settings")

_MIN_PASSWORD_LEN = 8


def _password_error(password: str) -> str | None:
    if len(password) < _MIN_PASSWORD_LEN:
        return f"New password must be at least {_MIN_PASSWORD_LEN} characters."
    if not any(c.isalpha() for c in password) or not any(c.isdigit() for c in password):
        return "New password must include at least one letter and one number."
    return None


@bp.url_value_preprocessor
def _load(endpoint: str | None, values: dict[str, Any] | None) -> None:
    if values is None:
        return
    slug = values.pop("slug", None)
    if slug is None:
        abort(404)
    load_workspace(slug)


@bp.url_defaults
def _add_slug(endpoint: str, values: dict[str, Any]) -> None:
    if hasattr(g, "workspace") and "slug" not in values:
        values["slug"] = g.workspace.slug


@bp.route("/", methods=["GET", "POST"])
def show() -> Any:
    user = current_user()

    if request.method == "POST":
        current = request.form.get("current_password", "")
        new = request.form.get("new_password", "")
        confirm = request.form.get("confirm_password", "")

        if not check_password_hash(user.password, current):
            flash("Your current password is incorrect.", "error")
        elif (err := _password_error(new)):
            flash(err, "error")
        elif new != confirm:
            flash("Those passwords don't match.", "error")
        elif new == current:
            flash("Your new password must be different from your current one.", "error")
        else:
            user.password = generate_password_hash(new)
            user.save()
            flash("Your password has been updated.", "success")
        # POST/redirect/GET so a refresh doesn't resubmit the form.
        return redirect(url_for("settings.show", slug=g.workspace.slug))

    return render_template("settings/show.html", workspace=g.workspace, user=user)
