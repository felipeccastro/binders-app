"""Binder routes: board view + status settings."""

import json
from typing import Any

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for
from peewee import DoesNotExist

from models import Binder, Card, FieldDef, FieldValue, Status, User
from services.auth import current_user, load_workspace, requires
from services.fields import (
    VALID_TYPES,
    build_config,
    config_for,
    get_values_for_cards,
    list_fields,
    serialize_select_options,
    unique_field_key,
)
from services.markdown import render_md


bp = Blueprint("binder", __name__, url_prefix="/w/<slug>/b/<binder_slug>")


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
        # Only add binder_slug for endpoints that need it (in this blueprint).
        from flask import current_app

        if endpoint:
            bp_name = endpoint.split(".")[0]
            if bp_name in current_app.blueprints:
                prefix = current_app.blueprints[bp_name].url_prefix or ""
                if "<binder_slug>" in prefix:
                    values["binder_slug"] = g.binder.slug


def _workspace_users():
    """Members of the current workspace, for assignee dropdowns."""
    from models import WorkspaceMember

    return list(
        User.select()
        .join(WorkspaceMember, on=(WorkspaceMember.user == User.id))
        .where(WorkspaceMember.workspace == g.workspace)
        .order_by(User.name)
    )


@bp.route("/", methods=["GET"])
def board() -> Any:
    user = current_user()
    statuses = list(
        Status.select()
        .where(Status.binder == g.binder)
        .order_by(Status.position, Status.id)
    )
    cards = list(
        Card.select()
        .where((Card.binder == g.binder) & (Card.archived_at.is_null(True)))
        .order_by(Card.position, Card.id)
    )
    cards_by_status: dict[int | None, list[Card]] = {s.id: [] for s in statuses}
    cards_by_status[None] = []  # cards with NULL status
    for c in cards:
        cards_by_status.setdefault(
            c.status_id if c.status_id else None, []
        ).append(c)
    fields = list_fields(g.binder)
    values_by_card = get_values_for_cards(cards)
    field_configs = {f.id: config_for(f) for f in fields}
    return render_template(
        "binder/board.html",
        user=user,
        workspace=g.workspace,
        binder=g.binder,
        statuses=statuses,
        cards_by_status=cards_by_status,
        users=_workspace_users(),
        role=g.workspace_role,
        render_md=render_md,
        fields=fields,
        values_by_card=values_by_card,
        field_configs=field_configs,
    )


@bp.route("/settings", methods=["GET"])
@requires("admin")
def settings() -> Any:
    user = current_user()
    statuses = list(
        Status.select()
        .where(Status.binder == g.binder)
        .order_by(Status.position, Status.id)
    )
    fields = list_fields(g.binder)
    field_options_text = {
        f.id: serialize_select_options(config_for(f).get("options", []))
        for f in fields
    }
    field_configs = {f.id: config_for(f) for f in fields}
    return render_template(
        "binder/settings.html",
        user=user,
        workspace=g.workspace,
        binder=g.binder,
        statuses=statuses,
        fields=fields,
        field_options_text=field_options_text,
        field_configs=field_configs,
        valid_field_types=VALID_TYPES,
        role=g.workspace_role,
    )


# ---------------------------------------------------------------------------
# Status CRUD
# ---------------------------------------------------------------------------


_VALID_COLORS = {"gray", "blue", "green", "orange", "red", "purple", "pink"}
_VALID_CATEGORIES = {"open", "in_progress", "done", "archived"}


@bp.route("/statuses/new", methods=["POST"])
@requires("admin")
def create_status() -> Any:
    name = request.form.get("name", "").strip()
    color = request.form.get("color", "gray")
    category = request.form.get("category", "open")
    if not name:
        flash("Status name is required.", "error")
        return redirect(url_for("binder.settings"))
    if color not in _VALID_COLORS:
        color = "gray"
    if category not in _VALID_CATEGORIES:
        category = "open"

    last = (
        Status.select()
        .where(Status.binder == g.binder)
        .order_by(Status.position.desc())
        .first()
    )
    position = (last.position + 1) if last else 0
    Status.create(
        binder=g.binder, name=name, color=color, category=category, position=position
    )
    return redirect(url_for("binder.settings"))


@bp.route("/statuses/<int:status_id>", methods=["POST"])
@requires("admin")
def update_status(status_id: int) -> Any:
    try:
        status = Status.get(
            (Status.id == status_id) & (Status.binder == g.binder)
        )
    except DoesNotExist:
        abort(404)
    name = request.form.get("name", "").strip()
    color = request.form.get("color", status.color)
    category = request.form.get("category", status.category)
    if name:
        status.name = name
    if color in _VALID_COLORS:
        status.color = color
    if category in _VALID_CATEGORIES:
        status.category = category
    status.save()
    return redirect(url_for("binder.settings"))


