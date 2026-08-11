"""Row-level visibility for account-enabled binders.

Staff (owner/admin/member) and *agent* accounts see everything — the app's
historical behaviour. A *client* account (``WorkspaceMember.role == "client"``)
sees only its own card plus cards one relation-hop away from it, in either
direction.

"Related" is bidirectional here (see ``services/relations``): a single CardLink
touching the client's card makes the neighbour visible — but never the
neighbour's *other* neighbours, so one client can never see another through a
shared record.

The one entry point is ``visible_card_ids(member)``, which returns either a set
of card ids or ``None`` meaning "no restriction". Everything else is derived
from it, so there is a single place to audit.
"""

from __future__ import annotations

from typing import Iterable

from models import Binder, Card, CardLink, WorkspaceMember


def is_client(member: WorkspaceMember | None) -> bool:
    return member is not None and member.role == "client"


def visible_card_ids(member: WorkspaceMember | None) -> set[int] | None:
    """Card ids a member may see. ``None`` means no restriction (see all)."""
    if member is None:
        return set()  # not a member of this workspace → nothing
    if member.role != "client":
        return None  # staff + agent accounts: full access
    card_id = member.card_id
    if not card_id:
        return set()  # misconfigured client account: sees nothing
    ids = {card_id}
    for link in CardLink.select(CardLink.to_card).where(CardLink.from_card == card_id):
        ids.add(link.to_card_id)
    for link in CardLink.select(CardLink.from_card).where(CardLink.to_card == card_id):
        ids.add(link.from_card_id)
    return ids


def can_see_card(member: WorkspaceMember | None, card: Card) -> bool:
    ids = visible_card_ids(member)
    return ids is None or card.id in ids


def scope_cards(member: WorkspaceMember | None, query):
    """Constrain a Card select to what ``member`` may see. No-op for staff."""
    ids = visible_card_ids(member)
    if ids is None:
        return query
    if not ids:
        return query.where(Card.id << [-1])  # match nothing
    return query.where(Card.id << list(ids))


def visible_binder_ids(member: WorkspaceMember | None) -> set[int] | None:
    """Binder ids a client can see — those holding ≥1 visible card (which always
    includes the client's own binder, since their own card is visible). ``None``
    means no restriction."""
    ids = visible_card_ids(member)
    if ids is None:
        return None
    if not ids:
        return set()
    return {
        c.binder_id for c in Card.select(Card.binder).where(Card.id << list(ids))
    }


def can_see_binder(member: WorkspaceMember | None, binder: Binder) -> bool:
    bids = visible_binder_ids(member)
    return bids is None or binder.id in bids


def filter_binders(
    member: WorkspaceMember | None, binders: Iterable[Binder]
) -> list[Binder]:
    bids = visible_binder_ids(member)
    if bids is None:
        return list(binders)
    return [b for b in binders if b.id in bids]


def nav_binders(
    member: WorkspaceMember | None, binders: Iterable[Binder]
) -> list[Binder]:
    """Binders for the sidebar: what ``filter_binders`` allows, minus the
    client's own binder when it holds nothing but their own card.

    A "Clients" nav entry that opens a one-row list is noise — the portal links
    straight to that card as "Profile" instead. If the client can see a second
    card in there (a parent company, say), the binder stays: the list is now
    telling them something.
    """
    out = filter_binders(member, binders)
    if not is_client(member) or member is None or not member.card_id:
        return out
    own = member.card
    ids = visible_card_ids(member) or set()
    has_siblings = (
        Card.select()
        .where(
            (Card.binder == own.binder_id)
            & (Card.id << list(ids))
            & (Card.id != own.id)
        )
        .exists()
    )
    if has_siblings:
        return out
    return [b for b in out if b.id != own.binder_id]


def account_context(member: WorkspaceMember | None) -> dict | None:
    """The current_account view-model: {"type": agent|client, "card": Card}.

    Present when the membership is linked to a card (an account holder). None for
    ordinary staff who aren't tied to any card.
    """
    if member is None:
        return None
    if member.role == "client":
        return {"type": "client", "card": member.card}
    if member.card_id:
        return {"type": "agent", "card": member.card}
    return None
