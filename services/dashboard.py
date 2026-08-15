"""Per-user, per-workspace dashboard.

One Dashboard row per (workspace, owner_user). widgets_json drives layout:
  {"widgets": [{"kind": "status_summary"}, {"kind": "assigned_me"}, ...]}

Built-in widget kinds (Phase 7):
  - assigned_me    list of cards assigned to the current user
  - recent         cards the current user opened most recently
  - pinned         cards the current user pinned (see services/card_signals.py)
  - status_summary breakdown of card counts by status category, per binder

Activity feed widget is deferred to Phase 8.
"""

from __future__ import annotations

import datetime
import json
from dataclasses import dataclass
from typing import Any

from peewee import JOIN, DoesNotExist

from models import Binder, Card, CardPin, CardVisit, Dashboard, Status, User, Workspace


DEFAULT_LAYOUT = {
    "widgets": [
        {"kind": "status_summary"},
        {"kind": "assigned_me"},
        {"kind": "recent"},
        {"kind": "pinned"},
    ]
}


VALID_KINDS = ("assigned_me", "recent", "pinned", "status_summary")


def get_or_create_dashboard(workspace: Workspace, user: User) -> Dashboard:
    try:
        return Dashboard.get(
            (Dashboard.workspace == workspace)
            & (Dashboard.owner_user == user)
        )
    except DoesNotExist:
        return Dashboard.create(
            workspace=workspace,
            owner_user=user,
            widgets_json=json.dumps(DEFAULT_LAYOUT),
        )


def parse_layout(dashboard: Dashboard) -> dict:
    try:
        out = json.loads(dashboard.widgets_json or "{}")
    except json.JSONDecodeError:
        out = {}
    if "widgets" not in out:
        out = dict(DEFAULT_LAYOUT)
    return out


def write_layout(dashboard: Dashboard, layout: dict) -> None:
    dashboard.widgets_json = json.dumps(layout)
    dashboard.updated_at = datetime.datetime.now()
    dashboard.save()


# ---------------------------------------------------------------------------
# Widget computation
# ---------------------------------------------------------------------------


@dataclass
class CardItem:
    """One row in a card list. Shared with the client portal home
    (services/portal.py), which renders the same rows in client language."""

    id: int
    slug: str
    title: str
    binder_name: str
    binder_slug: str
    status_name: str | None
    status_color: str | None
    assignee_name: str | None


def card_to_item(card: Card) -> CardItem:
    return CardItem(
        id=card.id,
        slug=card.slug,
        title=card.title,
        binder_name=card.binder.name,
        binder_slug=card.binder.slug,
        status_name=card.status.name if card.status_id else None,
        status_color=card.status.color if card.status_id else None,
        assignee_name=card.assignee.name if card.assignee_id else None,
    )


def workspace_cards_q(workspace: Workspace):
    """Live cards in live binders. Workspace-wide — every client-facing caller
    must run it through ``visibility.scope_cards`` before reading rows."""
    return (
        Card.select(Card, Binder, Status)
        .join(Binder)
        .switch(Card)
        .join(Status, on=(Status.id == Card.status), join_type=JOIN.LEFT_OUTER)
        .where(
            (Binder.workspace == workspace)
            & (Card.archived_at.is_null(True))
            & (Binder.archived_at.is_null(True))
        )
    )


def widget_assigned_me(workspace: Workspace, user: User, limit: int = 10) -> dict[str, Any]:
    rows = (
        workspace_cards_q(workspace)
        .where(Card.assignee == user)
        .order_by(Card.position, Card.id)
        .limit(limit)
    )
    items = [card_to_item(c) for c in rows]
    total = (
        Card.select()
        .join(Binder)
        .where(
            (Binder.workspace == workspace)
            & (Card.archived_at.is_null(True))
            & (Binder.archived_at.is_null(True))
            & (Card.assignee == user)
        )
        .count()
    )
    return {"kind": "assigned_me", "cards": items, "total": total}


def widget_recent(workspace: Workspace, user: User, limit: int = 8) -> dict[str, Any]:
    """Cards this user opened most recently, newest first."""
    rows = (
        workspace_cards_q(workspace)
        .switch(Card)
        .join(CardVisit, on=(CardVisit.card == Card.id))
        .where(CardVisit.user == user)
        .order_by(CardVisit.viewed_at.desc(), CardVisit.id.desc())
        .limit(limit)
    )
    return {"kind": "recent", "cards": [card_to_item(c) for c in rows]}


def widget_pinned(workspace: Workspace, user: User, limit: int = 12) -> dict[str, Any]:
    """Cards this user pinned, most recently pinned first. Private to them."""
    rows = (
        workspace_cards_q(workspace)
        .switch(Card)
        .join(CardPin, on=(CardPin.card == Card.id))
        .where(CardPin.user == user)
        .order_by(CardPin.created_at.desc(), CardPin.id.desc())
        .limit(limit)
    )
    items = [card_to_item(c) for c in rows]
    return {"kind": "pinned", "cards": items, "total": len(items)}


def widget_status_summary(workspace: Workspace, user: User) -> dict[str, Any]:
    """Per binder: counts by status category."""
    binders = list(
        Binder.select()
        .where(
            (Binder.workspace == workspace)
            & (Binder.archived_at.is_null(True))
        )
        .order_by(Binder.position, Binder.id)
    )
    breakdown: list[dict[str, Any]] = []
    for b in binders:
        counts = {"open": 0, "in_progress": 0, "done": 0, "archived": 0, "none": 0}
        rows = (
            Card.select(Card, Status)
            .join(Status, on=(Status.id == Card.status), join_type=JOIN.LEFT_OUTER)
            .where(
                (Card.binder == b)
                & (Card.archived_at.is_null(True))
            )
        )
        for c in rows:
            cat = c.status.category if c.status_id else "none"
            counts[cat] = counts.get(cat, 0) + 1
        total = sum(counts.values())
        if total == 0:
            continue
        breakdown.append({
            "binder_name": b.name,
            "binder_slug": b.slug,
            "counts": counts,
            "total": total,
        })
    return {"kind": "status_summary", "breakdown": breakdown}


_COMPUTE = {
    "assigned_me":     widget_assigned_me,
    "recent":          widget_recent,
    "pinned":          widget_pinned,
    "status_summary":  widget_status_summary,
}


def render_widgets(layout: dict, workspace: Workspace, user: User) -> list[dict[str, Any]]:
    """Compute the data payload for every widget in the layout.

    "Assigned to me" is left out on Free, where assignment is hidden across the
    UI and nothing new can land in it. The spec stays in the saved layout, so
    the widget comes back on upgrade.
    """
    from services import billing

    widgets = layout.get("widgets") or []
    widgets = sorted(
        widgets,
        key=lambda spec: 0 if spec.get("kind") == "status_summary" else 1,
    )
    team = billing.is_team(workspace)
    out: list[dict[str, Any]] = []
    for spec in widgets:
        kind = spec.get("kind")
        fn = _COMPUTE.get(kind)
        if not fn or (kind == "assigned_me" and not team):
            continue
        out.append(fn(workspace, user))
    return out
