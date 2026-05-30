"""Auth routes: login, logout, first-run setup, invite-register."""

from typing import Any

from flask import (
    Blueprint,
    flash,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from peewee import DoesNotExist, IntegrityError
from werkzeug.security import check_password_hash, generate_password_hash

from models import (
    Binder,
    Invite,
    User,
    Workspace,
    WorkspaceMember,
    seed_default_statuses,
    seed_default_views,
    unique_binder_slug,
    unique_workspace_slug,
)
from services.auth import public, user_workspaces
from services.templates import apply_template, get_template, list_templates


bp = Blueprint("auth", __name__)


def _default_landing(user: User) -> str:
    """Where to send a freshly-authenticated user."""
    spaces = user_workspaces(user)
    if not spaces:
        return url_for("auth.setup")
    return url_for("workspace.dashboard", slug=spaces[0].slug)


@bp.route("/login", methods=["GET", "POST"])
@public
def login() -> Any:
    if User.select().count() == 0:
        return redirect(url_for("auth.setup"))

    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        try:
            user = User.get(User.email == email)
            if check_password_hash(user.password, password):
                session["user_id"] = user.id
                return redirect(_default_landing(user))
        except DoesNotExist:
            pass
        flash("Invalid email or password.", "error")

    return render_template("auth/login.html")


@bp.route("/logout", methods=["POST"])
@public
def logout() -> Any:
    session.clear()
    return redirect(url_for("auth.login"))


@bp.route("/setup", methods=["GET", "POST"])
@public
def setup() -> Any:
    """First-run: create initial user + workspace.

    Once any user exists, this redirects to login (the workspace-create
    UI for additional workspaces will live under /w/new and is out of
    Phase 1 scope).
    """
    if User.select().count() > 0:
        return redirect(url_for("auth.login"))

    if request.method == "POST":
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        org = request.form.get("org", "").strip()
        template_slug = request.form.get("template", "blank")

        if not all([name, email, password, org]):
            flash("All fields are required.", "error")
            return render_template(
                "auth/setup.html", templates=list_templates()
            )

        try:
            user = User.create(
                name=name,
                email=email,
                password=generate_password_hash(password),
            )
        except IntegrityError:
            flash("That email is already registered.", "error")
            return render_template(
                "auth/setup.html", templates=list_templates()
            )

        workspace = Workspace.create(
            slug=unique_workspace_slug(org),
            name=org,
            owner=user,
        )
        WorkspaceMember.create(workspace=workspace, user=user, role="owner")

        applied = False
        if template_slug and template_slug != "blank":
            binders_created, _ = apply_template(workspace, template_slug, user)
            applied = binders_created > 0

        if not applied:
            # Fallback for blank or invalid template: seed a starter binder.
            binder = Binder.create(
                workspace=workspace,
                slug=unique_binder_slug(workspace, "Tasks"),
                name="Tasks",
                icon="check-square",
                position=0,
                created_by=user,
            )
            seed_default_statuses(binder)
            seed_default_views(binder)

        session["user_id"] = user.id
        return redirect(url_for("workspace.show", slug=workspace.slug))

    return render_template("auth/setup.html", templates=list_templates())


@bp.route("/workspaces/new", methods=["GET", "POST"])
def new_workspace() -> Any:
    """Create an additional workspace for the current user."""
    from services.auth import current_user

    user = current_user()
    if user is None:
        return redirect(url_for("auth.login"))

    if request.method == "POST":
        org = request.form.get("org", "").strip()
        template_slug = request.form.get("template", "blank")
        if not org:
            flash("Workspace name is required.", "error")
            return render_template(
                "auth/new_workspace.html", templates=list_templates()
            )

        workspace = Workspace.create(
            slug=unique_workspace_slug(org),
            name=org,
            owner=user,
        )
        WorkspaceMember.create(workspace=workspace, user=user, role="owner")

        applied = False
        if template_slug and template_slug != "blank":
            binders_created, _ = apply_template(workspace, template_slug, user)
            applied = binders_created > 0

        if not applied:
            binder = Binder.create(
                workspace=workspace,
                slug=unique_binder_slug(workspace, "Tasks"),
                name="Tasks",
                icon="check-square",
                position=0,
                created_by=user,
            )
            seed_default_statuses(binder)
            seed_default_views(binder)

        return redirect(url_for("workspace.show", slug=workspace.slug))

    return render_template("auth/new_workspace.html", templates=list_templates())


@bp.route("/invite/<token>", methods=["GET", "POST"])
@public
def register(token: str) -> Any:
    try:
        invite = Invite.get(
            (Invite.token == token) & (Invite.accepted == False)  # noqa: E712
        )
    except DoesNotExist:
        flash("This invite link is invalid or has already been used.", "error")
        return redirect(url_for("auth.login"))

    if request.method == "POST":
        name = request.form.get("name", "").strip()
        password = request.form.get("password", "")

        if not name or not password:
            flash("Name and password are required.", "error")
            return render_template("auth/register.html", invite=invite)

        try:
            user = User.create(
                name=name,
                email=invite.email.lower(),
                password=generate_password_hash(password),
            )
        except IntegrityError:
            flash("That email is already registered.", "error")
            return render_template("auth/register.html", invite=invite)

        if invite.workspace_id is not None:
            WorkspaceMember.create(
                workspace=invite.workspace,
                user=user,
                role=invite.role or "member",
            )
        invite.accepted = True
        invite.save()
        session["user_id"] = user.id
        return redirect(_default_landing(user))

    return render_template("auth/register.html", invite=invite)
