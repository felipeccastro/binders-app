"""Card-to-card relations.

A "relation" FieldDef on binder A points at binder B (B = `config_json.related_binder_id`).
Each link is one CardLink row: from_card ∈ A, to_card ∈ B, field = the FieldDef on A.

The link is logically bidirectional. The Client card (binder B) shows incoming links
from Tickets (binder A) without anyone defining an inverse FieldDef — we just query
where `to_card = client_card` and group by the source field.
"""

from __future__ import annotations

import json
from typing import Any

from peewee import DoesNotExist

from models import Binder, Card, CardLink, FieldDef


# ---------------------------------------------------------------------------
# Field helpers
# ---------------------------------------------------------------------------


def relation_fields_for_binder(binder: Binder) -> list[FieldDef]:
    return list(
        FieldDef.select()
        .where((FieldDef.binder == binder) & (FieldDef.type == "relation"))
        .order_by(FieldDef.position, FieldDef.id)
    )


def related_binder_id(field: FieldDef) -> int | None:
    try:
        cfg = json.loads(field.config_json or "{}")
    except json.JSONDecodeError:
        return None
    val = cfg.get("related_binder_id")
    if isinstance(val, int):
        return val
    if isinstance(val, str) and val.isdigit():
        return int(val)
    return None


def related_binder(field: FieldDef) -> Binder | None:
    bid = related_binder_id(field)
    if bid is None:
        return None
    try:
        return Binder.get_by_id(bid)
    except DoesNotExist:
        return None


def fields_pointing_to(binder: Binder) -> list[FieldDef]:
    """Every relation FieldDef across the workspace whose target is `binder`."""
    candidates = (
        FieldDef.select()
        .where((FieldDef.type == "relation") & (FieldDef.binder != binder))
    )
    out: list[FieldDef] = []
    for f in candidates:
        if related_binder_id(f) == binder.id:
            out.append(f)
    return out


# ---------------------------------------------------------------------------
# Forward + inverse queries
# ---------------------------------------------------------------------------


def forward_links(card: Card, field: FieldDef) -> list[Card]:
    """Cards card → others via `field`."""
    return list(
        Card.select()
        .join(CardLink, on=(CardLink.to_card == Card.id))
        .where((CardLink.from_card == card) & (CardLink.field == field))
        .order_by(Card.title)
    )


def inverse_links(card: Card, field: FieldDef) -> list[Card]:
    """Cards others → card via `field` (others live in field.binder)."""
    return list(
        Card.select()
        .join(CardLink, on=(CardLink.from_card == Card.id))
        .where((CardLink.to_card == card) & (CardLink.field == field))
        .order_by(Card.title)
    )


def linked_card_ids_forward(card: Card, field: FieldDef) -> set[int]:
    return {
        link.to_card_id
        for link in CardLink.select().where(
            (CardLink.from_card == card) & (CardLink.field == field)
        )
    }


# ---------------------------------------------------------------------------
# Mutations
# ---------------------------------------------------------------------------


def add_link(from_card: Card, to_card: Card, field: FieldDef) -> CardLink | None:
    """Create a CardLink. Returns the row (existing or new). None on invalid input."""
    if from_card.id == to_card.id:
        return None  # no self-links
    if field.type != "relation":
        return None
    if field.binder_id != from_card.binder_id:
        return None
    target_bid = related_binder_id(field)
    if target_bid is None or to_card.binder_id != target_bid:
        return None
    try:
        return CardLink.get(
            (CardLink.from_card == from_card)
            & (CardLink.to_card == to_card)
            & (CardLink.field == field)
        )
    except DoesNotExist:
        return CardLink.create(from_card=from_card, to_card=to_card, field=field)


def remove_link(from_card: Card, to_card: Card, field: FieldDef) -> bool:
    """Remove a CardLink. Returns True if a row was deleted."""
    return (
        CardLink.delete()
        .where(
            (CardLink.from_card == from_card)
            & (CardLink.to_card == to_card)
            & (CardLink.field == field)
        )
        .execute()
        > 0
    )


# ---------------------------------------------------------------------------
# View-side composition: groups for a card's modal
# ---------------------------------------------------------------------------


def related_groups_for_card(card: Card) -> dict[str, Any]:
    """Return {"forward": [...], "inverse": [...], "inverse_empty": [...]}
    ready for the card modal.

    Each entry: {"field": FieldDef, "binder": Binder, "cards": [Card]}.
    Forward groups live on the card's own binder; inverse groups originate
    from relation fields on OTHER binders that point at this card's binder.
    ``inverse_empty`` is the binders that point here but haven't linked this
    card yet — one Binder each, however many fields they point with.
    """
    forward: list[dict[str, Any]] = []
    for f in relation_fields_for_binder(card.binder):
        target = related_binder(f)
        if target is None:
            continue
        forward.append({
            "field": f,
            "binder": target,
            "cards": forward_links(card, f),
        })

    # Inverse groups are read-only — there's no "+ link" affordance on them, so
    # an empty one is a heading over nothing. A binder several others point at
    # (a Clients binder, typically) used to show one "No incoming links yet"
    # block per pointing field on every card — three of them if three fields
    # happen to be named "Client". Groups with links render in full; the rest
    # collapse to one line naming the binders, deduplicated.
    inverse: list[dict[str, Any]] = []
    empty_binders: dict[int, Binder] = {}
    for f in fields_pointing_to(card.binder):
        # `f` lives on a source binder; cards linked TO this card via `f`.
        cards = inverse_links(card, f)
        if cards:
            inverse.append({"field": f, "binder": f.binder, "cards": cards})
        else:
            empty_binders.setdefault(f.binder_id, f.binder)

    # A binder that already has links to this card isn't "empty" just because a
    # second field of its own points here without any.
    linked_binder_ids = {e["binder"].id for e in inverse}
    inverse_empty = [
        b for bid, b in empty_binders.items() if bid not in linked_binder_ids
    ]
    inverse_empty.sort(key=lambda b: (b.position, b.id))

    return {"forward": forward, "inverse": inverse, "inverse_empty": inverse_empty}


def candidate_cards(field: FieldDef, exclude_card: Card | None = None) -> list[Card]:
    """Cards in the target binder that aren't already linked from exclude_card."""
    target = related_binder(field)
    if target is None:
        return []
    q = (
        Card.select()
        .where((Card.binder == target) & (Card.archived_at.is_null(True)))
        .order_by(Card.title)
    )
    if exclude_card is None:
        return list(q)
    already = linked_card_ids_forward(exclude_card, field)
    already.add(exclude_card.id)
    return [c for c in q if c.id not in already]
