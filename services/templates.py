"""Workspace template loading + application.

Templates live in templates_data/workspaces/*.json. Each file has:
  - slug, name, description
  - binders: [{name, slug, icon, statuses: [...], fields: [...]}]
    - status: {name, color, category}
    - field:  {name, key, type, ...type-specific config}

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
    Binder,
    FieldDef,
    Status,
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
}


def _build_field_config(spec: dict, slug_to_binder_id: dict[str, int]) -> dict:
    """Return the FieldDef.config_json shape for a spec entry."""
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
    return cfg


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
        seed_default_views(binder)

    # Pass 2: custom fields (relations now resolvable).
    fields_created = 0
    for spec in binder_specs:
        wanted_slug = spec.get("slug") or unique_binder_slug(workspace, spec["name"])
        bid = slug_to_binder_id.get(wanted_slug)
        if bid is None:
            continue
        # Skip if binder already had fields (re-apply protection).
        if FieldDef.select().where(FieldDef.binder == bid).exists():
            continue
        for f_pos, fspec in enumerate(spec.get("fields") or []):
            ftype = fspec.get("type", "text")
            if ftype not in _VALID_FIELD_TYPES:
                continue
            cfg = _build_field_config(fspec, slug_to_binder_id)
            if cfg.get("_skip"):
                # Relation target missing — drop the field.
                continue
            FieldDef.create(
                binder=bid,
                key=fspec.get("key") or fspec["name"].lower().replace(" ", "_"),
                name=fspec["name"],
                type=ftype,
                position=f_pos,
                config_json=json.dumps(cfg),
                required=bool(fspec.get("required", False)),
            )
            fields_created += 1

    return binders_created, fields_created
