"""Write tools for the AI assistant.

The chat assistant (services/ai.py) can call these to mutate the *current
workspace*: create/edit binders, statuses, fields/relations, forms,
automations, and card data. Each function takes (workspace, actor, role) plus
structured keyword args (the LLM supplies JSON, so there's no Flask-form
parsing here) and returns a small dict the model reads back.

Design rules (locked in with the user):
  - Creates/edits apply immediately. The agent loop runs them inline.
  - The only destructive op is archiving a binder (reversible) — and it is
    NOT executed here. `archive_binder` returns a `pending_action` descriptor;
    services.ai stashes it on the assistant message so the chat can render an
    Apply/Cancel control. `execute_pending_action` runs it on confirm.
  - No hard deletes are exposed. If the user asks, the model declines and
    points them to Settings.
  - Everything is scoped to `workspace`; workspace creation is out of scope.
  - Permission gating mirrors the web routes: structural writes need `admin`;
    card writes need `member`.

All functions are defensive: they return `{"error": "..."}` rather than
raising, so a confused model gets a message it can relay and retry.
"""

from __future__ import annotations

import datetime
import json
from typing import Any, Callable

from peewee import DoesNotExist

from models import (
    Automation,
    Binder,
    Card,
    FieldDef,
    Form,
    Status,
    Tag,
    User,
    WorkspaceMember,
    seed_default_statuses,
    seed_default_views,
    unique_binder_slug,
    unique_card_slug,
)
from services.auth import role_at_least
from services.activity import record as record_activity
from services.automations import VALID_ACTION_TYPES, VALID_TRIGGERS, validate_condition
from services.fields import (
    VALID_TYPES,
    config_for,
    coerce_value,
    parse_select_options,
    unique_field_key,
    upsert_value,
)
from services.forms import unique_form_slug
from services.formulas import VALID_RESULT_TYPES as FORMULA_RESULT_TYPES
from services.formulas import validate as validate_formula
from services.relations import (
    add_link,
    related_binder,
    related_binder_id,
    relation_fields_for_binder,
    remove_link,
)
from services import rollups
from services.search import index_card

# Mirror the constants the web routes validate against.
COLORS = {"gray", "blue", "green", "orange", "red", "purple", "pink"}
CATEGORIES = {"open", "in_progress", "done", "archived"}

# Field types the assistant can create. Rollups reference a relation field plus
# a target field on the related binder — we resolve both by name below.
CREATABLE_FIELD_TYPES = (
    "text", "textarea", "number", "date", "select", "multi_select",
    "checkbox", "relation", "formula", "rollup",
)


# ---------------------------------------------------------------------------
# Permission + lookup helpers
# ---------------------------------------------------------------------------


def _need(role: str | None, minimum: str) -> str | None:
    """Return an error message if `role` is below `minimum`, else None."""
    if role is None or not role_at_least(role, minimum):
        return f"This needs the {minimum} role; the chat owner is {role or 'not a member'}."
    return None


def _find_binder(workspace, name: str) -> Binder | None:
    name = (name or "").strip().lower()
    if not name:
        return None
    binders = list(
        Binder.select().where(
            (Binder.workspace == workspace) & (Binder.archived_at.is_null(True))
        )
    )
    for b in binders:
        if b.name.lower() == name:
            return b
    for b in binders:
        if name in b.name.lower():
            return b
    return None


def _find_in(rows: list, name: str, attr: str = "name"):
    name = (name or "").strip().lower()
    if not name:
        return None
    for r in rows:
        if (getattr(r, attr) or "").lower() == name:
            return r
    for r in rows:
        if name in (getattr(r, attr) or "").lower():
            return r
    return None


def _find_status(binder: Binder, name: str) -> Status | None:
    return _find_in(list(Status.select().where(Status.binder == binder)), name)


# Colours cycled when the AI creates tags without specifying one, so tags read
# as distinct chips by default instead of all-gray. Mirrors the template palette.
_TAG_PALETTE = ["blue", "green", "orange", "purple", "pink", "red"]


def _next_tag_color(binder: Binder) -> str:
    n = Tag.select().where(Tag.binder == binder).count()
    return _TAG_PALETTE[n % len(_TAG_PALETTE)]


def _resolve_tag(binder: Binder, name: str | None) -> Tag | None:
    """Resolve a tag by name within a binder, creating it on demand (with a
    cycled colour). Empty → None (i.e. untag). Tags are created lazily so the
    assistant can tag freely."""
    if name is None:
        return None
    name = name.strip()
    if not name:
        return None
    existing = list(Tag.select().where(Tag.binder == binder))
    found = _find_in(existing, name)
    if found is not None:
        return found
    pos = (max((t.position for t in existing), default=-1)) + 1
    return Tag.create(
        binder=binder, name=name, color=_next_tag_color(binder), position=pos
    )


