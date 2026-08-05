# Binders — Implementation Plan

A staged plan to grow the existing Flask/Peewee/Jinja kanban into the Binders product described in `SPEC-Binders.md`. The plan is deliberately phased so each milestone is shippable and the philosophy ("Trello simplicity, software that stays light") is enforced at every step.

> **Superseded below:** due date is no longer a built-in card attribute. Binders that need a deadline declare a `date` custom field instead, and everything this plan hangs off the built-in — the `due_date` column and index, overdue/due-soon notifications, the nightly `apscheduler` scan, the Overdue and Upcoming dashboard widgets, the due-date filter chips, and recurring cards — has been removed. `apscheduler` is no longer a dependency. See the "Due date removal" section of `BUILT.md`.

---

## 0. Stack & Constraints

**Keep current stack:**
- Python + Flask + Jinja2 (server-side rendered)
- Peewee ORM on SQLite (`app.db`)
- Werkzeug for password hashing
- Vanilla CSS in `static/style.css`
- No build step. No SPA. Progressive enhancement only.

**Add, minimally and only when needed:**
- `htmx` (CDN, no build) for partial updates: drag/drop status moves, inline edits, modal loads, command palette results.
- `openpyxl` for `.xlsx` import/export.
- `Babel` + `Flask-Babel` for localization (en, pt-BR, es).
- `python-dateutil` for date parsing (locale-aware imports).
- A tiny `Markdown` renderer (`markdown`) for card descriptions/comments.
- `apscheduler` (in-process) for due-soon/overdue scans + recurring cards. No Celery/Redis.

**Stack rules (binding):**
- No JS framework. No npm. No webpack.
- No background workers beyond `apscheduler`.
- One SQLite file. WAL mode enabled. No Postgres until forced.
- No abstraction layer over Peewee. Models stay flat and queryable.

---

## 1. Architectural Shape

Five conceptual layers, mapped to files:

| Layer | Where | Notes |
|---|---|---|
| Models | `models.py` (split per domain when it exceeds ~400 lines into `models/`) | Peewee classes only. No business logic. |
| Services | `services/` | One module per domain: `imports.py`, `views.py`, `relations.py`, `notifications.py`, `recurring.py`, `search.py`, `activity.py`. Pure functions taking models; no Flask imports. |
| Routes | `routes/` (Flask blueprints) | One blueprint per top-level concept: `auth`, `workspace`, `binder`, `card`, `view`, `form`, `import_export`, `dashboard`, `search`, `admin`. |
| Templates | `templates/` | Partials prefixed `_`. One directory per blueprint. |
| Static | `static/` | One CSS file, split into sections by comment headers. |

**Multi-tenancy:** Everything below the User is scoped to a Workspace. Every query that hits a workspace-scoped table MUST filter by `workspace_id`. Introduce a `g.workspace` request-context helper and a `workspace_scoped(query)` helper to make this hard to forget.

---

## 2. Data Model

A foundational data design. Most subsequent features are additive on top of this.

### 2.1 Core tables

