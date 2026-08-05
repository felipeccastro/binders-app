# Binders — Implementation record

What's been built so far. Phases reference `PLAN-Binders.md`; commit hashes
point at the corresponding atomic landing. Anything called out as "Deferred"
is intentional, scoped out per the plan, and slated for the named phase.

---

## Phase 1 — Workspace foundation · `0bb20fa`

Converted the single-tenant kanban into a multi-workspace, multi-binder app.

**Models**: `Workspace`, `WorkspaceMember(role)`, `Binder(workspace, slug, icon,
position)`, `Status(binder, color, category, position)`, `Card(binder, status,
assignee, due_date, description_md)`. Workspace slug, binder slug per workspace,
and a one-shot migration that converts the legacy `task` table into a default
"Tasks" binder under an auto-created workspace.

**Routing**: app split into a factory + blueprints (`routes/auth.py`,
`routes/workspace.py`, `routes/binder.py`, `routes/card.py`,
`routes/members.py`). Every workspace-scoped URL is `/w/<slug>/...`; every
binder URL is `/w/<slug>/b/<binder_slug>/...`. `services/auth.py` exposes
`load_workspace`, `current_user`, `@requires(role)`, `@public`.

**Templates**: `templates/_layouts/shell.html` is the new shared shell;
auth pages moved under `templates/auth/`; binder + card partials under
`templates/binder/`, `templates/card/`.

---

## Phase 2 — Custom fields · `0bb20fa`

Per-binder typed fields rendered dynamically on the card modal.

**Models**: `FieldDef(binder, key, name, type, position, config_json, required)`
and `FieldValue(card, field, value_text|value_num|value_date|value_bool|value_json)`.
Seven types ship: `text`, `textarea`, `number`, `date`, `select`,
`multi_select`, `checkbox`. (Relation is reserved for Phase 4.)

**Service**: `services/fields.py` owns validation/coercion, form-binding, and
the option-removal orphan cleanup so a `value_text` referencing a deleted
`select` option gets cleared.

**UI**: settings page grows a Fields section with type chip, options textarea
(`Label|color` syntax), min/max for numbers, required toggle, drag-to-reorder.
Card modal and new-card dialog render the dynamic inputs.

---

## Phase 3 — Views · `7d430e8` (+ fix `8e6f345`)

Three view kinds (Board, Table, List) with filter / sort / group.

**Model**: `View(binder, name, kind, owner_user, is_shared, position,
config_json)`. `config_json` shape:
`{filters: {status_ids, assignee_ids, due, fields}, sort: {by, dir}, group_by,
visible_fields}`. Every new binder seeds a Board/Table/List trio; existing
binders are backfilled on boot.

**Service**: `services/views.py` does filter → sort → group as pure
functions over a card list, plus `merge_query_overrides` so URL params
layer on top of the saved config.

**Routes**: `binder.show?view=<id>` replaces the old `binder.board`.
`create_view`, `update_view`, `delete_view` under the binder.

**Templates**: factored a shared `binder/_view_shell.html` that owns the
header, view tabs, filter chips, and dialogs. `view_board.html` (kanban with
drag/drop), `view_table.html` (sortable headers, sticky title col, custom-field
columns), `view_list.html` (mobile-friendly grouped rows).

**Filter chips bar**: one-click toggles for *Assigned to me*, *Overdue*,
*Due today*, *Due this week*, layered on the saved config via query string.

**View-config dialog**: rename, group_by, sort, status/assignee/due filters,
visible-field picker (Table only), delete view.

**Fix** (`8e6f345`): Board and List always group by status if the saved
config doesn't explicitly set `group_by` (caught after a config edit cleared
the key and left the board with zero columns).

**Deferred**: inline cell edit on Table (rows currently open the existing
modal, which is functional).

---

## Phase 4 — Relations · `6b12b0e`

Bidirectional links between binders. A relation FieldDef on binder A points
at binder B; opening a card in B shows the reverse links automatically.

