"""Public forms.

A Form is a public-facing entry point that creates a card in a binder.
fields_json is the form's field selection (in order), each entry one of:
    {"kind": "title"}
    {"kind": "description"}
    {"kind": "field", "field_id": <int>, "required_override": bool|null}

`submit_form` validates the input, creates the card, and records a
"created" activity entry tagged with the form id. Rate-limiting +
honeypot are handled in the route, not here.
"""

from __future__ import annotations

import datetime
import json
import re
from typing import Any

from peewee import DoesNotExist

from models import (
    Binder,
    Card,
    FieldDef,
    Form,
    Status,
    User,
    slugify,
    unique_card_slug,
)
from services.activity import record as record_activity
from services.fields import coerce_value, upsert_value
from services.notifications import notify
from services.search import index_card


# ---------------------------------------------------------------------------
# Persistence helpers
# ---------------------------------------------------------------------------


def unique_form_slug(binder: Binder, name: str) -> str:
    base = slugify(name)
    candidate = base
    n = 2
    while (
        Form.select()
        .where((Form.binder == binder) & (Form.slug == candidate))
        .exists()
    ):
        candidate = f"{base}-{n}"
        n += 1
    return candidate


def parse_fields(form: Form) -> list[dict]:
    try:
        out = json.loads(form.fields_json or "[]")
    except json.JSONDecodeError:
        return []
    return out if isinstance(out, list) else []


# ---------------------------------------------------------------------------
# Field selection → renderable entries (used by both public + admin pages)
# ---------------------------------------------------------------------------


def expand_fields(form: Form) -> list[dict]:
    """For each entry in fields_json, build a render-friendly dict.

    Each output:
        {"kind": "title"|"description"|"field",
         "label": str,
         "required": bool,
         "field": FieldDef | None  (when kind == 'field')}
    """
    expanded: list[dict] = []
    for entry in parse_fields(form):
        kind = entry.get("kind")
        if kind == "title":
            expanded.append({
                "kind": "title", "label": "Title", "required": True, "field": None,
            })
        elif kind == "description":
            expanded.append({
                "kind": "description", "label": "Description",
                "required": bool(entry.get("required")), "field": None,
            })
        elif kind == "field":
            fid = entry.get("field_id")
            try:
                fdef = FieldDef.get(
                    (FieldDef.id == fid) & (FieldDef.binder == form.binder)
                )
            except DoesNotExist:
                continue
            override = entry.get("required_override")
            required = bool(fdef.required) if override is None else bool(override)
            expanded.append({
                "kind": "field", "label": fdef.name,
                "required": required, "field": fdef,
            })
    return expanded


# ---------------------------------------------------------------------------
# Submission
# ---------------------------------------------------------------------------


def submit_form(
    form: Form, request_form
) -> tuple[Card | None, list[str]]:
    """Process a submission. Returns (card, errors)."""
    entries = expand_fields(form)
    if not entries:
        return None, ["This form has no fields configured."]

    title = ""
    description = ""
    custom_values: list[tuple[FieldDef, dict[str, Any]]] = []
    errors: list[str] = []

    for entry in entries:
        kind = entry["kind"]
        if kind == "title":
            title = (request_form.get("title", "") or "").strip()
            if not title:
                errors.append("Title is required.")
        elif kind == "description":
            description = (request_form.get("description", "") or "").strip()
            if entry["required"] and not description:
                errors.append("Description is required.")
        elif kind == "field":
            fdef = entry["field"]
            # Mirror the requested "required" flag onto a clone for validation.
            fdef.required = entry["required"]
            key = f"field_{fdef.id}"
            if fdef.type == "multi_select":
                raw: Any = request_form.getlist(key)
            elif fdef.type == "checkbox":
                raw = request_form.get(key) is not None
            elif fdef.type == "relation":
                continue  # relations aren't form-fillable on the public form
            elif fdef.type in ("formula", "rollup"):
                continue  # formulas + rollups are computed, not user-supplied
            else:
                raw = request_form.get(key, "")
            ok, cols, err = coerce_value(fdef, raw)
            if not ok:
                errors.append(err or f"{fdef.name}: invalid")
                continue
            custom_values.append((fdef, cols))

    if errors:
        return None, errors

    # Pick a status: form default, else first open status in the binder.
    status = form.default_status
    if status is None:
        status = (
            Status.select()
            .where(Status.binder == form.binder)
            .order_by(Status.position)
            .first()
        )

    last = (
        Card.select()
        .where((Card.binder == form.binder) & (Card.status == status))
        .order_by(Card.position.desc())
        .first()
    )
    position = (last.position + 1) if last else 0

    card = Card.create(
        binder=form.binder,
        title=title,
        slug=unique_card_slug(form.binder, title),
        description_md=description,
        status=status,
        assignee=form.default_assignee,
        position=position,
        created_by=form.created_by,
    )
    for fdef, cols in custom_values:
        upsert_value(card, fdef, cols)

    record_activity(
        card, form.created_by, "created",
        payload={"via_form_id": form.id, "via_form_name": form.name},
    )
    # Notify the default assignee (if set + not the form's creator).
    if form.default_assignee_id and form.default_assignee_id != (form.created_by_id or -1):
        notify(form.default_assignee, "assignment", card, actor=form.created_by)
    index_card(card)
    return card, []