```python
Workspace        (id, slug, name, locale, currency, owner, created_at, archived_at)
WorkspaceMember  (workspace, user, role: owner|admin|member, created_at)
                  UNIQUE(workspace, user)

Binder           (id, workspace, slug, name, icon, type: standard|user,
                  position, archived_at, created_by, created_at)
                  UNIQUE(workspace, slug)
BinderMember     (binder, user, role: viewer|editor|admin)  # optional override
                  UNIQUE(binder, user)

Status           (id, binder, name, color, position, category: open|in_progress|done|archived)
                  Categories are fixed; names are user-defined. Categories drive
                  "overdue/due soon" and dashboard rollups.

Card             (id, binder, title, description_md, status, assignee, due_date,
                  position, created_by, created_at, updated_at, archived_at)
                  Indexed: (binder, status, position), (assignee), (due_date).

FieldDef         (id, binder, key, name, type, position, config_json, required)
                  type ∈ text|textarea|number|date|select|multi_select|checkbox|relation
                  config_json holds: select options, related_binder_id, etc.

FieldValue       (id, card, field, value_text, value_num, value_date, value_bool, value_json)
                  Pick one column per type; index (field, card).
                  For relation fields, link rows live in CardLink (see below), not here.

CardLink         (id, from_card, to_card, field, created_at)
                  Bidirectional logical edge; we store one row but query both directions.
                  field is the relation FieldDef this link belongs to.
                  UNIQUE(from_card, to_card, field).

Comment          (id, card, author, body_md, created_at, edited_at)
Attachment       (id, card, filename, stored_path, mime, size, uploaded_by, created_at)

Activity         (id, card, actor, kind, payload_json, created_at)
                  kind ∈ created|field_changed|status_changed|assigned|commented|
                          attached|linked|unlinked|archived|imported

Notification     (id, user, workspace, kind, card, payload_json, read_at, created_at)
                  kind ∈ mention|assignment|overdue|due_soon|status_change|comment|related

Invite           (id, workspace, email, token, role, invited_by, accepted_at, created_at)

View             (id, binder, name, kind: board|table|list, owner_user, is_shared,
                  config_json: filters, sort, group_by, visible_fields, position)
                  kind=board defaults to group_by=status.

Form             (id, binder, slug, name, intro_md, success_md, fields_json,
                  default_status, default_assignee, created_by, archived_at)
                  Public URL: /f/<workspace_slug>/<form_slug>.

RecurringRule    (id, source_card, frequency: daily|weekly|monthly,
                  every_n, day_of_week, day_of_month, next_run_at, last_run_at, active)

Dashboard        (id, scope: workspace|binder, scope_id, owner_user, is_shared,
                  widgets_json)

Workspace search uses an SQLite FTS5 virtual table:
SearchIndex(workspace, card, title, description, comments) — rebuilt on writes.
```

### 2.2 Migration from the existing schema

The existing app has `User`, `Task`, `Invite`. Migration steps:

1. Add `Workspace`, `WorkspaceMember`. Create a default workspace on first boot.
2. Add `Binder`, `Status`, `Card`. Backfill: create a "Tasks" binder; copy each `Task` row to `Card` with three default statuses (`todo`, `doing`, `done`).
3. Drop `Task` table only after backfill verified in dev.
4. Use a single `migrations/` directory with numbered SQL files run by a `flask db-migrate` CLI command. Don't pull in Alembic — Peewee migrations are simple here.

---

## 3. Phased Roadmap

Each phase is shippable. Estimated effort assumes one engineer.

### Phase 1 — Workspace foundation (~1 week)

**Goal:** convert single-tenant kanban into multi-workspace, multi-binder.

- [ ] Models: `Workspace`, `WorkspaceMember`, `Binder`, `Status`, `Card`.
- [ ] First-run setup creates Workspace + member.
- [ ] Workspace switcher in header (only one slot for now, but the plumbing matters).
- [ ] Binder list page (`/w/<slug>`): create / rename / reorder (drag handles, htmx).
- [ ] Binder page (`/w/<slug>/b/<binder>`) with Board view (existing kanban, generalised).
- [ ] Status CRUD inside binder settings; reorder; cannot delete the last status of a category.
- [ ] Card create/edit modal (htmx-loaded), description rendered as Markdown.
- [ ] Replace existing `Task` model and routes (back-compat migration described above).
- [ ] Workspace roles enforced: only `owner`/`admin` may edit binder structure.

**Done when:** a user can sign up, create a workspace, create binders, customise statuses per binder, and run the existing kanban flow against the new shape.

### Phase 2 — Custom fields (~1 week)

- [ ] `FieldDef` + `FieldValue` models; binder settings UI to add/reorder/delete fields.
- [ ] Field types: text, textarea, number, date, select, multi-select, checkbox. (Relation deferred to Phase 4.)
- [ ] Card modal renders fields dynamically based on `FieldDef` for the binder.
- [ ] Validation: required, min/max for number, option whitelist for select.
- [ ] Field config UI: select options with colours; date format respects workspace locale.