def _find_field(binder: Binder, name: str) -> FieldDef | None:
    return _find_in(list(FieldDef.select().where(FieldDef.binder == binder)), name)


def _find_form(binder: Binder, name: str) -> Form | None:
    return _find_in(
        list(Form.select().where((Form.binder == binder) & (Form.archived_at.is_null(True)))),
        name,
    )


def _find_automation(binder: Binder, name: str) -> Automation | None:
    return _find_in(list(Automation.select().where(Automation.binder == binder)), name)


def _workspace_members(workspace) -> list[User]:
    return list(
        User.select()
        .join(WorkspaceMember, on=(WorkspaceMember.user == User.id))
        .where(WorkspaceMember.workspace == workspace)
    )


def _resolve_assignee(workspace, actor: User | None, raw: str | None) -> tuple[User | None, str | None]:
    """Resolve an assignee reference (name, email, or 'me'). Returns
    (user, error). (None, None) means 'no assignee' was requested."""
    raw = (raw or "").strip()
    if not raw:
        return None, None
    if raw.lower() in ("me", "myself") and actor is not None:
        return actor, None
    members = _workspace_members(workspace)
    low = raw.lower()
    for u in members:
        if (u.email or "").lower() == low or (u.name or "").lower() == low:
            return u, None
    for u in members:
        if low in (u.name or "").lower():
            return u, None
    return None, f"No workspace member matches {raw!r}."


def _next_position(model, **where) -> int:
    q = model.select()
    for k, v in where.items():
        q = q.where(getattr(model, k) == v)
    last = q.order_by(model.position.desc()).first()
    return (last.position + 1) if last else 0


# ---------------------------------------------------------------------------
# Binders
# ---------------------------------------------------------------------------


# Rotated across custom in_progress statuses that don't specify their own colour,
# so a tailored lifecycle looks varied instead of three shades of blue.
_STATUS_COLOR_ROTATION = ("blue", "orange", "purple", "pink", "red")


def _seed_custom_statuses(binder: Binder, specs: list) -> list[str]:
    """Seed a binder with a caller-defined lifecycle instead of Todo/In Progress/
    Done. Each spec is a string 'Name', 'Name|color', or 'Name|color|category'
    (color/category optional). Missing categories are inferred by position
    (first=open, last=done, else in_progress); missing colors follow the
    category (open=gray, done=green) with in_progress rotating for variety."""
    names: list[str] = []
    n = len(specs)
    rot = 0
    pos = 0
    for spec in specs:
        parts = [p.strip() for p in str(spec).split("|")]
        name = parts[0]
        if not name:
            continue
        color = (parts[1].lower() if len(parts) > 1 else "")
        category = (parts[2].lower() if len(parts) > 2 else "")
        if category not in CATEGORIES:
            category = "open" if pos == 0 else ("done" if pos == n - 1 else "in_progress")
        if color not in COLORS:
            if category == "open":
                color = "gray"
            elif category == "done":
                color = "green"
            elif category == "archived":
                color = "gray"
            else:
                color = _STATUS_COLOR_ROTATION[rot % len(_STATUS_COLOR_ROTATION)]
                rot += 1
        Status.create(binder=binder, name=name, color=color, category=category, position=pos)
        names.append(name)
        pos += 1
    return names


def create_binder(workspace, actor, role, *, name: str, icon: str = "folder",
                  statuses: Any = None, tags: Any = None) -> dict:
    if err := _need(role, "admin"):
        return {"error": err}
    name = (name or "").strip()
    if not name:
        return {"error": "Binder name is required."}
    binder = Binder.create(
        workspace=workspace,
        slug=unique_binder_slug(workspace, name),
        name=name,
        icon=(icon or "folder").strip() or "folder",
        position=_next_position(Binder, workspace=workspace),
        created_by=actor,
    )
    specs = [s for s in statuses if str(s).strip()] if isinstance(statuses, list) else []
    if specs:
        created = _seed_custom_statuses(binder, specs)
        note = f"Created with statuses: {', '.join(created)}."
    else:
        seed_default_statuses(binder)
        note = "Created with default statuses (Todo/In Progress/Done)."
    tag_specs = [t for t in tags if str(t).strip()] if isinstance(tags, list) else []
    tag_names: list[str] = []
    for name_ in tag_specs:
        tag_names.append(_resolve_tag(binder, str(name_)).name)
    if tag_names:
        note += f" Tags: {', '.join(tag_names)}."
    seed_default_views(binder)
    return {"ok": True, "binder": binder.name, "slug": binder.slug,
            "note": note + " List/Board/Table/Markdown views added."}


