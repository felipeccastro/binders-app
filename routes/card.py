"""Card CRUD routes. Scoped to a binder via /w/<slug>/b/<binder_slug>."""

import datetime
from typing import Any

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for
from peewee import DoesNotExist

from models import Binder, Card, FieldDef, Status, User, WorkspaceMember
from services.auth import current_user, load_workspace
from services.fields import apply_form
from services.markdown import render_md
from services.relations import add_link, remove_link, related_binder_id


bp = Blueprint("card", __name__, url_prefix="/w/<slug>/b/<binder_slug>/cards")


@bp.url_value_preprocessor
def _load(endpoint: str | None, values: dict[str, Any] | None) -> None:
    if values is None:
        return
    slug = values.pop("slug", None)
    binder_slug = values.pop("binder_slug", None)
    if slug is None or binder_slug is None:
        abort(404)
    workspace = load_workspace(slug)
    try:
        binder = Binder.get(
            (Binder.workspace == workspace)
            & (Binder.slug == binder_slug)
            & (Binder.archived_at.is_null(True))
        )
    except DoesNotExist:
        abort(404)
    g.binder = binder


@bp.url_defaults
def _add_slugs(endpoint: str, values: dict[str, Any]) -> None:
    if hasattr(g, "workspace") and "slug" not in values:
        values["slug"] = g.workspace.slug
    if hasattr(g, "binder") and "binder_slug" not in values:
        values["binder_slug"] = g.binder.slug


def _board_url() -> str:
    return url_for("binder.show")


def _parse_int(raw: str | None) -> int | None:
    if not raw:
        return None
    try:
        return int(raw)
    except (TypeError, ValueError):
        return None


def _resolve_assignee(raw: str | None) -> User | None:
    uid = _parse_int(raw)
    if uid is None:
        return None
    # Must be a member of the current workspace.
    try:
        WorkspaceMember.get(
            (WorkspaceMember.workspace == g.workspace)
            & (WorkspaceMember.user == uid)
        )
    except DoesNotExist:
        return None
    try:
        return User.get_by_id(uid)
    except DoesNotExist:
        return None


def _resolve_status(raw: str | None) -> Status | None:
    sid = _parse_int(raw)
    if sid is None:
        return None
    try:
        return Status.get((Status.id == sid) & (Status.binder == g.binder))
    except DoesNotExist:
        return None


def _parse_due(raw: str | None) -> datetime.date | None:
    if not raw:
        return None
    try:
        return datetime.date.fromisoformat(raw)
    except ValueError:
        return None


@bp.route("/new", methods=["POST"])
def create() -> Any:
    user = current_user()
    title = request.form.get("title", "").strip()
    if not title:
        flash("Title is required.", "error")
        return redirect(_board_url())

    status = _resolve_status(request.form.get("status_id")) or (
        Status.select()
        .where(Status.binder == g.binder)
        .order_by(Status.position)
        .first()
    )
    assignee = _resolve_assignee(request.form.get("assignee_id"))
    due_date = _parse_due(request.form.get("due_date"))

    # Append at the end of the chosen column.
    last_pos = (
        Card.select()
        .where((Card.binder == g.binder) & (Card.status == status))
        .order_by(Card.position.desc())
        .first()
    )
    position = (last_pos.position + 1) if last_pos else 0

    card = Card.create(
        binder=g.binder,
        title=title,
        description_md=request.form.get("description", "").strip(),
        status=status,
        assignee=assignee,
        due_date=due_date,
        created_by=user,
        position=position,
    )
    for err in apply_form(card, request.form):
        flash(err, "error")
    return redirect(_board_url())


