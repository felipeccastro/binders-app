"""Workspace members + invites."""

import secrets
from typing import Any

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for
from peewee import DoesNotExist

from models import Invite, User, WorkspaceMember
from services.auth import current_user, load_workspace, requires


bp = Blueprint("members", __name__, url_prefix="/w/<slug>/members")


@bp.url_value_preprocessor
def _load(endpoint: str | None, values: dict[str, Any] | None) -> None:
    if values is None:
        return
    slug = values.pop("slug", None)
    if slug is None:
        abort(404)
    load_workspace(slug)


@bp.url_defaults
def _add_slug(endpoint: str, values: dict[str, Any]) -> None:
    if hasattr(g, "workspace") and "slug" not in values:
        values["slug"] = g.workspace.slug


@bp.route("/", methods=["GET", "POST"])
def show() -> Any:
    user = current_user()
    new_invite_url = None

    if request.method == "POST":
        if g.workspace_role not in ("owner", "admin"):
            abort(403)
        email = request.form.get("email", "").strip().lower()
        role = request.form.get("role", "member")
        if role not in ("admin", "member"):
            role = "member"
        if not email:
            flash("Email is required.", "error")
        else:
            token = secrets.token_urlsafe(32)
            Invite.create(
                workspace=g.workspace,
                email=email,
                token=token,
                role=role,
                invited_by=user,
            )
            new_invite_url = request.host_url.rstrip("/") + url_for(
                "auth.register", token=token
            )
            flash(f"Invite created for {email}.", "success")

    members = list(
        WorkspaceMember.select()
        .where(WorkspaceMember.workspace == g.workspace)
        .join(User, on=(WorkspaceMember.user == User.id))
        .order_by(User.name)
    )
    invites = list(
        Invite.select()
        .where(Invite.workspace == g.workspace)
        .order_by(Invite.created_at.desc())
    )

    return render_template(
        "members/show.html",
        user=user,
        workspace=g.workspace,
        members=members,
        invites=invites,
        new_invite_url=new_invite_url,
        role=g.workspace_role,
    )