def rename_binder(workspace, actor, role, *, binder_name: str, new_name: str) -> dict:
    if err := _need(role, "admin"):
        return {"error": err}
    binder = _find_binder(workspace, binder_name)
    if binder is None:
        return {"error": f"No binder named {binder_name!r}."}
    new_name = (new_name or "").strip()
    if not new_name:
        return {"error": "New name is required."}
    binder.name = new_name
    binder.save()
    return {"ok": True, "binder": binder.name}


def archive_binder(workspace, actor, role, *, binder_name: str) -> dict:
    """Destructive — does NOT execute. Returns a pending_action descriptor for
    the caller to stash and have the user confirm."""
    if err := _need(role, "admin"):
        return {"error": err}
    binder = _find_binder(workspace, binder_name)
    if binder is None:
        return {"error": f"No binder named {binder_name!r}."}
    return {
        "status": "pending_confirmation",
        "message": (
            f"Prepared to archive the {binder.name!r} binder. This is reversible "
            "but awaits the user's confirmation — tell them to click Apply to proceed."
        ),
        "pending_action": {
            "type": "archive_binder",
            "binder_id": binder.id,
            "binder_name": binder.name,
        },
    }


# ---------------------------------------------------------------------------
# Statuses
# ---------------------------------------------------------------------------


def create_status(workspace, actor, role, *, binder_name: str, name: str,
                  color: str = "gray", category: str = "open") -> dict:
    if err := _need(role, "admin"):
        return {"error": err}
    binder = _find_binder(workspace, binder_name)
    if binder is None:
        return {"error": f"No binder named {binder_name!r}."}
    name = (name or "").strip()
    if not name:
        return {"error": "Status name is required."}
    Status.create(
        binder=binder,
        name=name,
        color=color if color in COLORS else "gray",
        category=category if category in CATEGORIES else "open",
        position=_next_position(Status, binder=binder),
    )
    return {"ok": True, "binder": binder.name, "status": name}


def create_tag(workspace, actor, role, *, binder_name: str, name: str,
               color: str | None = None) -> dict:
    if err := _need(role, "admin"):
        return {"error": err}
    binder = _find_binder(workspace, binder_name)
    if binder is None:
        return {"error": f"No binder named {binder_name!r}."}
    name = (name or "").strip()
    if not name:
        return {"error": "Tag name is required."}
    existing = _find_in(list(Tag.select().where(Tag.binder == binder)), name)
    if existing is not None:
        return {"ok": True, "binder": binder.name, "tag": existing.name, "existing": True}
    # Default to a cycled colour so tags aren't all gray unless one is given.
    chosen = color if (color in COLORS) else _next_tag_color(binder)
    Tag.create(
        binder=binder,
        name=name,
        color=chosen,
        position=_next_position(Tag, binder=binder),
    )
    return {"ok": True, "binder": binder.name, "tag": name, "color": chosen}


def update_status(workspace, actor, role, *, binder_name: str, status_name: str,
                  new_name: str | None = None, color: str | None = None,
                  category: str | None = None) -> dict:
    if err := _need(role, "admin"):
        return {"error": err}
    binder = _find_binder(workspace, binder_name)
    if binder is None:
        return {"error": f"No binder named {binder_name!r}."}
    status = _find_status(binder, status_name)
    if status is None:
        return {"error": f"No status named {status_name!r} in {binder.name!r}."}
    if new_name and new_name.strip():
        status.name = new_name.strip()
    if color and color in COLORS:
        status.color = color
    if category and category in CATEGORIES:
        status.category = category
    status.save()
    return {"ok": True, "binder": binder.name, "status": status.name}


# ---------------------------------------------------------------------------
# Fields / relations
# ---------------------------------------------------------------------------


def _options_text(options: Any) -> str:
    """The select-option parser wants newline-separated `label[|color]` lines;
    the LLM gives us a list of strings. Bridge the two."""
    if isinstance(options, str):
        return options
    if isinstance(options, list):
        return "\n".join(str(o) for o in options)
    return ""


