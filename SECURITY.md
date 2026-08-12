# Security

This document describes the security measures built into Binders. It reflects
what the code actually does, including known limitations and the assumptions a
deployer should be aware of. File references point at the relevant module rather
than line numbers (which drift).

## Reporting a vulnerability

Please report suspected vulnerabilities privately to **security@binders.app**
rather than opening a public issue. Include steps to reproduce and the affected
version/commit. We aim to acknowledge reports promptly.

---

## Authentication

- **Password hashing** — passwords are hashed with Werkzeug's
  `generate_password_hash` and verified with `check_password_hash`
  (`routes/auth.py`, `routes/settings.py`). Plaintext passwords are never stored
  or logged.
- **Password policy** — enforced by `_password_error`: minimum **8 characters**
  and at least **one letter and one digit**. Applied at first-run setup,
  invite registration, password reset, and password change.
- **Login throttling** — sliding-window rate limits on `/login`: **10 attempts /
  15 min per IP** and **5 attempts / 15 min per email** (`routes/auth.py` using
  `services/ratelimit.py`).
- **Generic failure message** — login returns "Invalid email or password" for
  both unknown emails and wrong passwords, avoiding account enumeration.
- **Session fixation defense** — `session.clear()` is called before establishing
  a new session on login, setup, invite registration, and Google sign-in.

## Sessions

- State is a Flask signed cookie holding only `user_id`; the user is re-resolved
  each request via `current_user()` (`services/auth.py`).
- Signed with `SECRET_KEY`. **Set a strong `SECRET_KEY` in production** — if it
  is unset the app falls back to a hard-coded development key (`app.py`), which
  is unsafe for any real deployment.
- Logout and password reset both call `session.clear()`.
- Cookie flags rely on Flask defaults (`HttpOnly`, `SameSite=Lax`). Serve the
  app over HTTPS in production so the session cookie is protected in transit.

## CSRF protection

- A per-session token is generated with `secrets.token_urlsafe(32)` and exposed
  via `<meta name="csrf-token">` (`app.py`, `templates/base.html`).
- Client side (in `base.html`): non-GET **forms** get a hidden `_csrf_token`
  field injected automatically, and same-origin non-GET **`fetch`** calls get an
  `X-CSRF-Token` header.
- Server side: a `before_request` hook validates every state-changing request
  (anything other than GET/HEAD/OPTIONS) using **`hmac.compare_digest`**
  (timing-safe) and returns **400** on mismatch. This applies even to `@public`
  routes, so public form submissions are CSRF-checked too.
- The one exemption is the **Stripe webhook** (`POST /billing/webhook`, marked
  `@csrf_exempt`): it has no browser, session, or form behind it. It
  authenticates the request itself instead — `stripe.Webhook.construct_event`
  verifies the **`Stripe-Signature`** HMAC over the raw body against
  `STRIPE_WEBHOOK_SECRET`, and a payload that fails verification is rejected
  with **400** and never acted on. With no signing secret configured the
  endpoint answers **503** (so Stripe retries) rather than trusting the body.
  Subscription state is then re-read from the Stripe API, so even a replayed
  valid event can only write the plan Stripe currently reports.

## Authorization

- **Login required by default** — a `before_request` hook
  (`require_login_before_request`) redirects anonymous traffic to the login page.
  Routes opt out explicitly with the `@public` decorator (login, logout, setup,
  invite registration, Google OAuth start/callback, public forms, and the
  legal pages).
- **Workspace scoping** — `load_workspace(slug)` verifies the current user is a
  member and aborts **404** (not 403) when the workspace is missing *or* the user
  isn't a member, so it doesn't leak which workspaces exist.
- **Role-based access** — roles are ranked `member < admin < owner`. The
  `@requires(role)` decorator gates structural operations (managing binders,
  statuses, fields, views, automations, members) and returns **403** when the
  caller's role is insufficient. The AI assistant's write tools are gated by the
  same role checks.

## Password reset

- Tokens are generated with `secrets.token_urlsafe(32)`, stored in the
  `PasswordReset` model, **single-use**, and expire after **30 minutes**.
- Requesting a new reset marks any earlier unused tokens for that user as used,
  so only the latest link is valid; a successful reset consumes the token.
