"""Auth + workspace context helpers."""

import secrets
from functools import wraps
from typing import Any, Callable

from flask import abort, g, redirect, request, session, url_for
from peewee import DoesNotExist

from models import User, Workspace, WorkspaceMember


F = Callable[..., Any]


def public(f: F) -> F:
    """Mark a view as not requiring authentication."""
    f.is_public = True  # type: ignore[attr-defined]
    return f


def csrf_exempt(f: F) -> F:
    """Mark a view as exempt from the app-wide CSRF check (see app.py).

    Only for endpoints that authenticate the request itself instead of relying
    on the session cookie — today just the Stripe webhook, which is verified by
    its signature header and has no browser or form behind it.
    """
    f.csrf_exempt = True  # type: ignore[attr-defined]
    return f


def login_user(user: User) -> None:
    """Establish an authenticated session for `user`.

    Marks the session permanent so it honours PERMANENT_SESSION_LIFETIME
    (7 days) instead of expiring when the browser closes. Clears any prior
    session state first to avoid fixation.

    Seeds the CSRF token here, in this single request, so the freshly cleared
    session already carries one before the browser starts navigating. Otherwise
    the token is minted lazily on first template render (app._csrf_token), and
    Turbo's concurrent page loads + link prefetches each hit a token-less
    session at once, mint *different* tokens, and race to set the cookie — the
    page ends up stamped with one token while the surviving cookie holds
    another, so the next POST fails CSRF with a 400.
    """
    session.clear()
    session.permanent = True
    session["user_id"] = user.id
    session["_csrf_token"] = secrets.token_urlsafe(32)


def current_user() -> User | None:
    uid = session.get("user_id")
    if uid is None:
        return None
    try:
        return User.get_by_id(uid)
    except DoesNotExist:
        return None


def user_workspaces(user: User) -> list[Workspace]:
    return list(
        Workspace.select()
        .join(WorkspaceMember, on=(WorkspaceMember.workspace == Workspace.id))
        .where(
            (WorkspaceMember.user == user)
            & (Workspace.archived_at.is_null(True))
        )
        .order_by(Workspace.name)
    )


def membership(workspace: Workspace, user: User) -> WorkspaceMember | None:
    try:
        return WorkspaceMember.get(
            (WorkspaceMember.workspace == workspace)
            & (WorkspaceMember.user == user)
        )
    except DoesNotExist:
        return None


# "client" ranks below "member" so every @requires("member")/@requires("admin")
# view excludes client accounts automatically — they get read access only to
# cards related to their own card (see services/visibility.py), never the admin
# surfaces (settings, fields, automations, member management).
_ROLE_RANK = {"client": 1, "member": 2, "admin": 3, "owner": 4}


def role_at_least(role: str, minimum: str) -> bool:
    return _ROLE_RANK.get(role, 0) >= _ROLE_RANK.get(minimum, 99)


def load_workspace(slug: str) -> Workspace:
    """Resolve a workspace by slug and verify the current user is a member.

    Sets g.workspace and g.workspace_role. Aborts 404 if not found or not a
    member (404 rather than 403 to avoid leaking workspace existence).
    """
    user = current_user()
    if user is None:
        abort(401)
    try:
        workspace = Workspace.get(
            (Workspace.slug == slug) & (Workspace.archived_at.is_null(True))
        )
    except DoesNotExist:
        abort(404)
    member = membership(workspace, user)
    if member is None:
        abort(404)
    g.workspace = workspace
    g.workspace_role = member.role
    # Stash the membership so downstream code (visibility scoping, the
    # current_account helper) can read role + linked card without re-querying.
    g.workspace_member = member
    return workspace


def requires(minimum_role: str) -> Callable[[F], F]:
    """Decorator: require g.workspace_role >= minimum_role."""

    def decorator(view: F) -> F:
        @wraps(view)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            role = getattr(g, "workspace_role", None)
            if role is None or not role_at_least(role, minimum_role):
                abort(403)
            return view(*args, **kwargs)

        return wrapper

    return decorator


def require_login_before_request() -> Any:
    """Registered as before_request: redirect anonymous traffic to login."""
    if request.endpoint is None or request.endpoint == "static":
        return None
    from flask import current_app

    view = current_app.view_functions.get(request.endpoint)
    if view is not None and getattr(view, "is_public", False):
        return None
    if "user_id" not in session:
        return redirect(url_for("auth.login"))
    return None
