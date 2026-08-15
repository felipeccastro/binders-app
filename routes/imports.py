"""Spreadsheet import wizard: upload → map → preview/commit."""

from __future__ import annotations

import datetime
import json
import os
import secrets
import tempfile
from dataclasses import asdict
from typing import Any

from flask import (
    Blueprint, abort, flash, g, redirect, render_template, request, url_for,
)
from peewee import DoesNotExist

from models import Binder, FieldDef
from services import billing
from services.auth import current_user, load_workspace, requires
from services.imports import (
    ColumnInference,
    ImportPlan,
    ParsedSheet,
    commit as do_commit,
    dry_run,
    infer_columns,
    parse_upload,
    suggest_mapping,
)


bp = Blueprint("imports", __name__, url_prefix="/w/<slug>/import")


@bp.url_value_preprocessor
def _load(endpoint: str | None, values: dict[str, Any] | None) -> None:
    if values is None or "slug" not in values:
        return
    slug = values.pop("slug")
    load_workspace(slug)


@bp.url_defaults
def _add_slug(endpoint: str, values: dict[str, Any]) -> None:
    from flask import current_app

    if "slug" in values or not hasattr(g, "workspace"):
        return
    if endpoint and endpoint.split(".")[0] in current_app.blueprints:
        prefix = current_app.blueprints[endpoint.split(".")[0]].url_prefix or ""
        if "<slug>" in prefix:
            values["slug"] = g.workspace.slug


# ---------------------------------------------------------------------------
# Server-side stash for the parsed sheet (keyed by random token)
# ---------------------------------------------------------------------------

_STASH_DIR = os.path.join(tempfile.gettempdir(), "binders_imports")
os.makedirs(_STASH_DIR, exist_ok=True)


def _stash_path(token: str) -> str:
    # Token is hex-only — safe to use as a filename.
    safe = "".join(c for c in token if c.isalnum())
    if not safe:
        abort(404)
    return os.path.join(_STASH_DIR, safe + ".json")


def _save_stash(token: str, payload: dict) -> None:
    with open(_stash_path(token), "w", encoding="utf-8") as f:
        json.dump(payload, f)