def _build_rollup_cfg(
    binder: Binder,
    cfg: dict[str, Any],
    relation_field_name: str | None,
    target_field_name: str | None,
    aggregation: str | None,
    result_type: str | None,
) -> str | None:
    """Populate `cfg` for a rollup field, resolving the relation + target fields
    by name. Returns an error string or None. Mirrors routes/binder.py's
    _rollup_target_fields / _validate_rollup so chat and Settings agree on what
    is valid."""
    agg = (aggregation or "").strip().lower()
    if agg not in rollups.VALID_AGGREGATIONS:
        return (
            "Rollups need an aggregation ∈ "
            + "/".join(rollups.VALID_AGGREGATIONS)
            + " (count needs no target; the rest aggregate a target field)."
        )

    rel_fields = relation_fields_for_binder(binder)
    rel = _find_in(rel_fields, relation_field_name or "")
    if rel is None:
        return (
            "Rollups aggregate across a relation — create a relation field on "
            f"{binder.name!r} first, then pass its name as relation_field_name."
        )

    # Valid targets: non-computed, non-relation fields on the related binder.
    target_binder = related_binder(rel)
    valid_targets = [
        f for f in FieldDef.select().where(FieldDef.binder == target_binder)
        if f.type not in ("formula", "rollup", "relation")
    ] if target_binder is not None else []

    target_field_id = None
    if agg != "count":
        tgt = _find_in(valid_targets, target_field_name or "")
        if tgt is None:
            avail = ", ".join(f.name for f in valid_targets) or "(none)"
            return (
                f"{agg.upper()} rollups need a target_field_name on the related "
                f"binder. Available: {avail}."
            )
        target_field_id = tgt.id

    cfg["relation_field_id"] = rel.id
    cfg["target_field_id"] = target_field_id
    cfg["aggregation"] = agg
    cfg["result_type"] = result_type if result_type in rollups.VALID_RESULT_TYPES else "auto"

    verr = rollups.validate_config(cfg, rel_fields, {rel.id: valid_targets})
    if verr:
        return f"Rollup error: {verr}"
    return None


def create_field(workspace, actor, role, *, binder_name: str, name: str, type: str,
                 options: Any = None, related_binder_name: str | None = None,
                 expr: str | None = None, result_type: str | None = None,
                 relation_field_name: str | None = None,
                 target_field_name: str | None = None,
                 aggregation: str | None = None,
                 required: bool = False) -> dict:
    if err := _need(role, "admin"):
        return {"error": err}
    binder = _find_binder(workspace, binder_name)
    if binder is None:
        return {"error": f"No binder named {binder_name!r}."}
    name = (name or "").strip()
    if not name:
        return {"error": "Field name is required."}
    if type not in CREATABLE_FIELD_TYPES:
        return {"error": f"Unknown field type {type!r}. Allowed: {', '.join(CREATABLE_FIELD_TYPES)}."}

    cfg: dict[str, Any] = {}
    if type in ("select", "multi_select"):
        cfg["options"] = parse_select_options(_options_text(options))
        if not cfg["options"]:
            return {"error": "Select fields need at least one option."}
    elif type == "relation":
        target = _find_binder(workspace, related_binder_name or "")
        if target is None:
            return {"error": "Pick an existing target binder (related_binder_name) for the relation."}
        cfg["related_binder_id"] = target.id
    elif type == "formula":
        expr = (expr or "").strip()
        if not expr:
            return {"error": "Formula fields need an expression (expr)."}
        verr = validate_formula(expr)
        if verr:
            return {"error": f"Formula error: {verr}"}
        cfg["expr"] = expr
        cfg["result_type"] = result_type if result_type in FORMULA_RESULT_TYPES else "auto"
    elif type == "rollup":
        rerr = _build_rollup_cfg(
            binder, cfg, relation_field_name, target_field_name, aggregation, result_type
        )
        if rerr:
            return {"error": rerr}

    FieldDef.create(
        binder=binder,
        key=unique_field_key(binder, name),
        name=name,
        type=type,
        position=_next_position(FieldDef, binder=binder),
        config_json=json.dumps(cfg),
        required=bool(required),
    )
    return {"ok": True, "binder": binder.name, "field": name, "type": type}


def update_field(workspace, actor, role, *, binder_name: str, field_name: str,
                 new_name: str | None = None, required: bool | None = None,
                 options: Any = None) -> dict:
    if err := _need(role, "admin"):
        return {"error": err}
    binder = _find_binder(workspace, binder_name)
    if binder is None:
        return {"error": f"No binder named {binder_name!r}."}
    field = _find_field(binder, field_name)
    if field is None:
        return {"error": f"No field named {field_name!r} in {binder.name!r}."}
    if new_name and new_name.strip():
        field.name = new_name.strip()
    if required is not None:
        field.required = bool(required)
    if options is not None and field.type in ("select", "multi_select"):
        parsed = parse_select_options(_options_text(options))
        if not parsed:
            return {"error": "Select fields need at least one option."}
        cfg = config_for(field)
        cfg["options"] = parsed
        field.config_json = json.dumps(cfg)
        _drop_orphaned_select_values(field, {o["value"] for o in parsed})
    field.save()
    return {"ok": True, "binder": binder.name, "field": field.name}


