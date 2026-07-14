"""Views: filter, sort, group cards for any view kind.

A View has a `config_json` blob with the following shape (all optional):

  {
    "filters": {
      "status_ids":   [int, ...],          # any-of
      "status_cat":   "open|in_progress|done|archived",
      "tag_ids":      [int, ...],          # any-of
      "assignee_ids": [int, ..., "me"],    # "me" expands to current_user.id
      "due":          "overdue|today|week|none|any",
      "fields":       {"<field_id>": ["value", ...]}   # select / multi_select any-of
    },
    "sort":          {"by": "title|due_date|created_at|updated_at|position",
                      "dir": "asc|desc"},
    "group_by":      "status|tag|assignee|none|field:<field_id>",
    "visible_fields": [<field_id>, ...]    # built-in cols always shown; this controls custom-field columns on Table
  }

The board view is fundamentally `group_by: status`. The default List view groups
by `tag`. The table view defaults to flat (group_by: none).
"""

from __future__ import annotations

import datetime
import json
from typing import Any

from peewee import fn

from models import Card, CardLink, FieldDef, FieldValue, Status, Tag, View


# ---------------------------------------------------------------------------
# Config helpers
# ---------------------------------------------------------------------------


def parse_config(view: View) -> dict:
    try:
        return json.loads(view.config_json or "{}")
    except json.JSONDecodeError:
        return {}


def write_config(view: View, cfg: dict) -> None:
    view.config_json = json.dumps(cfg)
    view.save()


def merge_query_overrides(cfg: dict, query: dict) -> dict:
    """Layer URL query overrides on top of saved config (ephemeral)."""
    out = json.loads(json.dumps(cfg))  # deep copy
    filters = out.setdefault("filters", {})

    if "status" in query:
        ids = [int(x) for x in query.getlist("status") if x.isdigit()]
        if ids:
            filters["status_ids"] = ids
    if "tag" in query:
        ids = [int(x) for x in query.getlist("tag") if x.isdigit()]
        if ids:
            filters["tag_ids"] = ids
    if "assignee" in query:
        raw = query.getlist("assignee")
        filters["assignee_ids"] = [
            int(x) if x.isdigit() else x for x in raw
        ]
    if "due" in query:
        filters["due"] = query.get("due")
    if "sort" in query:
        by, _, dir_ = query.get("sort", "").partition(":")
        if by:
            out["sort"] = {"by": by, "dir": dir_ or "asc"}
    if "group" in query:
        out["group_by"] = query.get("group")
    return out


# ---------------------------------------------------------------------------
# Filter
# ---------------------------------------------------------------------------


def _resolve_assignee_ids(raw: list, current_user_id: int | None) -> list[int]:
    out: list[int] = []
    for x in raw:
        if x == "me":
            if current_user_id is not None:
                out.append(current_user_id)
        elif isinstance(x, int):
            out.append(x)
    return out


def filter_cards(
    cards: list[Card],
    cfg: dict,
    fields_by_id: dict[int, FieldDef],
    values_by_card: dict[int, dict[int, FieldValue]],
    current_user_id: int | None,
) -> list[Card]:
    filters = cfg.get("filters", {})
    if not filters:
        return cards

    status_ids = set(filters.get("status_ids") or [])
    status_cat = filters.get("status_cat")
    tag_ids = set(filters.get("tag_ids") or [])
    assignee_ids = set(
        _resolve_assignee_ids(filters.get("assignee_ids") or [], current_user_id)
    )
    due = filters.get("due")
    field_filters: dict[int, set] = {
        int(fid): set(vals)
        for fid, vals in (filters.get("fields") or {}).items()
        if vals
    }
    # Relation filters: {field_id: [target_card_id, ...]}.
    raw_rel = filters.get("relations") or {}
    relation_filters: dict[int, set[int]] = {}
    for fid, ids in raw_rel.items():
        try:
            relation_filters[int(fid)] = {
                int(x) for x in ids if str(x).isdigit()
            }
        except (TypeError, ValueError):
            continue
    # Pre-fetch the matching links: {field_id: {from_card_id, ...}}.
    matching_from_cards: dict[int, set[int]] = {}
    if relation_filters:
        for fid, targets in relation_filters.items():
            if not targets:
                continue
            from_ids = {
                row.from_card_id
                for row in CardLink.select().where(
                    (CardLink.field == fid) & (CardLink.to_card.in_(targets))
                )
            }
            matching_from_cards[fid] = from_ids

    today = datetime.date.today()
    week_end = today + datetime.timedelta(days=7)

    out: list[Card] = []
    status_categories: dict[int, str] = {}
    if status_cat:
        # Avoid re-fetching status rows for every card.
        for s in Status.select().where(Status.id.in_({c.status_id for c in cards if c.status_id})):
            status_categories[s.id] = s.category

    for c in cards:
        if status_ids and c.status_id not in status_ids:
            continue
        if status_cat:
            cat = status_categories.get(c.status_id)
            if cat != status_cat:
                continue
        if tag_ids and c.tag_id not in tag_ids:
            continue
        if assignee_ids and c.assignee_id not in assignee_ids:
            continue
        if due:
            if due == "overdue":
                if not c.due_date or c.due_date >= today:
                    continue
            elif due == "today":
                if c.due_date != today:
                    continue
            elif due == "week":
                if not c.due_date or not (today <= c.due_date <= week_end):
                    continue
            elif due == "none":
                if c.due_date is not None:
                    continue
            elif due == "any":
                if c.due_date is None:
                    continue
        if field_filters:
            card_vals = values_by_card.get(c.id, {})
            ok = True
            for fid, allowed in field_filters.items():
                fdef = fields_by_id.get(fid)
                if not fdef:
                    continue
                fv = card_vals.get(fid)
                if fdef.type == "select":
                    if not fv or fv.value_text not in allowed:
                        ok = False
                        break
                elif fdef.type == "multi_select":
                    items = []
                    if fv and fv.value_json:
                        try:
                            items = json.loads(fv.value_json)
                        except json.JSONDecodeError:
                            items = []
                    if not any(i in allowed for i in items):
                        ok = False
                        break
            if not ok:
                continue
        if matching_from_cards:
            ok = True
            for fid, from_ids in matching_from_cards.items():
                if c.id not in from_ids:
                    ok = False
                    break
            if not ok:
                continue
        out.append(c)
    return out