def _load_stash(token: str) -> dict | None:
    try:
        with open(_stash_path(token), "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return None


def _delete_stash(token: str) -> None:
    try:
        os.unlink(_stash_path(token))
    except OSError:
        pass


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------


@bp.route("/", methods=["GET"])
@requires("admin")
def start() -> Any:
    user = current_user()
    binders = list(
        Binder.select()
        .where(
            (Binder.workspace == g.workspace)
            & (Binder.archived_at.is_null(True))
        )
        .order_by(Binder.position, Binder.id)
    )
    return render_template(
        "imports/upload.html",
        user=user,
        workspace=g.workspace,
        binders=binders,
        role=g.workspace_role,
    )


@bp.route("/upload", methods=["POST"])
@requires("admin")
def upload() -> Any:
    file = request.files.get("file")
    if not file or not file.filename:
        flash("Pick a file to upload.", "error")
        return redirect(url_for("imports.start"))

    blob = file.read()
    try:
        sheets = parse_upload(blob, file.filename)
    except ValueError as e:
        flash(str(e), "error")
        return redirect(url_for("imports.start"))
    if not sheets:
        flash("That file looks empty.", "error")
        return redirect(url_for("imports.start"))

    # Phase 6 MVP: import the first sheet only. Multi-sheet opt-in deferred.
    sheet = sheets[0]
    columns = infer_columns(sheet)

    target = request.form.get("target_binder") or "new"
    target_binder_id: int | None = None
    new_binder_name: str | None = None
    if target == "new":
        new_binder_name = (
            request.form.get("new_binder_name", "").strip()
            or sheet.name
            or file.filename.rsplit(".", 1)[0]
        )
        existing_fields: list[FieldDef] = []
    else:
        try:
            target_binder_id = int(target)
        except ValueError:
            target_binder_id = None
        if target_binder_id is None:
            flash("Pick a target binder.", "error")
            return redirect(url_for("imports.start"))
        existing_fields = [
            f for f in FieldDef.select().where(FieldDef.binder == target_binder_id)
            if f.type not in ("formula", "rollup")
        ]

    mapping = suggest_mapping(columns, existing_fields)
    if not billing.is_team(g.workspace):
        # Free has no assignee to map into (the mapping step doesn't offer it),
        # so an "Owner"/"Assigned to" column starts out skipped — the importer
        # can still point it at a field instead.
        mapping = {
            idx: ("skip" if slot == "assignee" else slot)
            for idx, slot in mapping.items()
        }

    token = secrets.token_hex(16)
    _save_stash(token, {
        "sheet": {
            "name": sheet.name,
            "headers": sheet.headers,
            "rows": sheet.rows,
        },
        "columns": [
            {
                "header": c.header,
                "type": c.type,
                "options": c.options,
                "date_format": c.date_format,
                "number_locale": c.number_locale,
            }
            for c in columns
        ],
        "mapping": {str(k): v for k, v in mapping.items()},
        "target_binder_id": target_binder_id,
        "new_binder_name": new_binder_name,
    })

    return redirect(url_for("imports.map_columns", token=token))


@bp.route("/<token>/map", methods=["GET"])
@requires("admin")
def map_columns(token: str) -> Any:
    state = _load_stash(token)
    if state is None:
        abort(404)
    sheet = state["sheet"]
    columns = [ColumnInference(**c) for c in state["columns"]]
    mapping = {int(k): v for k, v in state["mapping"].items()}
    target_id = state.get("target_binder_id")

    existing_fields: list[FieldDef] = []
    binder = None
    if target_id:
        try:
            binder = Binder.get(
                (Binder.id == target_id) & (Binder.workspace == g.workspace)
            )
        except DoesNotExist:
            binder = None
        if binder is not None:
            existing_fields = [
                f for f in FieldDef.select()
                    .where(FieldDef.binder == binder)
                    .order_by(FieldDef.position)
                if f.type not in ("formula", "rollup")
            ]

    return render_template(
        "imports/map.html",
        user=current_user(),
        workspace=g.workspace,
        sheet_name=sheet["name"],
        headers=sheet["headers"],
        preview_rows=sheet["rows"][:20],
        total_rows=len(sheet["rows"]),
        columns=columns,
        mapping=mapping,
        existing_fields=existing_fields,
        target_binder=binder,
        new_binder_name=state.get("new_binder_name"),
        token=token,
        role=g.workspace_role,
    )


@bp.route("/<token>/preview", methods=["POST"])
@requires("admin")
def preview(token: str) -> Any:
    state = _load_stash(token)
    if state is None:
        abort(404)

    # Pull user-edited mapping + column types from the form.
    raw_mapping = {}
    for key, value in request.form.items():
        if key.startswith("map_"):
            try:
                raw_mapping[int(key.removeprefix("map_"))] = value
            except ValueError:
                continue
    for idx, col in enumerate(state["columns"]):
        new_type = request.form.get(f"type_{idx}")
        if new_type:
            col["type"] = new_type
    state["mapping"] = {str(k): v for k, v in raw_mapping.items()}
    if state.get("target_binder_id") is None:
        state["new_binder_name"] = (
            request.form.get("new_binder_name", "").strip()
            or state.get("new_binder_name")
            or "Imported"
        )
    _save_stash(token, state)

    plan = _state_to_plan(state, g.workspace)
    report = dry_run(plan, g.workspace)

    return render_template(
        "imports/preview.html",
        user=current_user(),
        workspace=g.workspace,
        report=report,
        token=token,
        role=g.workspace_role,
    )


@bp.route("/<token>/commit", methods=["POST"])
@requires("admin")
def commit(token: str) -> Any:
    state = _load_stash(token)
    if state is None:
        abort(404)
    plan = _state_to_plan(state, g.workspace)
    cards, fields, statuses = do_commit(plan, g.workspace, current_user())
    _delete_stash(token)

    flash(
        f"Imported {cards} card(s), created {fields} field(s) and "
        f"{statuses} status(es).",
        "success",
    )

    # Resolve where to land: the binder we just imported into.
    if plan.target_binder_id:
        binder = Binder.get_by_id(plan.target_binder_id)
    else:
        binder = (
            Binder.select()
            .where(Binder.workspace == g.workspace)
            .order_by(Binder.id.desc())
            .first()
        )
    return redirect(
        url_for("binder.show", slug=g.workspace.slug, binder_slug=binder.slug)
    )


def _state_to_plan(state: dict, workspace) -> ImportPlan:
    sheet = ParsedSheet(
        name=state["sheet"]["name"],
        headers=state["sheet"]["headers"],
        rows=state["sheet"]["rows"],
    )
    columns = [ColumnInference(**c) for c in state["columns"]]
    mapping = {int(k): v for k, v in state["mapping"].items()}
    return ImportPlan(
        sheet=sheet,
        columns=columns,
        mapping=mapping,
        target_binder_id=state.get("target_binder_id"),
        new_binder_name=state.get("new_binder_name"),
        new_binder_slug=None,
    )
