"""Per-user, per-workspace dashboard.

One Dashboard row per (workspace, owner_user). widgets_json drives layout:
  {"widgets": [{"kind": "overdue"}, {"kind": "assigned_me"}, ...]}

Built-in widget kinds (Phase 7):
  - overdue        list of cards across all binders with due_date < today
  - assigned_me    list of cards assigned to the current user
  - upcoming_due   cards due in the next 7 days
  - status_summary breakdown of card counts by status category, per binder

Activity feed widget is deferred to Phase 8.
"""

from __future__ import annotations

import datetime
import json
from dataclasses import dataclass
from typing import Any

from peewee import JOIN, DoesNotExist

from models import Binder, Card, Dashboard, Status, User, Workspace


DEFAULT_LAYOUT = {
    "widgets": [
        {"kind": "status_summary"},
        {"kind": "assigned_me"},
        {"kind": "overdue"},
        {"kind": "upcoming_due"},
    ]
}


VALID_KINDS = ("overdue", "assigned_me", "upcoming_due", "status_summary")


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
    id: int
    slug: str
    title: str
    binder_name: str
    binder_slug: str
    status_name: str | None
    status_color: str | None
    due_date: datetime.date | None
    assignee_name: str | None


def _card_to_item(card: Card) -> CardItem:
    return CardItem(
        id=card.id,
        slug=card.slug,
        title=card.title,
        binder_name=card.binder.name,
        binder_slug=card.binder.slug,
        status_name=card.status.name if card.status_id else None,
        status_color=card.status.color if card.status_id else None,
        due_date=card.due_date,
        assignee_name=card.assignee.name if card.assignee_id else None,
    )


def _workspace_cards_q(workspace: Workspace):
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


def widget_overdue(workspace: Workspace, user: User, limit: int = 10) -> dict[str, Any]:
    today = datetime.date.today()
    rows = (
        _workspace_cards_q(workspace)
        .where(Card.due_date.is_null(False) & (Card.due_date < today))
        .order_by(Card.due_date)
        .limit(limit)
    )
    items = [_card_to_item(c) for c in rows]
    total = (
        Card.select()
        .join(Binder)
        .where(
            (Binder.workspace == workspace)
            & (Card.archived_at.is_null(True))
            & (Binder.archived_at.is_null(True))
            & Card.due_date.is_null(False)
            & (Card.due_date < today)
        )
        .count()
    )
    return {"kind": "overdue", "cards": items, "total": total}


def widget_assigned_me(workspace: Workspace, user: User, limit: int = 10) -> dict[str, Any]:
    rows = (
        _workspace_cards_q(workspace)
        .where(Card.assignee == user)
        # NULL due_dates sort last via the boolean: "due is null" desc → 0 (date set) first.
        .order_by(Card.due_date.is_null(True), Card.due_date, Card.position)
        .limit(limit)
    )
    items = [_card_to_item(c) for c in rows]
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


def widget_upcoming_due(workspace: Workspace, user: User, days: int = 7, limit: int = 10) -> dict[str, Any]:
    today = datetime.date.today()
    end = today + datetime.timedelta(days=days)
    rows = (
        _workspace_cards_q(workspace)
        .where(
            Card.due_date.is_null(False)
            & (Card.due_date >= today)
            & (Card.due_date <= end)
        )
        .order_by(Card.due_date)
        .limit(limit)
    )
    items = [_card_to_item(c) for c in rows]
    return {"kind": "upcoming_due", "cards": items, "days": days}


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
    "overdue":         widget_overdue,
    "assigned_me":     widget_assigned_me,
    "upcoming_due":    widget_upcoming_due,
    "status_summary":  widget_status_summary,
}


def render_widgets(layout: dict, workspace: Workspace, user: User) -> list[dict[str, Any]]:
    """Compute the data payload for every widget in the layout."""
    widgets = layout.get("widgets") or []
    widgets = sorted(
        widgets,
        key=lambda spec: 0 if spec.get("kind") == "status_summary" else 1,
    )
    out: list[dict[str, Any]] = []
    for spec in widgets:
        kind = spec.get("kind")
        fn = _COMPUTE.get(kind)
        if not fn:
            continue
        out.append(fn(workspace, user))
    return out