# ---------------------------------------------------------------------------
# Sort
# ---------------------------------------------------------------------------


_SORT_KEY_BUILTINS = {
    "title": lambda c: (c.title or "").lower(),
    "due_date": lambda c: (c.due_date is None, c.due_date or datetime.date.max),
    "created_at": lambda c: c.created_at,
    "updated_at": lambda c: c.updated_at,
    "position": lambda c: c.position,
}


def sort_cards(
    cards: list[Card],
    cfg: dict,
    status_positions: dict[int, int],
) -> list[Card]:
    sort_cfg = cfg.get("sort")
    if not sort_cfg:
        # Default: by status position then card position (board-friendly).
        return sorted(
            cards,
            key=lambda c: (
                status_positions.get(c.status_id, 9999),
                c.position,
                c.id,
            ),
        )
    by = sort_cfg.get("by", "position")
    dir_ = sort_cfg.get("dir", "asc")
    key = _SORT_KEY_BUILTINS.get(by, _SORT_KEY_BUILTINS["position"])
    return sorted(cards, key=key, reverse=(dir_ == "desc"))


# ---------------------------------------------------------------------------
# Group
# ---------------------------------------------------------------------------


def group_cards(
    cards: list[Card],
    cfg: dict,
    statuses: list[Status],
    users_by_id: dict[int, Any],
    fields_by_id: dict[int, FieldDef],
    values_by_card: dict[int, dict[int, FieldValue]],
    tags: list[Tag] | None = None,
) -> tuple[list[dict], list[Card]]:
    """Group cards into (groups, ungrouped).

    Each group dict: {"key": str_or_int, "label": str, "color": str|None, "cards": list[Card]}.
    For group_by=none, returns ([], cards).
    """
    mode = cfg.get("group_by") or "none"

    if mode == "none":
        return [], cards

    if mode == "status":
        groups_by_id: dict[int | None, list[Card]] = {s.id: [] for s in statuses}
        groups_by_id[None] = []
        for c in cards:
            groups_by_id.setdefault(c.status_id, []).append(c)
        out: list[dict] = []
        for s in statuses:
            out.append({
                "key": s.id,
                "label": s.name,
                "color": s.color,
                "status": s,
                "cards": groups_by_id.get(s.id, []),
            })
        # Cards with NULL status (shouldn't happen for healthy data).
        if groups_by_id.get(None):
            out.append({
                "key": None, "label": "(no status)", "color": None,
                "status": None, "cards": groups_by_id[None],
            })
        return out, []

    if mode == "tag":
        tag_list = tags or []
        buckets_by_tag: dict[int | None, list[Card]] = {t.id: [] for t in tag_list}
        buckets_by_tag[None] = []
        for c in cards:
            buckets_by_tag.setdefault(c.tag_id, []).append(c)
        out_tag: list[dict] = []
        for t in tag_list:
            out_tag.append({
                "key": t.id,
                "label": t.name,
                "color": t.color,
                "tag": t,
                "cards": buckets_by_tag.get(t.id, []),
            })
        # Untagged cards land in their own trailing group.
        if buckets_by_tag.get(None):
            out_tag.append({
                "key": None, "label": "(no tag)", "color": None,
                "tag": None, "cards": buckets_by_tag[None],
            })
        return out_tag, []

    if mode == "assignee":
        buckets: dict[int | None, list[Card]] = {}
        for c in cards:
            buckets.setdefault(c.assignee_id, []).append(c)
        out2: list[dict] = []
        for uid, items in sorted(buckets.items(), key=lambda kv: (kv[0] is None, kv[0] or 0)):
            user = users_by_id.get(uid) if uid else None
            out2.append({
                "key": uid,
                "label": user.name if user else "Unassigned",
                "color": None,
                "cards": items,
            })
        return out2, []

    if mode.startswith("field:"):
        try:
            fid = int(mode.split(":", 1)[1])
        except ValueError:
            return [], cards
        fdef = fields_by_id.get(fid)
        if not fdef:
            return [], cards

        if fdef.type == "relation":
            card_ids = [c.id for c in cards]
            links = (
                list(
                    CardLink.select().where(
                        (CardLink.field == fid) & (CardLink.from_card.in_(card_ids))
                    )
                )
                if card_ids
                else []
            )
            cards_by_id = {c.id: c for c in cards}
            by_target: dict[int | None, list[Card]] = {}
            linked: set[int] = set()
            for link in links:
                src = cards_by_id.get(link.from_card_id)
                if src is None:
                    continue
                by_target.setdefault(link.to_card_id, []).append(src)
                linked.add(link.from_card_id)
            for c in cards:
                if c.id not in linked:
                    by_target.setdefault(None, []).append(c)
            target_ids = [tid for tid in by_target.keys() if tid is not None]
            targets = (
                {t.id: t for t in Card.select().where(Card.id.in_(target_ids))}
                if target_ids
                else {}
            )
            out_rel: list[dict] = []
            for t in sorted(targets.values(), key=lambda t: (t.position, t.id)):
                out_rel.append({
                    "key": t.id,
                    "label": t.title or "Untitled",
                    "color": None,
                    "cards": by_target.get(t.id, []),
                })
            if by_target.get(None):
                out_rel.append({
                    "key": None, "label": "(none)", "color": None,
                    "cards": by_target[None],
                })
            return out_rel, []

        if fdef.type not in ("select", "multi_select"):
            return [], cards
        cfg_options = []
        try:
            cfg_options = json.loads(fdef.config_json).get("options", [])
        except json.JSONDecodeError:
            pass
        by_value: dict[str | None, list[Card]] = {}
        for c in cards:
            fv = values_by_card.get(c.id, {}).get(fid)
            keys: list[str | None]
            if fdef.type == "select":
                keys = [fv.value_text if fv else None]
            else:
                items: list[str] = []
                if fv and fv.value_json:
                    try:
                        items = json.loads(fv.value_json)
                    except json.JSONDecodeError:
                        items = []
                keys = items or [None]
            for k in keys:
                by_value.setdefault(k, []).append(c)
        out3: list[dict] = []
        for opt in cfg_options:
            out3.append({
                "key": opt["value"],
                "label": opt["label"],
                "color": opt.get("color", "gray"),
                "cards": by_value.get(opt["value"], []),
            })
        if by_value.get(None):
            out3.append({
                "key": None, "label": "(none)", "color": None,
                "cards": by_value[None],
            })
        return out3, []

    return [], cards


