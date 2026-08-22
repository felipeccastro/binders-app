"""Binders — Flask app factory and entrypoint."""

import datetime
import json
import hmac
import os
import secrets
from typing import Any

from flask import Flask, abort, g, redirect, render_template, request, session, url_for
from peewee import DoesNotExist

from models import db, init_database, run_migrations
from routes import (
    ai,
    attachments,
    auth,
    billing,
    binder,
    card,
    comments,
    exports,
    forms,
    imports,
    legal,
    members,
    notifications,
    search,
    settings,
    support,
    workspace,
)
from services.notifications import unread_count
from services.auth import current_user, public, require_login_before_request, user_workspaces


def _fromjson(raw: str | None) -> Any:
    if not raw:
        return []
    try:
        return json.loads(raw)
    except (TypeError, ValueError, json.JSONDecodeError):
        return []


def _render_chat(raw: str | None) -> str:
    """Render assistant/user chat bodies as HTML.

    The flow is escape-first, then markdown: the markdown library treats
    its input as text by default, so any raw HTML the model emits (or a
    user pastes) is already neutralised before parsing. After rendering,
    we tag [#123] card refs with a span so they pop visually and the JS
    side can wire them to deep-links.
    """
    import html as _html
    import re

    import markdown as _md

    if not raw:
        return ""
    escaped = _html.escape(raw)
    rendered = _md.markdown(
        escaped,
        extensions=["extra", "sane_lists", "nl2br"],
        output_format="html",
    )
    rendered = re.sub(
        r"\[#(\d+)\]", r'<span class="chat-cite-inline">#\1</span>', rendered
    )
    return rendered


def _load_dotenv() -> None:
    """Read .env into os.environ. Dependency-free; existing shell vars win."""
    path = os.path.join(os.path.dirname(__file__), ".env")
    if not os.path.exists(path):
        return
    with open(path) as f:
        for raw in f:
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            key = key.strip()
            value = value.strip()
            # Strip a single matched pair of surrounding quotes.
            if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
                value = value[1:-1]
            os.environ.setdefault(key, value)


