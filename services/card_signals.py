"""Per-user card signals: what you opened recently, and what you pinned.

Both are private to one user — nobody else's dashboard reflects them. The
read side (the Recent / Pinned dashboard widgets) lives in services/dashboard.py;
this module owns the writes and the small lookups the card editor needs.
"""

from __future__ import annotations

import datetime

from peewee import IntegrityError

from models import Card, CardPin, CardVisit, User


# How many visits we keep per user. "Recent" only ever shows the top handful;
# the rest is history nobody reads, so the tail gets trimmed on insert.
VISIT_HISTORY = 50


def record_visit(user: User | None, card: Card) -> None:
    """Mark `card` as just-opened by `user`. Idempotent, and cheap on repeats."""
    if user is None:
        return
    now = datetime.datetime.now()
    bumped = (
        CardVisit.update(viewed_at=now)
        .where((CardVisit.user == user) & (CardVisit.card == card))
        .execute()
    )
    if bumped:
        return
    try:
        CardVisit.create(user=user, card=card, viewed_at=now)
    except IntegrityError:
        # Raced with another tab that inserted the same row — its timestamp is
        # within milliseconds of ours, so there's nothing to fix up.
        return
    _trim_history(user)


def _trim_history(user: User) -> None:
    stale = [
        v.id
        for v in (
            CardVisit.select(CardVisit.id)
            .where(CardVisit.user == user)
            .order_by(CardVisit.viewed_at.desc(), CardVisit.id.desc())
            # SQLite requires a LIMIT for OFFSET to be legal, but Postgres
            # rejects a negative one — peewee fills in each backend's own
            # "no cap" form (limit_max) when only an offset is set, so don't
            # spell the SQLite spelling out here.
            .offset(VISIT_HISTORY)
        )
    ]
    if stale:
        CardVisit.delete().where(CardVisit.id.in_(stale)).execute()


def is_pinned(user: User | None, card: Card) -> bool:
    if user is None:
        return False
    return (
        CardPin.select()
        .where((CardPin.user == user) & (CardPin.card == card))
        .exists()
    )


def pinned_ids(user: User | None, card_ids: list[int]) -> set[int]:
    """Which of `card_ids` this user has pinned — one query for a whole board."""
    if user is None or not card_ids:
        return set()
    return {
        p.card_id
        for p in CardPin.select(CardPin.card).where(
            (CardPin.user == user) & (CardPin.card.in_(card_ids))
        )
    }


def toggle_pin(user: User, card: Card) -> bool:
    """Flip the pin. Returns the new state (True = now pinned)."""
    unpinned = (
        CardPin.delete()
        .where((CardPin.user == user) & (CardPin.card == card))
        .execute()
    )
    if unpinned:
        return False
    try:
        CardPin.create(user=user, card=card)
    except IntegrityError:
        # Double-click race: another request pinned it first. Same end state.
        pass
    return True
