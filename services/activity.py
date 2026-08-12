"""Per-card activity recorder.

Every meaningful change to a card writes one Activity row. Routes call
record(...) instead of poking Activity.create directly so the kind/payload
shape stays consistent.

Kinds (extensible):
  created          {}
  title_changed    {"from": str, "to": str}
  desc_changed     {}
  status_changed   {"from_id": int|None, "from_name": str|None,
                    "to_id": int|None,   "to_name": str|None}
  assigned         {"from_id": int|None, "from_name": str|None,
                    "to_id": int|None,   "to_name": str|None}
  tagged           {"from_id": int|None, "from_name": str|None,
                    "to_id": int|None,   "to_name": str|None}
  field_changed    {"field_id": int, "field_name": str}
  commented        {"comment_id": int, "preview": str}
  linked           {"target_card_id": int, "target_title": str,
                    "field_id": int, "field_name": str}
  unlinked         {"target_card_id": int, "target_title": str,
                    "field_id": int, "field_name": str}
  attached         {"attachment_id": int, "filename": str}
  imported         {} (batch_id set)
"""

from __future__ import annotations

import datetime
import json
from typing import Any

from models import Activity, Card, User


def record(
    card: Card,
    actor: User | None,
    kind: str,
    payload: dict[str, Any] | None = None,
    batch_id: str | None = None,
) -> Activity:
    return Activity.create(
        card=card,
        actor=actor,
        kind=kind,
        payload_json=json.dumps(payload or {}),
        batch_id=batch_id,
    )


def list_for_card(card: Card, limit: int | None = None) -> list[Activity]:
    q = (
        Activity.select()
        .where(Activity.card == card)
        .order_by(Activity.created_at.desc(), Activity.id.desc())
    )
    if limit:
        q = q.limit(limit)
    return list(q)


def payload_of(activity: Activity) -> dict:
    try:
        return json.loads(activity.payload_json or "{}")
    except json.JSONDecodeError:
        return {}


def humanize(activity: Activity) -> str:
    """One-liner used in timeline rendering."""
    p = payload_of(activity)
    actor = activity.actor.name if activity.actor_id else "Someone"
    k = activity.kind
    if k == "created":
        return f"{actor} created this card"
    if k == "title_changed":
        return f"{actor} renamed to “{p.get('to', '')}”"
    if k == "desc_changed":
        return f"{actor} updated the description"
    if k == "status_changed":
        to = p.get("to_name") or "—"
        frm = p.get("from_name") or "—"
        return f"{actor} moved {frm} → {to}"
    if k == "assigned":
        to = p.get("to_name") or "(none)"
        return f"{actor} assigned to {to}"
    if k == "tagged":
        to = p.get("to_name")
        frm = p.get("from_name")
        if not to:
            return f"{actor} removed the {frm or ''} tag".replace("  ", " ")
        return f"{actor} tagged this {to}"
    if k == "field_changed":
        return f"{actor} edited {p.get('field_name', 'a field')}"
    if k == "commented":
        return f"{actor} commented"
    if k == "linked":
        return f"{actor} linked “{p.get('target_title', '?')}” via {p.get('field_name', 'relation')}"
    if k == "unlinked":
        return f"{actor} removed link to “{p.get('target_title', '?')}”"
    if k == "attached":
        return f"{actor} attached {p.get('filename', 'a file')}"
    if k == "imported":
        return f"{actor or 'Importer'} imported this card"
    if k == "automated":
        name = p.get("automation_name") or "Automation"
        action = p.get("action") or ""
        verbs = {
            "set_status": f"moved to “{p.get('to_name', '?')}”",
            "set_field": f"set {p.get('field_name', 'a field')}",
            "notify_assignee": "notified the assignee",
            "send_email": f"sent email to {p.get('to', '?')}",
        }
        what = verbs.get(action, "ran")
        return f"Automation “{name}” {what}"
    if k == "automation_error":
        name = p.get("automation_name") or "Automation"
        return f"Automation “{name}” failed: {p.get('error', '?')}"
    return f"{actor} did: {k}"
