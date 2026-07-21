# Binders — Feature Documentation

A tour of everything Binders does. For setup and configuration see
[README.md](README.md); for security details see [SECURITY.md](SECURITY.md).

Binders organizes work as **workspaces → binders → cards**. A *binder* is a
board/project; a *card* is an item within it. On top of that core sit custom
fields, multiple views, automations, forms, search, and an AI assistant.

---

## Contents

- [Accounts & sign-in](#accounts--sign-in)
- [Workspaces, members & roles](#workspaces-members--roles)
- [Binders & cards](#binders--cards)
- [Statuses](#statuses)
- [Tags](#tags)
- [Custom fields](#custom-fields)
- [Views & filters](#views--filters)
- [Markdown view](#markdown-view)
- [Dashboard](#dashboard)
- [Relations between binders](#relations-between-binders)
- [Comments & @mentions](#comments--mentions)
- [Attachments](#attachments)
- [Activity log](#activity-log)
- [Notifications](#notifications)
- [Automations](#automations)
- [Recurring cards](#recurring-cards)
- [Public forms](#public-forms)
- [Import & export](#import--export)
- [Search & command palette](#search--command-palette)
- [AI chat assistant](#ai-chat-assistant)
- [Workspace templates](#workspace-templates)
- [Settings & appearance](#settings--appearance)
- [Interface & behavior](#interface--behavior)
- [Data model reference](#data-model-reference)

---

## Accounts & sign-in

- **Email + password** sign-in, with a password policy (8+ chars, at least one
  letter and one digit).
- **Google sign-in** ("Continue with Google") appears on the login and setup
  pages when Google OAuth is configured. Accounts are linked by email, so the
  same person can use either method to reach the same account. A Google-only
  account can later set a password from Settings to enable email login too.
- **Forgot password** sends a single-use, 30-minute reset link by email.
- **First run** routes the very first user to `/setup` to create their account
  and first workspace. After that, new people join by **invitation** (or Google
  sign-in, if enabled).

## Workspaces, members & roles

- Each user can belong to multiple **workspaces**; everything else is scoped to a
  workspace (`/w/<slug>/…`).
- **Members & roles**: `owner`, `admin`, and `member`.
  - *Member* — work with cards (create, edit, comment, attach).
  - *Admin* — also manage workspace structure (binders, statuses, fields, views,
    automations, forms) and members.
  - *Owner* — full control.
- **Invitations**: admins/owners invite people by email; the invite carries the
  role and a one-time registration link. Invites can also be sent as email when
  Postmark is configured.

## Binders & cards

- A **binder** is a container of cards (a board/project). Admins create, rename,
  reorder (drag-and-drop), and archive binders.
- A **card** has a title, a Markdown **description**, an optional **assignee**
  (a workspace member), an optional **due date**, a **status**, and any custom
  field values.
- Cards are edited in a modal that **auto-saves** each field change; the
  description uses a rich `contenteditable` editor.
- Cards can be deleted, and they accumulate an [activity log](#activity-log),
  [comments](#comments--mentions), and [attachments](#attachments).

## Statuses

- Every binder has its own ordered set of **statuses**, each with a **category**
  (`open`, `in_progress`, `done`, `archived`) and a color (gray, blue, green,
  orange, red, purple, or pink).
- Admins create, rename, recolor, reorder, and delete statuses. The default set
  is Todo / In Progress / Done.
- Categories drive dashboard summaries and "open vs done" logic.

## Custom fields

Admins define custom fields per binder. Supported types (`services/fields.py`):

| Type | Description |
| --- | --- |
| `text` | Single-line text |
| `textarea` | Multi-line text |
| `number` | Numeric, with optional min/max |
| `date` | Calendar date |
| `checkbox` | Boolean |
| `select` | Single choice from color-coded options |
| `multi_select` | Multiple choices (stored as a JSON array) |
| `relation` | Link to cards in **another** binder (forward-only) |
| `formula` | Computed, Excel-like expression over the card's fields |
| `rollup` | Aggregate (count/sum/avg/min/max) over related cards |

- **Formulas** and **rollups** are computed at render/export time and never
  stored. **Relation** fields enable rollups by linking cards across binders.
- Computed and relation fields can't be set directly by imports or automations.

## Tags

- Alongside statuses, every binder has an ordered set of **tags** (name + color),
  managed in binder settings just like statuses. A card carries **at most one
  tag** (`Card.tag`).
- A **status** is where a card sits in its workflow; a **tag** is a cross-cutting
  theme/area/phase you group and filter by. The default List view groups by tag.
- Tags are created in settings, by editing the Markdown view (`# heading`), or by
  the AI (which is prompted to use them creatively when generating content).

## Views & filters

Each binder has **one main view** that remembers the display **kind** and its
filters/sort/grouping. Switch the kind from the toolbar:

- **List** *(default)* — dense, groupable listing; grouped by **tag** by default.
- **Board** — kanban columns grouped by status (or another field).
- **Table** — rows with inline editing and selectable visible columns.
- **Markdown** — the whole binder as one editable Markdown document
  (see below).

The view's configuration covers:

- **Grouping** — by tag, status, assignee, or a custom field.
- **Sorting** — by title, due date, created/updated time, or position; asc/desc.
- **Filters** — tag, status, assignee (including a "me" alias), due date
  (overdue / today / this week / none / any), select & multi-select field
  values, and relation links.

The binder's **tags** appear in the toolbar as filter chips (replacing the old
list of saved views). URL query parameters can override the saved filters for an
ad-hoc look (e.g. `?tag=` or `?status=` without saving).

## Markdown view

The Markdown view renders a binder as a single document and edits back to the
cards. The grammar: `# heading` → **tag**, `## heading` → **card title**, the
body under a card → its **description** (full Markdown), and `key = value` lines
→ **fields** (`status`, `assignee`, `due`, or any custom field by name).

Saving is a **full sync**: cards are matched by title; a new `##` block creates a
card, a dropped block archives one, and card order follows the document. Editing
is beside a live, formatted preview. Saving reports what changed
(created / updated / archived).

## Dashboard

A per-user, per-workspace dashboard of widgets:

- **Status summary** — card counts by status category, per binder.
- **Assigned to me** — your open cards.
- **Overdue** — cards past their due date.
- **Upcoming** — cards due within the next 7 days.

The widget layout is stored per user, so each member gets their own dashboard.

## Relations between binders

- A **relation field** links a card to cards in a different binder
  (forward-only: card A → field → card B).
- In the card editor, related cards appear as **chips** with an add/remove
  picker; linking and unlinking happen in place (without a full reload).
- Relations power **rollup** fields and show up as "incoming links" on the
  target cards. Linking/unlinking is recorded in the activity log.

## Comments & @mentions

- Cards have a threaded **comment** stream rendered from Markdown.
- **@mention** a workspace member to notify them.
- A comment's author (or an admin/owner) can delete it.

## Attachments

- Upload files to a card (10 MB max per request).
- Active/markup file types (`.js`, `.html`, `.svg`, `.css`, `.xml`, …) are
  blocked; stored files get randomized names and are served only through an
  authenticated, workspace-scoped download route.
- The uploader (or an admin/owner) can delete an attachment.

## Activity log

Every meaningful change to a card is recorded — created, title changed,
description changed, status changed, assigned, due-date changed, linked/unlinked,
attached, commented — with the actor and timestamp. The card editor shows recent
activity inline.

## Notifications

In-app notification center, per user per workspace, covering:

- **mention** — you were @mentioned in a comment,
- **assignment** — a card was assigned to you,
- **comment** — activity on a card you're involved with,
- **overdue** / **due_soon** — due-date reminders (generated nightly),
- **linked** — one of your cards was linked from another.

An unread badge is shown in the UI; opening a notification marks it read and
jumps to the card. A nightly background job (00:05) scans open, assigned cards
and emits overdue / due-soon notifications, de-duplicated per day.

## Automations

Per-binder rules with **trigger → (optional) condition → actions**:

- **Triggers** — `card_created`, `status_changed` (optionally to a specific
  status), or `field_changed` (for a specific field).
- **Condition** — an optional formula expression (same engine as formula fields)
  that must be true for the actions to run.
- **Actions** (one or more) — set status, set a field value, set the due date to
  *today + N days*, notify the assignee, or send an email.
- A recursion guard prevents automations from triggering each other in a loop,
  and each automation tracks its last-fired time and run count.

## Recurring cards

When creating a card you can set a **repeat** frequency (daily / weekly /
monthly / yearly) and a count (up to 60). Binders creates the series with
stepped due dates and numbered titles (e.g. "Standup 1/5"), grouped together for
activity tracking.

## Public forms

- Build **public intake forms** per binder: choose whether to collect a
  title/description, which custom fields to expose, and defaults (status,
  assignee). Forms have Markdown intro and success messages.
- Forms are reachable without logging in at `/f/<workspace>/<binder>/<form>`. A
  submission creates a card in the target binder with the provided values.
- Spam protection: per-IP rate limiting (6 / 10 min) and a hidden honeypot
  field.

## Import & export

- **Import** (CSV/Excel) is a guided wizard: upload → the app infers column
  types → map columns to existing or new fields (creating fields on demand, and
  optionally a new binder) → preview → commit.
- **Export** produces a CSV of a binder's cards including ID, title, status,
  assignee, due date, description, and every custom field — with relations
  rendered as linked-card titles and formula/rollup values computed.

## Search & command palette

- A **⌘K command palette** searches binders (by name) and cards across the
  workspace.
- Card search is powered by **SQLite FTS5** (porter stemming, unicode
  tokenization) over card titles, descriptions, and comments, returning matching
  snippets.

## AI chat assistant

A per-user, per-workspace chat assistant that understands and can change your
workspace:

- **Backends** — OpenAI (when `OPENAI_API_KEY` is set; default `gpt-4o-mini`) or
  a local **Ollama** model (default `gemma4`). Both run the same tool-calling
  agent loop.
- **Retrieval (RAG)** — each turn is enriched with FTS5 search hits and a "map"
  of the workspace (binders with their status/field counts) to ground answers
  and reduce hallucination.
- **Reads** — workspace structure, card details, member list, and search.
- **Writes** — create/edit binders, statuses, fields, relations, automations,
  forms, and cards. Write tools respect the same role permissions as the UI.
- **Confirmation** — destructive actions (e.g. archiving a binder) are held as
  *pending* and rendered with Apply / Cancel buttons; nothing happens until you
  confirm.
- **Threads & citations** — conversations are saved as threads; assistant
  messages cite the cards used as context, and a rolling window of recent
  messages is kept for continuity.

## Workspace templates

When creating a workspace (or via the AI), you can apply a **template** that
bootstraps a set of binders, statuses, fields, and automations. Templates are
applied idempotently — re-running skips binders that already exist.

## Settings & appearance

- **Settings** (`/w/<slug>/settings`) lets a user switch the **theme**
  (dark/light) and change/set their **password**. Google-only accounts see a
  "Set a password" form (no current password required); password accounts see a
  "Change password" form that requires the current one.
- The theme preference is stored per-device in `localStorage` and applied to the
  page before first paint (no flash).

## Interface & behavior

- **Turbo Drive** gives SPA-like navigation without a full page reload.
- **`oat.js`** wires UI behavior through data attributes; small inline scripts
  handle specifics (auto-save, drag-drop, theme, command palette).
- **Drag-and-drop** reorders binders, statuses, fields, and moves cards between
  board columns (recording activity and firing automations).
- **Card auto-save** posts each field change over `fetch` and keeps the editor
  open.
- Installable as a **PWA** (manifest + icons).

---

## Data model reference

The Peewee models in `models.py`:

| Model | Purpose |
| --- | --- |
| `User` | Account: email, name, password hash (empty for Google-only) |
| `Workspace` | Top-level tenant; slug, name, owner, locale/currency |
| `WorkspaceMember` | User ↔ workspace membership with a role |
| `Binder` | A board/project within a workspace |
| `Status` | A binder's status column (name, color, category, order) |
| `Tag` | A binder's grouping tag (name, color, order); a card has at most one |
| `Card` | An item: title, description, status, tag, assignee, due date |
| `FieldDef` | A custom field definition (type + config) on a binder |
| `FieldValue` | A card's value for a custom field |
| `CardLink` | A relation link between two cards via a relation field |
| `Activity` | An audit entry for a card change |
| `Comment` | A card comment (Markdown) with @mentions |
| `Attachment` | An uploaded file on a card |
| `Notification` | A per-user in-app notification |
| `Dashboard` | A user's per-workspace dashboard widget layout |
| `View` | A saved board/table/list view with filters/sort/grouping |
| `Form` | A public intake form definition |
| `Invite` | A pending workspace invitation token |
| `PasswordReset` | A single-use, expiring password-reset token |
| `ChatThread` | An AI chat conversation |
| `ChatMessage` | A message within a chat thread (with citations/pending action) |
| `Automation` | A per-binder trigger → condition → actions rule |
