"""Workspace template loading + application.

Templates live in templates_data/workspaces/*.json. Each file has:
  - slug, name, description
  - binders: [{name, slug, icon, statuses: [...], tags: [...], fields: [...], automations: [...]}]
    - status: {name, color, category}
    - tag:    a plain name string, or {name, color}
    - field:  {name, key, type, ...type-specific config}
    - automation: {name, trigger_type, trigger_config, condition_expr, actions}

Two-pass apply: create all binders + statuses first, then create fields
so relation targets can be resolved by slug. Idempotent against rerun:
binders that already exist (by slug) get skipped entirely.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

from models import (
    Automation,
    Binder,
    FieldDef,
    Status,
    Tag,
    User,
    Workspace,
    seed_default_views,
    unique_binder_slug,
)


TEMPLATES_DIR = Path(__file__).parent.parent / "templates_data" / "workspaces"


# ---------------------------------------------------------------------------
# Discovery / loading
# ---------------------------------------------------------------------------


def _load_one(path: Path) -> dict[str, Any]:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


@lru_cache(maxsize=1)
def _all_templates() -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    if not TEMPLATES_DIR.exists():
        return out
    for path in sorted(TEMPLATES_DIR.glob("*.json")):
        try:
            data = _load_one(path)
        except (OSError, json.JSONDecodeError):
            continue
        slug = data.get("slug") or path.stem
        out[slug] = data
    return out


# Display order: blank last, others alphabetical by name.
def list_templates() -> list[dict[str, Any]]:
    all_ts = _all_templates()
    ordered = sorted(all_ts.values(), key=lambda t: (t["slug"] == "blank", t["name"]))
    return ordered


def get_template(slug: str) -> dict[str, Any] | None:
    return _all_templates().get(slug)


# ---------------------------------------------------------------------------
# Apply
# ---------------------------------------------------------------------------


_VALID_FIELD_TYPES = {
    "text", "textarea", "number", "date",
    "select", "multi_select", "checkbox", "relation",
    "formula", "rollup",
}


def _build_field_config(spec: dict, slug_to_binder_id: dict[str, int]) -> dict:
    """Return the FieldDef.config_json shape for a spec entry.

    Rollup configs that reference another field by key are NOT resolved here
    — that's done in a deferred pass once every non-rollup field exists.
    """
    ftype = spec["type"]
    cfg: dict[str, Any] = {}
    if ftype in ("select", "multi_select"):
        cfg["options"] = [
            {
                "value": o["value"],
                "label": o["label"],
                "color": o.get("color", "gray"),
            }
            for o in spec.get("options", [])
        ]
    elif ftype == "number":
        if "min" in spec:
            cfg["min"] = spec["min"]
        if "max" in spec:
            cfg["max"] = spec["max"]
    elif ftype == "relation":
        target_slug = spec.get("related_binder_slug")
        bid = slug_to_binder_id.get(target_slug) if target_slug else None
        if bid is None:
            return {"_skip": True}
        cfg["related_binder_id"] = bid
    elif ftype == "formula":
        cfg["expr"] = spec.get("expr") or ""
        cfg["result_type"] = spec.get("result_type") or "auto"
    elif ftype == "rollup":
        # Refs are resolved in pass 3 — keep the keys here as a placeholder.
        cfg["aggregation"] = spec.get("aggregation") or "count"
        cfg["result_type"] = spec.get("result_type") or "auto"
        cfg["_via_relation_key"] = spec.get("via_relation_key")
        cfg["_target_field_key"] = spec.get("target_field_key")
    return cfg


def _resolve_automation_config(
    cfg: dict[str, Any],
    status_by_name: dict[str, int],
    field_by_key: dict[str, int],
) -> dict[str, Any]:
    """Resolve template-friendly status names and field keys to DB IDs."""
    out: dict[str, Any] = {}
    for key, value in (cfg or {}).items():
        if key == "to_status":
            sid = status_by_name.get(str(value).lower())
            if sid is not None:
                out["to_status_id"] = sid
            continue
        if key == "status":
            sid = status_by_name.get(str(value).lower())
            if sid is not None:
                out["status_id"] = sid
            continue
        if key == "field":
            fid = field_by_key.get(str(value))
            if fid is not None:
                out["field_id"] = fid
            continue
        out[key] = value
    return out


def _seed_automations_for_binder(binder_id: int, specs: list[dict]) -> int:
    """Create template automations for a binder if it has none yet."""
    if not specs:
        return 0
    if Automation.select().where(Automation.binder == binder_id).exists():
        return 0

    status_by_name = {
        s.name.lower(): s.id
        for s in Status.select().where(Status.binder == binder_id)
    }
    field_by_key = {
        f.key: f.id
        for f in FieldDef.select().where(FieldDef.binder == binder_id)
    }

    created = 0
    for pos, spec in enumerate(specs):
        trigger_type = spec.get("trigger_type")
        actions = spec.get("actions") or []
        if trigger_type not in ("card_created", "status_changed", "field_changed"):
            continue
        if not isinstance(actions, list) or not actions:
            continue

        resolved_actions = []
        for action in actions:
            if not isinstance(action, dict):
                continue
            atype = action.get("type")
            if atype not in (
                "set_status",
                "set_field",
                "set_due_offset",
                "notify_assignee",
                "send_email",
            ):
                continue
            resolved_actions.append({
                "type": atype,
                "config": _resolve_automation_config(
                    action.get("config") or {}, status_by_name, field_by_key
                ),
            })
        if not resolved_actions:
            continue

        trigger_cfg = _resolve_automation_config(
            spec.get("trigger_config") or {}, status_by_name, field_by_key
        )
        Automation.create(
            binder=binder_id,
            name=spec.get("name") or "Template automation",
            active=bool(spec.get("active", True)),
            trigger_type=trigger_type,
            trigger_config_json=json.dumps(trigger_cfg),
            condition_expr=spec.get("condition_expr") or "",
            actions_json=json.dumps(resolved_actions),
            position=pos,
        )
        created += 1
    return created


def apply_template(
    workspace: Workspace, template_slug: str, user: User
) -> tuple[int, int]:
    """Apply a template to an empty/partial workspace.

    Returns (binders_created, fields_created). Existing binders in the
    workspace (same slug) are skipped silently — re-applying a template
    won't duplicate data.
    """
    template = get_template(template_slug)
    if template is None:
        return 0, 0

    binder_specs = template.get("binders", []) or []
    if not binder_specs:
        return 0, 0

    # Pass 1: binders, statuses, default views.
    slug_to_binder_id: dict[str, int] = {}
    binders_created = 0
    for pos, spec in enumerate(binder_specs):
        wanted_slug = spec.get("slug") or unique_binder_slug(workspace, spec["name"])
        existing = (
            Binder.select()
            .where((Binder.workspace == workspace) & (Binder.slug == wanted_slug))
            .first()
        )
        if existing is not None:
            slug_to_binder_id[wanted_slug] = existing.id
            continue
        binder = Binder.create(
            workspace=workspace,
            slug=wanted_slug,
            name=spec["name"],
            icon=spec.get("icon", "folder"),
            position=pos,
            created_by=user,
        )
        slug_to_binder_id[wanted_slug] = binder.id
        binders_created += 1
        for s_pos, s in enumerate(spec.get("statuses") or []):
            Status.create(
                binder=binder,
                name=s["name"],
                color=s.get("color", "gray"),
                category=s.get("category", "open"),
                position=s_pos,
            )
        for t_pos, t in enumerate(spec.get("tags") or []):
            # A tag spec is either a plain name or {"name", "color"}.
            if isinstance(t, str):
                t = {"name": t}
            Tag.create(
                binder=binder,
                name=t["name"],
                color=t.get("color", "gray"),
                position=t_pos,
            )
        seed_default_views(binder, spec.get("view"))

    # Pass 2: custom fields — defer rollups so target fields exist first.
    # binder_field_keys[binder_id][field_key] = field_id
    binder_field_keys: dict[int, dict[str, int]] = {}
    # deferred rollups: (binder_id, position, fspec, cfg_with_placeholders)
    deferred_rollups: list[tuple[int, int, dict, dict]] = []
    fields_created = 0
    for spec in binder_specs:
        wanted_slug = spec.get("slug") or unique_binder_slug(workspace, spec["name"])
        bid = slug_to_binder_id.get(wanted_slug)
        if bid is None:
            continue
        # Skip if binder already had fields (re-apply protection).
        if FieldDef.select().where(FieldDef.binder == bid).exists():
            continue
        keys_for_binder = binder_field_keys.setdefault(bid, {})
        for f_pos, fspec in enumerate(spec.get("fields") or []):
            ftype = fspec.get("type", "text")
            if ftype not in _VALID_FIELD_TYPES:
                continue
            cfg = _build_field_config(fspec, slug_to_binder_id)
            if cfg.get("_skip"):
                # Relation target missing — drop the field.
                continue
            if ftype == "rollup":
                deferred_rollups.append((bid, f_pos, fspec, cfg))
                continue
            new_field = FieldDef.create(
                binder=bid,
                key=fspec.get("key") or fspec["name"].lower().replace(" ", "_"),
                name=fspec["name"],
                type=ftype,
                position=f_pos,
                config_json=json.dumps(cfg),
                required=bool(fspec.get("required", False)),
            )
            keys_for_binder[new_field.key] = new_field.id
            fields_created += 1

    # Pass 3: rollups — resolve via_relation_key and target_field_key.
    for bid, pos, fspec, cfg in deferred_rollups:
        keys_for_binder = binder_field_keys.get(bid, {})
        rel_key = cfg.pop("_via_relation_key", None)
        tgt_key = cfg.pop("_target_field_key", None)
        rel_field_id = keys_for_binder.get(rel_key) if rel_key else None
        if rel_field_id is None:
            continue  # relation field on this binder is missing — drop rollup
        try:
            rel_field = FieldDef.get_by_id(rel_field_id)
        except FieldDef.DoesNotExist:
            continue
        try:
            rel_cfg = json.loads(rel_field.config_json or "{}")
        except json.JSONDecodeError:
            rel_cfg = {}
        target_binder_id = rel_cfg.get("related_binder_id")
        cfg["relation_field_id"] = rel_field_id
        # Resolve target field (skip lookup for count aggregation).
        if cfg.get("aggregation") != "count":
            target_keys = binder_field_keys.get(target_binder_id, {})
            target_field_id = target_keys.get(tgt_key) if tgt_key else None
            if target_field_id is None:
                continue  # target field missing — drop rollup
            cfg["target_field_id"] = target_field_id
        FieldDef.create(
            binder=bid,
            key=fspec.get("key") or fspec["name"].lower().replace(" ", "_"),
            name=fspec["name"],
            type="rollup",
            position=pos,
            config_json=json.dumps(cfg),
            required=False,
        )
        fields_created += 1

    # Pass 4: automations — resolve status names and field keys to IDs.
    for spec in binder_specs:
        wanted_slug = spec.get("slug") or unique_binder_slug(workspace, spec["name"])
        bid = slug_to_binder_id.get(wanted_slug)
        if bid is None:
            continue
        _seed_automations_for_binder(bid, spec.get("automations") or [])

    return binders_created, fields_created
