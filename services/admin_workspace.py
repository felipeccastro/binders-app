"""Bookkeeping for the canonical admin workspace (slug "admin") — the Binders
team's own SaaS-template workspace used to track Binders' own customers.

Two binders in it are canonical, i.e. the product itself writes to them:

  Clients  — one card per signup (`record_signup_as_client`)
  Support  — one card per ticket filed from the in-app Contact support form
             (`create_support_ticket`), linked back to the reporter's Clients
             card so a ticket arrives with its customer attached, and tagged
             with the kind of request the reporter picked (`support_tags`).

Everything here is best-effort in the same sense: the admin workspace is a
convention, not a schema guarantee. A deployment that doesn't have it (a fresh
dev database, a self-hosted install) gets `None` back rather than an error, and
callers degrade.
"""

from __future__ import annotations

from peewee import DoesNotExist

from models import (
    Binder,
    Card,
    FieldDef,
    FieldValue,
    Status,
    Tag,
    User,
    Workspace,
    unique_card_slug,
)
from services.fields import coerce_value, upsert_value
from services.relations import add_link
from services.search import index_card

ADMIN_WORKSPACE_SLUG = "admin"
CLIENTS_BINDER_SLUG = "clients"
SUPPORT_BINDER_SLUG = "support"


def canonical_binder(binder_slug: str) -> Binder | None:
    """The admin workspace's binder with this slug, or None if either is gone."""
    try:
        workspace = Workspace.get(Workspace.slug == ADMIN_WORKSPACE_SLUG)
        return Binder.get(
            (Binder.workspace == workspace)
            & (Binder.slug == binder_slug)
            & (Binder.archived_at.is_null(True))
        )
    except DoesNotExist:
        return None


def _field(binder: Binder, key: str) -> FieldDef | None:
    return FieldDef.get_or_none((FieldDef.binder == binder) & (FieldDef.key == key))


def _set_field(card: Card, binder: Binder, key: str, raw: object) -> None:
    fdef = _field(binder, key)
    if fdef is None:
        return
    ok, cols, _err = coerce_value(fdef, raw)
    if ok:
        upsert_value(card, fdef, cols)


def _append_card(binder: Binder, title: str, **kwargs) -> Card:
    """Create a card in the binder's first status, at the end of that column."""
    status = (
        Status.select()
        .where(Status.binder == binder)
        .order_by(Status.position)
        .first()
    )
    last = (
        Card.select()
        .where((Card.binder == binder) & (Card.status == status))
        .order_by(Card.position.desc())
        .first()
    )
    return Card.create(
        binder=binder,
        title=title,
        slug=unique_card_slug(binder, title),
        status=status,
        position=(last.position + 1) if last else 0,
        **kwargs,
    )


def record_signup_as_client(user: User, company: str | None = None) -> None:
    """Create a Free-plan card for a newly signed-up user in the admin
    workspace's Clients binder, so the Binders team can see new signups
    without leaving the product. Best-effort: a missing admin workspace or
    any failure here must never block account creation.
    """
    binder = canonical_binder(CLIENTS_BINDER_SLUG)
    if binder is None:
        return

    try:
        title = company or user.name
        card = _append_card(binder, title, created_by=binder.workspace.owner)

        for key, raw in (
            ("company", title),
            ("contact_name", user.name),
            ("email", user.email),
            ("plan", "free"),
        ):
            _set_field(card, binder, key, raw)

        index_card(card)
    except Exception as e:  # a bookkeeping hiccup must never break signup
        print(f"[admin-workspace] couldn't record signup for {user.email}: {e}")


def client_card_for(user: User) -> Card | None:
    """The user's card in the admin Clients binder, matched on the email the
    signup recorded. None for anyone who never got one — a teammate invited
    into someone else's workspace, a portal client, a self-hosted install.

    Email is the join because it's what `record_signup_as_client` writes and
    what the Binders team keys on by hand. A user who later changes their
    address drifts out of the match; their tickets arrive unlinked rather than
    attached to the wrong customer, which is the safe direction to fail.
    """
    binder = canonical_binder(CLIENTS_BINDER_SLUG)
    if binder is None:
        return None
    email_field = _field(binder, "email")
    if email_field is None:
        return None
    return (
        Card.select()
        .join(FieldValue, on=(FieldValue.card == Card.id))
        .where(
            (Card.binder == binder)
            & (Card.archived_at.is_null(True))
            & (FieldValue.field == email_field)
            & (FieldValue.value_text == user.email)
        )
        .order_by(Card.id)
        .first()
    )


def support_tags() -> list[Tag]:
    """The Support binder's tags — Bug, How-to, Billing… — offered to the
    reporter in the contact modal. Read live so renaming a tag renames the
    choice, and empty when there's no binder (or no tags) to offer.
    """
    binder = canonical_binder(SUPPORT_BINDER_SLUG)
    if binder is None:
        return []
    return list(
        Tag.select().where(Tag.binder == binder).order_by(Tag.position, Tag.id)
    )


def create_support_ticket(
    user: User,
    subject: str,
    message: str,
    tag_id: int | None = None,
    workspace: Workspace | None = None,
) -> Card | None:
    """File a ticket in the admin workspace's Support binder.

    Returns the new card, or None when there's no Support binder to file into
    (the caller tells the user it couldn't be sent rather than dropping it
    silently). `created_by` is the reporter — they aren't a member of the admin
    workspace, but they are who wrote it, and the Binders team wants the name.

    `tag_id` is the kind of request (Bug, How-to, …) as the reporter classified
    it; an id from another binder is ignored rather than trusted. Severity, by
    contrast, is left unset on purpose: how urgent this is for the team is the
    team's triage call, and the ticket lands in the binder's first status where
    that call gets made.
    """
    binder = canonical_binder(SUPPORT_BINDER_SLUG)
    if binder is None:
        return None

    tag = None
    if tag_id is not None:
        tag = Tag.get_or_none((Tag.id == tag_id) & (Tag.binder == binder))

    card = _append_card(
        binder, subject, description_md=message, created_by=user, tag=tag
    )

    # Who to answer, on the card itself. The relation below carries the same
    # thing when it resolves — this line is what's left when it doesn't.
    origin = f" ({workspace.name})" if workspace is not None else ""
    _set_field(
        card,
        binder,
        "notes",
        f"Filed from the app by {user.name} <{user.email}>{origin}.",
    )

    client_card = client_card_for(user)
    client_field = _field(binder, "client")
    if client_card is not None and client_field is not None:
        add_link(card, client_card, client_field)

    index_card(card)
    return card
