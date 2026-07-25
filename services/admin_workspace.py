"""Bookkeeping for the canonical admin workspace (slug "admin") — the Binders
team's own SaaS-template workspace used to track Binders' own customers."""

from __future__ import annotations

from peewee import DoesNotExist

from models import Binder, Card, FieldDef, Status, User, Workspace, unique_card_slug
from services.fields import coerce_value, upsert_value
from services.search import index_card

ADMIN_WORKSPACE_SLUG = "admin"
CLIENTS_BINDER_SLUG = "clients"


def record_signup_as_client(user: User, company: str | None = None) -> None:
    """Create a Free-plan card for a newly signed-up user in the admin
    workspace's Clients binder, so the Binders team can see new signups
    without leaving the product. Best-effort: a missing admin workspace or
    any failure here must never block account creation.
    """
    try:
        workspace = Workspace.get(Workspace.slug == ADMIN_WORKSPACE_SLUG)
        binder = Binder.get(
            (Binder.workspace == workspace) & (Binder.slug == CLIENTS_BINDER_SLUG)
        )
    except DoesNotExist:
        return

    try:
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
        position = (last.position + 1) if last else 0

        title = company or user.name
        card = Card.create(
            binder=binder,
            title=title,
            slug=unique_card_slug(binder, title),
            status=status,
            position=position,
            created_by=workspace.owner,
        )

        for key, raw in (
            ("company", title),
            ("contact_name", user.name),
            ("email", user.email),
            ("plan", "free"),
        ):
            fdef = FieldDef.get_or_none(
                (FieldDef.binder == binder) & (FieldDef.key == key)
            )
            if fdef is None:
                continue
            ok, cols, _err = coerce_value(fdef, raw)
            if ok:
                upsert_value(card, fdef, cols)

        index_card(card)
    except Exception as e:  # a bookkeeping hiccup must never break signup
        print(f"[admin-workspace] couldn't record signup for {user.email}: {e}")
