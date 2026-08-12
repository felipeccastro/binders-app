"""Auth routes: login, logout, first-run setup, invite-register, password reset."""

import datetime
import secrets
from typing import Any

from flask import (
    Blueprint,
    flash,
    jsonify,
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
    PasswordReset,
    User,
    Workspace,
    WorkspaceMember,
    is_postgres,
    seed_default_statuses,
    seed_default_views,
    slugify,
    unique_binder_slug,
    unique_workspace_slug,
)
from services import billing, google_oauth
from services.admin_workspace import record_signup_as_client
from services.auth import login_user, membership, public, user_workspaces
from services.google_oauth import GoogleOAuthError
from services.mailer import Mailer, MailerError
from services.ratelimit import RateLimiter, client_ip
from services.templates import apply_template, get_template, list_templates
from services.urls import public_url


bp = Blueprint("auth", __name__)

# Password-reset request throttling (process-local). Per IP guards the endpoint
# from being hammered; per email keeps one address from being mail-bombed even
# from rotating IPs.
_RESET_TTL_MINUTES = 30
_MIN_PASSWORD_LEN = 8
_reset_ip_limit = RateLimiter(max_hits=5, window_seconds=900)     # 5 / 15 min / IP
_reset_email_limit = RateLimiter(max_hits=3, window_seconds=900)  # 3 / 15 min / email
_login_ip_limit = RateLimiter(max_hits=10, window_seconds=900)    # 10 / 15 min / IP
_login_email_limit = RateLimiter(max_hits=5, window_seconds=900)  # 5 / 15 min / email

# Seeded by scripts/reset_test_db.py. The landing page's "View demo" link
# opens /login?demo=1, which prefills these — kept as a flag rather than
# passing the password in the query string.
DEMO_EMAIL = "demo@example.com"
DEMO_PASSWORD = "password"


def _password_error(password: str) -> str | None:
    if len(password) < _MIN_PASSWORD_LEN:
        return f"Password must be at least {_MIN_PASSWORD_LEN} characters."
    if not any(c.isalpha() for c in password) or not any(c.isdigit() for c in password):
        return "Password must include at least one letter and one number."
    return None


def _default_landing(user: User) -> str:
    """Where to send a freshly-authenticated user."""
    spaces = user_workspaces(user)
    if not spaces:
        return url_for("auth.setup")
    ws = spaces[0]
    # A client account has no access to the staff dashboard — land it on the
    # portal home, which answers "where does everything stand" from its own
    # card plus the records one hop away.
    member = WorkspaceMember.get_or_none(
        (WorkspaceMember.workspace == ws) & (WorkspaceMember.user == user)
    )
    if member and member.role == "client" and member.card_id:
        return url_for("workspace.home", slug=ws.slug)
    return url_for("workspace.dashboard", slug=ws.slug)


def _seed_from_description(workspace: Workspace, user: User, description: str):
    """Prompt-first onboarding: hand the user's description to the AI assistant
    so it builds out the workspace (binders, fields, relations, rollups, example
    cards) in a fresh chat thread. Returns the ChatThread when the assistant
    actually built at least one binder, else None so the caller can fall back to
    a starter binder and tell the user.

    Success is judged by what got created, not by the absence of an error: a
    weak/misconfigured backend can answer with plain text (no tool calls) and
    leave the workspace empty, and a backend that drops mid-build can still have
    created a few binders before dying. Both cases are handled by counting
    binders after the run. Any backend error is swallowed — a builder hiccup
    must never block account creation."""
    from models import Binder, ChatThread
    from services.ai import LLMError, send_message

    thread = ChatThread.create(workspace=workspace, owner=user)
    try:
        send_message(thread, description)
    except LLMError:
        pass
    except Exception as e:  # never let a builder hiccup 500 the signup
        print(f"[onboarding] AI workspace build failed: {e}")

    built = (
        Binder.select()
        .where((Binder.workspace == workspace) & (Binder.archived_at.is_null(True)))
        .count()
    )
    if built:
        return thread
    # Nothing got built — discard the empty thread; the caller seeds a starter
    # binder and flashes a note so the user isn't stranded on an empty workspace.
    thread.delete_instance(recursive=True)
    return None