**Models**: `CardLink(from_card, to_card, field)`. Unique on the triplet,
indexed on `(to_card, field)` for the inverse direction.

**Service**: `services/relations.py` — `relation_fields_for_binder`,
`fields_pointing_to`, `forward_links`, `inverse_links`, `add_link`,
`remove_link` (self-link blocked, target-binder validated), and
`related_groups_for_card` that builds the modal's `{forward, inverse}` panels.

**Routes**: `card.link` and `card.unlink`. Field create accepts `relation` +
`related_binder_id`; settings UI exposes Relation in the type picker. Target
binder locked after creation.

**Card modal**: forward groups show "FieldName → TargetBinder" with linked
cards + a quick-add `<select>` of candidate cards. Inverse groups show
"SourceBinder ← via FieldName" with incoming links. Linked-card chips link to
the target binder's view with `?card=<id>`, and `_view_shell.js` auto-opens
that modal on page load.

**View filter**: `services/views.filter_cards` honors a new `relations:
{field_id: [target_ids]}` shape; the view-config modal renders one chip group
per relation field on the binder.

**Deferred**: `linked`/`unlinked` activity entries (added in Phase 8).

---

## Phase 5 — Workspace templates · `654ef2c`

Six bundled workspace templates plus a Blank fallback. Source of truth is
`TEMPLATES.md`; `templates_data/_build.py` regenerates the JSON files from
compact Python definitions that mirror it.

**JSON shape** (`templates_data/workspaces/*.json`): each workspace declares
its binders inline, each binder has statuses (with color + category derived
from name) and fields (typed from snake_case keys — `*_date` → date,
`*_relation` → relation with target resolved by prefix, etc.). Select fields
get baked options (priority, severity, plan, source, channel, payment_method,
appointment_type, invoice_type, recurrence, effort).

**Service**: `services/templates.py` does a two-pass apply: pass 1 creates
binders + statuses + default views, pass 2 creates fields with relation
targets resolved via a slug index built in pass 1. Re-applying is safe;
existing binders by slug are skipped.

**Wizard**: `auth.setup` now renders account fields + template picker
side-by-side. `/workspaces/new` lets signed-in users add additional
workspaces; sidebar gets a "+ New workspace" entry.

**Templates shipped**: SaaS, Agency, Clinic, School, Consultancy, Blank.

---

## Phase 6 — Spreadsheet import · `50439c3`

Four-step wizard at `/w/<slug>/import` (admin-only).

**Service**: `services/imports.py` handles CSV (auto-detects comma vs
semicolon delimiter) and XLSX (openpyxl, read-only, data-only). Per-column
type inference:
- 5 date formats (incl. `dd/mm/yyyy`, `dd-mm-yyyy`)
- Numbers in en (`1,234.56`) and pt-BR (`1.234,56`) locales
- Checkboxes (boolean-ish)
- Select (≤12 uniques, ratio ≤ 0.75)
- Multi-select (commas/semicolons inside cells)
- Textarea (avg length > 80)
- Text fallback

`suggest_mapping` auto-binds known headers (Title/Status/Owner/Due) to
built-in card slots; everything else proposes a new FieldDef.

**Wizard routes** (all admin-only):
- `GET /` upload picker + new-or-existing binder choice
- `POST /upload` parses, infers, stashes the parsed sheet in a tmpfile keyed
  by a 16-byte token
- `GET /<t>/map` shows inferred types + suggested mapping with a 20-row
  preview table; user can override types
- `POST /<t>/preview` renders the dry-run summary (rows to create, fields to
  add, statuses inferred from a Status column)
- `POST /<t>/commit` atomic `db.atomic()` write: binder + statuses + fields
  + cards + field values. Each imported card writes an `imported` activity
  row tagged with a `batch_id`.

**Sidebar**: new "Import" entry.

**Deferred**: XLSX multi-sheet opt-in (first sheet only for now).

---

## Phase 7 — Per-user workspace dashboard · `ecb7bd1`

**Model**: `Dashboard(workspace, owner_user, widgets_json)` unique on
`(workspace, owner_user)` — one row per user per workspace.