@bp.route("/<int:card_id>", methods=["POST"])
def update(card_id: int) -> Any:
    try:
        card = Card.get((Card.id == card_id) & (Card.binder == g.binder))
    except DoesNotExist:
        abort(404)

    title = request.form.get("title", "").strip()
    if title:
        card.title = title
    card.description_md = request.form.get("description", "").strip()

    status = _resolve_status(request.form.get("status_id"))
    if status:
        card.status = status

    # Empty assignee_id explicitly clears it; absent field leaves it alone.
    if "assignee_id" in request.form:
        card.assignee = _resolve_assignee(request.form.get("assignee_id"))

    if "due_date" in request.form:
        card.due_date = _parse_due(request.form.get("due_date"))

    card.updated_at = datetime.datetime.now()
    card.save()
    for err in apply_form(card, request.form):
        flash(err, "error")
    return redirect(_board_url())


@bp.route("/<int:card_id>/move", methods=["POST"])
def move(card_id: int) -> Any:
    """Drag-drop: change status and/or position. Called from SortableJS."""
    try:
        card = Card.get((Card.id == card_id) & (Card.binder == g.binder))
    except DoesNotExist:
        abort(404)

    status = _resolve_status(request.form.get("status_id"))
    if status:
        card.status = status

    # Reorder within the target column. Client sends the new ordered list.
    ordered = request.form.getlist("ordered_ids")
    if ordered:
        for pos, raw in enumerate(ordered):
            cid = _parse_int(raw)
            if cid is None:
                continue
            Card.update(position=pos).where(
                (Card.id == cid) & (Card.binder == g.binder)
            ).execute()
    else:
        card.save()

    return "", 204


@bp.route("/<int:card_id>/delete", methods=["POST"])
def delete(card_id: int) -> Any:
    try:
        card = Card.get((Card.id == card_id) & (Card.binder == g.binder))
    except DoesNotExist:
        return redirect(_board_url())
    card.delete_instance()
    return redirect(_board_url())


# ---------------------------------------------------------------------------
# Relations
# ---------------------------------------------------------------------------


def _resolve_relation_field(field_id_raw: str | None) -> FieldDef | None:
    fid = _parse_int(field_id_raw)
    if fid is None:
        return None
    try:
        f = FieldDef.get(
            (FieldDef.id == fid)
            & (FieldDef.binder == g.binder)
            & (FieldDef.type == "relation")
        )
    except DoesNotExist:
        return None
    return f


def _resolve_target_card(card_id_raw: str | None, field: FieldDef) -> Card | None:
    cid = _parse_int(card_id_raw)
    if cid is None:
        return None
    target_bid = related_binder_id(field)
    if target_bid is None:
        return None
    try:
        target = Card.get((Card.id == cid) & (Card.binder == target_bid))
    except DoesNotExist:
        return None
    # Confirm the target binder belongs to the active workspace.
    if target.binder.workspace_id != g.workspace.id:
        return None
    return target


@bp.route("/<int:card_id>/link", methods=["POST"])
def link(card_id: int) -> Any:
    try:
        card = Card.get((Card.id == card_id) & (Card.binder == g.binder))
    except DoesNotExist:
        abort(404)

    field = _resolve_relation_field(request.form.get("field_id"))
    if field is None:
        flash("Unknown relation field.", "error")
        return redirect(_board_url() + f"?card={card.id}")
    target = _resolve_target_card(request.form.get("target_card_id"), field)
    if target is None:
        flash("Couldn't link — target card not found.", "error")
        return redirect(_board_url() + f"?card={card.id}")
    if add_link(card, target, field) is None:
        flash("Couldn't create that link.", "error")
    return redirect(_board_url() + f"?card={card.id}")


@bp.route("/<int:card_id>/unlink", methods=["POST"])
def unlink(card_id: int) -> Any:
    try:
        card = Card.get((Card.id == card_id) & (Card.binder == g.binder))
    except DoesNotExist:
        abort(404)
    field = _resolve_relation_field(request.form.get("field_id"))
    target_id = _parse_int(request.form.get("target_card_id"))
    if field is None or target_id is None:
        return redirect(_board_url() + f"?card={card.id}")
    try:
        target = Card.get_by_id(target_id)
    except DoesNotExist:
        return redirect(_board_url() + f"?card={card.id}")
    remove_link(card, target, field)
    return redirect(_board_url() + f"?card={card.id}")