def _drop_orphaned_select_values(field: FieldDef, allowed: set[str]) -> None:
    """Remove option values no longer valid after a select's options change.
    Mirrors routes/binder.py:_drop_orphaned_select_values."""
    from models import FieldValue

    if field.type == "select":
        for fv in FieldValue.select().where(FieldValue.field == field):
            if fv.value_text and fv.value_text not in allowed:
                fv.delete_instance()
    elif field.type == "multi_select":
        for fv in FieldValue.select().where(FieldValue.field == field):
            if not fv.value_json:
                continue
            try:
                items = json.loads(fv.value_json)
            except json.JSONDecodeError:
                items = []
            kept = [i for i in items if i in allowed]
            if kept == items:
                continue
            if kept:
                fv.value_json = json.dumps(kept)
                fv.save()
            else:
                fv.delete_instance()


# ---------------------------------------------------------------------------
# Forms
# ---------------------------------------------------------------------------


def _build_form_fields(binder: Binder, fields: Any) -> tuple[list[dict], str | None]:
    """Turn a list like ["title", "description", "Priority"] into fields_json
    entries. Field names are resolved against the binder."""
    if not isinstance(fields, list) or not fields:
        return [], "Provide a non-empty list of form fields (e.g. ['title', 'Priority'])."
    entries: list[dict] = []
    for item in fields:
        key = str(item).strip()
        low = key.lower()
        if low == "title":
            entries.append({"kind": "title"})
        elif low == "description":
            entries.append({"kind": "description"})
        else:
            fdef = _find_field(binder, key)
            if fdef is None:
                return [], f"No field named {key!r} in {binder.name!r}."
            if fdef.type in ("relation", "formula", "rollup"):
                return [], f"Field {fdef.name!r} ({fdef.type}) can't go on a public form."
            entries.append({"kind": "field", "field_id": fdef.id})
    if not any(e["kind"] == "title" for e in entries):
        entries.insert(0, {"kind": "title"})
    return entries, None


def create_form(workspace, actor, role, *, binder_name: str, name: str, fields: Any,
                intro: str | None = None, success: str | None = None,
                default_status_name: str | None = None) -> dict:
    if err := _need(role, "admin"):
        return {"error": err}
    binder = _find_binder(workspace, binder_name)
    if binder is None:
        return {"error": f"No binder named {binder_name!r}."}
    name = (name or "").strip()
    if not name:
        return {"error": "Form name is required."}
    entries, ferr = _build_form_fields(binder, fields)
    if ferr:
        return {"error": ferr}

    default_status = None
    if default_status_name:
        default_status = _find_status(binder, default_status_name)
        if default_status is None:
            return {"error": f"No status named {default_status_name!r} in {binder.name!r}."}

    form = Form.create(
        binder=binder,
        slug=unique_form_slug(binder, name),
        name=name,
        intro_md=(intro or "").strip(),
        success_md=(success or "").strip() or "Thanks — we've recorded your submission.",
        fields_json=json.dumps(entries),
        default_status=default_status,
        created_by=actor,
    )
    return {"ok": True, "binder": binder.name, "form": form.name, "slug": form.slug}


def update_form(workspace, actor, role, *, binder_name: str, form_name: str,
                new_name: str | None = None, fields: Any = None,
                intro: str | None = None, success: str | None = None,
                default_status_name: str | None = None) -> dict:
    if err := _need(role, "admin"):
        return {"error": err}
    binder = _find_binder(workspace, binder_name)
    if binder is None:
        return {"error": f"No binder named {binder_name!r}."}
    form = _find_form(binder, form_name)
    if form is None:
        return {"error": f"No form named {form_name!r} in {binder.name!r}."}
    if new_name and new_name.strip():
        form.name = new_name.strip()
    if intro is not None:
        form.intro_md = intro.strip()
    if success is not None:
        form.success_md = success.strip() or form.success_md
    if fields is not None:
        entries, ferr = _build_form_fields(binder, fields)
        if ferr:
            return {"error": ferr}
        form.fields_json = json.dumps(entries)
    if default_status_name is not None:
        status = _find_status(binder, default_status_name) if default_status_name else None
        if default_status_name and status is None:
            return {"error": f"No status named {default_status_name!r} in {binder.name!r}."}
        form.default_status = status
    form.save()
    return {"ok": True, "binder": binder.name, "form": form.name}


# ---------------------------------------------------------------------------
# Automations
# ---------------------------------------------------------------------------