@bp.route("/login", methods=["GET", "POST"])
@public
def login() -> Any:
    if User.select().count() == 0:
        if is_postgres():
            return redirect(url_for("auth.setup"))
        # Local/dev SQLite database with nothing in it yet — self-heal by
        # reseeding rather than bouncing to /setup, so a fresh clone can just
        # hit "View demo" without anyone having to remember to run the seed
        # script first. Never done against Postgres (production).
        from scripts.reset_test_db import seed_all

        seed_all()

    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        if _login_ip_limit.hit(client_ip()) or _login_email_limit.hit(email or "unknown"):
            flash("Too many sign-in attempts. Please wait a few minutes and try again.", "error")
            return render_template("auth/login.html")
        try:
            user = User.get(User.email == email)
            # An empty password means this is a Google-only account with no
            # local password set; never let it authenticate by password.
            if user.password and check_password_hash(user.password, password):
                login_user(user)
                return redirect(_default_landing(user))
        except DoesNotExist:
            pass
        flash("Invalid email or password.", "error")
        return render_template("auth/login.html")

    prefill_email = DEMO_EMAIL if request.args.get("demo") else ""
    prefill_password = DEMO_PASSWORD if request.args.get("demo") else ""
    return render_template(
        "auth/login.html", prefill_email=prefill_email, prefill_password=prefill_password
    )


@bp.route("/logout", methods=["POST"])
@public
def logout() -> Any:
    session.clear()
    return redirect(url_for("auth.login"))


@bp.route("/setup", methods=["GET", "POST"])
@public
def setup() -> Any:
    """Account creation entry point (linked from the landing page).

    First run (no users yet): the full create-account + create-workspace form,
    plus "Continue with Google".

    Once users exist: email/password sign-up is invite-only, so the open
    self-serve path is Google. Render the sign-up page (Google + log-in link)
    rather than bouncing to login, so "Get started" lands somewhere real.
    """
    if User.select().count() > 0:
        return render_template("auth/signup.html")

    if request.method == "POST":
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        org = request.form.get("org", "").strip()
        template_slug = request.form.get("template", "blank")
        describe = request.form.get("describe", "").strip()

        if not all([name, email, password, org]):
            flash("All fields are required.", "error")
            return render_template(
                "auth/setup.html", templates=list_templates()
            )
        err = _password_error(password)
        if err:
            flash(err, "error")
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

        record_signup_as_client(user, company=org)

        workspace = Workspace.create(
            slug=unique_workspace_slug(org),
            name=org,
            owner=user,
        )
        WorkspaceMember.create(workspace=workspace, user=user, role="owner")
        login_user(user)

        # Prompt-first path: hand off to the animated building page, which runs
        # the AI build in the background and redirects to the new binder.
        if describe:
            session["pending_build"] = {"ws": workspace.id, "describe": describe}
            return redirect(url_for("auth.building"))

        applied = False
        if template_slug and template_slug != "blank":
            binders_created, _ = apply_template(workspace, template_slug, user)
            applied = binders_created > 0

        if not applied:
            # Fallback for blank/invalid template or an unavailable assistant:
            # seed a starter binder so the workspace isn't empty.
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
        slug_input = request.form.get("slug", "").strip()
        template_slug = request.form.get("template", "blank")
        describe = request.form.get("describe", "").strip()
        spaces = user_workspaces(user)
        cancel_slug = spaces[0].slug if spaces else None

        if not org:
            flash("Workspace name is required.", "error")
            return render_template(
                "auth/new_workspace.html",
                templates=list_templates(),
                org=org,
                cancel_slug=cancel_slug,
            )

        # The slug is the workspace's globally-unique URL key. Honour an
        # explicit slug, otherwise derive it from the name; either way reject a
        # collision rather than silently appending a suffix, so the user knows
        # the name they picked is taken.
        slug = slugify(slug_input or org)
        if Workspace.select().where(Workspace.slug == slug).exists():
            flash(
                "That workspace name is already in use. Please choose another.",
                "error",
            )
            return render_template(
                "auth/new_workspace.html",
                templates=list_templates(),
                org=org,
                slug=slug_input,
                cancel_slug=cancel_slug,
            )

        workspace = Workspace.create(
            slug=slug,
            name=org,
            owner=user,
        )
        WorkspaceMember.create(workspace=workspace, user=user, role="owner")

        if describe:
            session["pending_build"] = {"ws": workspace.id, "describe": describe}
            return redirect(url_for("auth.building"))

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

    spaces = user_workspaces(user)
    return render_template(
        "auth/new_workspace.html",
        templates=list_templates(),
        cancel_slug=spaces[0].slug if spaces else None,
    )


def _seed_starter_binder(workspace: Workspace, user: User) -> "Binder":
    """A single empty Tasks binder — the fallback when there's nothing else."""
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
    return binder


def _pending_build_workspace(user: User) -> "Workspace | None":
    """Resolve the workspace queued for an AI build, verifying the current user
    owns it. Returns None if there's nothing pending or it isn't theirs."""
    pending = session.get("pending_build")
    if not isinstance(pending, dict):
        return None
    try:
        workspace = Workspace.get(
            (Workspace.id == pending.get("ws"))
            & (Workspace.archived_at.is_null(True))
        )
    except DoesNotExist:
        return None
    if membership(workspace, user) is None:
        return None
    return workspace


