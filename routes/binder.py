"""Binder routes: board view + status settings."""

import json
from typing import Any

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for
from peewee import DoesNotExist

from models import (
    Activity,
    Attachment,
    Automation,
    Binder,
    Card,
    Comment,
    FieldDef,
    FieldValue,
    Status,
    Tag,
    User,
    View,
    WorkspaceMember,
)
from services import billing, card_signals, visibility
from services.accounts import account_state, account_states
from services.activity import humanize as humanize_activity
from services.auth import current_user, load_workspace, requires
from services.comments import render_mentions
from services.fields import (
    VALID_TYPES,
    build_config,
    config_for,
    get_values_for_cards,
    list_fields,
    serialize_select_options,
    unique_field_key,
)
from services.automations import (
    VALID_ACTION_TYPES, VALID_TRIGGERS,
    list_automations,
    validate_condition as validate_automation_condition,
)
from services.formulas import compute_for_cards as compute_formula_values
from services.formulas import validate as validate_formula
from services.rollups import compute_for_cards as compute_rollup_values
from services.rollups import validate_config as validate_rollup_config
from services.markdown import render_md
from services.relations import (
    candidate_cards,
    related_binder as relation_target_binder,
    related_groups_for_card,
)
from services.views import (
    SORT_BY_OPTIONS,
    VALID_KINDS,
    VALID_SORT_BY,
    apply_view,
    get_default_view,
    list_views,
    merge_query_overrides,
    parse_config,
    write_config,
)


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
    """Members of the current workspace. Used to resolve a card's assignee to a
    name — NOT to populate anything a client can read (see _listable_users)."""
    from models import WorkspaceMember

    return list(
        User.select()
        .join(WorkspaceMember, on=(WorkspaceMember.user == User.id))
        .where(WorkspaceMember.workspace == g.workspace)
        .order_by(User.name)
    )


def _listable_users(users):
    """The roster a template may enumerate. Empty for a client account: the
    staff list isn't theirs to browse, and it used to reach them twice over —
    as assignee pills on every card and as the @mention JSON in the page
    source. Their own card's assignee still renders by name (read-only); that
    resolves off the card, not off this list."""
    if visibility.is_client(getattr(g, "workspace_member", None)):
        return []
    return users


def _resolve_view(view_id: str | None, user) -> View | None:
    if view_id:
        try:
            v = View.get((View.id == int(view_id)) & (View.binder == g.binder))
        except (ValueError, DoesNotExist):
            return None
        if not v.is_shared and v.owner_user_id != (user.id if user else None):
            return None
        return v
    return get_default_view(g.binder, user)