**Service**: `services/dashboard.py` auto-seeds the default layout on first
view. Four widget computers:
- `assigned_me` — your cards across all binders, ordered by due then position
- `overdue` — anything past due across binders
- `upcoming_due` — next 7 days
- `status_summary` — counts grouped by status category, per binder, rendered
  as a stacked bar

**Routes / UX**: `GET /w/<slug>/dashboard`. Dashboard is the new post-login
landing page (`home` + `auth._default_landing`). Sidebar "Dashboard" entry
sits above "Binders". Each widget item deep-links to `binder.show?card=<id>`,
which the Phase 4 auto-open hook turns into "land in the right binder with
that card's modal already open".

**Deferred**: a recent-activity widget (waits for Phase 8); a dashboard
editor UI (model already supports custom layouts).

---

## Phase 8 — Activity, comments, attachments, notifications · `1c0a0cd`

**Models**: `Activity(card, actor, kind, payload_json, batch_id)`,
`Comment(card, author, body_md, mentions_json, edited_at)`,
`Attachment(card, filename, stored_path, mime, size, uploaded_by)`,
`Notification(user, workspace, kind, card, actor, payload_json, read_at)`.

**Activity** (`services/activity.py`): `record(card, actor, kind, payload)`
is the single entry point. Wired into card create/update (title/desc/status/
assignee/due changes), card link/unlink, attachments, comments, and import
(with a `batch_id`). `humanize()` is the timeline one-liner.

**Comments** (`services/comments.py`): `create_comment` parses `@mentions`
against workspace members (by name, email, email-prefix, or first name)
and emits notifications. Thread participants and the assignee get a
`comment` notification; mentions get a `mention` notification.
`render_mentions` highlights `@tokens` in the rendered HTML.

**Notifications** (`services/notifications.py`): `notify(user, kind, card,
…, dedup_key=…)` skips on dedup hit. `unread_count` ships in the context
processor so every page renders the bell pill. `mark_read` and
`mark_all_read` from `/w/<slug>/notifications/`.

**Attachments**: stored under
`static/uploads/<workspace_id>/<card_id>/<token>_<safe_name>`. 10 MB limit
(already enforced on the Flask app). Per-attachment delete restricted to
uploader or workspace admin.

**Scheduler** (`services/scheduler.py`): `APScheduler.BackgroundScheduler`
in-process, daily cron at 00:05. Walks every open assigned card and emits
`overdue` (due_date < today) or `due_soon` (≤ 2 days). Dedup key is the
calendar date so re-running mid-day produces no duplicates. Guarded by
`WERKZEUG_RUN_MAIN` so the reloader's parent doesn't double up.

**Card modal**: three new stacked sections — Attachments (list + upload +
delete), Comments (timeline + compose textarea + @mention rendering),
Activity timeline.

**Deferred (per plan)**: email delivery (Phase 8b, SMTP-gated); the "status
change on a watched card" trigger (needs a watch model out of MVP scope).

---

## Phase 9 — Search & command palette · `3a68220`

**Index**: SQLite FTS5 virtual table `search_index(title, description,
comments, workspace_id, binder_id, card_id)`. Created at boot; first run
backfills from existing cards. Tokenizer is `porter unicode61`.

**Service**: `services/search.py` is the only writer.
- `index_card` upserts the row joining title + description + concatenated
  comment bodies
- `delete_card` removes by card id
- `search(workspace_id, q, binder_id=, limit=)` returns bm25-ranked
  `SearchHit`s with `snippet()` highlights
- `_build_match` tokenizes with a unicode word regex so `orange-comment`
  splits correctly against porter-tokenized indexed text and every token
  becomes a prefix match

**Hooks wired into**: card create/update/delete, comment create/delete,
import commit loop.

**Search page**: `/w/<slug>/search?q=&binder=` with bm25-ranked results
and `<mark>`-highlighted snippets.

