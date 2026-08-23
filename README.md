# Binders

Binders is a self-hostable, collaborative project- and work-tracking app — think
flexible boards ("binders") of cards with custom fields, multiple views,
automations, public intake forms, full-text search, and a built-in AI assistant
that can read and modify your workspace.

It's a single Flask application backed by SQLite, with server-rendered Jinja
templates progressively enhanced by [Turbo](https://turbo.hotwired.dev/) and a
small amount of vanilla JS. No build step, no Node, no external database.

- **Features overview:** [DOCUMENTATION.md](DOCUMENTATION.md)
- **Security measures:** [SECURITY.md](SECURITY.md)

---

## Highlights

- **Workspaces, binders & cards** with roles (owner / admin / member).
- **Custom fields** — text, textarea, number, date, checkbox, single/multi
  select, relations between binders, and computed **formula** and **rollup**
  fields.
- **Views** — board (kanban), table, and list, each with saved filters,
  grouping, and sorting; shared or private.
- **Automations** — trigger → condition → action rules per binder.
- **AI chat** — a tool-calling assistant (OpenAI *or* a local Ollama model) with
  full-text retrieval over your workspace.
- **Public forms**, **CSV/Excel import & export**, **comments with @mentions**,
  **attachments**, **activity log**, **in-app notifications**, **recurring
  cards**, and a **⌘K command palette** backed by SQLite FTS5.
- **Email/password and Google sign-in**, with seamless account linking by email.

See [DOCUMENTATION.md](DOCUMENTATION.md) for the full feature tour.

---

## Requirements

- **Python 3.10+** (the code uses `X | None` type syntax and modern f-strings).
- No external services are required to run. Optional integrations (email, AI,
  Google sign-in) are enabled purely through environment variables.

## Quick start

```bash
# 1. Clone and enter the project
cd binders

# 2. Create a virtualenv and install dependencies
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# 3. (Optional) configure integrations
cp .env.example .env
#   edit .env to add OpenAI/Ollama, Postmark, Google OAuth, SECRET_KEY, etc.

# 4. Run
make dev
# (equivalent to `python app.py`)
```

The app starts on **http://localhost:5000** (host `0.0.0.0`, port `5000`,
`debug=True`, threaded). The SQLite database (`app.db`) and all tables are
created automatically on first run — there is no separate migration step.

> You can also run it with `flask run`, but `python app.py` is the supported
> path: its `__main__` block initializes the database and applies migrations.
> Bare `make` (no `dev`) starts the production server instead — see
> Deployment below.

### First run

Visit the app and you'll be sent to **`/setup`**, where the very first user
creates their account and their first workspace (optionally from a starter
template). After that, additional people join by **invitation** (or, if Google
sign-in is enabled, by signing in with Google).

## Deployment

`python app.py` runs Flask's builtin dev server — fine for local work, not
meant to be exposed publicly (single-threaded request handling once you
disable `debug`, no hardening against slow clients). In production, run
`app:app` under gunicorn instead:

```bash
make run
# equivalent to:
gunicorn app:app --bind 0.0.0.0:$PORT --workers 2 --worker-class gthread --threads 4 --timeout 120
```

This is what Render's start command should run (`$PORT` defaults to `5000`
when unset, e.g. for a local smoke test).

- `--worker-class gthread --threads 4` mirrors the dev server's
  `threaded=True`: a long request (e.g. a slow LLM call) shouldn't block other
  users. Tune worker/thread counts to the host's CPU and expected concurrency.
- `create_app()` wires up the database connection on import, so gunicorn's
  import of `app:app` is enough to get a live DB — but it does **not** run
  migrations (only the `python app.py` `__main__` block does that). Run
  `make db-migrate` as a separate deploy step before starting gunicorn.
- Set `SECRET_KEY` and `PUBLIC_BASE_URL` (see Configuration below) — both
  default to dev-only fallbacks.

---

## Configuration

Configuration is entirely via environment variables, read from a `.env` file at
startup (a small dependency-free loader; real shell variables take precedence).
Everything is optional — the app runs with sensible fallbacks and simply hides
or disables features whose configuration is missing.