@bp.route("/", methods=["GET"])
def show() -> Any:
    user = current_user()
    member = getattr(g, "workspace_member", None)
    # A client account may only open binders that hold records related to it.
    if not visibility.can_see_binder(member, g.binder):
        abort(404)
    view = _resolve_view(request.args.get("view"), user)
    if view is None:
        abort(404)

    statuses = list(
        Status.select()
        .where(Status.binder == g.binder)
        .order_by(Status.position, Status.id)
    )
    tags = list(
        Tag.select()
        .where(Tag.binder == g.binder)
        .order_by(Tag.position, Tag.id)
    )
    cards = list(
        visibility.scope_cards(
            member,
            Card.select().where(
                (Card.binder == g.binder) & (Card.archived_at.is_null(True))
            ),
        )
    )
    fields = list_fields(g.binder)
    fields_by_id = {f.id: f for f in fields}
    values_by_card = get_values_for_cards(cards)
    field_configs = {f.id: config_for(f) for f in fields}
    formula_values_by_card = compute_formula_values(cards, fields, values_by_card)
    rollup_values_by_card = compute_rollup_values(cards, fields)
    users = _workspace_users()
    users_by_id = {u.id: u for u in users}

    cfg = merge_query_overrides(parse_config(view), request.args)
    # Default grouping when the config doesn't specify one: Board is by
    # definition column-per-status; List is the default view and groups by
    # Tag (the new primary grouping dimension). Table stays flat unless asked.
    if not cfg.get("group_by"):
        if view.kind == "board":
            cfg["group_by"] = "status"
        elif view.kind == "list":
            cfg["group_by"] = "tag"
    sorted_cards, grouped = apply_view(
        cards,
        cfg,
        statuses=statuses,
        users_by_id=users_by_id,
        fields_by_id=fields_by_id,
        values_by_card=values_by_card,
        current_user_id=user.id if user else None,
        tags=tags,
    )

    cards_by_status: dict[int | None, list[Card]] = {s.id: [] for s in statuses}
    cards_by_status[None] = []
    for c in sorted_cards:
        cards_by_status.setdefault(c.status_id, []).append(c)

    # Every visible card's editor is inlined into the view (card/_modal.html),
    # so the whole per-card context is built here rather than per card page.
    # This is the expensive half of the trade: the response grows with the card
    # count, and in exchange opening a card costs no round trip.
    relations_by_card = {c.id: related_groups_for_card(c) for c in sorted_cards}
    # Cards available to link, per (card.id, field.id).
    link_candidates: dict[tuple[int, int], list[Card]] = {}
    for c in sorted_cards:
        for entry in relations_by_card[c.id]["forward"]:
            link_candidates[(c.id, entry["field"].id)] = candidate_cards(
                entry["field"], c
            )

    # Comments, activity, attachments and account state per visible card.
    card_ids = [c.id for c in sorted_cards]
    card_comments: dict[int, list[Comment]] = {cid: [] for cid in card_ids}
    card_activity: dict[int, list[Activity]] = {cid: [] for cid in card_ids}
    card_attachments: dict[int, list[Attachment]] = {cid: [] for cid in card_ids}
    if card_ids:
        for cm in (
            Comment.select()
            .where(Comment.card.in_(card_ids))
            .order_by(Comment.created_at)
        ):
            card_comments.setdefault(cm.card_id, []).append(cm)
        for act in (
            Activity.select()
            .where(Activity.card.in_(card_ids))
            .order_by(Activity.created_at.desc(), Activity.id.desc())
        ):
            # Newest first, so keeping the first 200 per card matches the cap
            # the standalone card page applies.
            entries = card_activity.setdefault(act.card_id, [])
            if len(entries) < 200:
                entries.append(act)
        for att in (
            Attachment.select()
            .where(Attachment.card.in_(card_ids))
            .order_by(Attachment.created_at)
        ):
            card_attachments.setdefault(att.card_id, []).append(att)
    card_accounts = account_states(sorted_cards)

    def render_comment(body: str) -> str:
        return render_mentions(render_md(body or ""))

    # Everything card/_modal.html needs, in one bundle.
    card_context = {
        "relations_by_card": relations_by_card,
        "link_candidates": link_candidates,
        "card_comments": card_comments,
        "card_activity": card_activity,
        "card_attachments": card_attachments,
        "card_accounts": card_accounts,
        "pinned_card_ids": card_signals.pinned_ids(user, card_ids),
        "render_comment": render_comment,
        "humanize_activity": humanize_activity,
    }

    # For the view-config modal: pickable target cards per relation field.
    from services.relations import related_binder as _related_binder

    # The relation filter picker lists candidate cards across target binders —
    # don't hand a client the full set of titles it otherwise can't see.
    relation_filter_options: dict[int, dict[str, Any]] = {}
    for f in ([] if visibility.is_client(member) else fields):
        if f.type != "relation":
            continue
        target = _related_binder(f)
        if target is None:
            continue
        relation_filter_options[f.id] = {
            "field": f,
            "binder": target,
            "cards": list(
                Card.select()
                .where(
                    (Card.binder == target)
                    & (Card.archived_at.is_null(True))
                )
                .order_by(Card.title)
            ),
        }

    views = list_views(g.binder, user)

    # The Markdown view renders (and edits) the whole binder as one document —
    # it bypasses per-card scoping and is a full-sync editing surface, so it's
    # staff-only. A client landing here falls back to the scoped list view.
    if view.kind == "markdown" and visibility.is_client(member):
        return render_template(
            "binder/view_list.html",
            user=user,
            workspace=g.workspace,
            binder=g.binder,
            view=view,
            views=[],
            view_cfg=cfg,
            statuses=statuses,
            tags=tags,
            cards=sorted_cards,
            grouped=grouped,
            cards_by_status=cards_by_status,
            users=_listable_users(users),
            role=g.workspace_role,
            render_md=render_md,
            fields=fields,
            values_by_card=values_by_card,
            field_configs=field_configs,
            formula_values_by_card=formula_values_by_card,
            rollup_values_by_card=rollup_values_by_card,
            sort_by_options=SORT_BY_OPTIONS,
            relation_filter_options=relation_filter_options,
            **card_context,
        )

    # The Markdown view renders the whole binder as one editable document.
    if view.kind == "markdown":
        from services.markdown_doc import _SETTABLE, _RESERVED, serialize_binder

        field_keys = sorted(_RESERVED) + [
            f.name.strip().lower() for f in fields if f.type in _SETTABLE
        ]
        return render_template(
            "binder/view_markdown.html",
            user=user,
            workspace=g.workspace,
            binder=g.binder,
            view=view,
            views=views,
            statuses=statuses,
            tags=tags,
            role=g.workspace_role,
            md_source=serialize_binder(g.binder),
            tag_colors={(t.name or "").strip().lower(): t.color for t in tags},
            field_keys=field_keys,
        )

    template = f"binder/view_{view.kind}.html"

    return render_template(
        template,
        user=user,
        workspace=g.workspace,
        binder=g.binder,
        view=view,
        views=views,
        view_cfg=cfg,
        statuses=statuses,
        tags=tags,
        cards=sorted_cards,
        grouped=grouped,
        cards_by_status=cards_by_status,
        users=_listable_users(users),
        role=g.workspace_role,
        render_md=render_md,
        fields=fields,
        values_by_card=values_by_card,
        field_configs=field_configs,
        formula_values_by_card=formula_values_by_card,
        rollup_values_by_card=rollup_values_by_card,
        sort_by_options=SORT_BY_OPTIONS,
        relation_filter_options=relation_filter_options,
        **card_context,
    )