def create_automation(workspace, actor, role, *, binder_name: str, name: str,
                      trigger_type: str, action_type: str, condition: str | None = None,
                      trigger_status_name: str | None = None,
                      trigger_field_name: str | None = None,
                      trigger_days_before: Any = None,
                      action_status_name: str | None = None,
                      action_field_name: str | None = None,
                      action_value: Any = None, action_days: Any = None,
                      action_message: str | None = None, action_to: str | None = None,
                      action_subject: str | None = None, action_body: str | None = None,
                      active: bool = True) -> dict:
    if err := _need(role, "admin"):
        return {"error": err}
    binder = _find_binder(workspace, binder_name)
    if binder is None:
        return {"error": f"No binder named {binder_name!r}."}
    name = (name or "").strip()
    if not name:
        return {"error": "Automation name is required."}
    if trigger_type not in VALID_TRIGGERS:
        return {"error": f"Unknown trigger {trigger_type!r}. Allowed: {', '.join(VALID_TRIGGERS)}."}
    if action_type not in VALID_ACTION_TYPES:
        return {"error": f"Unknown action {action_type!r}. Allowed: {', '.join(VALID_ACTION_TYPES)}."}

    # Trigger config
    trigger_cfg: dict[str, Any] = {}
    if trigger_type == "status_changed" and trigger_status_name:
        s = _find_status(binder, trigger_status_name)
        if s is None:
            return {"error": f"No status named {trigger_status_name!r} in {binder.name!r}."}
        trigger_cfg["to_status_id"] = s.id
    elif trigger_type == "field_changed" and trigger_field_name:
        f = _find_field(binder, trigger_field_name)
        if f is None:
            return {"error": f"No field named {trigger_field_name!r} in {binder.name!r}."}
        trigger_cfg["field_id"] = f.id
    elif trigger_type == "due_date_reached":
        if trigger_days_before is None or str(trigger_days_before).strip() == "":
            trigger_cfg["days_before"] = 0
        else:
            try:
                trigger_cfg["days_before"] = int(trigger_days_before)
            except (TypeError, ValueError):
                return {"error": "trigger_days_before must be an integer."}

    # Condition
    condition = (condition or "").strip()
    cerr = validate_condition(condition)
    if cerr:
        return {"error": f"Condition error: {cerr}"}

    # Action config
    action_cfg, aerr = _build_action_cfg(
        binder, action_type, action_status_name, action_field_name,
        action_value, action_days, action_message, action_to, action_subject, action_body,
    )
    if aerr:
        return {"error": aerr}

    Automation.create(
        binder=binder,
        name=name,
        trigger_type=trigger_type,
        trigger_config_json=json.dumps(trigger_cfg),
        condition_expr=condition,
        actions_json=json.dumps([{"type": action_type, "config": action_cfg}]),
        active=bool(active),
        position=_next_position(Automation, binder=binder),
    )
    return {"ok": True, "binder": binder.name, "automation": name, "active": bool(active)}


def _build_action_cfg(binder, action_type, status_name, field_name, value, days,
                      message, to, subject, body) -> tuple[dict, str | None]:
    cfg: dict[str, Any] = {}
    if action_type == "set_status":
        s = _find_status(binder, status_name or "")
        if s is None:
            return {}, "set_status needs an existing action_status_name."
        cfg["status_id"] = s.id
    elif action_type == "set_field":
        f = _find_field(binder, field_name or "")
        if f is None:
            return {}, "set_field needs an existing action_field_name."
        if f.type in ("formula", "rollup", "relation"):
            return {}, "Computed and relation fields can't be set by an automation."
        cfg["field_id"] = f.id
        cfg["value"] = value if value is not None else ""
    elif action_type == "set_due_offset":
        try:
            cfg["days"] = int(days)
        except (TypeError, ValueError):
            return {}, "set_due_offset needs an integer action_days."
    elif action_type == "notify_assignee":
        msg = (message or "").strip()
        if not msg:
            return {}, "notify_assignee needs an action_message."
        cfg["message"] = msg
    elif action_type == "send_email":
        to = (to or "").strip()
        subject = (subject or "").strip()
        if not to:
            return {}, "send_email needs an action_to (an address or 'assignee')."
        if not subject:
            return {}, "send_email needs an action_subject."
        cfg["to"] = to
        cfg["subject"] = subject
        cfg["body"] = (body or "").strip()
    return cfg, None


def toggle_automation(workspace, actor, role, *, binder_name: str,
                      automation_name: str, active: bool) -> dict:
    if err := _need(role, "admin"):
        return {"error": err}
    binder = _find_binder(workspace, binder_name)
    if binder is None:
        return {"error": f"No binder named {binder_name!r}."}
    a = _find_automation(binder, automation_name)
    if a is None:
        return {"error": f"No automation named {automation_name!r} in {binder.name!r}."}
    a.active = bool(active)
    a.save()
    return {"ok": True, "binder": binder.name, "automation": a.name, "active": a.active}


