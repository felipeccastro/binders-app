"""Card CRUD routes. Scoped to a binder via /w/<slug>/b/<binder_slug>."""

import datetime
import secrets
from typing import Any

from flask import Blueprint, abort, flash, g, jsonify, redirect, render_template, request, url_for
from peewee import DoesNotExist

from models import (
    Binder,
    Card,
    FieldDef,
    Invite,
    Status,
    Tag,
    User,
    WorkspaceMember,
    unique_card_slug,
)
from services import accounts, billing, card_signals, visibility
from services.auth import current_user, load_workspace, requires
from services.activity import record as record_activity
from services.automations import (
    fire_card_created, fire_status_changed,
)
from services.fields import apply_form
from services.mailer import Mailer, MailerError
from services.markdown import render_md
from services.notifications import unread_count as notification_unread_count
from services.relations import add_link, remove_link, related_binder_id
from services.search import delete_card as desearch_card, index_card
from services.urls import card_return_url, public_url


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


def _require_card_access(card: Card) -> None:
    """Guard a card write for the current member. No-op for staff/agents; a
    client may only touch cards within their visible (related) set."""
    if not visibility.can_see_card(getattr(g, "workspace_member", None), card):
        abort(403)


def _board_url() -> str:
    return url_for("binder.show")


def _card_url(card: Card) -> str:
    return card_return_url(card)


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


def _resolve_tag(raw: str | None) -> Tag | None:
    """A tag of this binder, or None — which is also how the editor clears it
    (the "None" radio posts an empty value)."""
    tid = _parse_int(raw)
    if tid is None:
        return None
    try:
        return Tag.get((Tag.id == tid) & (Tag.binder == g.binder))
    except DoesNotExist:
        return None


@bp.route("/new", methods=["POST"])
@requires("member")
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
    tag = _resolve_tag(request.form.get("tag_id"))
    description = request.form.get("description", "").strip()

    # Append at the end of the chosen column.
    last_pos = (
        Card.select()
        .where((Card.binder == g.binder) & (Card.status == status))
        .order_by(Card.position.desc())
        .first()
    )
    next_position = (last_pos.position + 1) if last_pos else 0

    card = Card.create(
        binder=g.binder,
        title=title,
        slug=unique_card_slug(g.binder, title),
        description_md=description,
        status=status,
        assignee=assignee,
        tag=tag,
        created_by=user,
        position=next_position,
    )
    record_activity(card, user, "created")
    for err in apply_form(card, request.form):
        flash(err, "error")
    index_card(card)
    fire_card_created(card, user)

    if assignee is not None and assignee != user:
        from services.notifications import notify
        notify(assignee, "assignment", card, actor=user)

    return redirect(_board_url())


@bp.route("/<int:card_id>", methods=["POST"])
def update(card_id: int) -> Any:
    try:
        card = Card.get((Card.id == card_id) & (Card.binder == g.binder))
    except DoesNotExist:
        abort(404)
    _require_card_access(card)

    user = current_user()

    old_title = card.title
    old_desc = card.description_md
    old_status_id = card.status_id
    old_status_name = card.status.name if card.status_id else None
    old_assignee_id = card.assignee_id
    old_assignee_name = card.assignee.name if card.assignee_id else None
    old_tag_id = card.tag_id
    old_tag_name = card.tag.name if card.tag_id else None

    title = request.form.get("title", "").strip()
    if title:
        card.title = title
    card.description_md = request.form.get("description", "").strip()

    status = _resolve_status(request.form.get("status_id"))
    if status:
        card.status = status

    # Assignment is staff-side. A client's editor renders the assignee
    # read-only, and the field is ignored here too so a hand-rolled POST can't
    # reassign the card (or unassign it) out from under the team.
    if "assignee_id" in request.form and not visibility.is_client(
        getattr(g, "workspace_member", None)
    ):
        card.assignee = _resolve_assignee(request.form.get("assignee_id"))

    # The editor always posts tag_id (an empty value for "None"), so its
    # presence — not its truthiness — is what says the user touched the row.
    if "tag_id" in request.form:
        card.tag = _resolve_tag(request.form.get("tag_id"))

    card.updated_at = datetime.datetime.now()
    card.save()

    if title and title != old_title:
        record_activity(card, user, "title_changed", {"from": old_title, "to": title})
    if card.description_md != (old_desc or ""):
        record_activity(card, user, "desc_changed")
    status_changed_now = card.status_id != old_status_id
    if status_changed_now:
        record_activity(card, user, "status_changed", {
            "from_id": old_status_id, "from_name": old_status_name,
            "to_id": card.status_id,
            "to_name": card.status.name if card.status_id else None,
        })
    if card.tag_id != old_tag_id:
        record_activity(card, user, "tagged", {
            "from_id": old_tag_id, "from_name": old_tag_name,
            "to_id": card.tag_id,
            "to_name": card.tag.name if card.tag_id else None,
        })
    if card.assignee_id != old_assignee_id:
        record_activity(card, user, "assigned", {
            "from_id": old_assignee_id, "from_name": old_assignee_name,
            "to_id": card.assignee_id,
            "to_name": card.assignee.name if card.assignee_id else None,
        })
        if card.assignee_id and card.assignee_id != (user.id if user else None):
            from services.notifications import notify
            notify(card.assignee, "assignment", card, actor=user)

    for err in apply_form(card, request.form):
        flash(err, "error")
    index_card(card)
    if status_changed_now:
        fire_status_changed(card, user, old_status_id, card.status_id)
    # Fields auto-save via fetch (see shell.html); a 204 lets the modal stay
    # open without a full-page reload. Non-fetch submits still redirect.
    if request.headers.get("X-Requested-With") == "fetch":
        return "", 204
    return redirect(_board_url())


