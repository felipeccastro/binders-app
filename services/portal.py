"""The client portal home — the page a client account lands on.

A client signs in every week or two to answer four questions: what's the
status, what do you need from me, what's happened lately, and where are my
files. This module composes those answers into a fixed layout: no widget
configuration, no per-user Dashboard row, nothing to set up. The staff
dashboard (services/dashboard.py) is the arrangeable one; this is a product.

Everything here is built from the client's own card plus its one-hop
neighbours, and every query is filtered by ``services.visibility`` — the card
id set is resolved once in ``home_context`` and every section reads from it, so
there is a single place to audit for cross-client leaks.
"""

from __future__ import annotations

import datetime
from typing import Any

from models import (
    Activity,
    Attachment,
    Binder,
    Card,
    CardPin,
    CardVisit,
    User,
    Workspace,
    WorkspaceMember,
)
from services import visibility
from services.activity import payload_of
from services.dashboard import CardItem, card_to_item, workspace_cards_q


ATTENTION_LIMIT = 8
PROJECT_LIMIT = 6          # cards shown per binder before "+N more"
UPDATES_LIMIT = 10
FILES_LIMIT = 6
RECENT_LIMIT = 5
PINNED_LIMIT = 5

# The client-visible slice of the activity log: what moved, what was said, what
# was shared. Field edits, relinking and renames are staff bookkeeping.
UPDATE_KINDS = ("status_changed", "commented", "attached")


def home_context(
    workspace: Workspace, user: User, member: WorkspaceMember
) -> dict[str, Any]:
    """Everything workspace/home.html renders, for one client account."""
    ids = visibility.visible_card_ids(member) or set()
    own_id = member.card_id
    return {
        "greeting_name": (user.name or "").split(" ")[0] or user.name,
        "own_card": member.card if own_id else None,
        "attention": _attention(workspace, member, user),
        "projects": _projects(workspace, member, own_id),
        "updates": _updates(ids, user),
        "files": _files(ids),
        "recent": _recent(workspace, member, user),
        "pinned": _pinned(workspace, member, user),
    }


def _scoped_cards_q(workspace: Workspace, member: WorkspaceMember):
    return visibility.scope_cards(member, workspace_cards_q(workspace))


def _attention(
    workspace: Workspace, member: WorkspaceMember, user: User
) -> list[CardItem]:
    """What the client owes us: cards assigned to them. The portal does the
    chasing so the account manager's inbox doesn't have to."""
    rows = (
        _scoped_cards_q(workspace, member)
        .where(Card.assignee == user)
        .order_by(Card.position, Card.id)
        .limit(ATTENTION_LIMIT)
    )
    return [card_to_item(c) for c in rows]


def _projects(
    workspace: Workspace, member: WorkspaceMember, own_id: int | None
) -> list[dict[str, Any]]:
    """Their one-hop cards grouped by binder — "where everything stands".

    Their own card is excluded: it's the client themself, not a project, and it
    gets its own link in the header.
    """
    q = _scoped_cards_q(workspace, member)
    if own_id:
        q = q.where(Card.id != own_id)
    groups: dict[int, dict[str, Any]] = {}
    for card in q.order_by(Binder.position, Binder.id, Card.position, Card.id):
        group = groups.setdefault(
            card.binder_id,
            {
                "binder_name": card.binder.name,
                "binder_slug": card.binder.slug,
                "cards": [],
                "total": 0,
            },
        )
        group["total"] += 1
        if len(group["cards"]) < PROJECT_LIMIT:
            group["cards"].append(card_to_item(card))
    for group in groups.values():
        group["more"] = group["total"] - len(group["cards"])
    return list(groups.values())


