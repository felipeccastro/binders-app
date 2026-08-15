"""Form routes — both the public /f/<ws>/<binder>/<form> page and the admin builder."""

from __future__ import annotations

import datetime
import json
import time
from collections import deque
from typing import Any

from flask import (
    Blueprint, abort, current_app, flash, g, redirect, render_template,
    request, url_for,
)
from peewee import DoesNotExist

from models import Binder, FieldDef, Form, Status, User, Workspace, WorkspaceMember
from services import billing
from services.auth import current_user, load_workspace, public, requires
from services.forms import (
    expand_fields,
    parse_fields,
    submit_form,
    unique_form_slug,
)
from services.fields import list_fields
from services.markdown import render_md


# ---------------------------------------------------------------------------
# Public-facing form: /f/<ws>/<binder>/<form>
# ---------------------------------------------------------------------------

public_bp = Blueprint("forms_public", __name__, url_prefix="/f")


# Per-IP rate limit: 6 submissions / 10 minutes / form. In-memory ring buffer.
_RATE_WINDOW = 600
_RATE_MAX = 6
_rate: dict[str, deque[float]] = {}


def _rate_key(form_id: int, ip: str) -> str:
    return f"{form_id}:{ip}"


def _rate_limited(form_id: int, ip: str) -> bool:
    key = _rate_key(form_id, ip)
    now = time.time()
    bucket = _rate.setdefault(key, deque())
    while bucket and now - bucket[0] > _RATE_WINDOW:
        bucket.popleft()
    if len(bucket) >= _RATE_MAX:
        return True
    bucket.append(now)
    return False


def _client_ip() -> str:
    fwd = request.headers.get("X-Forwarded-For", "")
    if fwd:
        return fwd.split(",")[0].strip()
    return request.remote_addr or "0.0.0.0"


def _load_public_form(
    ws_slug: str, binder_slug: str, form_slug: str
) -> tuple[Workspace, Form]:
    try:
        ws = Workspace.get(
            (Workspace.slug == ws_slug) & (Workspace.archived_at.is_null(True))
        )
    except DoesNotExist:
        abort(404)
    try:
        # Form slugs are unique per binder, not per workspace, so the binder
        # slug is required to identify a form unambiguously — every binder's
        # "Intake form" otherwise shares the slug "intake-form".
        form = (
            Form.select()
            .join(Binder)
            .where(
                (Binder.workspace == ws)
                & (Binder.slug == binder_slug)
                & (Form.slug == form_slug)
                & (Form.archived_at.is_null(True))
                & (Binder.archived_at.is_null(True))
            )
            .get()
        )
    except DoesNotExist:
        abort(404)
    # Publishing a form is Team-only. To the visitor the URL simply doesn't
    # exist — a locked page would tell a stranger about a workspace's billing
    # state, and the builder already explains the gate to the owner.
    if billing.gate(ws, "forms"):
        abort(404)
    return ws, form


@public_bp.route("/<ws_slug>/<binder_slug>/<form_slug>", methods=["GET"])
@public
def show(ws_slug: str, binder_slug: str, form_slug: str) -> Any:
    ws, form = _load_public_form(ws_slug, binder_slug, form_slug)
    entries = expand_fields(form)
    return render_template(
        "forms/public.html",
        workspace=ws,
        form=form,
        entries=entries,
        render_md=render_md,
        submitted=False,
        errors=[],
    )


@public_bp.route("/<ws_slug>/<binder_slug>/<form_slug>", methods=["POST"])
@public
def submit(ws_slug: str, binder_slug: str, form_slug: str) -> Any:
    ws, form = _load_public_form(ws_slug, binder_slug, form_slug)

    # Honeypot: any value in `website` means we're talking to a bot.
    if request.form.get("website", "").strip():
        # Pretend success to deny bots feedback.
        return render_template(
            "forms/public.html",
            workspace=ws, form=form, entries=expand_fields(form),
            render_md=render_md, submitted=True, errors=[],
        )

    if _rate_limited(form.id, _client_ip()):
        return render_template(
            "forms/public.html",
            workspace=ws, form=form, entries=expand_fields(form),
            render_md=render_md, submitted=False,
            errors=["Too many submissions. Try again in a few minutes."],
        )

    card, errors = submit_form(form, request.form)
    if errors:
        return render_template(
            "forms/public.html",
            workspace=ws, form=form, entries=expand_fields(form),
            render_md=render_md, submitted=False, errors=errors,
        )

    return render_template(
        "forms/public.html",
        workspace=ws, form=form, entries=expand_fields(form),
        render_md=render_md, submitted=True, errors=[],
    )


# ---------------------------------------------------------------------------
# Admin: builder under /w/<slug>/b/<binder_slug>/forms
# ---------------------------------------------------------------------------

admin_bp = Blueprint(
    "forms_admin", __name__, url_prefix="/w/<slug>/b/<binder_slug>/forms"
)


@admin_bp.url_value_preprocessor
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
    g.binder = binder


@admin_bp.url_defaults
def _add_slugs(endpoint: str, values: dict[str, Any]) -> None:
    if hasattr(g, "workspace") and "slug" not in values:
        values["slug"] = g.workspace.slug
    if hasattr(g, "binder") and "binder_slug" not in values:
        values["binder_slug"] = g.binder.slug


def _workspace_users() -> list[User]:
    return list(
        User.select()
        .join(WorkspaceMember, on=(WorkspaceMember.user == User.id))
        .where(WorkspaceMember.workspace == g.workspace)
        .order_by(User.name)
    )


