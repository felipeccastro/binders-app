"""User settings. Scoped to a workspace via /w/<slug>/settings.

Appearance (Dark/Light mode — a purely client-side preference stored in
localStorage and applied to <html> before first paint, see base.html), changing
the account password, and — for admins — a pointer at the workspace's plan,
which lives on its own page (routes/billing.py) because everything it does
happens over at Stripe.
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

from services import billing
from services.auth import current_user, load_workspace, role_at_least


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
        had_password = user.has_password
        new = request.form.get("new_password", "")
        confirm = request.form.get("confirm_password", "")

        error = None
        if had_password:
            # Existing local password → must prove the current one.
            current = request.form.get("current_password", "")
            if not check_password_hash(user.password, current):
                error = "Your current password is incorrect."
            elif new == current:
                error = "Your new password must be different from your current one."
        # Google-only accounts (no local password) skip that check and just set one.
        if error is None:
            error = _password_error(new)
        if error is None and new != confirm:
            error = "Those passwords don't match."

        if error:
            flash(error, "error")
        else:
            user.password = generate_password_hash(new)
            user.save()
            flash(
                "Your password has been updated."
                if had_password
                else "Password set — you can now sign in with email or with Google.",
                "success",
            )
        # POST/redirect/GET so a refresh doesn't resubmit the form.
        return redirect(url_for("settings.show", slug=g.workspace.slug))

    # Only admins can act on billing, so only they get told what the plan is.
    plan = None
    if role_at_least(g.workspace_role, "admin"):
        plan = billing.plan_label(billing.for_workspace(g.workspace))

    return render_template(
        "settings/show.html", workspace=g.workspace, user=user, plan=plan
    )
