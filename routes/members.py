"""Workspace members + invites."""

import secrets
from typing import Any

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for
from peewee import DoesNotExist

from models import Invite, User, WorkspaceMember
from services import billing
from services.auth import current_user, load_workspace, requires
from services.mailer import Mailer, MailerError
from services.urls import public_url


bp = Blueprint("members", __name__, url_prefix="/w/<slug>/members")


@bp.url_value_preprocessor
def _load(endpoint: str | None, values: dict[str, Any] | None) -> None:
    if values is None:
        return
    slug = values.pop("slug", None)
    if slug is None:
        abort(404)
    load_workspace(slug)
    # The member roster isn't a client surface.
    if getattr(g, "workspace_role", None) == "client":
        abort(403)


@bp.url_defaults
def _add_slug(endpoint: str, values: dict[str, Any]) -> None:
    if hasattr(g, "workspace") and "slug" not in values:
        values["slug"] = g.workspace.slug


def _invite_url(invite: Invite) -> str:
    return public_url("auth.register", token=invite.token)


def _default_invite_message(inviter: User, role: str) -> str:
    return (
        f"Hi,\n\n"
        f"{inviter.name} has invited you to join the \"{g.workspace.name}\" "
        f"workspace on Binders as {'an' if role == 'admin' else 'a'} {role}.\n\n"
        f"Click the button below to accept and set up your account — looking "
        f"forward to working together!"
    )


@bp.route("/", methods=["GET", "POST"])
def show() -> Any:
    user = current_user()
    pending_invite = None  # set on POST → opens the "edit message" dialog

    if request.method == "POST":
        if g.workspace_role not in ("owner", "admin"):
            abort(403)
        email = request.form.get("email", "").strip().lower()
        role = request.form.get("role", "member")
        if role not in ("admin", "member"):
            role = "member"
        denial = billing.gate(g.workspace, "members")
        if denial:
            # A seat is a paid thing: no invite is created on Free, so there's
            # nothing to accept later either.
            flash(denial, "error")
        elif not email:
            flash("Email is required.", "error")
        else:
            token = secrets.token_urlsafe(32)
            pending_invite = Invite.create(
                workspace=g.workspace,
                email=email,
                token=token,
                role=role,
                invited_by=user,
            )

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
        invite_urls={inv.id: _invite_url(inv) for inv in invites},
        pending_invite=pending_invite,
        pending_invite_url=_invite_url(pending_invite) if pending_invite else None,
        default_message=(
            _default_invite_message(user, pending_invite.role)
            if pending_invite
            else None
        ),
        role=g.workspace_role,
        can_invite=billing.is_team(g.workspace),
    )


@bp.route("/invites/<token>/send", methods=["POST"])
def send_invite(token: str) -> Any:
    if g.workspace_role not in ("owner", "admin"):
        abort(403)
    # A workspace that dropped to Free may still hold invites from when it was
    # on Team. Mailing one now would only lead the invitee to a refusal.
    denial = billing.gate(g.workspace, "members")
    if denial:
        flash(denial, "error")
        return redirect(url_for("members.show"))
    try:
        invite = Invite.get(
            (Invite.token == token) & (Invite.workspace == g.workspace)
        )
    except DoesNotExist:
        abort(404)

    user = current_user()
    message = request.form.get("message", "").strip()
    try:
        Mailer.send_invite(
            invite=invite,
            invite_url=_invite_url(invite),
            message=message,
            inviter=user,
            workspace=g.workspace,
        )
        flash(f"Invite sent to {invite.email}.", "success")
    except MailerError as e:
        flash(f"Couldn't send the invite: {e}", "error")

    return redirect(url_for("members.show"))