**Done when:** a binder can have arbitrary fields, edited inline on the card.

### Phase 3 — Views (~1 week)

- [ ] `View` model + binder-scoped view picker (Board / Table / List).
- [ ] **Table view:** sortable columns, inline edit per cell, column visibility, sticky title column.
- [ ] **List view:** mobile-first dense list, grouped by status by default.
- [ ] Saved views: store filter+sort+group_by+visible_fields in `config_json`.
- [ ] Filter chips bar (status, assignee, custom field, due date). Filter logic shared across views via `services/views.py`.

**Done when:** any binder can be viewed as Board/Table/List with persistent saved filters.

### Phase 4 — Relations (~1 week)

This is the core differentiator. Get it right.

- [ ] `FieldDef.type = "relation"` with `config_json.related_binder_id`.
- [ ] `CardLink` table; helpers to query both directions.
- [ ] Card modal "Related" section: lists linked cards grouped by relation field, with quick-add typeahead.
- [ ] Bidirectional visibility: from `Card A → Client`, the Client card shows A under its inverse section automatically (no second FieldDef required for the inverse — query is symmetric).
- [ ] Filtering by relation: "show invoices where client = X".
- [ ] Activity entries: `linked` / `unlinked`.

**Done when:** a Clients binder can be linked to Invoices, Tickets, Onboarding; opening a client card shows all three groups.

### Phase 5 — Templates (~3 days)

- [ ] **Binder templates:** JSON definitions in `templates_data/binders/*.json` describing statuses, fields, default views. Apply on binder create.
- [ ] Bundled: Clients, Finance, Support, Product, Operations, Blank.
- [ ] **Workspace templates:** JSON in `templates_data/workspaces/*.json` referencing binder templates + suggested relations. Bundled: SaaS, Agency, Clinic, School, Consultancy, Blank.
- [ ] Workspace-create wizard offers a template picker. After creation, suggested relations are wired up.

**Done when:** picking "SaaS" on workspace creation yields a working multi-binder workspace with sensible defaults.

### Phase 6 — Spreadsheet import (~1 week)

Core onboarding. Locale-aware.

- [ ] CSV (`,` and `;`) + XLSX (via `openpyxl`).
- [ ] Wizard:
  1. Upload file → preview first 20 rows.
  2. Choose target binder (existing or new).
  3. Map columns → fields (auto-suggest by header similarity).
  4. Infer field types from data (date detection, number, single vs multi-select).
  5. Infer statuses from a "Status" column if present.
  6. Dry-run preview: N rows will be created, M skipped, P field defs added.
  7. Commit.
- [ ] XLSX multi-sheet: one binder per sheet (opt-in checkbox).
- [ ] Locale rules: pt-BR semicolon CSV, `1.234,56` numbers, `dd/mm/yyyy` dates.
- [ ] `Activity` entries marked `imported` with batch id.

**Done when:** a user can import a real spreadsheet and end up with a usable binder.

### Phase 7 — Dashboards & operational visibility (~1 week)

- [ ] **Binder dashboard:** status counts, overdue list, recent activity, upcoming due dates.
- [ ] **Workspace dashboard:** overdue across binders, assigned-to-me, recent activity, status summaries.
- [ ] Widgets defined declaratively in `widgets_json`; small fixed library (count, list, breakdown).
- [ ] "Stale detection" deferred (spec says maybe later).

**Done when:** logging in surfaces overdue/assigned items without navigating.

### Phase 8 — Activity, comments, notifications (~1 week)

- [ ] `Activity` writes on every meaningful change (centralised in `services/activity.py`).
- [ ] Card detail page tab: Activity timeline.
- [ ] Comments: Markdown, `@mention` parsing (links to user, emits notification).
- [ ] Attachments: store under `static/uploads/<workspace>/<card>/`; 10MB limit (already enforced).
- [ ] **Notifications:** in-app first.
  - Triggers: mention, assignment, status change you watch, comment on card you're on, overdue, due-soon.
  - Storage: `Notification` table; nav bell with unread count; `/notifications` page.
