"""Card comments with @mention parsing.

@mentions: token like @alice or @"alice smith" resolves to a workspace
member by case-insensitive name or email prefix. Resolved mentions
trigger mention notifications; participants of the thread get a
comment notification (deduped per dedup_key per render of comments).
"""

from __future__ import annotations

import datetime
import json
import re
from typing import Any

from models import Card, Comment, User, WorkspaceMember
from services.activity import record as record_activity
from services.notifications import notify
from services.search import index_card


_MENTION_RE = re.compile(r"@(?:\"([^\"]+)\"|([A-Za-z0-9._-]+))")


def parse_mentions(body: str, workspace) -> list[User]:
    """Return distinct User rows the @ tokens in `body` resolve to."""
    if not body:
        return []
    members = list(
        User.select()
        .join(WorkspaceMember, on=(WorkspaceMember.user == User.id))
        .where(WorkspaceMember.workspace == workspace)
    )
    by_name = {u.name.lower(): u for u in members}
    by_email = {u.email.lower(): u for u in members}
    # also index by first word of name for short @first handles.
    by_first = {}
    for u in members:
        first = (u.name.split() or [""])[0].lower()
        by_first.setdefault(first, u)
    resolved: dict[int, User] = {}
    for m in _MENTION_RE.finditer(body):
        token = (m.group(1) or m.group(2) or "").strip().lower()
        if not token:
            continue
        user = (
            by_name.get(token)
            or by_email.get(token)
            or by_first.get(token)
            # email-prefix match (alice → alice@example.com)
            or next((u for k, u in by_email.items() if k.split("@")[0] == token), None)
        )
        if user is not None:
            resolved[user.id] = user
    return list(resolved.values())


def render_mentions(body: str) -> str:
    """Wrap @tokens in <span class='mention'> for the timeline render.

    Caller is responsible for HTML escaping the body before passing it in.
    """
    return _MENTION_RE.sub(
        lambda m: f'<span class="mention">@{m.group(1) or m.group(2)}</span>',
        body,
    )


def list_for_card(card: Card) -> list[Comment]:
    return list(
        Comment.select()
        .where(Comment.card == card)
        .order_by(Comment.created_at)
    )


def thread_participants(card: Card, exclude: User | None) -> list[User]:
    """Users who have previously commented on the card."""
    seen: dict[int, User] = {}
    for c in Comment.select().where(Comment.card == card):
        if exclude and c.author_id == exclude.id:
            continue
        seen[c.author_id] = c.author
    return list(seen.values())


def create_comment(card: Card, author: User, body: str) -> Comment | None:
    body = (body or "").strip()
    if not body:
        return None
    workspace = card.binder.workspace
    mentioned = parse_mentions(body, workspace)
    comment = Comment.create(
        card=card,
        author=author,
        body_md=body,
        mentions_json=json.dumps([u.id for u in mentioned]),
    )
    record_activity(card, author, "commented", {
        "comment_id": comment.id,
        "preview": (body[:120] + "…") if len(body) > 120 else body,
    })
    # Notify mentioned users.
    mentioned_ids: set[int] = set()
    for u in mentioned:
        notify(u, "mention", card, actor=author,
               payload={"comment_id": comment.id})
        mentioned_ids.add(u.id)
    # Notify other thread participants (besides author + already-mentioned).
    for u in thread_participants(card, exclude=author):
        if u.id in mentioned_ids:
            continue
        notify(u, "comment", card, actor=author,
               payload={"comment_id": comment.id})
    # Notify the assignee too if not author/mentioned/participant.
    if card.assignee_id and card.assignee_id != author.id and card.assignee_id not in mentioned_ids:
        notify(card.assignee, "comment", card, actor=author,
               payload={"comment_id": comment.id})
    index_card(card)
    return comment


def delete_comment(comment: Comment) -> None:
    card = comment.card
    comment.delete_instance()
    index_card(card)
