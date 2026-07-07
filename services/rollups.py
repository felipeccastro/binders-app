"""Rollup fields: aggregate a value across cards linked via a relation field.

A rollup field on binder A has a config like:

    {
      "relation_field_id": <id of a relation FieldDef on binder A>,
      "target_field_id":   <id of a FieldDef on the related binder, or null>,
      "aggregation":       "count" | "sum" | "avg" | "min" | "max",
      "result_type":       "auto" | "number" | "text" | "date"
    }

Forward direction only: from a card in A, follow the relation to linked cards in
binder B and aggregate one of their fields.

`count` is the only aggregation that doesn't require a target field.

Like formulas, rollups are computed at render time — never stored. Errors render
as #REF (missing referenced field), #TYPE (wrong target type for the aggregation),
or #ERR.
"""

from __future__ import annotations

import datetime
import json
from typing import Any

from models import Card, CardLink, FieldDef, FieldValue


VALID_AGGREGATIONS = ("count", "sum", "avg", "min", "max")
VALID_RESULT_TYPES = ("auto", "number", "text", "date")


class RollupError(Exception):
    sentinel = "#ERR"


class RefError(RollupError):
    sentinel = "#REF"


class TypeMismatch(RollupError):
    sentinel = "#TYPE"


def _parse_config(field: FieldDef) -> dict:
    try:
        return json.loads(field.config_json or "{}")
    except json.JSONDecodeError:
        return {}


def _coerce_int(v: Any) -> int | None:
    if isinstance(v, int):
        return v
    if isinstance(v, str) and v.isdigit():
        return int(v)
    return None


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def validate_config(
    cfg: dict,
    binder_relation_fields: list[FieldDef],
    target_fields_by_relation: dict[int, list[FieldDef]],
) -> str | None:
    """Validate a rollup config before persisting. Returns error message or None.

    Args:
        cfg: candidate {relation_field_id, target_field_id, aggregation, result_type}
        binder_relation_fields: relation FieldDefs on the current binder.
        target_fields_by_relation: {relation_field_id: [valid target FieldDefs]}.
    """
    rel_id = _coerce_int(cfg.get("relation_field_id"))
    if rel_id is None:
        return "Pick a relation field."
    rel_ids = {f.id for f in binder_relation_fields}
    if rel_id not in rel_ids:
        return "Unknown relation field."

    agg = (cfg.get("aggregation") or "").lower()
    if agg not in VALID_AGGREGATIONS:
        return f"Unknown aggregation: {agg!r}"

    target_id = _coerce_int(cfg.get("target_field_id"))
    if agg != "count":
        if target_id is None:
            return f"{agg.upper()} needs a target field."
        valid_targets = {f.id for f in target_fields_by_relation.get(rel_id, [])}
        if target_id not in valid_targets:
            return "Target field not available on the related binder."

    return None


def render_value(v: Any, result_type: str | None) -> str:
    if v is None:
        return ""
    if isinstance(v, bool):
        return "✓" if v else "—"
    if isinstance(v, float):
        if v.is_integer():
            return str(int(v))
        return f"{v:g}"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, datetime.date):
        return v.strftime("%b %d, %Y")
    return str(v)


# ---------------------------------------------------------------------------
# Aggregation helpers
# ---------------------------------------------------------------------------


def _native_value(field: FieldDef, fv: FieldValue | None) -> Any:
    if fv is None:
        return None
    t = field.type
    if t == "number":
        return fv.value_num
    if t == "date":
        return fv.value_date
    if t == "checkbox":
        return bool(fv.value_bool) if fv.value_bool is not None else None
    if t in ("text", "textarea", "select"):
        return fv.value_text
    if t == "multi_select":
        try:
            return json.loads(fv.value_json or "[]")
        except json.JSONDecodeError:
            return []
    return None


def _aggregate(agg: str, values: list[Any]) -> Any:
    if agg == "count":
        return len(values)
    # Other aggregations operate on non-None values.
    cleaned = [v for v in values if v is not None and v != ""]
    if not cleaned:
        return None
    if agg == "sum":
        try:
            return sum(float(v) for v in cleaned)
        except (TypeError, ValueError) as e:
            raise TypeMismatch(f"sum: {e}") from e
    if agg == "avg":
        try:
            nums = [float(v) for v in cleaned]
        except (TypeError, ValueError) as e:
            raise TypeMismatch(f"avg: {e}") from e
        return sum(nums) / len(nums)
    if agg in ("min", "max"):
        try:
            return min(cleaned) if agg == "min" else max(cleaned)
        except TypeError as e:
            raise TypeMismatch(f"{agg}: {e}") from e
    raise RollupError(f"unknown aggregation: {agg}")


# ---------------------------------------------------------------------------
# Card-level computation (batched across many cards)
# ---------------------------------------------------------------------------