- [ ] **Email delivery** (Phase 8b): SMTP via env vars; per-user digest preference (immediate vs daily). Skip until SMTP is configured.
- [ ] `apscheduler` job: nightly overdue/due-soon scan emits notifications.

**Done when:** activity is complete, mentions/assignments notify reliably.

### Phase 9 — Search & command palette (~3 days)

- [ ] SQLite FTS5 `SearchIndex` rebuilt on card writes (via a tiny hook in `services/search.py`).
- [ ] `/search?q=` with filters by binder/assignee/status; cards + comments + descriptions.
- [ ] Command palette (`Cmd/Ctrl-K`): htmx-driven, returns search results, "create card", "open binder", saved-view jumps.

**Done when:** any card or comment is findable in <100ms on a workspace of 10k cards.

### Phase 10 — Public forms (~3 days)

- [ ] `Form` model + public route `/f/<workspace>/<form>`.
- [ ] Form builder: pick fields, set order, customise intro/success text.
- [ ] Anti-spam: simple honeypot field + per-IP rate limit (in-memory, sufficient for MVP).
- [ ] Submission → card create with `default_status` / `default_assignee`.
- [ ] Activity entry: `created` via form.

**Done when:** a "Support intake" form generates tickets in the Support binder from outside the workspace.

### Phase 11 — Bulk ops, export, recurring, quick capture (~1 week)

- [ ] **Bulk ops:** Table view checkbox column → action bar: assign, status, archive, delete, move-to-binder.
- [ ] **Export:** CSV and XLSX per binder; honors current view's visible fields.
- [ ] **Recurring cards:** `RecurringRule` + `apscheduler` daily tick at 00:05 workspace-time; clones source card on schedule.
- [ ] **Quick capture:** global `+` button + keyboard shortcut → modal asks binder + title → creates card with defaults.

**Done when:** operational power-users have everything they need to run real workflows.

### Phase 12 — Permissions, user-type binders, localization, mobile polish (~1 week)

- [ ] **Workspace roles** already enforced; add **binder roles** (`BinderMember` overrides workspace role).
- [ ] **Scoped admins:** binder-admin role + filter rules (e.g., "teacher sees only assigned students"). Defined declaratively in binder settings; no rule engine.
- [ ] **User-type binders:** `Binder.type = "user"` flag; cards can link to a `User`; enables "Students", "Patients", etc.
- [ ] **Localization:** Flask-Babel wired; extract strings; pt-BR + es catalogs. Locale stored on workspace + per-user override.
- [ ] **Mobile pass:** focus on List view, card modal, comments, notifications. Audit at 360px width.

**Done when:** a multi-team workspace with scoped admins works in three languages on mobile.

### Phase 13 — AI layer (~3 days, optional)

- [ ] One Anthropic API integration (Claude Sonnet 4.6 default) behind a feature flag.
- [ ] Surfaces:
  - Import: suggest column→field mappings.
  - Card: summarise long thread.
  - Workspace Q&A: "what needs attention", "what changed this week" — answered from a structured digest fed into the prompt; do NOT free-text query the DB.
- [ ] Use prompt caching for the workspace context block.

**Done when:** import is materially easier and a "needs attention" digest is one click away.

---

## 4. Cross-Cutting Concerns

### 4.1 Authorization

A single decorator `@requires(scope, role)` reading `g.workspace` / `g.binder`. Every route is either `@public` or guarded. No ad-hoc `session["user_id"]` checks scattered through views (the existing pattern of `before_request` stays for login, but resource-level checks move to decorators).

### 4.2 Activity & notifications

All writes that should produce activity/notifications go through service functions, never directly through model `.save()` in routes. The service layer is the only place that knows how to emit an `Activity` row and queue notifications.

