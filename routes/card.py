"""Card CRUD routes. Scoped to a binder via /w/<slug>/b/<binder_slug>."""

import calendar
import datetime
import secrets
import uuid
from typing import Any

from flask import Blueprint, abort, flash, g, jsonify, redirect, render_template, request, url_for
from peewee import DoesNotExist

from models import Binder, Card, FieldDef, Invite, Status, User, WorkspaceMember, unique_card_slug
from services import accounts, visibility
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
from services.urls import public_url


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
    return url_for(
        "binder.card_page",
        slug=g.workspace.slug,
        binder_slug=g.binder.slug,
        card_slug=card.slug,
    )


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


_REPEAT_FREQS = ("daily", "weekly", "monthly", "yearly")
_REPEAT_MAX = 60


def _parse_repeat(form) -> tuple[str | None, int]:
    """Return (frequency, count) or (None, 1) if no repeat is requested."""
    freq = (form.get("repeat_freq") or "").strip().lower()
    if freq not in _REPEAT_FREQS:
        return None, 1
    raw = form.get("repeat_count")
    try:
        count = int(raw) if raw else 1
    except (TypeError, ValueError):
        count = 1
    count = max(1, min(_REPEAT_MAX, count))
    if count < 2:
        return None, 1
    return freq, count


def _add_months(d: datetime.date, months: int) -> datetime.date:
    total = d.month - 1 + months
    year = d.year + total // 12
    month = total % 12 + 1
    day = min(d.day, calendar.monthrange(year, month)[1])
    return datetime.date(year, month, day)


def _step_date(base: datetime.date, freq: str, i: int) -> datetime.date:
    if freq == "daily":
        return base + datetime.timedelta(days=i)
    if freq == "weekly":
        return base + datetime.timedelta(weeks=i)
    if freq == "monthly":
        return _add_months(base, i)
    if freq == "yearly":
        return _add_months(base, i * 12)
    return base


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
    due_date = _parse_due(request.form.get("due_date"))
    description = request.form.get("description", "").strip()

    freq, count = _parse_repeat(request.form)
    batch_id = uuid.uuid4().hex if count > 1 else None

    # Append at the end of the chosen column.
    last_pos = (
        Card.select()
        .where((Card.binder == g.binder) & (Card.status == status))
        .order_by(Card.position.desc())
        .first()
    )
    next_position = (last_pos.position + 1) if last_pos else 0

    first_card: Card | None = None
    for i in range(count):
        card_title = f"{title} {i + 1}/{count}" if count > 1 else title
        card_due = _step_date(due_date, freq, i) if (due_date and freq) else due_date
        card = Card.create(
            binder=g.binder,
            title=card_title,
            slug=unique_card_slug(g.binder, card_title),
            description_md=description,
            status=status,
            assignee=assignee,
            due_date=card_due,
            created_by=user,
            position=next_position + i,
        )
        record_activity(card, user, "created", batch_id=batch_id)
        for err in apply_form(card, request.form):
            flash(err, "error")
        index_card(card)
        fire_card_created(card, user)
        if first_card is None:
            first_card = card

    if assignee is not None and assignee != user and first_card is not None:
        from services.notifications import notify
        notify(assignee, "assignment", first_card, actor=user)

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
    old_due = card.due_date

    title = request.form.get("title", "").strip()
    if title:
        card.title = title
    card.description_md = request.form.get("description", "").strip()

    status = _resolve_status(request.form.get("status_id"))
    if status:
        card.status = status

    if "assignee_id" in request.form:
        card.assignee = _resolve_assignee(request.form.get("assignee_id"))

    if "due_date" in request.form:
        card.due_date = _parse_due(request.form.get("due_date"))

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
    if card.assignee_id != old_assignee_id:
        record_activity(card, user, "assigned", {
            "from_id": old_assignee_id, "from_name": old_assignee_name,
            "to_id": card.assignee_id,
            "to_name": card.assignee.name if card.assignee_id else None,
        })
        if card.assignee_id and card.assignee_id != (user.id if user else None):
            from services.notifications import notify
            notify(card.assignee, "assignment", card, actor=user)
    if card.due_date != old_due:
        record_activity(card, user, "due_changed", {
            "from": old_due.isoformat() if old_due else None,
            "to": card.due_date.isoformat() if card.due_date else None,
        })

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