@bp.route("/c/<card_slug>", methods=["GET"])
def card_page(card_slug: str) -> Any:
    """A single card as its own full page (rendered to look like a dialog).

    Inside a binder, cards open as inlined modals — no round trip. This route
    backs everything that arrives from outside one: notification and email deep
    links, search and palette results, cross-binder relation chips, and the
    redirect after a mutation posted from here. Same body, one card's worth of
    context."""
    user = current_user()
    card = (
        Card.select()
        .where(
            (Card.binder == g.binder)
            & (Card.slug == card_slug)
            & (Card.archived_at.is_null(True))
        )
        .first()
    )
    if card is None:
        abort(404)
    member = getattr(g, "workspace_member", None)
    # A client may only open cards related (one hop) to their own card.
    if not visibility.can_see_card(member, card):
        abort(404)

    # A client opening its own card is on "Profile", not on a record inside a
    # list. Closing it goes to the portal home — never back to a one-row board
    # (which is why the binder is hidden from their sidebar in the first place).
    is_own_profile = visibility.is_client(member) and member.card_id == card.id

    # This page IS the open — the board's inlined dialogs have to ping
    # card.visit instead, since they never hit the server.
    card_signals.record_visit(user, card)

    statuses = list(
        Status.select()
        .where(Status.binder == g.binder)
        .order_by(Status.position, Status.id)
    )
    tags = list(
        Tag.select()
        .where(Tag.binder == g.binder)
        .order_by(Tag.position, Tag.id)
    )
    fields = list_fields(g.binder)
    field_configs = {f.id: config_for(f) for f in fields}
    values_by_card = get_values_for_cards([card])
    formula_values_by_card = compute_formula_values([card], fields, values_by_card)
    rollup_values_by_card = compute_rollup_values([card], fields)
    users = _workspace_users()

    relations = related_groups_for_card(card)
    link_candidates: dict[tuple[int, int], list[Card]] = {}
    for entry in relations["forward"]:
        link_candidates[(card.id, entry["field"].id)] = candidate_cards(
            entry["field"], card
        )

    comments = list(
        Comment.select().where(Comment.card == card).order_by(Comment.created_at)
    )
    activity = list(
        Activity.select()
        .where(Activity.card == card)
        .order_by(Activity.created_at.desc(), Activity.id.desc())
        .limit(200)
    )
    attachments = list(
        Attachment.select().where(Attachment.card == card).order_by(Attachment.created_at)
    )

    def render_comment(body: str) -> str:
        return render_mentions(render_md(body or ""))

    return render_template(
        "card/page.html",
        user=user,
        workspace=g.workspace,
        binder=g.binder,
        role=g.workspace_role,
        card=card,
        card_accounts={card.id: account_state(card)},
        pinned_card_ids=card_signals.pinned_ids(user, [card.id]),
        statuses=statuses,
        tags=tags,
        users=_listable_users(users),
        fields=fields,
        field_configs=field_configs,
        values_by_card=values_by_card,
        formula_values_by_card=formula_values_by_card,
        rollup_values_by_card=rollup_values_by_card,
        relations_by_card={card.id: relations},
        link_candidates=link_candidates,
        card_comments={card.id: comments},
        card_activity={card.id: activity},
        card_attachments={card.id: attachments},
        render_md=render_md,
        render_comment=render_comment,
        humanize_activity=humanize_activity,
        back_url=(
            url_for("workspace.home", slug=g.workspace.slug)
            if is_own_profile
            else url_for("binder.show", slug=g.workspace.slug, binder_slug=g.binder.slug)
        ),
        is_profile=is_own_profile,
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
    tags = list(
        Tag.select()
        .where(Tag.binder == g.binder)
        .order_by(Tag.position, Tag.id)
    )
    fields = list_fields(g.binder)
    field_options_text = {
        f.id: serialize_select_options(config_for(f).get("options", []))
        for f in fields
    }
    field_configs = {f.id: config_for(f) for f in fields}
    workspace_binders = list(
        Binder.select()
        .where(
            (Binder.workspace == g.workspace)
            & (Binder.archived_at.is_null(True))
        )
        .order_by(Binder.position, Binder.id)
    )
    # Rollup pickers: relation fields on this binder + valid target fields per
    # relation. Shipped to the settings template so the UI can cascade.
    rollup_relation_fields = [f for f in fields if f.type == "relation"]
    rollup_target_fields = _rollup_target_fields(rollup_relation_fields)
    rollup_target_fields_json = {
        rid: [
            {"id": f.id, "name": f.name, "type": f.type}
            for f in flist
        ]
        for rid, flist in rollup_target_fields.items()
    }
    automations = list_automations(g.binder)
    # Settable fields for the set_field action (skip computed / relation).
    settable_fields = [f for f in fields if f.type not in ("formula", "rollup", "relation")]
    return render_template(
        "binder/settings.html",
        user=user,
        workspace=g.workspace,
        binder=g.binder,
        statuses=statuses,
        tags=tags,
        fields=fields,
        field_options_text=field_options_text,
        field_configs=field_configs,
        valid_field_types=VALID_TYPES,
        workspace_binders=workspace_binders,
        rollup_relation_fields=rollup_relation_fields,
        rollup_target_fields=rollup_target_fields,
        rollup_target_fields_json=rollup_target_fields_json,
        automations=automations,
        settable_fields=settable_fields,
        valid_triggers=VALID_TRIGGERS,
        valid_action_types=VALID_ACTION_TYPES,
        role=g.workspace_role,
    )


_VALID_ACCOUNT_MODES = {"off", "agent", "client"}


@bp.route("/accounts", methods=["POST"])
@requires("admin")
def set_accounts() -> Any:
    """Turn this binder into an identity source (or off again).

    "agent" → invited cards sign in as member-level accounts (full workspace).
    "client" → invited cards sign in scoped to cards related to their own card.
    """
    mode = request.form.get("accounts_enabled", "off").strip()
    if mode not in _VALID_ACCOUNT_MODES:
        mode = "off"
    # Switching accounts ON is the paid step; switching them off is always
    # allowed, so a lapsed workspace is never stuck with a setting it can't
    # undo.
    if mode != "off":
        denial = billing.gate(g.workspace, "accounts")
        if denial:
            flash(denial, "error")
            return redirect(
                url_for("binder.settings", slug=g.workspace.slug, binder_slug=g.binder.slug)
            )
    g.binder.accounts_enabled = mode
    g.binder.save()
    flash("Account settings saved.", "success")
    return redirect(url_for("binder.settings", slug=g.workspace.slug, binder_slug=g.binder.slug))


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
# Tag CRUD  (mirrors Status — a per-binder, ordered, colored grouping label,
# but without a category and with no "can't delete the last one" rule since a
# binder can validly have zero tags.)
# ---------------------------------------------------------------------------


@bp.route("/tags/new", methods=["POST"])
@requires("admin")
def create_tag() -> Any:
    name = request.form.get("name", "").strip()
    color = request.form.get("color", "gray")
    if not name:
        flash("Tag name is required.", "error")
        return redirect(url_for("binder.settings"))
    if color not in _VALID_COLORS:
        color = "gray"

    last = (
        Tag.select()
        .where(Tag.binder == g.binder)
        .order_by(Tag.position.desc())
        .first()
    )
    position = (last.position + 1) if last else 0
    Tag.create(binder=g.binder, name=name, color=color, position=position)
    return redirect(url_for("binder.settings"))


@bp.route("/tags/<int:tag_id>", methods=["POST"])
@requires("admin")
def update_tag(tag_id: int) -> Any:
    try:
        tag = Tag.get((Tag.id == tag_id) & (Tag.binder == g.binder))
    except DoesNotExist:
        abort(404)
    name = request.form.get("name", "").strip()
    color = request.form.get("color", tag.color)
    if name:
        tag.name = name
    if color in _VALID_COLORS:
        tag.color = color
    tag.save()
    return redirect(url_for("binder.settings"))


@bp.route("/tags/<int:tag_id>/delete", methods=["POST"])
@requires("admin")
def delete_tag(tag_id: int) -> Any:
    try:
        tag = Tag.get((Tag.id == tag_id) & (Tag.binder == g.binder))
    except DoesNotExist:
        abort(404)
    # Cards keep working — the FK is SET NULL, so deleting a tag just untags
    # its cards (they fall into the "(no tag)" group).
    tag.delete_instance()
    return redirect(url_for("binder.settings"))


@bp.route("/tags/reorder", methods=["POST"])
@requires("admin")
def reorder_tags() -> Any:
    ids = request.form.getlist("tag_id")
    for position, raw_id in enumerate(ids):
        try:
            tid = int(raw_id)
        except ValueError:
            continue
        Tag.update(position=position).where(
            (Tag.id == tid) & (Tag.binder == g.binder)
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
    if ftype == "relation":
        target_id = cfg.get("related_binder_id")
        if target_id is None:
            flash("Pick a target binder for the relation.", "error")
            return redirect(url_for("binder.settings"))
        target_ok = Binder.select().where(
            (Binder.id == target_id) & (Binder.workspace == g.workspace)
        ).exists()
        if not target_ok:
            flash("Target binder not in this workspace.", "error")
            return redirect(url_for("binder.settings"))
    if ftype == "formula":
        expr = cfg.get("expr") or ""
        if not expr.strip():
            flash("Formula expression is required.", "error")
            return redirect(url_for("binder.settings"))
        err = validate_formula(expr)
        if err:
            flash(f"Formula error: {err}", "error")
            return redirect(url_for("binder.settings"))
    if ftype == "rollup":
        err = _validate_rollup(cfg)
        if err:
            flash(f"Rollup error: {err}", "error")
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
    if field.type == "formula":
        expr = cfg.get("expr") or ""
        if not expr.strip():
            flash("Formula expression is required.", "error")
            return redirect(url_for("binder.settings"))
        err = validate_formula(expr)
        if err:
            flash(f"Formula error: {err}", "error")
            return redirect(url_for("binder.settings"))
    if field.type == "rollup":
        err = _validate_rollup(cfg)
        if err:
            flash(f"Rollup error: {err}", "error")
            return redirect(url_for("binder.settings"))
    field.config_json = json.dumps(cfg)
    field.save()
    return redirect(url_for("binder.settings"))


def _rollup_target_fields(relation_fields: list[FieldDef]) -> dict[int, list[FieldDef]]:
    """For each relation field on this binder, the FieldDefs on the related
    binder that are valid rollup targets (non-computed, non-relation)."""
    out: dict[int, list[FieldDef]] = {}
    for rf in relation_fields:
        target_binder = relation_target_binder(rf)
        if target_binder is None:
            out[rf.id] = []
            continue
        out[rf.id] = [
            f for f in FieldDef.select()
                .where(FieldDef.binder == target_binder)
                .order_by(FieldDef.position, FieldDef.id)
            if f.type not in ("formula", "rollup", "relation")
        ]
    return out


def _validate_rollup(cfg: dict) -> str | None:
    """Validate a rollup config against this binder's relations."""
    rel_fields = [f for f in list_fields(g.binder) if f.type == "relation"]
    targets = _rollup_target_fields(rel_fields)
    return validate_rollup_config(cfg, rel_fields, targets)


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


# ---------------------------------------------------------------------------
# View CRUD
# ---------------------------------------------------------------------------


@bp.route("/views/<int:view_id>/kind", methods=["POST"])
@requires("member")
def set_view_kind(view_id: int) -> Any:
    """Flip the main view's kind (List/Board/Table/Markdown). This is a display
    choice on the single shared view, so any member may switch it — unlike the
    filters/sort in update_view, which stay admin-only."""
    try:
        view = View.get((View.id == view_id) & (View.binder == g.binder))
    except DoesNotExist:
        abort(404)
    kind = request.form.get("kind", "").strip()
    if kind in VALID_KINDS:
        view.kind = kind
        # Board columns *are* statuses (drag/drop moves a card between them), so
        # switching to Board flips the saved grouping to Status rather than
        # inheriting whatever the previous kind grouped by. Group by is a saved
        # setting, so it has to be written here, not defaulted at render time.
        if kind == "board":
            cfg = parse_config(view)
            cfg["group_by"] = "status"
            view.config_json = json.dumps(cfg)
        view.save()
    return redirect(url_for("binder.show", view=view.id))


@bp.route("/views/<int:view_id>", methods=["POST"])
@requires("admin")
def update_view(view_id: int) -> Any:
    try:
        view = View.get((View.id == view_id) & (View.binder == g.binder))
    except DoesNotExist:
        abort(404)

    name = request.form.get("name", "").strip()
    if name:
        view.name = name

    # The single main view can switch kind (Board/Table/List/Markdown) from the
    # toolbar switcher.
    kind = request.form.get("kind", "").strip()
    if kind and kind in VALID_KINDS:
        view.kind = kind

    cfg = parse_config(view)

    group_by = request.form.get("group_by")
    if group_by:
        cfg["group_by"] = group_by

    sort_by = request.form.get("sort_by", "").strip()
    sort_dir = request.form.get("sort_dir", "asc")
    if sort_by:
        if sort_by in VALID_SORT_BY:
            cfg["sort"] = {
                "by": sort_by,
                "dir": "desc" if sort_dir == "desc" else "asc",
            }
    else:
        cfg.pop("sort", None)

    filters: dict[str, Any] = {}
    status_ids = [int(x) for x in request.form.getlist("filter_status") if x.isdigit()]
    if status_ids:
        filters["status_ids"] = status_ids
    tag_ids = [int(x) for x in request.form.getlist("filter_tag") if x.isdigit()]
    if tag_ids:
        filters["tag_ids"] = tag_ids
    raw_assignees = request.form.getlist("filter_assignee")
    assignees: list[Any] = []
    for x in raw_assignees:
        if x == "me":
            assignees.append("me")
        elif x.isdigit():
            assignees.append(int(x))
    if assignees:
        filters["assignee_ids"] = assignees
    field_filters: dict[str, list[str]] = {}
    relation_filters: dict[str, list[int]] = {}
    for key in request.form.keys():
        if key.startswith("filter_field_"):
            fid = key.removeprefix("filter_field_")
            vals = [v for v in request.form.getlist(key) if v]
            if vals:
                field_filters[fid] = vals
        elif key.startswith("filter_relation_"):
            fid = key.removeprefix("filter_relation_")
            ids = [int(v) for v in request.form.getlist(key) if v.isdigit()]
            if ids:
                relation_filters[fid] = ids
    if field_filters:
        filters["fields"] = field_filters
    if relation_filters:
        filters["relations"] = relation_filters
    cfg["filters"] = filters

    if view.kind in ("table", "list"):
        visible = [int(x) for x in request.form.getlist("visible_field") if x.isdigit()]
        if visible:
            cfg["visible_fields"] = visible
        else:
            cfg.pop("visible_fields", None)

    view.config_json = json.dumps(cfg)
    view.save()
    return redirect(url_for("binder.show", view=view.id))


# ---------------------------------------------------------------------------
# Markdown view: save the edited document back to the cards (full sync).
# ---------------------------------------------------------------------------


@bp.route("/markdown", methods=["POST"])
@requires("member")
def save_markdown() -> Any:
    from services.markdown_doc import apply_document

    text = request.form.get("doc", "")
    res = apply_document(g.binder, text, current_user(), g.workspace_role)

    # Autosave posts over fetch and just wants a lightweight ack (no reload,
    # so the caret and scroll position are preserved). The change summary is
    # returned in a header the editor can surface.
    if request.headers.get("X-Requested-With") == "fetch":
        summary = (
            f"{res['created']} created, {res['updated']} updated, "
            f"{res['archived']} archived"
        )
        resp = ("", 204)
        from flask import make_response

        r = make_response(*resp)
        r.headers["X-Sync-Summary"] = summary
        return r

    parts = []
    if res["created"]:
        parts.append(f"{res['created']} created")
    if res["updated"]:
        parts.append(f"{res['updated']} updated")
    if res["archived"]:
        parts.append(f"{res['archived']} archived")
    flash("Saved — " + (", ".join(parts) if parts else "no changes") + ".", "success")
    for w in res["warnings"][:6]:
        flash(w, "error")

    view_id = request.form.get("view", "").strip()
    if view_id.isdigit():
        return redirect(url_for("binder.show", view=int(view_id)))
    return redirect(url_for("binder.show"))


# ---------------------------------------------------------------------------
# Automation CRUD
# ---------------------------------------------------------------------------


def _parse_automation_form(form) -> tuple[dict, str | None]:
    """Build {name, trigger_type, trigger_config_json, condition_expr,
    actions_json, active} from a Flask form. Returns (data, error_message)."""
    name = (form.get("name") or "").strip()
    if not name:
        return {}, "Name is required."

    trigger = form.get("trigger_type")
    if trigger not in VALID_TRIGGERS:
        return {}, "Unknown trigger."
    trigger_cfg: dict[str, Any] = {}
    if trigger == "status_changed":
        raw = (form.get("trigger_to_status_id") or "").strip()
        if raw.isdigit():
            sid = int(raw)
            if Status.select().where(
                (Status.id == sid) & (Status.binder == g.binder)
            ).exists():
                trigger_cfg["to_status_id"] = sid
    elif trigger == "field_changed":
        raw = (form.get("trigger_field_id") or "").strip()
        if raw.isdigit():
            fid = int(raw)
            if FieldDef.select().where(
                (FieldDef.id == fid) & (FieldDef.binder == g.binder)
            ).exists():
                trigger_cfg["field_id"] = fid

    condition = (form.get("condition_expr") or "").strip()
    err = validate_automation_condition(condition)
    if err:
        return {}, f"Condition: {err}"

    atype = form.get("action_type")
    if atype not in VALID_ACTION_TYPES:
        return {}, "Pick an action."
    action_cfg: dict[str, Any] = {}
    if atype == "set_status":
        raw = (form.get("action_status_id") or "").strip()
        if not raw.isdigit():
            return {}, "Pick a target status."
        sid = int(raw)
        if not Status.select().where(
            (Status.id == sid) & (Status.binder == g.binder)
        ).exists():
            return {}, "Status not in this binder."
        action_cfg["status_id"] = sid
    elif atype == "set_field":
        raw = (form.get("action_field_id") or "").strip()
        if not raw.isdigit():
            return {}, "Pick a target field."
        fid = int(raw)
        target = FieldDef.select().where(
            (FieldDef.id == fid) & (FieldDef.binder == g.binder)
        ).first()
        if target is None:
            return {}, "Field not in this binder."
        if target.type in ("formula", "rollup", "relation"):
            return {}, "Computed and relation fields can't be set by an automation."
        action_cfg["field_id"] = fid
        action_cfg["value"] = form.get("action_value") or ""
    elif atype == "notify_assignee":
        action_cfg["message"] = (form.get("action_message") or "").strip()
        if not action_cfg["message"]:
            return {}, "Notification message is required."
    elif atype == "send_email":
        to = (form.get("action_to") or "").strip()
        if not to:
            return {}, "Recipient is required."
        action_cfg["to"] = to
        action_cfg["subject"] = (form.get("action_subject") or "").strip()
        action_cfg["body"] = (form.get("action_body") or "").strip()
        if not action_cfg["subject"]:
            return {}, "Subject is required."

    return {
        "name": name,
        "trigger_type": trigger,
        "trigger_config_json": json.dumps(trigger_cfg),
        "condition_expr": condition,
        "actions_json": json.dumps([{"type": atype, "config": action_cfg}]),
        "active": bool(form.get("active")),
    }, None


@bp.route("/automations/new", methods=["POST"])
@requires("admin")
def create_automation() -> Any:
    data, err = _parse_automation_form(request.form)
    if err:
        flash(err, "error")
        return redirect(url_for("binder.settings"))
    last = (
        Automation.select()
        .where(Automation.binder == g.binder)
        .order_by(Automation.position.desc())
        .first()
    )
    pos = (last.position + 1) if last else 0
    Automation.create(binder=g.binder, position=pos, **data)
    return redirect(url_for("binder.settings"))


@bp.route("/automations/<int:automation_id>", methods=["POST"])
@requires("admin")
def update_automation(automation_id: int) -> Any:
    try:
        a = Automation.get(
            (Automation.id == automation_id) & (Automation.binder == g.binder)
        )
    except DoesNotExist:
        abort(404)
    data, err = _parse_automation_form(request.form)
    if err:
        flash(err, "error")
        return redirect(url_for("binder.settings"))
    for k, v in data.items():
        setattr(a, k, v)
    a.save()
    return redirect(url_for("binder.settings"))


@bp.route("/automations/<int:automation_id>/toggle", methods=["POST"])
@requires("admin")
def toggle_automation(automation_id: int) -> Any:
    try:
        a = Automation.get(
            (Automation.id == automation_id) & (Automation.binder == g.binder)
        )
    except DoesNotExist:
        abort(404)
    a.active = not a.active
    a.save()
    return redirect(url_for("binder.settings"))


@bp.route("/automations/<int:automation_id>/delete", methods=["POST"])
@requires("admin")
def delete_automation(automation_id: int) -> Any:
    try:
        a = Automation.get(
            (Automation.id == automation_id) & (Automation.binder == g.binder)
        )
    except DoesNotExist:
        abort(404)
    a.delete_instance()
    return redirect(url_for("binder.settings"))