| Variable | Purpose | Default / when unset |
| --- | --- | --- |
| `SECRET_KEY` | Flask session signing key | **dev fallback** — set this in production |
| `PUBLIC_BASE_URL` | Base URL for building external links (email/OAuth) | inferred from the request host |
| `OPENAI_API_KEY` | Use OpenAI as the AI backend | unset → falls back to local Ollama |
| `OPENAI_MODEL` | OpenAI model | `gpt-4o-mini` |
| `OPENAI_BASE_URL` | OpenAI-compatible endpoint | `https://api.openai.com/v1` |
| `OLLAMA_HOST` | Local Ollama server | `http://localhost:11434` |
| `OLLAMA_MODEL` | Ollama model (needs tool-calling) | `gemma4` |
| `POSTMARK_API_KEY` | Send transactional email via Postmark | unset → email features disabled |
| `POSTMARK_FROM` | Verified sender address | `no-reply@binders.app` |
| `GOOGLE_CLIENT_ID` | Google OAuth client ID | unset → "Continue with Google" hidden |
| `GOOGLE_CLIENT_SECRET` | Google OAuth client secret | unset → "Continue with Google" hidden |
| `STRIPE_SECRET_KEY` | Stripe API key for the Team plan | unset → Billing page says it's unconfigured |
| `STRIPE_PUBLIC_KEY` | Stripe publishable key | unset → no client-side Stripe; mode-checked against the secret key |
| `STRIPE_WEBHOOK_SECRET` | Verify `POST /billing/webhook` signatures | unset → webhooks refused (503) |
| `STRIPE_PRICE_ID` | Pin the exact Team price | unset → looked up by key, auto-created in test mode |
| `UPLOAD_FOLDER` | Where attachments are stored | `<instance>/uploads` |

Notes:

- **AI:** With no `OPENAI_API_KEY`, the assistant talks to a local Ollama server
  (`ollama pull gemma4`, Ollama 0.22+). Set `OPENAI_API_KEY` to use the cloud
  backend instead. Either way it uses the same tool-calling agent loop.
- **Email:** Invites and password-reset links require `POSTMARK_API_KEY`. Without
  it, those flows still work in the app but no mail is sent (errors are logged,
  never surfaced to users).
- **Google sign-in:** Create an OAuth *Web application* client and register the
  redirect URI `http://localhost:5000/auth/google/callback` (and your production
  URL). Set `PUBLIC_BASE_URL` in production so the redirect URI isn't derived
  from the request `Host` header. See `.env.example` for details.
- **Billing:** the Team plan ($20/month per workspace) runs on Stripe Checkout
  plus the Customer Portal. Locally, forward webhooks with
  `stripe listen --forward-to localhost:5000/billing/webhook` and put the
  printed `whsec_...` in `STRIPE_WEBHOOK_SECRET`. Test-mode keys create the
  $20/month price in the sandbox on first checkout; live mode needs
  `STRIPE_PRICE_ID` (or a live price carrying the `binders_team_monthly` lookup
  key). Stripe Tax is deliberately off until there's a tax registration.
- **Max upload size** is 10 MB per request.

---

## Architecture

```
app.py            Flask app factory (create_app) + __main__ entry point
models.py         Peewee models, init_db() (table + FTS5 creation), legacy migration
routes/           Blueprints (one module per feature area)
services/         Business logic (AI, fields, formulas, rollups, automations,
                  search, mailer, auth, ratelimit, google_oauth, billing, …)
templates/        Jinja templates (auth, workspace, binder, card, ai, forms,
                  imports, members, settings, legal, email, _layouts, _partials)
static/           style.css, PWA manifest/icons, and vendored JS
                  (turbo.min.js, oat.min.js / oat.min.css) — served under /assets
app.db            SQLite database (created on first run; WAL mode, FK enforcement)
```

- **Web framework:** Flask 3 with the application-factory pattern; blueprints
  are workspace-scoped under `/w/<slug>/…`.
- **Data:** Peewee ORM over SQLite (WAL journal, foreign keys on). A FTS5 virtual
  table powers card/comment search. Tables are auto-created on boot; there is no
  migrations framework (a one-shot legacy converter exists in `models.py`).
- **Frontend:** Server-rendered HTML, navigated by Turbo Drive; behavior is
  wired through `oat.js` and small inline scripts. Card descriptions use a
  `contenteditable` editor; card fields **auto-save** over `fetch`. A dark/light
  theme preference is stored in `localStorage` and applied before first paint.
- **Background jobs:** none. Everything happens in the request that caused it —
  automations fire on card edits, notifications are raised by user actions.

---

## Dependencies

From `requirements.txt`:

| Package | Why |
| --- | --- |
| `flask>=3.0` | Web framework |
| `peewee>=3.17` | SQLite ORM |
| `werkzeug>=3.0` | Password hashing & utilities |
| `openpyxl>=3.1` | Excel import/export |
| `certifi>=2024.0` | CA bundle for outbound HTTPS (AI / email / OAuth) |
| `markdown>=3.5` | Rendering AI chat replies |
| `stripe>=15.5` | Billing: subscription Checkout, Customer Portal, webhook signature verification |

---

## Project status & notes

- Designed to run as a single process. The in-memory rate limiters assume one
  worker; running multiple workers needs a shared store (see
  [SECURITY.md](SECURITY.md)).
- `debug=True` is set for local development — turn this off and set a strong
  `SECRET_KEY` before exposing the app publicly.