@bp.route("/building", methods=["GET"])
def building() -> Any:
    """Animated loading screen shown while the AI builds the workspace. The
    actual build is kicked off by a background fetch to auth.build_run."""
    from services.auth import current_user

    user = current_user()
    if user is None:
        return redirect(url_for("auth.login"))
    workspace = _pending_build_workspace(user)
    if workspace is None:
        # Nothing to build (direct hit, refresh after completion) — send them on.
        return redirect(_default_landing(user))
    return render_template("auth/building.html", workspace=workspace)


@bp.route("/building/run", methods=["POST"])
def build_run() -> Any:
    """Run the queued AI build synchronously and return the URL to redirect to.
    Called via fetch() from the building page so the wait is covered by the
    animation. Always returns JSON {"redirect": <url>} — a failed build falls
    back to a starter binder rather than erroring."""
    from services.auth import current_user

    user = current_user()
    if user is None:
        return jsonify({"redirect": url_for("auth.login")})

    workspace = _pending_build_workspace(user)
    # Pop immediately so a refresh/second call can't trigger a duplicate build.
    describe = (session.pop("pending_build", {}) or {}).get("describe", "")
    if workspace is None or not describe:
        return jsonify({"redirect": _default_landing(user)})

    thread = _seed_from_description(workspace, user, describe)
    if thread is not None:
        first = (
            Binder.select()
            .where(
                (Binder.workspace == workspace)
                & (Binder.archived_at.is_null(True))
            )
            .order_by(Binder.position, Binder.id)
            .first()
        )
        if first is not None:
            return jsonify(
                {"redirect": url_for("binder.show", slug=workspace.slug,
                                     binder_slug=first.slug)}
            )
        # Built a thread but somehow no binder — fall through to the chat.
        return jsonify(
            {"redirect": url_for("ai.thread", slug=workspace.slug,
                                 thread_id=thread.id)}
        )

    # Build produced nothing (backend down / model refused) — don't strand them.
    _seed_starter_binder(workspace, user)
    flash(
        "We couldn't build your workspace automatically just now, so we set you "
        "up with a starter binder — open the assistant and describe what you'd "
        "like to track to build it out.",
        "error",
    )
    return jsonify({"redirect": url_for("workspace.show", slug=workspace.slug)})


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

    # Accepting is where a seat (or a client login) actually comes into being,
    # so it's checked here too — an invite sent while the workspace was on Team
    # can't quietly add a member after it dropped to Free. Refused on GET as
    # well, so nobody fills in a form that can't succeed. The wording is for the
    # invitee, who can't act on the plan themselves.
    if invite.workspace_id is not None and not billing.is_team(invite.workspace):
        flash(
            "This invite can’t be accepted right now — the workspace’s plan "
            "doesn’t include additional people. Ask whoever invited you to "
            "upgrade, then use the link again.",
            "error",
        )
        return redirect(url_for("auth.login"))

    if request.method == "POST":
        name = request.form.get("name", "").strip()
        password = request.form.get("password", "")

        if not name or not password:
            flash("Name and password are required.", "error")
            return render_template("auth/register.html", invite=invite)
        err = _password_error(password)
        if err:
            flash(err, "error")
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
                # Account-enabled binder invites carry the card that represents
                # this person; link the membership back to it so visibility and
                # the card's Account panel resolve. Null for plain staff invites.
                card=invite.card,
            )
        invite.accepted = True
        invite.save()
        login_user(user)
        return redirect(_default_landing(user))

    return render_template("auth/register.html", invite=invite)


# ---------------------------------------------------------------------------
# Google sign-in
# ---------------------------------------------------------------------------


def _google_redirect_uri() -> str:
    # Must exactly match an Authorized redirect URI in the Google OAuth client.
    return public_url("auth.google_callback")


@bp.route("/auth/google")
@public
def google_start() -> Any:
    if not google_oauth.is_configured():
        flash("Google sign-in isn't available right now.", "error")
        return redirect(url_for("auth.login"))
    # Opaque state echoed back by Google; guards the callback against CSRF.
    state = secrets.token_urlsafe(24)
    session["google_oauth_state"] = state
    return redirect(
        google_oauth.build_auth_url(
            redirect_uri=_google_redirect_uri(), state=state
        )
    )