def compute_for_cards(
    cards: list[Card],
    fields: list[FieldDef],
) -> dict[int, dict[int, str]]:
    """Compute every rollup field for each card in `cards`.

    Returns {card_id: {field_id: rendered_string}}.
    """
    rollup_fields = [f for f in fields if f.type == "rollup"]
    out: dict[int, dict[int, str]] = {c.id: {} for c in cards}
    if not rollup_fields or not cards:
        return out

    card_ids = [c.id for c in cards]
    fields_by_id = {f.id: f for f in fields}

    # Pre-build per rollup field, the set of relation_field + target_field used.
    # Then batch the lookups: CardLink rows by relation_field, target FieldValue
    # rows for the to_cards.
    configs: dict[int, dict] = {}
    for f in rollup_fields:
        cfg = _parse_config(f)
        configs[f.id] = cfg

    # All relation field ids referenced.
    rel_field_ids: set[int] = set()
    target_field_ids: set[int] = set()
    for f in rollup_fields:
        cfg = configs[f.id]
        rel_id = _coerce_int(cfg.get("relation_field_id"))
        tgt_id = _coerce_int(cfg.get("target_field_id"))
        if rel_id is not None:
            rel_field_ids.add(rel_id)
        if tgt_id is not None:
            target_field_ids.add(tgt_id)

    # Each rollup relation field → the binder it points at, so we can also fold
    # in links stored on the OTHER side of the same relationship.
    rel_field_defs = (
        {f.id: f for f in FieldDef.select().where(FieldDef.id.in_(rel_field_ids))}
        if rel_field_ids
        else {}
    )
    rel_related_binder: dict[int, int | None] = {}
    for rid, rf in rel_field_defs.items():
        try:
            rc = json.loads(rf.config_json or "{}")
        except json.JSONDecodeError:
            rc = {}
        rel_related_binder[rid] = _coerce_int(rc.get("related_binder_id"))

    # links_by_card[(card_id, relation_field_id)] = [related_card_id, ...]
    # Forward: links made THROUGH the rollup's own relation field.
    links_by_card: dict[tuple[int, int], list[int]] = {}
    if rel_field_ids:
        for link in (
            CardLink.select()
            .where(
                (CardLink.from_card.in_(card_ids))
                & (CardLink.field.in_(rel_field_ids))
            )
        ):
            links_by_card.setdefault(
                (link.from_card_id, link.field_id), []
            ).append(link.to_card_id)

    # Reverse: the same relationship is often stored on the detail side (e.g.
    # each Rent Payment points to its Tenant), leaving the aggregating card with
    # no forward links. A rollup is forward-only by config, so without this it
    # would render blank. Fold in every incoming link whose source card lives in
    # the relation's related binder — that's the same relationship seen from the
    # other end — attributing it to that rollup's relation field. Deduped against
    # the forward links so a card linked both ways is counted once.
    rels_by_binder: dict[int, list[int]] = {}
    for rid, rb in rel_related_binder.items():
        if rb is not None:
            rels_by_binder.setdefault(rb, []).append(rid)
    if rels_by_binder:
        rev_rows = list(CardLink.select().where(CardLink.to_card.in_(card_ids)))
        from_ids = list({r.from_card_id for r in rev_rows})
        from_binder = (
            {c.id: c.binder_id
             for c in Card.select(Card.id, Card.binder).where(Card.id.in_(from_ids))}
            if from_ids
            else {}
        )
        for r in rev_rows:
            for rid in rels_by_binder.get(from_binder.get(r.from_card_id), []):
                bucket = links_by_card.setdefault((r.to_card_id, rid), [])
                if r.from_card_id not in bucket:
                    bucket.append(r.from_card_id)

    # Collect all related card ids we'll need values for (forward + reverse).
    referenced_to_cards: set[int] = set()
    for ids in links_by_card.values():
        referenced_to_cards.update(ids)

    # Target FieldDefs (looked up from DB — they may live in another binder).
    target_field_defs: dict[int, FieldDef] = {}
    if target_field_ids:
        for f in FieldDef.select().where(FieldDef.id.in_(target_field_ids)):
            target_field_defs[f.id] = f

    # Pre-fetch FieldValue rows for the target fields × referenced to_cards.
    target_values: dict[tuple[int, int], FieldValue] = {}
    if referenced_to_cards and target_field_ids:
        for fv in (
            FieldValue.select()
            .where(
                (FieldValue.card.in_(referenced_to_cards))
                & (FieldValue.field.in_(target_field_ids))
            )
        ):
            target_values[(fv.card_id, fv.field_id)] = fv

    for c in cards:
        for rf in rollup_fields:
            cfg = configs[rf.id]
            out[c.id][rf.id] = _compute_one(
                cfg=cfg,
                card_id=c.id,
                links_by_card=links_by_card,
                target_field_defs=target_field_defs,
                target_values=target_values,
            )
    return out


def _compute_one(
    *,
    cfg: dict,
    card_id: int,
    links_by_card: dict[tuple[int, int], list[int]],
    target_field_defs: dict[int, FieldDef],
    target_values: dict[tuple[int, int], FieldValue],
) -> str:
    rel_id = _coerce_int(cfg.get("relation_field_id"))
    tgt_id = _coerce_int(cfg.get("target_field_id"))
    agg = (cfg.get("aggregation") or "").lower()
    result_type = cfg.get("result_type") or "auto"

    if rel_id is None or agg not in VALID_AGGREGATIONS:
        return RefError.sentinel
    if agg != "count" and tgt_id is None:
        return RefError.sentinel
    if tgt_id is not None and tgt_id not in target_field_defs:
        return RefError.sentinel

    linked_ids = links_by_card.get((card_id, rel_id), [])

    if agg == "count":
        return render_value(len(linked_ids), result_type)

    target_field = target_field_defs[tgt_id]  # type: ignore[index]
    values: list[Any] = []
    for to_id in linked_ids:
        fv = target_values.get((to_id, tgt_id))
        values.append(_native_value(target_field, fv))

    try:
        result = _aggregate(agg, values)
    except RollupError as e:
        return getattr(e, "sentinel", "#ERR")

    return render_value(result, result_type)
