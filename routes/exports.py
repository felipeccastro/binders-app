"""CSV export of a binder's cards.

One row per card. Columns are the built-in card attributes followed by each
custom field in display order. Multi-select values are joined with `; `,
relations are joined card titles, dates are ISO strings.
"""

from __future__ import annotations

import csv
import io
import json
import re
from typing import Any

from flask import Blueprint, Response, abort, g
from peewee import DoesNotExist

from models import Binder, Card, CardLink, FieldDef, FieldValue, Status, User
from services.auth import load_workspace
from services.formulas import compute_for_cards as compute_formula_values
from services.rollups import compute_for_cards as compute_rollup_values


bp = Blueprint("exports", __name__, url_prefix="/w/<slug>/b/<binder_slug>")


@bp.url_value_preprocessor
def _load(endpoint: str | None, values: dict[str, Any] | None) -> None:
    if values is None:
        return
    slug = values.pop("slug", None)
    binder_slug = values.pop("binder_slug", None)
    if slug is None or binder_slug is None:
        abort(404)
    workspace = load_workspace(slug)
    try:
        binder = Binder.get(
            (Binder.workspace == workspace)
            & (Binder.slug == binder_slug)
            & (Binder.archived_at.is_null(True))
        )
    except DoesNotExist:
        abort(404)
    # CSV export dumps every card in the binder unscoped — staff/agents only.
    if getattr(g, "workspace_role", None) == "client":
        abort(403)
    g.binder = binder


def _safe_filename(name: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", name).strip("._-") or "binder"
    return cleaned[:80]


def _format_field_value(fd: FieldDef, fv: FieldValue | None) -> str:
    if fv is None:
        return ""
    if fd.type in ("text", "textarea", "select"):
        return fv.value_text or ""
    if fd.type == "number":
        return "" if fv.value_num is None else str(fv.value_num)
    if fd.type == "date":
        return fv.value_date.isoformat() if fv.value_date else ""
    if fd.type == "checkbox":
        return "true" if fv.value_bool else "false"
    if fd.type == "multi_select":
        try:
            return "; ".join(json.loads(fv.value_json or "[]"))
        except (ValueError, TypeError):
            return ""
    return ""


@bp.route("/export.csv", methods=["GET"])
def csv_export() -> Any:
    binder: Binder = g.binder

    fields = list(
        FieldDef.select()
        .where(FieldDef.binder == binder)
        .order_by(FieldDef.position, FieldDef.id)
    )

    cards = list(
        Card.select()
        .where((Card.binder == binder) & (Card.archived_at.is_null(True)))
        .order_by(Card.position, Card.id)
    )
    card_ids = [c.id for c in cards]

    # Pre-load FieldValue rows: {card_id: {field_id: FieldValue}}
    values_by_card: dict[int, dict[int, FieldValue]] = {cid: {} for cid in card_ids}
    if card_ids and fields:
        for fv in FieldValue.select().where(FieldValue.card.in_(card_ids)):
            values_by_card.setdefault(fv.card_id, {})[fv.field_id] = fv

    # Pre-load relation links — for each (from_card, relation field), the list
    # of target card titles. Cheaper than per-card queries.
    relation_field_ids = [f.id for f in fields if f.type == "relation"]
    links_by_card_field: dict[tuple[int, int], list[str]] = {}
    if card_ids and relation_field_ids:
        for ln in (
            CardLink.select(CardLink, Card)
            .join(Card, on=(CardLink.to_card == Card.id))
            .where(
                (CardLink.from_card.in_(card_ids))
                & (CardLink.field.in_(relation_field_ids))
            )
        ):
            links_by_card_field.setdefault((ln.from_card_id, ln.field_id), []).append(
                ln.to_card.title
            )

    # Resolve assignee + status names once.
    user_names: dict[int, str] = {
        u.id: u.name for u in User.select().where(
            User.id.in_({c.assignee_id for c in cards if c.assignee_id})
            if any(c.assignee_id for c in cards) else User.id.is_null()
        )
    }
    status_names: dict[int, str] = {
        s.id: s.name for s in Status.select().where(Status.binder == binder)
    }

    formula_values = compute_formula_values(cards, fields, values_by_card)
    rollup_values = compute_rollup_values(cards, fields)

    buf = io.StringIO()
    writer = csv.writer(buf)

    header = ["ID", "Title", "Status", "Assignee", "Due date", "Description"]
    for f in fields:
        header.append(f.name)
    writer.writerow(header)

    for c in cards:
        row = [
            c.id,
            c.title,
            status_names.get(c.status_id, ""),
            user_names.get(c.assignee_id, "") if c.assignee_id else "",
            c.due_date.isoformat() if c.due_date else "",
            c.description_md or "",
        ]
        for f in fields:
            if f.type == "relation":
                row.append("; ".join(links_by_card_field.get((c.id, f.id), [])))
            elif f.type == "formula":
                row.append(formula_values.get(c.id, {}).get(f.id, ""))
            elif f.type == "rollup":
                row.append(rollup_values.get(c.id, {}).get(f.id, ""))
            else:
                row.append(_format_field_value(f, values_by_card.get(c.id, {}).get(f.id)))
        writer.writerow(row)

    filename = f"{_safe_filename(binder.slug or binder.name)}.csv"
    return Response(
        buf.getvalue(),
        mimetype="text/csv",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-Content-Type-Options": "nosniff",
        },
    )