# ---------------------------------------------------------------------------
# All-in-one helper
# ---------------------------------------------------------------------------


def apply_view(
    cards: list[Card],
    cfg: dict,
    *,
    statuses: list[Status],
    users_by_id: dict[int, Any],
    fields_by_id: dict[int, FieldDef],
    values_by_card: dict[int, dict[int, FieldValue]],
    current_user_id: int | None,
    tags: list[Tag] | None = None,
) -> tuple[list[Card], list[dict]]:
    """Return (sorted_flat_cards, grouped) after filter/sort/group."""
    filtered = filter_cards(
        cards, cfg, fields_by_id, values_by_card, current_user_id
    )
    status_positions = {s.id: s.position for s in statuses}
    sorted_cards = sort_cards(filtered, cfg, status_positions)
    grouped, _ = group_cards(
        sorted_cards, cfg, statuses, users_by_id, fields_by_id, values_by_card,
        tags=tags,
    )
    return sorted_cards, grouped


# ---------------------------------------------------------------------------
# View CRUD helpers
# ---------------------------------------------------------------------------


VALID_KINDS = ("board", "table", "list", "markdown")
VALID_SORT_BY = ("title", "due_date", "created_at", "updated_at", "position")


def list_views(binder, user) -> list[View]:
    """All views accessible to `user` in the binder."""
    q = View.select().where(View.binder == binder).order_by(
        View.position, View.id
    )
    return [
        v for v in q
        if v.is_shared or (v.owner_user_id == (user.id if user else None))
    ]


def get_default_view(binder, user) -> View | None:
    views = list_views(binder, user)
    return views[0] if views else None