- **Anti-enumeration** — the "forgot password" endpoint always returns the same
  generic confirmation regardless of whether the email exists, and mailer errors
  are logged rather than surfaced.
- Rate limited to **5 / 15 min per IP** and **3 / 15 min per email**.

## Google sign-in (OAuth 2.0)

- Authorization-code flow implemented with the standard library over TLS
  (`services/google_oauth.py`).
- **CSRF on the callback** — a random `state` value is stored in the session and
  must match on return; it is popped after checking to prevent replay.
- **Verified email required** — sign-in is rejected unless Google reports
  `email_verified`.
- The `id_token` JWT signature is **not** verified locally; instead the code is
  exchanged and the profile fetched directly from Google's endpoints over HTTPS
  (server-to-server), so the email is trustworthy without local JWT validation.
- **Account linking** is by email: signing in with Google for an existing email
  logs into that same account. New Google accounts are created with an empty
  password sentinel and can never be authenticated by password until the user
  sets one in Settings.

## Input handling & injection

- **SQL** — all application queries go through the Peewee ORM (parameterized).
  The full-text search path uses `execute_sql` with `?` placeholders. The only
  f-string-interpolated SQL is in internal, one-shot schema migration code using
  hard-coded table names; no untrusted input reaches raw SQL.
- **XSS** — Jinja autoescaping is on. All user-authored rich text (card
  descriptions, comments, form intro/success copy) is rendered through
  `services/markdown.py`, which **escapes text first** and then emits only an
  **allowlist** of tags (`a, b, blockquote, br, code, div, em, i, li, ol, p,
  pre, span, strong, ul`). Disallowed tags such as `script`, `style`, `iframe`,
  and `object` are dropped, and `<a>`/`<span>` attributes are filtered (safe
  `href` schemes; `rel="noopener noreferrer"` on links; only `class="mention"`
  on spans). AI chat replies are HTML-escaped before Markdown rendering, so
  model output can't inject markup. Card descriptions entered via the
  `contenteditable` editor are sanitized through the same path on display.

## File uploads

- **Size cap** — `MAX_CONTENT_LENGTH` limits requests to **10 MB**.
- **Type filtering** — active/markup file types (`.js`, `.mjs`, `.html`, `.htm`,
  `.xhtml`, `.xml`, `.svg`, `.css`) are blocked to prevent stored-XSS via served
  files (`routes/attachments.py`).
- **Filename safety** — names are run through `secure_filename` and stored with a
  random `secrets.token_hex(16)` prefix to prevent collisions and guessing.
- **Path traversal** — the resolved storage path is checked to stay within the
  upload root; anything outside aborts 404.
- **No direct static serving** — a `before_request` hook blocks
  `/assets/uploads/`, so downloads must go through the authenticated,
  workspace-scoped `attachments.download` route.

## Abuse prevention

- **Public form spam** — public intake forms are rate limited to **6 submissions
  / 10 min per IP per form** and include a hidden **honeypot** field; bot
  submissions are silently accepted-and-discarded so the bot gets no signal
  (`routes/forms.py`).

## Email

- Transactional email (invites, password resets) is sent via the Postmark HTTP
  API over HTTPS using `certifi`'s CA bundle (`services/mailer.py`). The API
  token and sender come from environment variables and are never exposed to
  clients.

## Known limitations & deployment guidance

These are intentional trade-offs for a single-process, self-hosted app. Address
them before exposing Binders publicly or scaling out:

- **In-memory rate limiting** — login, password-reset, and form limiters live in
  worker memory and reset on restart; they are **not shared across workers or
  hosts**. A multi-worker/multi-host deployment needs a shared store (e.g.
  Redis) to enforce limits globally.
- **`SECRET_KEY` default** — must be overridden in production.
- **`debug=True`** — the development entry point runs Flask in debug mode; do not
  use it as-is in production. Run behind a production WSGI server and a TLS
  terminator.
- **No security response headers** — the app does not set `Content-Security-
  Policy`, `Strict-Transport-Security`, `X-Frame-Options`, or
  `X-Content-Type-Options`. Add these at your reverse proxy (and enable HSTS) for
  a hardened deployment.
- **No background scheduler** — the app runs no periodic jobs, so nothing is
  duplicated when it runs on multiple hosts. The in-memory rate limiters still
  assume a single instance.