@bp.route("/<int:card_id>/move", methods=["POST"])
def move(card_id: int) -> Any:
    """Drag-drop: change status and/or position. Called from SortableJS."""
    try:
        card = Card.get((Card.id == card_id) & (Card.binder == g.binder))
    except DoesNotExist:
        abort(404)
    _require_card_access(card)

    user = current_user()
    old_status_id = card.status_id
    old_status_name = card.status.name if card.status_id else None
    status = _resolve_status(request.form.get("status_id"))
    new_status_id = status.id if status else old_status_id
    if status:
        card.status = status
        card.updated_at = datetime.datetime.now()
        card.save(only=[Card.status, Card.updated_at])

    # Reorder within the target column. Client sends the new ordered list.
    ordered = request.form.getlist("ordered_ids")
    if ordered:
        for pos, raw in enumerate(ordered):
            cid = _parse_int(raw)
            if cid is None:
                continue
            if cid == card.id:
                card.position = pos
            Card.update(position=pos).where(
                (Card.id == cid) & (Card.binder == g.binder)
            ).execute()

    if status and new_status_id != old_status_id:
        record_activity(card, user, "status_changed", {
            "from_id": old_status_id,
            "from_name": old_status_name,
            "to_id": new_status_id,
            "to_name": status.name,
        })
        fire_status_changed(card, user, old_status_id, new_status_id)

    return jsonify({
        "unread_count": notification_unread_count(user, g.workspace) if user else 0,
    })


@bp.route("/<int:card_id>/delete", methods=["POST"])
@requires("member")
def delete(card_id: int) -> Any:
    try:
        card = Card.get((Card.id == card_id) & (Card.binder == g.binder))
    except DoesNotExist:
        return redirect(_board_url())
    desearch_card(card.id)
    card.delete_instance()
    return redirect(_board_url())


# ---------------------------------------------------------------------------
# Per-user signals (Recent / Pinned dashboard widgets)
# ---------------------------------------------------------------------------


def _signal_card(card_id: int) -> Card:
    try:
        card = Card.get((Card.id == card_id) & (Card.binder == g.binder))
    except DoesNotExist:
        abort(404)
    _require_card_access(card)
    return card


@bp.route("/<int:card_id>/visit", methods=["POST"])
def visit(card_id: int) -> Any:
    """Record that the current user just opened this card.

    Inside a binder cards open as inlined dialogs with no round trip, so the
    board pings this instead. The standalone card page records its own visit
    server-side (binder.card_page) and never calls this.
    """
    card = _signal_card(card_id)
    card_signals.record_visit(current_user(), card)
    return ("", 204)


@bp.route("/<int:card_id>/pin", methods=["POST"])
def pin(card_id: int) -> Any:
    """Toggle this card's pin for the current user. Pins are private."""
    card = _signal_card(card_id)
    user = current_user()
    if user is None:
        abort(403)
    return jsonify({"pinned": card_signals.toggle_pin(user, card)})


# ---------------------------------------------------------------------------
# Accounts (account-enabled binders)
# ---------------------------------------------------------------------------