def _updates(ids: set[int], user: User) -> list[dict[str, Any]]:
    """"What's happened since you were here" — status moves, messages and files
    on the client's cards. Their own actions are left out; this is news."""
    if not ids:
        return []
    rows = (
        Activity.select(Activity, Card, Binder)
        .join(Card, on=(Activity.card == Card.id))
        .join(Binder, on=(Card.binder == Binder.id))
        .where(
            (Activity.card << list(ids))
            & (Activity.kind << list(UPDATE_KINDS))
            & (Card.archived_at.is_null(True))
            & ((Activity.actor.is_null(True)) | (Activity.actor != user))
        )
        .order_by(Activity.created_at.desc(), Activity.id.desc())
        .limit(UPDATES_LIMIT)
    )
    out: list[dict[str, Any]] = []
    for a in rows:
        out.append(
            {
                "text": _humanize(a),
                "card_title": a.card.title,
                "card_slug": a.card.slug,
                "binder_slug": a.card.binder.slug,
                "when": a.created_at,
                "ago": ago(a.created_at),
            }
        )
    return out


def _humanize(activity: Activity) -> str:
    """Client language: comments are "messages", statuses are plain English,
    nobody is "assigned" anything."""
    p = payload_of(activity)
    actor = activity.actor.name if activity.actor_id else "The team"
    if activity.kind == "status_changed":
        to = p.get("to_name")
        return f"moved to {to}" if to else "status updated"
    if activity.kind == "commented":
        preview = (p.get("preview") or "").strip()
        return f"{actor} sent a message" + (f": “{preview}”" if preview else "")
    if activity.kind == "attached":
        return f"{actor} shared {p.get('filename', 'a file')}"
    return f"{actor} made an update"


def _files(ids: set[int]) -> list[dict[str, Any]]:
    """Everything shared with this client, newest first, across all their cards
    — so "where's that file you sent me" is one place, not a card hunt."""
    if not ids:
        return []
    rows = (
        Attachment.select(Attachment, Card, Binder)
        .join(Card, on=(Attachment.card == Card.id))
        .join(Binder, on=(Card.binder == Binder.id))
        .where((Attachment.card << list(ids)) & (Card.archived_at.is_null(True)))
        .order_by(Attachment.created_at.desc(), Attachment.id.desc())
        .limit(FILES_LIMIT)
    )
    return [
        {
            "id": a.id,
            "filename": a.filename,
            "size_kb": round((a.size or 0) / 1024, 1),
            "card_id": a.card_id,
            "card_title": a.card.title,
            "binder_slug": a.card.binder.slug,
            "ago": ago(a.created_at),
        }
        for a in rows
    ]


def _recent(
    workspace: Workspace, member: WorkspaceMember, user: User
) -> list[CardItem]:
    rows = (
        _scoped_cards_q(workspace, member)
        .switch(Card)
        .join(CardVisit, on=(CardVisit.card == Card.id))
        .where(CardVisit.user == user)
        .order_by(CardVisit.viewed_at.desc(), CardVisit.id.desc())
        .limit(RECENT_LIMIT)
    )
    return [card_to_item(c) for c in rows]


def _pinned(
    workspace: Workspace, member: WorkspaceMember, user: User
) -> list[CardItem]:
    rows = (
        _scoped_cards_q(workspace, member)
        .switch(Card)
        .join(CardPin, on=(CardPin.card == Card.id))
        .where(CardPin.user == user)
        .order_by(CardPin.created_at.desc(), CardPin.id.desc())
        .limit(PINNED_LIMIT)
    )
    return [card_to_item(c) for c in rows]


def ago(when: datetime.datetime | None) -> str:
    """Coarse relative time. A client reads "3 days ago", not a timestamp."""
    if when is None:
        return ""
    delta = datetime.datetime.now() - when
    seconds = delta.total_seconds()
    if seconds < 90:
        return "just now"
    if seconds < 3600:
        return f"{int(seconds // 60)} min ago"
    if seconds < 86400:
        hours = int(seconds // 3600)
        return f"{hours} hour ago" if hours == 1 else f"{hours} hours ago"
    days = int(seconds // 86400)
    if days == 1:
        return "yesterday"
    if days < 30:
        return f"{days} days ago"
    return when.strftime("%b %d")
