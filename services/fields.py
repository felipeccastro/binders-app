"""Custom fields: definitions, values, validation, form-binding.

Field types: text | textarea | number | date | select | multi_select | checkbox.
Relation is reserved for Phase 4 and is not surfaced here.

Storage shape:
  FieldDef.config_json:
    select / multi_select: {"options": [{"value": "v", "label": "L", "color": "blue"}]}
    number:                {"min": 0, "max": 100}

  FieldValue picks ONE column per type:
    text/textarea/select: value_text
    number:               value_num
    date:                 value_date
    checkbox:             value_bool
    multi_select:         value_json (JSON list of option values)
"""

from __future__ import annotations

import datetime
import json
from typing import Any

from peewee import DoesNotExist

from models import Binder, Card, FieldDef, FieldValue, slugify


VALID_TYPES = (
    "text",
    "textarea",
    "number",
    "date",
    "select",
    "multi_select",
    "checkbox",
    "relation",
    "formula",
    "rollup",
)

SELECT_COLORS = {"gray", "blue", "green", "orange", "red", "purple", "pink"}


def list_fields(binder: Binder) -> list[FieldDef]:
    return list(
        FieldDef.select()
        .where(FieldDef.binder == binder)
        .order_by(FieldDef.position, FieldDef.id)
    )


def get_values_for_card(card: Card) -> dict[int, FieldValue]:
    return {
        v.field_id: v
        for v in FieldValue.select().where(FieldValue.card == card)
    }


def get_values_for_cards(cards: list[Card]) -> dict[int, dict[int, FieldValue]]:
    """{card_id: {field_id: FieldValue}} for the given cards."""
    if not cards:
        return {}
    ids = [c.id for c in cards]
    out: dict[int, dict[int, FieldValue]] = {cid: {} for cid in ids}
    for v in FieldValue.select().where(FieldValue.card_id.in_(ids)):
        out.setdefault(v.card_id, {})[v.field_id] = v
    return out


def unique_field_key(binder: Binder, name: str) -> str:
    base = slugify(name).replace("-", "_") or "field"
    candidate = base
    n = 2
    while (
        FieldDef.select()
        .where((FieldDef.binder == binder) & (FieldDef.key == candidate))
        .exists()
    ):
        candidate = f"{base}_{n}"
        n += 1
    return candidate


def config_for(field: FieldDef) -> dict:
    try:
        return json.loads(field.config_json or "{}")
    except json.JSONDecodeError:
        return {}


def parse_select_options(raw: str | None) -> list[dict]:
    """Accept a newline-separated list of `label[|color]` lines."""
    if not raw:
        return []
    out: list[dict] = []
    seen: set[str] = set()
    for line in raw.splitlines():
        line = line.strip()
        if not line:
            continue
        if "|" in line:
            label, color = (part.strip() for part in line.split("|", 1))
        else:
            label, color = line, "gray"
        if color not in SELECT_COLORS:
            color = "gray"
        value = slugify(label).replace("-", "_")
        if not value or value in seen:
            continue
        seen.add(value)
        out.append({"value": value, "label": label, "color": color})
    return out


def serialize_select_options(options: list[dict]) -> str:
    """Inverse of parse_select_options — for editing in the settings form."""
    return "\n".join(
        f"{o['label']}|{o.get('color', 'gray')}" for o in options
    )


def build_config(field_type: str, form) -> dict:
    cfg: dict[str, Any] = {}
    if field_type in ("select", "multi_select"):
        cfg["options"] = parse_select_options(form.get("options"))
    if field_type == "number":
        for k in ("min", "max"):
            raw = form.get(k)
            if raw:
                try:
                    cfg[k] = float(raw)
                except ValueError:
                    pass
    if field_type == "relation":
        raw = form.get("related_binder_id")
        if raw and raw.isdigit():
            cfg["related_binder_id"] = int(raw)
    if field_type == "formula":
        expr = (form.get("expr") or "").strip()
        if expr:
            cfg["expr"] = expr
        result_type = (form.get("result_type") or "auto").strip()
        from services.formulas import VALID_RESULT_TYPES
        if result_type not in VALID_RESULT_TYPES:
            result_type = "auto"
        cfg["result_type"] = result_type
    if field_type == "rollup":
        from services.rollups import (
            VALID_AGGREGATIONS,
            VALID_RESULT_TYPES as ROLLUP_RESULT_TYPES,
        )
        rel = form.get("relation_field_id")
        if rel and rel.isdigit():
            cfg["relation_field_id"] = int(rel)
        tgt = form.get("target_field_id")
        if tgt and tgt.isdigit():
            cfg["target_field_id"] = int(tgt)
        agg = (form.get("aggregation") or "count").lower()
        if agg not in VALID_AGGREGATIONS:
            agg = "count"
        cfg["aggregation"] = agg
        rtype = (form.get("rollup_result_type") or "auto").strip()
        if rtype not in ROLLUP_RESULT_TYPES:
            rtype = "auto"
        cfg["result_type"] = rtype
    return cfg