# ---------------------------------------------------------------------------
# Cards + card data
# ---------------------------------------------------------------------------


def _normalize_select_value(field: FieldDef, raw: Any) -> Any:
    """LLMs tend to pass option labels ('High'); the store wants option values
    ('high'). Map labels → values where possible, leaving other input alone."""
    opts = config_for(field).get("options", [])
    by_value = {o["value"] for o in opts}
    by_label = {o["label"].lower(): o["value"] for o in opts}

    def one(v: Any) -> Any:
        s = str(v).strip()
        if s in by_value:
            return s
        return by_label.get(s.lower(), s)

    if field.type == "multi_select":
        items = raw if isinstance(raw, list) else [raw]
        return [one(v) for v in items if v not in (None, "")]
    return one(raw)


def _apply_card_fields(card: Card, binder: Binder, fields: Any) -> list[str]:
    """Apply a {field_name: value} dict to a card. Returns error strings."""
    if not isinstance(fields, dict):
        return []
    errors: list[str] = []
    defs = list(FieldDef.select().where(FieldDef.binder == binder))
    for fname, raw in fields.items():
        fdef = _find_in(defs, str(fname))
        if fdef is None:
            errors.append(f"No field named {fname!r}.")
            continue
        if fdef.type in ("relation", "formula", "rollup"):
            errors.append(f"{fdef.name} ({fdef.type}) can't be set this way.")
            continue
        value = raw
        if fdef.type in ("select", "multi_select"):
            value = _normalize_select_value(fdef, raw)
        ok, cols, err = coerce_value(fdef, value)
        if not ok:
            errors.append(err or f"{fdef.name}: invalid")
            continue
        upsert_value(card, fdef, cols)
    return errors


def create_card(workspace, actor, role, *, binder_name: str, title: str,
                status_name: str | None = None, tag_name: str | None = None,
                assignee: str | None = None,
                due_date: str | None = None, description: str | None = None,
                fields: Any = None) -> dict:
    if err := _need(role, "member"):
        return {"error": err}
    binder = _find_binder(workspace, binder_name)
    if binder is None:
        return {"error": f"No binder named {binder_name!r}."}
    title = (title or "").strip()
    if not title:
        return {"error": "Card title is required."}

    status = _find_status(binder, status_name) if status_name else None
    if status is None:
        status = Status.select().where(Status.binder == binder).order_by(Status.position).first()

    tag = _resolve_tag(binder, tag_name) if tag_name else None

    assignee_user, aerr = _resolve_assignee(workspace, actor, assignee)
    if aerr:
        return {"error": aerr}

    due = None
    if due_date:
        try:
            due = datetime.date.fromisoformat(due_date.strip())
        except (TypeError, ValueError):
            return {"error": f"due_date must be ISO format (YYYY-MM-DD), got {due_date!r}."}

    card = Card.create(
        binder=binder,
        title=title,
        slug=unique_card_slug(binder, title),
        description_md=(description or "").strip(),
        status=status,
        tag=tag,
        assignee=assignee_user,
        due_date=due,
        created_by=actor,
        position=_next_position(Card, binder=binder, status=status) if status else 0,
    )
    record_activity(card, actor, "created", payload={"via": "ai_chat"})
    field_errors = _apply_card_fields(card, binder, fields)
    index_card(card)

    # Fire automations after fields are set so conditions see them.
    from services.automations import fire_card_created
    fire_card_created(card, actor)

    out = {"ok": True, "binder": binder.name, "card_id": card.id, "title": card.title}
    if field_errors:
        out["field_warnings"] = field_errors
    return out