@bp.route("/<int:card_id>/invite", methods=["POST"])
@requires("admin")
def invite(card_id: int) -> Any:
    """Send (or re-send) an account invitation for this card.

    Only valid on account-enabled binders. Creates an Invite bound to the card
    with the role implied by the binder's account mode (agent → member,
    client → client), then emails it — falling back to surfacing the link if
    email isn't configured."""
    try:
        card = Card.get(
            (Card.id == card_id)
            & (Card.binder == g.binder)
            & (Card.archived_at.is_null(True))
        )
    except DoesNotExist:
        abort(404)

    mode = accounts.binder_mode(g.binder)
    if mode == "off":
        abort(404)

    # A binder can still be account-enabled from a Team period that has since
    # lapsed; the logins it already granted keep working, but new ones don't.
    denial = billing.gate(g.workspace, "accounts")
    if denial:
        flash(denial, "error")
        return redirect(_card_url(card))

    if accounts.account_member(card) is not None:
        flash("This card already has an active account.", "error")
        return redirect(_card_url(card))

    email = request.form.get("email", "").strip().lower()
    if not email:
        flash("An email address is required to send an invite.", "error")
        return redirect(_card_url(card))

    role = accounts.role_for_mode(mode)
    inv = accounts.pending_invite(card)
    if inv is None or inv.email != email:
        inv = Invite.create(
            workspace=g.workspace,
            email=email,
            token=secrets.token_urlsafe(32),
            role=role,
            card=card,
            invited_by=current_user(),
        )
    elif inv.role != role:
        # Keep a re-used invite in step with the binder's current mode.
        inv.role = role
        inv.save()

    invite_url = public_url("auth.register", token=inv.token)
    try:
        Mailer.send_invite(
            invite=inv,
            invite_url=invite_url,
            message="",
            inviter=current_user(),
            workspace=g.workspace,
        )
        flash(f"Invite sent to {email}.", "success")
    except MailerError:
        flash(f"Invite created — share this link: {invite_url}", "success")

    return redirect(_card_url(card))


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
@requires("member")
def link(card_id: int) -> Any:
    try:
        card = Card.get((Card.id == card_id) & (Card.binder == g.binder))
    except DoesNotExist:
        abort(404)

    # The picker links via fetch (see shell.html) to avoid a full-page reload
    # that resets the modal scroll; respond with just the new chip fragment.
    wants_fragment = request.headers.get("X-Requested-With") == "fetch"

    field = _resolve_relation_field(request.form.get("field_id"))
    if field is None:
        if wants_fragment:
            abort(422)
        flash("Unknown relation field.", "error")
        return redirect(_card_url(card))
    target = _resolve_target_card(request.form.get("target_card_id"), field)
    if target is None:
        if wants_fragment:
            abort(422)
        flash("Couldn't link — target card not found.", "error")
        return redirect(_card_url(card))
    link_row = add_link(card, target, field)
    if link_row is None:
        if wants_fragment:
            abort(422)
        flash("Couldn't create that link.", "error")
    else:
        record_activity(card, current_user(), "linked", {
            "target_card_id": target.id,
            "target_title": target.title,
            "field_id": field.id,
            "field_name": field.name,
        })
    if wants_fragment:
        return render_template(
            "card/_rel_chip.html",
            workspace=g.workspace,
            chip_card_id=card.id,
            chip_field_id=field.id,
            chip_binder_slug=target.binder.slug,
            linked=target,
        )
    return redirect(_card_url(card))


@bp.route("/<int:card_id>/unlink", methods=["POST"])
@requires("member")
def unlink(card_id: int) -> Any:
    try:
        card = Card.get((Card.id == card_id) & (Card.binder == g.binder))
    except DoesNotExist:
        abort(404)
    # The chip's ✕ unlinks via fetch (see shell.html) to avoid a full reload.
    wants_fragment = request.headers.get("X-Requested-With") == "fetch"

    field = _resolve_relation_field(request.form.get("field_id"))
    target_id = _parse_int(request.form.get("target_card_id"))
    if field is None or target_id is None:
        if wants_fragment:
            abort(422)
        return redirect(_card_url(card))
    try:
        target = Card.get_by_id(target_id)
    except DoesNotExist:
        if wants_fragment:
            abort(422)
        return redirect(_card_url(card))
    if remove_link(card, target, field):
        record_activity(card, current_user(), "unlinked", {
            "target_card_id": target.id,
            "target_title": target.title,
            "field_id": field.id,
            "field_name": field.name,
        })
    if wants_fragment:
        return "", 204
    return redirect(_card_url(card))