def coerce_value(
    field: FieldDef, raw: Any
) -> tuple[bool, dict[str, Any], str | None]:
    """Validate + project raw form input into FieldValue columns.

    Returns (ok, columns_dict, error_message). columns_dict has keys among
    value_text/value_num/value_date/value_bool/value_json.
    """
    cfg = config_for(field)
    ft = field.type

    if isinstance(raw, str):
        raw = raw.strip()

    def empty(msg: str) -> tuple[bool, dict[str, Any], str | None]:
        if field.required:
            return False, {}, f"{field.name} is required"
        return True, {}, None

    if ft == "text":
        if not raw:
            return empty(field.name)
        return True, {"value_text": raw[:500]}, None

    if ft == "textarea":
        if not raw:
            return empty(field.name)
        return True, {"value_text": raw}, None

    if ft == "number":
        if raw in (None, ""):
            return empty(field.name)
        try:
            num = float(raw)
        except (TypeError, ValueError):
            return False, {}, f"{field.name} must be a number"
        if "min" in cfg and num < cfg["min"]:
            return False, {}, f"{field.name} must be ≥ {cfg['min']}"
        if "max" in cfg and num > cfg["max"]:
            return False, {}, f"{field.name} must be ≤ {cfg['max']}"
        return True, {"value_num": num}, None

    if ft == "date":
        if not raw:
            return empty(field.name)
        try:
            d = datetime.date.fromisoformat(raw)
        except (TypeError, ValueError):
            return False, {}, f"{field.name} must be a valid date"
        return True, {"value_date": d}, None

    if ft == "checkbox":
        b = bool(raw)
        if not b:
            return True, {}, None  # unchecked → no row
        return True, {"value_bool": True}, None

    if ft == "select":
        if not raw:
            return empty(field.name)
        allowed = {o["value"] for o in cfg.get("options", [])}
        if raw not in allowed:
            return False, {}, f"{field.name}: invalid option"
        return True, {"value_text": raw}, None

    if ft == "multi_select":
        items = raw if isinstance(raw, list) else ([raw] if raw else [])
        allowed = {o["value"] for o in cfg.get("options", [])}
        items = [i for i in items if i in allowed]
        if not items:
            return empty(field.name)
        return True, {"value_json": json.dumps(items)}, None

    if ft == "relation":
        # Relations are managed via CardLink rows, not FieldValue. The form
        # binder skips this type; nothing to coerce here.
        return True, {}, None

    if ft == "formula":
        # Formulas are computed at render time; nothing to persist.
        return True, {}, None

    if ft == "rollup":
        # Rollups are computed at render time; nothing to persist.
        return True, {}, None

    return False, {}, f"{field.name}: unsupported type"


_VALUE_COLUMNS = ("value_text", "value_num", "value_date", "value_bool", "value_json")


def upsert_value(card: Card, field: FieldDef, columns: dict[str, Any]) -> None:
    """Persist a FieldValue. Empty columns dict means delete any existing row."""
    full = {k: columns.get(k) for k in _VALUE_COLUMNS}
    all_empty = all(v is None for v in full.values())

    try:
        fv = FieldValue.get(
            (FieldValue.card == card) & (FieldValue.field == field)
        )
    except DoesNotExist:
        fv = None

    if all_empty:
        if fv is not None:
            fv.delete_instance()
        return

    if fv is None:
        FieldValue.create(card=card, field=field, **full)
    else:
        for k, v in full.items():
            setattr(fv, k, v)
        fv.save()


def apply_form(card: Card, form) -> list[str]:
    """Read all `field_<id>` inputs from a Flask form and persist.

    Returns a list of error strings; an empty list means all good.
    """
    fields = list_fields(card.binder)
    errors: list[str] = []
    for f in fields:
        if f.type in ("relation", "formula", "rollup"):
            continue  # relations use CardLink; formula/rollup are computed
        key = f"field_{f.id}"
        if f.type == "multi_select":
            raw: Any = form.getlist(key)
        elif f.type == "checkbox":
            raw = form.get(key) is not None
        else:
            raw = form.get(key, "")
        ok, cols, err = coerce_value(f, raw)
        if not ok:
            errors.append(err or f"{f.name}: invalid")
            continue
        upsert_value(card, f, cols)
    return errors


def display_value(field: FieldDef, fv: FieldValue | None) -> Any:
    """Return a template-friendly value for the given field."""
    if fv is None:
        return None
    if field.type in ("text", "textarea", "select"):
        return fv.value_text
    if field.type == "number":
        return fv.value_num
    if field.type == "date":
        return fv.value_date
    if field.type == "checkbox":
        return bool(fv.value_bool)
    if field.type == "multi_select":
        if not fv.value_json:
            return []
        try:
            return json.loads(fv.value_json)
        except json.JSONDecodeError:
            return []
    return None


def option_lookup(field: FieldDef) -> dict[str, dict]:
    """{option_value: option_dict} for select/multi_select fields."""
    return {o["value"]: o for o in config_for(field).get("options", [])}