@bp.route("/statuses/<int:status_id>/delete", methods=["POST"])
@requires("admin")
def delete_status(status_id: int) -> Any:
    try:
        status = Status.get(
            (Status.id == status_id) & (Status.binder == g.binder)
        )
    except DoesNotExist:
        abort(404)

    # Phase 1 rule: never leave the binder with zero statuses.
    remaining = (
        Status.select()
        .where((Status.binder == g.binder) & (Status.id != status.id))
        .count()
    )
    if remaining == 0:
        flash("Can't delete the last status — add another first.", "error")
        return redirect(url_for("binder.settings"))

    card_count = Card.select().where(Card.status == status).count()
    if card_count > 0:
        flash(
            f"Can't delete '{status.name}' — {card_count} card(s) still use it. "
            "Move them first.",
            "error",
        )
        return redirect(url_for("binder.settings"))

    status.delete_instance()
    return redirect(url_for("binder.settings"))


@bp.route("/statuses/reorder", methods=["POST"])
@requires("admin")
def reorder_statuses() -> Any:
    ids = request.form.getlist("status_id")
    for position, raw_id in enumerate(ids):
        try:
            sid = int(raw_id)
        except ValueError:
            continue
        Status.update(position=position).where(
            (Status.id == sid) & (Status.binder == g.binder)
        ).execute()
    return "", 204


# ---------------------------------------------------------------------------
# Field CRUD
# ---------------------------------------------------------------------------


@bp.route("/fields/new", methods=["POST"])
@requires("admin")
def create_field() -> Any:
    name = request.form.get("name", "").strip()
    ftype = request.form.get("type", "text")
    required = bool(request.form.get("required"))
    if not name:
        flash("Field name is required.", "error")
        return redirect(url_for("binder.settings"))
    if ftype not in VALID_TYPES:
        flash("Unknown field type.", "error")
        return redirect(url_for("binder.settings"))

    cfg = build_config(ftype, request.form)
    if ftype in ("select", "multi_select") and not cfg.get("options"):
        flash("Add at least one option for a select field.", "error")
        return redirect(url_for("binder.settings"))

    last = (
        FieldDef.select()
        .where(FieldDef.binder == g.binder)
        .order_by(FieldDef.position.desc())
        .first()
    )
    position = (last.position + 1) if last else 0

    FieldDef.create(
        binder=g.binder,
        key=unique_field_key(g.binder, name),
        name=name,
        type=ftype,
        position=position,
        config_json=json.dumps(cfg),
        required=required,
    )
    return redirect(url_for("binder.settings"))


@bp.route("/fields/<int:field_id>", methods=["POST"])
@requires("admin")
def update_field(field_id: int) -> Any:
    try:
        field = FieldDef.get(
            (FieldDef.id == field_id) & (FieldDef.binder == g.binder)
        )
    except DoesNotExist:
        abort(404)

    name = request.form.get("name", "").strip()
    if name:
        field.name = name
    field.required = bool(request.form.get("required"))
    # Type changes wipe stored values for that field — keep simple by NOT
    # allowing type edits in Phase 2. Only name/required/config can change.
    cfg = build_config(field.type, request.form)
    if field.type in ("select", "multi_select"):
        if not cfg.get("options"):
            flash("Select fields need at least one option.", "error")
            return redirect(url_for("binder.settings"))
        # If options were removed, clear any FieldValues referring to them.
        allowed = {o["value"] for o in cfg["options"]}
        _drop_orphaned_select_values(field, allowed)
    field.config_json = json.dumps(cfg)
    field.save()
    return redirect(url_for("binder.settings"))


def _drop_orphaned_select_values(field: FieldDef, allowed: set[str]) -> None:
    """Remove FieldValue rows whose stored option is no longer in `allowed`."""
    if field.type == "select":
        for fv in FieldValue.select().where(FieldValue.field == field):
            if fv.value_text and fv.value_text not in allowed:
                fv.delete_instance()
        return
    if field.type == "multi_select":
        for fv in FieldValue.select().where(FieldValue.field == field):
            if not fv.value_json:
                continue
            try:
                items = json.loads(fv.value_json)
            except json.JSONDecodeError:
                items = []
            kept = [i for i in items if i in allowed]
            if kept == items:
                continue
            if kept:
                fv.value_json = json.dumps(kept)
                fv.save()
            else:
                fv.delete_instance()


@bp.route("/fields/<int:field_id>/delete", methods=["POST"])
@requires("admin")
def delete_field(field_id: int) -> Any:
    try:
        field = FieldDef.get(
            (FieldDef.id == field_id) & (FieldDef.binder == g.binder)
        )
    except DoesNotExist:
        abort(404)
    field.delete_instance()  # FieldValue rows cascade via FK
    return redirect(url_for("binder.settings"))


@bp.route("/fields/reorder", methods=["POST"])
@requires("admin")
def reorder_fields() -> Any:
    ids = request.form.getlist("field_id")
    for position, raw_id in enumerate(ids):
        try:
            fid = int(raw_id)
        except ValueError:
            continue
        FieldDef.update(position=position).where(
            (FieldDef.id == fid) & (FieldDef.binder == g.binder)
        ).execute()
    return "", 204