### 4.3 Localization rules

- Locale is a workspace setting (`en`, `pt-BR`, `es`) with per-user override.
- Templates use `{{ _("Cards") }}` always.
- Date and number rendering goes through `services/i18n.py` helpers (`fmt_date`, `fmt_num`, `fmt_currency`). Never call `strftime` directly in templates.

### 4.4 Custom-field storage trade-off

EAV (`FieldValue` rows per card+field) is chosen over per-binder dynamic tables because:
- Predictable migrations.
- Simpler import/export.
- Acceptable performance to ~100k cards per binder with the right indexes.

If a binder grows beyond that, the next step is materialised views per-binder — but explicitly deferred.

### 4.5 Relations performance

`CardLink` is denormalised once per logical link (not twice). Inverse queries use `WHERE to_card = ? OR from_card = ?` against a small per-binder set; for hot binders, add a covering index `(to_card, field)`. Reverse counts cached on `Card.relation_counts_json` if profiling demands.

### 4.6 Testing

- `pytest` + `pytest-flask`.
- One test DB per test (`:memory:`).
- Fixtures: `workspace`, `binder`, `user`, `card`. Compose freely.
- Smoke test per route: 200 on golden path, 403 on wrong tenant.

### 4.7 Observability

- Structured logging via stdlib `logging` with a JSON formatter (one ~30-line custom formatter, no library).
- Request id middleware. Log: user, workspace, route, ms.
- No external tracing yet.

---

## 5. Non-Goals (kept explicit)

From the spec, plus my own additions to prevent scope creep:

- No ERP, no accounting, no general-purpose automation engine.
- No formula fields, no rollups, no Airtable-style computed cells.
- No real-time multiplayer (websockets) — server-rendered, htmx-refreshed only.
- No native mobile app.
- No plugin SDK / scripting.
- No multi-region or sharding.

---

## 6. Risk Register

| Risk | Mitigation |
|---|---|
| Custom-field EAV becomes slow at scale | Indexes, then per-type materialised views per binder (deferred). |
| Relation graph queries get N+1 in list views | Precompute relation counts; eager-load via `prefetch` in the view service. |
| Import wizard becomes the support black hole | Treat dry-run preview as the contract; never commit before user explicit "Import N rows". Log every batch. |
| Localization debt accumulates | Adopt `_()` from day one of Phase 1, even before catalogs exist. |
| Notifications flood inboxes | Per-user delivery preference + daily digest mode. Default to "important only". |
| `apscheduler` in-process ties to one worker | Document single-worker constraint; revisit if scaled out. |

---

## 7. Suggested Build Order at File Level

When work begins, the first PR is mechanical and high-leverage:

1. Introduce `routes/` blueprints — split `app.py` into `routes/auth.py`, `routes/board.py`, `routes/members.py`. No behaviour change.
2. Introduce `services/` directory (empty stubs).
3. Add `Workspace` + `WorkspaceMember` models; migration writes a default workspace and binds the existing user to it.
4. Add `Binder` + `Status`; migrate `Task` → `Card` under a default binder.
5. Then start Phase 1 feature work.

---

## 8. Open Questions for the User

These should be answered before Phase 1 starts:

1. Should the first workspace be auto-created on signup, or should signup go through a workspace-create wizard?
2. Email delivery (SMTP) — do you have a target provider, or should we ship in-app-only first?
3. AI layer (Phase 13) — is Anthropic the chosen vendor, or keep it provider-agnostic behind an interface?
4. Per-binder permissions: do you need the scoped-admin examples (teacher/support-lead/account-manager) in MVP, or can they wait until after Phase 12 lands?
5. Mobile: any specific device matrix or just "works on a recent iPhone/Android in Safari/Chrome"?

---

*This plan errs on the side of finishing each phase before starting the next, so every commit lands on a working product. Phases can be re-ordered if a stakeholder needs (for example) public forms before relations — only Phases 1–3 are true prerequisites for everything else.*