**Command palette**: always-mounted `<dialog id="cmd-palette">` in the
shell. `⌘K` / `Ctrl-K` opens globally; `/palette?q=` returns a partial
(matched binders + top 8 cards) fed in via a debounced 120 ms fetch
loop. Clicking the sidebar Search link also opens the palette.

---

## Phase 10 — Public forms · `bdaf094`

**Model**: `Form(binder, slug, name, intro_md, success_md, fields_json,
default_status, default_assignee, archived_at, created_by)`. Unique on
`(binder, slug)`. `fields_json` is the ordered field selection;
entries are `{kind: title|description|field, field_id?, required_override?}`.

**Service** (`services/forms.py`):
- `expand_fields` turns the selection into render-ready dicts (label,
  required flag, resolved FieldDef)
- `submit_form` validates via the existing `coerce_value` helper, creates
  the card, persists field values, records `created` activity tagged with
  `via_form_id`, indexes the card, notifies the default assignee

**Two blueprints**:
- `forms_public` at `/f/<ws>/<form>`: marked `@public` so the auth
  before-request hook lets it through. GET renders; POST runs honeypot +
  rate limit before validation.
- `forms_admin` at `/w/<ws>/b/<binder>/forms/`: list, new, edit, archive.

**Anti-abuse**:
- Honeypot: visually-hidden `<input name="website">`. Any value pretends
  success (denies bots feedback).
- Per-IP rate limit: 6 submissions per 10 minutes per form, in-memory
  ring buffer keyed by `f"{form_id}:{ip}"`. `X-Forwarded-For` honored.

**Form builder UI**: side-by-side basics column (name, intro/success
Markdown, default status, default assignee) + fields column (each row
toggles inclusion + a "required override" checkbox). New "Forms" icon
sits next to the settings cog in the binder header.

---

## Cross-cutting

**Templates**: `templates_data/workspaces/*.json` (Phase 5) + the form
selection JSON (Phase 10) follow the same shape — content-addressable,
human-readable, validated at load time.

**Auth surface**: every route is either `@public` or guarded by
`load_workspace`-injected `g.workspace` + `g.workspace_role` via the
`@requires(role)` decorator.

**Indexing discipline**: search_index updates are an explicit call at
each write site (no triggers). The only writers are `routes/card.py`,
`services/comments.py`, `services/forms.py`, `services/imports.py`.

**Notification idempotency**: `notify()` still accepts a `dedup_key` for
callers that can fire more than once for the same event, though with the
nightly scan gone every notification now comes from a user action.

**No background jobs**: there is no scheduler. Everything happens in the
request that caused it.

---

## Due date removal

Due date stopped being a basic card attribute. A binder that runs on
deadlines declares a `date` custom field instead; the workspace templates
that used to lean on the built-in (Support, Finance, Operations, Billing)
now ship a real "Due date" field, and their `DAYS({due_date}, TODAY())`
formulas resolve against it because `due_date` is no longer shadowed by a
built-in ref in `services/formulas.py`.

Removed with it, because each existed only to serve the built-in:

- `Card.due_date` and its index (`migrations/004_drop_card_due_date.py`,
  which also scrubs the automations, notifications, dashboard layouts, and
  view configs that referenced it)
- the `due_date_reached` trigger and the `set_due_offset` action
- the Overdue and Due soon dashboard widgets (leaving Status summary +
  Assigned to me)
- the `overdue` / `due_soon` notification kinds
- `services/scheduler.py` and the `apscheduler` dependency — both nightly
  jobs were due-date scans, so the module had nothing left to run
- the new-card Repeat control (daily/weekly/monthly ×N), whose whole job was
  stepping due dates across the generated series
- the `due` view filter and `due_date` sort, the CSV "Due date" column, the
  `due_date` import slot, and the `due =` key in the Markdown view

**Migration guard fix**: `migrations/002` and `003` probed `_column_exists`
unconditionally. peewee-migrate replays already-applied migrations in "fake"
mode with `Database.execute_sql` mocked, so the probe returned a `Mock` and
every subsequent migration run crashed. Both now skip the probe when
`kwargs["fake"]` is set.
