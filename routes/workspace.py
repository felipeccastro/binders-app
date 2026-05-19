"""Workspace-level routes: binder list, archive, reorder."""

from typing import Any

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from peewee import DoesNotExist

from models import (
    Binder,
    Card,
    Status,
    seed_default_statuses,
    seed_default_views,
    unique_binder_slug,
)
from services.auth import current_user, load_workspace, requires
from services.dashboard import (
    get_or_create_dashboard,
    parse_layout,
    render_widgets,
)


bp = Blueprint("workspace", __name__, url_prefix="/w/<slug>")


@bp.url_value_preprocessor
def _load(endpoint: str | None, values: dict[str, Any] | None) -> None:
    if values is None or "slug" not in values:
        return
    slug = values.pop("slug")
    load_workspace(slug)


@bp.url_defaults
def _add_slug(endpoint: str, values: dict[str, Any]) -> None:
    # Auto-inject the current workspace's slug into url_for calls inside
    # workspace-scoped routes.
    from flask import current_app, g

    if "slug" in values or not hasattr(g, "workspace"):
        return
    if endpoint and endpoint.split(".")[0] in current_app.blueprints:
        bp = current_app.blueprints[endpoint.split(".")[0]]
        if bp.url_prefix and "<slug>" in bp.url_prefix:
            values["slug"] = g.workspace.slug


def _open_binders():
    from flask import g

    return list(
        Binder.select()
        .where((Binder.workspace == g.workspace) & (Binder.archived_at.is_null(True)))
        .order_by(Binder.position, Binder.id)
    )


@bp.route("/dashboard", methods=["GET"])
def dashboard() -> Any:
    from flask import g

    user = current_user()
    dashboard_row = get_or_create_dashboard(g.workspace, user)
    layout = parse_layout(dashboard_row)
    widgets = render_widgets(layout, g.workspace, user)
    return render_template(
        "workspace/dashboard.html",
        user=user,
        workspace=g.workspace,
        role=g.workspace_role,
        widgets=widgets,
    )


@bp.route("/", methods=["GET"])
def show() -> Any:
    from flask import g

    user = current_user()
    binders = _open_binders()
    # Card counts per binder for the list view.
    counts: dict[int, int] = {}
    for b in binders:
        counts[b.id] = (
            Card.select()
            .where((Card.binder == b) & (Card.archived_at.is_null(True)))
            .count()
        )
    return render_template(
        "workspace/show.html",
        user=user,
        workspace=g.workspace,
        binders=binders,
        binder_counts=counts,
        role=g.workspace_role,
    )


@bp.route("/binders/new", methods=["POST"])
@requires("admin")
def create_binder() -> Any:
    from flask import g

    name = request.form.get("name", "").strip()
    if not name:
        flash("Binder name is required.", "error")
        return redirect(url_for("workspace.show"))

    user = current_user()
    last = (
        Binder.select()
        .where(Binder.workspace == g.workspace)
        .order_by(Binder.position.desc())
        .first()
    )
    position = (last.position + 1) if last else 0

    binder = Binder.create(
        workspace=g.workspace,
        slug=unique_binder_slug(g.workspace, name),
        name=name,
        icon="folder",
        position=position,
        created_by=user,
    )
    seed_default_statuses(binder)
    seed_default_views(binder)
    return redirect(url_for("binder.show", binder_slug=binder.slug))


@bp.route("/binders/<int:binder_id>/rename", methods=["POST"])
@requires("admin")
def rename_binder(binder_id: int) -> Any:
    from flask import g

    try:
        binder = Binder.get(
            (Binder.id == binder_id) & (Binder.workspace == g.workspace)
        )
    except DoesNotExist:
        abort(404)
    name = request.form.get("name", "").strip()
    if name:
        binder.name = name
        binder.save()
    return redirect(url_for("workspace.show"))


@bp.route("/binders/<int:binder_id>/archive", methods=["POST"])
@requires("admin")
def archive_binder(binder_id: int) -> Any:
    from flask import g
    import datetime

    try:
        binder = Binder.get(
            (Binder.id == binder_id) & (Binder.workspace == g.workspace)
        )
    except DoesNotExist:
        abort(404)
    binder.archived_at = datetime.datetime.now()
    binder.save()
    return redirect(url_for("workspace.show"))


@bp.route("/binders/reorder", methods=["POST"])
@requires("admin")
def reorder_binders() -> Any:
    """Accept a list of binder ids in the new order."""
    from flask import g

    ids = request.form.getlist("binder_id")
    for position, raw_id in enumerate(ids):
        try:
            bid = int(raw_id)
        except ValueError:
            continue
        Binder.update(position=position).where(
            (Binder.id == bid) & (Binder.workspace == g.workspace)
        ).execute()
    # 204 because this is fired from JS (SortableJS) without a redirect.
    return "", 204
