"""User settings. Scoped to a workspace via /w/<slug>/settings.

The only setting for now is appearance (Dark/Light mode), which is a purely
client-side preference stored in localStorage and applied to <html> before
first paint (see base.html). The page just renders the toggle UI.
"""

from typing import Any

from flask import Blueprint, abort, g, render_template, url_for

from services.auth import current_user, load_workspace


bp = Blueprint("settings", __name__, url_prefix="/w/<slug>/settings")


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


@bp.route("/")
def show() -> Any:
    return render_template("settings/show.html", workspace=g.workspace, user=current_user())