def _intake_form() -> Form:
    """The binder's single intake form, created on first access.

    A binder has exactly one form. We find-or-create it lazily so that
    clicking "Forms" lands straight on the form definition page.
    """
    form = (
        Form.select()
        .where((Form.binder == g.binder) & (Form.archived_at.is_null(True)))
        .order_by(Form.created_at)
        .first()
    )
    if form is not None:
        return form
    name = "Intake form"
    return Form.create(
        binder=g.binder,
        slug=unique_form_slug(g.binder, name),
        name=name,
        fields_json=json.dumps([{"kind": "title"}, {"kind": "description"}]),
        created_by=current_user(),
    )


@admin_bp.route("/", methods=["GET"])
@requires("admin")
def index() -> Any:
    if billing.gate(g.workspace, "forms"):
        # Render the gate rather than lazily creating a form row for a
        # workspace that can't publish one.
        return render_template("forms/edit.html", **_form_edit_context(None))
    return redirect(url_for("forms_admin.edit", form_id=_intake_form().id))


def _form_edit_context(form: Form | None) -> dict[str, Any]:
    # Forms collect user input. Computed fields (formula/rollup) are omitted.
    fields = [f for f in list_fields(g.binder) if f.type not in ("formula", "rollup")]
    statuses = list(
        Status.select()
        .where(Status.binder == g.binder)
        .order_by(Status.position)
    )
    selected: list[dict] = parse_fields(form) if form else [
        {"kind": "title"},
        {"kind": "description"},
    ]
    selected_field_ids = {e.get("field_id") for e in selected if e.get("kind") == "field"}
    return {
        "user": current_user(),
        "workspace": g.workspace,
        "binder": g.binder,
        "role": g.workspace_role,
        "form": form,
        "fields": fields,
        "statuses": statuses,
        "members": _workspace_users(),
        "selected": selected,
        "selected_field_ids": selected_field_ids,
        # Set on Free: the template shows the upgrade nudge in place of the
        # builder and the public link.
        "forms_denial": billing.gate(g.workspace, "forms"),
    }


@admin_bp.route("/new", methods=["GET", "POST"])
@requires("admin")
def create() -> Any:
    if request.method == "POST":
        form = _save_form(None)
        if form is not None:
            return redirect(url_for("forms_admin.edit", form_id=form.id))
    return render_template("forms/edit.html", **_form_edit_context(None))


@admin_bp.route("/<int:form_id>", methods=["GET", "POST"])
@requires("admin")
def edit(form_id: int) -> Any:
    try:
        form = Form.get((Form.id == form_id) & (Form.binder == g.binder))
    except DoesNotExist:
        abort(404)
    if request.method == "POST":
        if _save_form(form) is not None:
            flash("Saved.", "success")
        return redirect(url_for("forms_admin.edit", form_id=form.id))
    return render_template("forms/edit.html", **_form_edit_context(form))


def _save_form(form: Form | None) -> Form | None:
    if denial := billing.gate(g.workspace, "forms"):
        flash(denial, "error")
        return None
    name = (request.form.get("name") or "").strip()
    if not name:
        flash("Form name is required.", "error")
        return None
    intro = (request.form.get("intro_md") or "").strip()
    success = (request.form.get("success_md") or "").strip() or \
              "Thanks — we've recorded your submission."

    raw_status = request.form.get("default_status_id") or ""
    default_status = None
    if raw_status.isdigit():
        try:
            default_status = Status.get(
                (Status.id == int(raw_status)) & (Status.binder == g.binder)
            )
        except DoesNotExist:
            default_status = None

    raw_assignee = request.form.get("default_assignee_id") or ""
    default_assignee = None
    if raw_assignee.isdigit():
        try:
            default_assignee = (
                User.select()
                .join(WorkspaceMember, on=(WorkspaceMember.user == User.id))
                .where(
                    (User.id == int(raw_assignee))
                    & (WorkspaceMember.workspace == g.workspace)
                )
                .get()
            )
        except DoesNotExist:
            default_assignee = None

    entries: list[dict] = []
    if request.form.get("include_title"):
        entries.append({"kind": "title"})
    if request.form.get("include_description"):
        entries.append({
            "kind": "description",
            "required": bool(request.form.get("desc_required")),
        })
    for raw_fid in request.form.getlist("include_field"):
        if not raw_fid.isdigit():
            continue
        fid = int(raw_fid)
        # Validate it belongs to this binder.
        try:
            FieldDef.get((FieldDef.id == fid) & (FieldDef.binder == g.binder))
        except DoesNotExist:
            continue
        req_override = request.form.get(f"field_{fid}_required") == "1"
        entries.append({
            "kind": "field",
            "field_id": fid,
            "required_override": req_override,
        })
    fields_json = json.dumps(entries)

    if form is None:
        slug = unique_form_slug(g.binder, name)
        form = Form.create(
            binder=g.binder,
            slug=slug,
            name=name,
            intro_md=intro,
            success_md=success,
            fields_json=fields_json,
            default_status=default_status,
            default_assignee=default_assignee,
            created_by=current_user(),
        )
    else:
        form.name = name
        form.intro_md = intro
        form.success_md = success
        form.fields_json = fields_json
        form.default_status = default_status
        form.default_assignee = default_assignee
        form.save()
    return form


@admin_bp.route("/<int:form_id>/archive", methods=["POST"])
@requires("admin")
def archive(form_id: int) -> Any:
    try:
        form = Form.get((Form.id == form_id) & (Form.binder == g.binder))
    except DoesNotExist:
        abort(404)
    form.archived_at = datetime.datetime.now()
    form.save()
    return redirect(url_for("forms_admin.index"))
