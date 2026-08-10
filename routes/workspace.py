"""Workspace-level routes: binder list, archive, reorder."""

from typing import Any

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from peewee import DoesNotExist

from models import (
    Binder,
    Card,
    Status,
    seed_default_statuses,
    seed_default_tags,
    seed_default_views,
    unique_binder_slug,
)
from services import portal, visibility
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

    # The dashboard widgets aggregate across the whole workspace, so it's not a
    # client surface — send a client to the portal home instead.
    if getattr(g, "workspace_role", None) == "client":
        return redirect(url_for("workspace.home", slug=g.workspace.slug))

    user = current_user()
    dashboard_row = get_or_create_dashboard(g.workspace, user)
    layout = parse_layout(dashboard_row)
    widgets = render_widgets(layout, g.workspace, user)
    has_binders = (
        Binder.select()
        .where((Binder.workspace == g.workspace) & (Binder.archived_at.is_null(True)))
        .exists()
    )
    return render_template(
        "workspace/dashboard.html",
        user=user,
        workspace=g.workspace,
        role=g.workspace_role,
        widgets=widgets,
        has_binders=has_binders,
    )


@bp.route("/home", methods=["GET"])
def home() -> Any:
    """The client portal home. Fixed layout, composed from the client's own
    card and its one-hop neighbours — see services/portal.py."""
    from flask import g

    member = getattr(g, "workspace_member", None)
    if not visibility.is_client(member):
        # Staff have the dashboard; there is nothing here for them yet.
        return redirect(url_for("workspace.dashboard", slug=g.workspace.slug))
    if not member.card_id:
        # A client account with no card sees nothing at all (visibility.py) —
        # a misconfigured invite rather than a page we can render.
        abort(403)

    user = current_user()
    return render_template(
        "workspace/home.html",
        user=user,
        workspace=g.workspace,
        role=g.workspace_role,
        **portal.home_context(g.workspace, user, member),
    )


@bp.route("/", methods=["GET"])
def show() -> Any:
    # The standalone Binders page is gone — binders live in the sidebar now
    # (with per-binder rename/archive + "New binder"). Keep this URL working by
    # sending it to the dashboard.
    return redirect(url_for("workspace.dashboard"))


def _unused_binder_list() -> Any:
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


@bp.route("/capture", methods=["POST"])
@requires("member")
def capture() -> Any:
    """Quick capture: a free-text note is triaged by the AI into a new card in
    the right binder (title/status/tag/fields inferred). Posted in the
    background from the dashboard; returns JSON for the fetch caller."""
    from flask import g, jsonify

    from services.ai import quick_capture

    user = current_user()
    text = request.form.get("text", "")
    res = quick_capture(g.workspace, user, g.workspace_role, text)

    if res.get("ok"):
        try:
            card = Card.get_by_id(res["card_id"])
            res["url"] = url_for(
                "binder.card_page",
                slug=g.workspace.slug,
                binder_slug=card.binder.slug,
                card_slug=card.slug,
            )
        except DoesNotExist:
            pass

    if request.headers.get("X-Requested-With") == "fetch":
        return jsonify(res), (200 if res.get("ok") else 422)

    # Non-JS fallback: flash + redirect back to the binder list.
    if res.get("ok"):
        flash(f"Filed “{res['title']}” in {res['binder']}.", "success")
    else:
        flash(res.get("error", "Capture failed."), "error")
    return redirect(url_for("workspace.dashboard"))


@bp.route("/binders/new", methods=["POST"])
@requires("admin")
def create_binder() -> Any:
    from flask import g

    name = request.form.get("name", "").strip()
    if not name:
        flash("Binder name is required.", "error")
        return redirect(url_for("workspace.dashboard"))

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
    seed_default_tags(binder)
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
    return redirect(url_for("workspace.dashboard"))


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
    return redirect(url_for("workspace.dashboard"))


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