def create_app() -> Flask:
    _load_dotenv()
    # Bind the DB proxy to Postgres or SQLite based on the now-loaded env, so
    # every entry point (python app.py, flask run, gunicorn) has a live
    # connection. Schema is applied separately via run_migrations().
    init_database()
    app = Flask(__name__, static_url_path="/assets")
    app.secret_key = os.environ.get(
        "SECRET_KEY", "binders-dev-secret-change-in-production"
    )
    app.config["MAX_CONTENT_LENGTH"] = 10 * 1024 * 1024  # 10 MB
    # Keep users signed in for 7 days. Sessions are only persisted this long when
    # marked permanent (see services.auth.login_user); without this they default
    # to browser-session cookies that vanish when the browser closes.
    app.config["PERMANENT_SESSION_LIFETIME"] = datetime.timedelta(days=7)
    app.config["UPLOAD_FOLDER"] = os.environ.get(
        "UPLOAD_FOLDER", os.path.join(app.instance_path, "uploads")
    )
    app.jinja_env.filters["fromjson"] = _fromjson
    app.jinja_env.filters["render_chat"] = _render_chat

    def _csrf_token() -> str:
        token = session.get("_csrf_token")
        if not token:
            token = secrets.token_urlsafe(32)
            session["_csrf_token"] = token
        return token

    app.jinja_env.globals["csrf_token"] = _csrf_token

    def _team_only_message(feature: str) -> str:
        from services import billing

        return billing.team_only_message(feature, getattr(g, "workspace", None))

    # Used by _partials/upgrade_nudge.html so a gate's wording lives in one
    # place (services/billing.py) whether it's flashed or rendered.
    app.jinja_env.globals["team_only_message"] = _team_only_message

    @app.before_request
    def _open_db() -> None:
        db.connect(reuse_if_open=True)

    @app.before_request
    def _block_static_uploads() -> None:
        if request.endpoint == "static" and request.path.startswith("/assets/uploads/"):
            abort(404)
        return None

    @app.before_request
    def _csrf_protect() -> None:
        if request.method in ("GET", "HEAD", "OPTIONS"):
            return None
        # Endpoints marked @csrf_exempt authenticate the request themselves and
        # have no session or form behind them (the Stripe webhook verifies a
        # signature over the raw body instead).
        view = app.view_functions.get(request.endpoint or "")
        if view is not None and getattr(view, "csrf_exempt", False):
            return None
        expected = _csrf_token()
        supplied = (
            request.form.get("_csrf_token")
            or request.headers.get("X-CSRF-Token")
            or ""
        )
        if not hmac.compare_digest(expected, supplied):
            abort(400)
        return None

    @app.teardown_request
    def _close_db(_exc: Any) -> None:
        if not db.is_closed():
            db.close()

    app.before_request(require_login_before_request)

    @app.after_request
    def _turbo_form_errors(resp: Any) -> Any:
        # Turbo refuses to render a non-redirect 200 response to a mutating
        # form submit ("Form responses must redirect to another location"),
        # which would silently swallow our validation-error pages. Every
        # successful mutating request in this app redirects (POST/redirect/GET),
        # so the only 200 HTML responses to a non-GET request are exactly those
        # re-rendered error pages — re-flag them 422 so Turbo renders them in
        # place. JSON endpoints (e.g. card move) are untouched.
        # The import wizard and public form-fill legitimately answer a POST
        # with a 200 next step (not an error); their forms opt out of Turbo
        # (data-turbo="false") and submit natively, so leave those 200s alone.
        # Our own fetch()-driven requests (relation link/unlink) handle the
        # response themselves and must keep their real 200 status — they never
        # go through Turbo, so the redirect rule doesn't apply.
        if (
            request.method not in ("GET", "HEAD", "OPTIONS")
            and resp.status_code == 200
            and resp.mimetype == "text/html"
            and request.blueprint not in ("imports", "forms_public")
            and request.headers.get("X-Requested-With") != "fetch"
        ):
            resp.status_code = 422
        return resp

    @app.context_processor
    def inject_globals() -> dict[str, Any]:
        from models import Binder
        from services import google_oauth

        # Safe defaults. This processor runs on EVERY render, including the
        # 500 error page — where the request already crashed and the DB
        # session may be in a broken transaction. If any query below raises,
        # degrade to these rather than cascading into a second failure.
        safe: dict[str, Any] = {
            "current_user": None,
            "user_workspaces": [],
            "workspace": None,
            "binders": [],
            "role": None,
            "user": None,
            "unread_count": 0,
            "google_enabled": False,
            "current_account": None,
            "support_tags": [],
            "is_team": False,
            "is_solo": False,
        }
        try:
            safe["google_enabled"] = google_oauth.is_configured()
        except Exception:  # noqa: BLE001
            pass
        try:
            user = current_user()
            spaces = user_workspaces(user) if user else []
            ws = getattr(g, "workspace", None)
            member = getattr(g, "workspace_member", None)
            ws_binders: list[Binder] = []
            if ws is not None:
                ws_binders = list(
                    Binder.select()
                    .where(
                        (Binder.workspace == ws) & (Binder.archived_at.is_null(True))
                    )
                    .order_by(Binder.position, Binder.id)
                )
                # Client accounts only see binders that hold records related to
                # them; staff/agents see all. Keeps the sidebar honest.
                from services import visibility

                ws_binders = visibility.nav_binders(member, ws_binders)
                current_account = visibility.account_context(member)
            else:
                current_account = None
            n_unread = unread_count(user, ws) if (user and ws) else 0
            # The Contact support modal lives in the shell, so its "what kind
            # of request is this" choices are needed on every workspace page.
            from services import admin_workspace

            tags = admin_workspace.support_tags() if ws is not None else []
            # Team-only surfaces (inviting people, card logins) render a nudge
            # instead of their form on Free, so the plan is needed wherever the
            # shell renders — one lookup per request rather than per template.
            from services import billing as billing_service

            team = billing_service.is_team(ws) if ws is not None else False
            # And a workspace of one hides the surfaces that need a second
            # person to mean anything (notifications, a public intake form) —
            # see the note in services/billing.py.
            solo = (
                billing_service.is_solo(ws)
                if (ws is not None and not team)
                else False
            )
        except Exception:  # noqa: BLE001
            return safe
        safe.update({
            "current_user": user,
            "user_workspaces": spaces,
            "workspace": ws,
            "binders": ws_binders,
            "role": getattr(g, "workspace_role", None),
            "user": user,
            "unread_count": n_unread,
            "current_account": current_account,
            "support_tags": tags,
            "is_team": team,
            "is_solo": solo,
        })
        return safe

    app.register_blueprint(auth.bp)
    app.register_blueprint(workspace.bp)
    app.register_blueprint(binder.bp)
    app.register_blueprint(card.bp)
    app.register_blueprint(members.bp)
    app.register_blueprint(settings.bp)
    app.register_blueprint(legal.bp)
    app.register_blueprint(imports.bp)
    app.register_blueprint(exports.bp)
    app.register_blueprint(comments.bp)
    app.register_blueprint(attachments.bp)
    app.register_blueprint(notifications.bp)
    app.register_blueprint(search.bp)
    app.register_blueprint(support.bp)
    app.register_blueprint(ai.bp)
    app.register_blueprint(billing.bp)
    app.register_blueprint(billing.webhook_bp)
    app.register_blueprint(forms.public_bp)
    app.register_blueprint(forms.admin_bp)

    @app.route("/")
    @public
    def home() -> Any:
        user = current_user()
        if user is None:
            # Public marketing landing page for logged-out visitors. The Team
            # price comes from services.billing so the pricing table can never
            # drift from what Stripe actually charges.
            from services import billing as billing_service

            return render_template(
                "landing.html",
                team_price=billing_service.team_price_display(
                    billing_service.active_currency()
                ),
            )
        spaces = user_workspaces(user)
        if not spaces:
            # Logged in but no workspace yet → create one (not /setup, which is
            # now the public sign-up page).
            return redirect(url_for("auth.new_workspace"))
        return redirect(url_for("workspace.dashboard", slug=spaces[0].slug))

    @app.errorhandler(404)
    def _not_found(_e: Any) -> Any:
        # Covers dead links: a card/binder that was deleted, archived, or moved,
        # plus any mistyped URL. Copy is intentionally generic-but-warm.
        return render_template("errors/error.html"), 404

    @app.errorhandler(403)
    def _forbidden(_e: Any) -> Any:
        return render_template(
            "errors/error.html",
            code=403,
            heading="You don’t have access",
            message="You’re signed in, but you don’t have permission to view this. "
                    "If this looks like a mistake, ask a workspace admin for access.",
        ), 403

    @app.errorhandler(500)
    def _server_error(_e: Any) -> Any:
        # A 500 means something already threw mid-request, so the DB session
        # may be sitting in a broken transaction. Roll it back before we
        # render anything that queries (the context processor does). Both the
        # rollback and the render are guarded so the error page can't cascade
        # into a second 500 — worst case we return a dependency-free string.
        try:
            if not db.is_closed():
                db.rollback()
        except Exception:  # noqa: BLE001
            pass
        try:
            return render_template(
                "errors/error.html",
                code=500,
                heading="Something went wrong",
                message="An unexpected error occurred on our end. It’s been logged "
                        "— please try again in a moment.",
            ), 500
        except Exception:  # noqa: BLE001
            return (
                "<!doctype html><meta charset=utf-8><title>500 · Binders</title>"
                "<h1>Something went wrong</h1>"
                "<p>An unexpected error occurred. Please try again.</p>",
                500,
                {"Content-Type": "text/html; charset=utf-8"},
            )

    return app


app = create_app()


if __name__ == "__main__":
    run_migrations()
    # threaded=True lets the dev server handle concurrent requests. Without it,
    # a long POST (e.g., a slow LLM call) blocks every other request — including
    # the redirect target the form-submit-then-reload flow needs to fetch —
    # which manifested as the chat page being stuck on "Thinking…" forever.
    # extra_files makes the reloader pick up .env edits so users don't have to
    # remember to manually restart after rotating their API key.
    env_path = os.path.join(os.path.dirname(__file__), ".env")
    app.run(
        host="0.0.0.0",
        port=5000,
        debug=True,
        threaded=True,
        extra_files=[env_path] if os.path.exists(env_path) else None,
    )
