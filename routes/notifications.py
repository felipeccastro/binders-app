"""Notifications page + mark-read endpoints."""

from typing import Any

from flask import Blueprint, abort, g, redirect, render_template, request, url_for
from peewee import DoesNotExist

from models import Notification
from services import billing
from services.auth import current_user, load_workspace
from services.notifications import (
    headline,
    list_for_user,
    mark_all_read,
    mark_read,
)


bp = Blueprint("notifications", __name__, url_prefix="/w/<slug>/notifications")


@bp.url_value_preprocessor
def _load(endpoint: str | None, values: dict[str, Any] | None) -> None:
    if values is None or "slug" not in values:
        return
    slug = values.pop("slug")
    load_workspace(slug)


@bp.url_defaults
def _add_slug(endpoint: str, values: dict[str, Any]) -> None:
    if hasattr(g, "workspace") and "slug" not in values:
        values["slug"] = g.workspace.slug


@bp.before_request
def _hide_from_solo_workspaces() -> Any:
    """A workspace of one has no notifications surface at all.

    Nothing here can fire without a second person, so the nav drops the link
    (see _layouts/shell.html) and a stale bookmark 404s rather than landing on
    a page that will always be empty. Rows already written stay put and the
    page comes back the moment someone else joins.
    """
    if hasattr(g, "workspace") and billing.is_solo(g.workspace):
        abort(404)
    return None


@bp.route("/", methods=["GET"])
def show() -> Any:
    user = current_user()
    rows = list_for_user(user, workspace=g.workspace)
    return render_template(
        "workspace/notifications.html",
        user=user,
        workspace=g.workspace,
        role=g.workspace_role,
        notifications=rows,
        headline=headline,
    )


@bp.route("/<int:notification_id>/read", methods=["POST"])
def read(notification_id: int) -> Any:
    user = current_user()
    mark_read(user, notification_id)
    # Where to land? Either the card (if any) or back to /notifications.
    try:
        n = Notification.get(
            (Notification.id == notification_id) & (Notification.user == user)
        )
    except DoesNotExist:
        return redirect(url_for("notifications.show"))
    if n.card_id:
        card = n.card
        return redirect(
            url_for(
                "binder.card_page",
                slug=g.workspace.slug,
                binder_slug=card.binder.slug,
                card_slug=card.slug,
            )
        )
    return redirect(url_for("notifications.show"))


@bp.route("/read-all", methods=["POST"])
def read_all() -> Any:
    mark_all_read(current_user(), workspace=g.workspace)
    return redirect(url_for("notifications.show"))