def update_card(workspace, actor, role, *, card_id: int, title: str | None = None,
                status_name: str | None = None, tag_name: str | None = None,
                assignee: str | None = None,
                due_date: str | None = None, description: str | None = None,
                fields: Any = None) -> dict:
    if err := _need(role, "member"):
        return {"error": err}
    try:
        card = (
            Card.select().join(Binder)
            .where(
                (Card.id == int(card_id))
                & (Binder.workspace == workspace)
                & (Card.archived_at.is_null(True))
            )
            .get()
        )
    except (DoesNotExist, TypeError, ValueError):
        return {"error": f"No card #{card_id} in this workspace."}

    binder = card.binder
    old_status_id = card.status_id

    if title and title.strip():
        old = card.title
        card.title = title.strip()
        if card.title != old:
            record_activity(card, actor, "title_changed", {"from": old, "to": card.title})
    if description is not None:
        card.description_md = description.strip()
        record_activity(card, actor, "desc_changed")
    if status_name:
        s = _find_status(binder, status_name)
        if s is None:
            return {"error": f"No status named {status_name!r} in {binder.name!r}."}
        card.status = s
    if tag_name is not None:
        # "" clears the tag; a name resolves (creating the tag on demand).
        card.tag = _resolve_tag(binder, tag_name)
    if assignee is not None:
        if assignee.strip() == "":
            card.assignee = None
        else:
            au, aerr = _resolve_assignee(workspace, actor, assignee)
            if aerr:
                return {"error": aerr}
            card.assignee = au
    if due_date is not None:
        if due_date.strip() == "":
            card.due_date = None
        else:
            try:
                card.due_date = datetime.date.fromisoformat(due_date.strip())
            except (TypeError, ValueError):
                return {"error": f"due_date must be ISO format (YYYY-MM-DD), got {due_date!r}."}

    card.updated_at = datetime.datetime.now()
    card.save()

    field_errors = _apply_card_fields(card, binder, fields)
    index_card(card)

    if card.status_id != old_status_id:
        record_activity(card, actor, "status_changed", {
            "from_id": old_status_id,
            "to_id": card.status_id,
            "to_name": card.status.name if card.status_id else None,
        })
        from services.automations import fire_status_changed
        fire_status_changed(card, actor, old_status_id, card.status_id)

    out = {"ok": True, "card_id": card.id, "title": card.title,
           "status": card.status.name if card.status_id else None}
    if field_errors:
        out["field_warnings"] = field_errors
    return out


# ---------------------------------------------------------------------------
# Relations (card links)
# ---------------------------------------------------------------------------


def _card_in_workspace(workspace, card_id: Any) -> Card | None:
    try:
        return (
            Card.select().join(Binder)
            .where((Card.id == int(card_id)) & (Binder.workspace == workspace))
            .get()
        )
    except (DoesNotExist, TypeError, ValueError):
        return None


def link_cards(workspace, actor, role, *, from_card_id: int, field_name: str,
               to_card_id: int) -> dict:
    if err := _need(role, "member"):
        return {"error": err}
    from_card = _card_in_workspace(workspace, from_card_id)
    if from_card is None:
        return {"error": f"No card #{from_card_id} in this workspace."}
    field = _find_in(relation_fields_for_binder(from_card.binder), field_name)
    if field is None:
        return {"error": f"No relation field named {field_name!r} on {from_card.binder.name!r}."}
    to_card = _card_in_workspace(workspace, to_card_id)
    if to_card is None:
        return {"error": f"No card #{to_card_id} in this workspace."}
    link = add_link(from_card, to_card, field)
    if link is None:
        return {"error": "Couldn't link — check the target card is in the related binder."}
    record_activity(from_card, actor, "linked", {
        "target_card_id": to_card.id, "target_title": to_card.title,
        "field_id": field.id, "field_name": field.name,
    })
    return {"ok": True, "from_card_id": from_card.id, "to_card_id": to_card.id, "field": field.name}


def unlink_cards(workspace, actor, role, *, from_card_id: int, field_name: str,
                 to_card_id: int) -> dict:
    if err := _need(role, "member"):
        return {"error": err}
    from_card = _card_in_workspace(workspace, from_card_id)
    if from_card is None:
        return {"error": f"No card #{from_card_id} in this workspace."}
    field = _find_in(relation_fields_for_binder(from_card.binder), field_name)
    if field is None:
        return {"error": f"No relation field named {field_name!r} on {from_card.binder.name!r}."}
    to_card = _card_in_workspace(workspace, to_card_id)
    if to_card is None:
        return {"error": f"No card #{to_card_id} in this workspace."}
    if remove_link(from_card, to_card, field):
        record_activity(from_card, actor, "unlinked", {
            "target_card_id": to_card.id, "target_title": to_card.title,
            "field_id": field.id, "field_name": field.name,
        })
        return {"ok": True}
    return {"error": "No such link existed."}


# ---------------------------------------------------------------------------
# Deferred execution of confirmed destructive actions
# ---------------------------------------------------------------------------


def execute_pending_action(workspace, actor, role, action: dict) -> dict:
    """Run an action that was queued for user confirmation (see archive_binder).
    Called from the confirm route after the user clicks Apply."""
    if not isinstance(action, dict):
        return {"error": "Malformed action."}
    if action.get("type") == "archive_binder":
        if err := _need(role, "admin"):
            return {"error": err}
        try:
            binder = Binder.get(
                (Binder.id == action.get("binder_id")) & (Binder.workspace == workspace)
            )
        except DoesNotExist:
            return {"error": "That binder no longer exists."}
        binder.archived_at = datetime.datetime.now()
        binder.save()
        return {"ok": True, "archived": binder.name}
    return {"error": f"Unknown pending action {action.get('type')!r}."}
