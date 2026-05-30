"""In-app notifications.

Triggers (Phase 8 MVP):
  - mention      a comment @-mentioned the user
  - assignment   the user was assigned to a card
  - comment      a card the user has previously commented on got a new comment
  - overdue      apscheduler nightly: card crossed its due_date
  - due_soon     apscheduler nightly: card is due within 2 days
  - linked       a relation was created targeting the user's assigned card

Each Notification belongs to a workspace + user. The bell in the nav reads
unread_count(user, workspace); /notifications lists them all.
"""

from __future__ import annotations

import datetime
import json
from typing import Any, Iterable

from peewee import DoesNotExist

from models import Card, Comment, Notification, User, Workspace


VALID_KINDS = (
    "mention", "assignment", "comment", "overdue", "due_soon", "linked",
    "automation",
)


def notify(
    user: User,
    kind: str,
    card: Card | None,
    actor: User | None = None,
    payload: dict[str, Any] | None = None,
    workspace: Workspace | None = None,
    dedup_key: str | None = None,
) -> Notification | None:
    """Create a notification. Skip if (user, kind, card, dedup_key) already exists unread."""
    if kind not in VALID_KINDS:
        return None
    if user is None:
        return None
    if actor is not None and actor.id == user.id and kind != "mention":
        # Skip self-notifications for incidental actions (commenting on your
        # own thread, assigning to yourself, etc.). Self-@-mentions are
        # intentional — the author explicitly typed their own handle — so we
        # let them through.
        return None
    ws = workspace
    if ws is None and card is not None:
        ws = card.binder.workspace
    if ws is None:
        return None

    if dedup_key is not None:
        for existing in (
            Notification.select()
            .where(
                (Notification.user == user)
                & (Notification.kind == kind)
                & (Notification.card == card)
            )
        ):
            if json.loads(existing.payload_json or "{}").get("dedup_key") == dedup_key:
                return None  # already notified for this key

    full_payload = dict(payload or {})
    if dedup_key:
        full_payload["dedup_key"] = dedup_key

    return Notification.create(
        user=user,
        workspace=ws,
        kind=kind,
        card=card,
        actor=actor,
        payload_json=json.dumps(full_payload),
    )


def unread_count(user: User, workspace: Workspace | None = None) -> int:
    q = Notification.select().where(
        (Notification.user == user) & (Notification.read_at.is_null(True))
    )
    if workspace is not None:
        q = q.where(Notification.workspace == workspace)
    return q.count()


def list_for_user(
    user: User, workspace: Workspace | None = None, limit: int = 50
) -> list[Notification]:
    q = Notification.select().where(Notification.user == user)
    if workspace is not None:
        q = q.where(Notification.workspace == workspace)
    return list(q.order_by(Notification.created_at.desc()).limit(limit))


def mark_read(user: User, notification_id: int) -> bool:
    try:
        n = Notification.get(
            (Notification.id == notification_id) & (Notification.user == user)
        )
    except DoesNotExist:
        return False
    if n.read_at is None:
        n.read_at = datetime.datetime.now()
        n.save()
    return True


def mark_all_read(user: User, workspace: Workspace | None = None) -> int:
    q = Notification.update(read_at=datetime.datetime.now()).where(
        (Notification.user == user) & (Notification.read_at.is_null(True))
    )
    if workspace is not None:
        q = q.where(Notification.workspace == workspace)
    return q.execute()


def headline(notif: Notification) -> str:
    actor = notif.actor.name if notif.actor_id else "Someone"
    try:
        p = json.loads(notif.payload_json or "{}")
    except json.JSONDecodeError:
        p = {}
    title = notif.card.title if notif.card_id else "a card"
    if notif.kind == "mention":
        return f"{actor} mentioned you on “{title}”"
    if notif.kind == "assignment":
        return f"{actor} assigned “{title}” to you"
    if notif.kind == "comment":
        return f"{actor} commented on “{title}”"
    if notif.kind == "overdue":
        return f"“{title}” is overdue"
    if notif.kind == "due_soon":
        days = p.get("in_days")
        suffix = f" (in {days} day{'s' if days != 1 else ''})" if days is not None else ""
        return f"“{title}” is due soon{suffix}"
    if notif.kind == "linked":
        return f"{actor} linked “{title}”"
    if notif.kind == "automation":
        msg = (p.get("message") or "").strip()
        if msg:
            return msg
        name = p.get("automation_name") or "Automation"
        return f"“{name}” ran on “{title}”"
    return f"{actor}: {notif.kind}"