@bp.route("/auth/google/callback")
@public
def google_callback() -> Any:
    if not google_oauth.is_configured():
        return redirect(url_for("auth.login"))

    expected = session.pop("google_oauth_state", None)
    if request.args.get("error"):
        flash("Google sign-in was cancelled.", "error")
        return redirect(url_for("auth.login"))

    state = request.args.get("state")
    code = request.args.get("code")
    if not code or not state or state != expected:
        flash("Google sign-in failed — please try again.", "error")
        return redirect(url_for("auth.login"))

    try:
        tokens = google_oauth.exchange_code(
            code=code, redirect_uri=_google_redirect_uri()
        )
        info = google_oauth.fetch_userinfo(tokens.get("access_token", ""))
    except GoogleOAuthError as e:
        flash(f"Couldn't sign in with Google: {e}", "error")
        return redirect(url_for("auth.login"))

    email = (info.get("email") or "").strip().lower()
    verified = info.get("email_verified")
    is_verified = verified is True or str(verified).lower() == "true"
    if not email or not is_verified:
        flash("Your Google account doesn't have a verified email.", "error")
        return redirect(url_for("auth.login"))
    name = (info.get("name") or "").strip() or email.split("@")[0]

    created = False
    try:
        user = User.get(User.email == email)
    except DoesNotExist:
        # Open signup: a brand-new account linked to this Google email. It has
        # no local password ("" sentinel) — they sign in with Google until they
        # set one in Settings (or via the reset flow), after which either method
        # works for the same account.
        user = User.create(name=name, email=email, password="")
        record_signup_as_client(user)
        created = True

    login_user(user)
    if created or not user_workspaces(user):
        # No workspace yet → take them straight to creating their first one
        # (the first-run /setup page is reserved for the very first user).
        return redirect(url_for("auth.new_workspace"))
    return redirect(_default_landing(user))


# ---------------------------------------------------------------------------
# Password reset
# ---------------------------------------------------------------------------


def _issue_reset(user: User) -> None:
    """Invalidate the user's outstanding reset tokens, mint a fresh one, and
    email the link. Mailer failures are logged, never surfaced (surfacing them
    would leak that the account exists)."""
    PasswordReset.update(used=True).where(
        (PasswordReset.user == user) & (PasswordReset.used == False)  # noqa: E712
    ).execute()
    token = secrets.token_urlsafe(32)
    PasswordReset.create(
        user=user,
        token=token,
        expires_at=datetime.datetime.now()
        + datetime.timedelta(minutes=_RESET_TTL_MINUTES),
    )
    reset_url = public_url("auth.reset_password", token=token)
    try:
        Mailer.send_password_reset(
            user=user, reset_url=reset_url, ttl_minutes=_RESET_TTL_MINUTES
        )
    except MailerError as e:
        print(f"[forgot-password] couldn't email reset link to {user.email}: {e}")


def _valid_reset(token: str) -> PasswordReset | None:
    """Return the matching unused, unexpired reset token, or None."""
    try:
        reset = PasswordReset.get(
            (PasswordReset.token == token) & (PasswordReset.used == False)  # noqa: E712
        )
    except DoesNotExist:
        return None
    if reset.expires_at < datetime.datetime.now():
        return None
    return reset


@bp.route("/forgot-password", methods=["GET", "POST"])
@public
def forgot_password() -> Any:
    if request.method == "POST":
        # Throttle the endpoint per IP first; only then per target email.
        if _reset_ip_limit.hit(client_ip()):
            flash(
                "Too many requests. Please wait a few minutes and try again.",
                "error",
            )
            return render_template("auth/forgot_password.html")

        email = request.form.get("email", "").strip().lower()
        if email and not _reset_email_limit.hit(email):
            try:
                user = User.get(User.email == email)
            except DoesNotExist:
                user = None
            if user is not None:
                _issue_reset(user)

        # Always the same response, whether or not the address is registered,
        # so the form can't be used to discover which emails have accounts.
        flash(
            "If an account exists for that email, we've sent a link to reset "
            "your password.",
            "success",
        )
        return render_template("auth/forgot_password.html")

    return render_template("auth/forgot_password.html")


@bp.route("/reset-password/<token>", methods=["GET", "POST"])
@public
def reset_password(token: str) -> Any:
    reset = _valid_reset(token)
    if reset is None:
        flash("This password reset link is invalid or has expired.", "error")
        return redirect(url_for("auth.forgot_password"))

    if request.method == "POST":
        password = request.form.get("password", "")
        confirm = request.form.get("confirm", "")

        err = _password_error(password)
        if err:
            flash(err, "error")
            return render_template("auth/reset_password.html", token=token)
        if password != confirm:
            flash("Those passwords don't match.", "error")
            return render_template("auth/reset_password.html", token=token)

        user = reset.user
        user.password = generate_password_hash(password)
        user.save()
        # Consume this token and retire any other outstanding ones.
        PasswordReset.update(used=True).where(
            (PasswordReset.user == user) & (PasswordReset.used == False)  # noqa: E712
        ).execute()
        # Drop any existing session so the reset takes effect from a clean
        # sign-in with the new password.
        session.clear()
        flash("Your password has been updated. Please sign in.", "success")
        return redirect(url_for("auth.login"))

    return render_template("auth/reset_password.html", token=token)
