# Binders — Feature Documentation

A tour of everything Binders does. For setup and configuration see
[README.md](README.md); for security details see [SECURITY.md](SECURITY.md).

Binders organizes work as **workspaces → binders → cards**. A *binder* is a
board/project; a *card* is an item within it. On top of that core sit custom
fields, multiple views, automations, forms, search, and an AI assistant.

---

## Contents

- [Public site & sign-in](#public-site--sign-in)
- [Workspaces, members & roles](#workspaces-members--roles)
- [Getting started: templates & the AI builder](#getting-started-templates--the-ai-builder)
- [Account-enabled binders & client access](#account-enabled-binders--client-access)
- [Binders & cards](#binders--cards)
- [Statuses](#statuses)
- [Tags](#tags)
- [Custom fields](#custom-fields)
- [Views & filters](#views--filters)
- [Markdown view](#markdown-view)
- [Dashboard](#dashboard)
- [Client portal home](#client-portal-home)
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
- [Settings & appearance](#settings--appearance)
- [Plans & billing](#plans--billing)
- [Interface & behavior](#interface--behavior)
- [Data model reference](#data-model-reference)

---

## Public site & sign-in

- The logged-out **landing page** (`/`) is a single-page marketing site: a
  prompt-driven hero ("Describe your work. Watch Binders build it."), sections
  on quick capture, the Markdown view, connected records, a feature grid
  (views, custom fields & rollups, the AI builder, dashboards & automations,
  import/export, forms, client portal & onboarding), and a two-plan pricing
  table (see [Plans & billing](#plans--billing)).
- **"View demo"** on the landing page opens the login form with demo
  credentials pre-filled (`demo@example.com`); you still click Log in to enter.
  On a fresh SQLite dev database, logging in self-heals by seeding demo data
  first instead of redirecting to setup.
- **Email + password** sign-in, with a password policy (8+ chars, at least one
  letter and one digit).
- **Google sign-in** ("Continue with Google") appears on the login and setup
  pages when Google OAuth is configured. Accounts are linked by email, so the
  same person can use either method to reach the same account. A Google-only
  account can later set a password from Settings to enable email login too.
- **Forgot password** sends a single-use, 30-minute reset link by email.
- **First run** routes the very first user to `/setup` to create their account
  and first workspace; anyone who's signed in but belongs to no workspace is
  sent to create one the same way. After that, new people join by
  **invitation** (or Google sign-in, if enabled).
- Every self-serve signup (first-run setup or a fresh Google account) is
  logged as a card in Binders' own internal "admin" workspace, tracking new
  signees as Free clients — Binders runs its own customer tracking on Binders.

## Workspaces, members & roles

- Each user can belong to multiple **workspaces**; everything else is scoped to a
  workspace (`/w/<slug>/…`).
- **Members & roles**: `owner`, `admin`, `member`, and `client`.
  - *Client* — scoped access tied to a single card (see
    [Account-enabled binders](#account-enabled-binders--client-access)); can't
    reach workspace-wide surfaces (search, export, member roster, AI, other
    binders' data).
  - *Member* — work with cards (create, edit, comment, attach).
  - *Admin* — also manage workspace structure (binders, statuses, fields, views,
    automations, forms) and members.
  - *Owner* — full control.
- **Invitations**: admins/owners invite people by email; the invite carries the
  role and a one-time registration link. Invites can also be sent as email when
  Postmark is configured. Client invites are instead sent from a specific card
  (see below). Inviting anyone at all is a **Team plan** feature — on Free the
  invite form is replaced by an upgrade nudge (see
  [Plans & billing](#plans--billing)).

## Getting started: templates & the AI builder

When creating a workspace (first-run `/setup`, or `/workspaces/new` for an
existing user who joins with none), the same form offers two ways to start:

- **Describe it** — a free-text box ("Describe what you want to manage").
  Submitting redirects to an animated **building** page (spinning logo,
  rotating status text — "Designing your binders…", "Wiring up rollups and
  formulas…") while the AI assistant designs the workspace from scratch:
  binders, a realistic **status lifecycle** per binder (e.g. a Client binder
  gets Lead → Active → Retained → Churned, not a generic Todo/Done), tags,
  custom fields, relations, rollups, automations, and a few example cards.
  When it finishes you land inside the first binder it built.
- **Pick a template** — prebuilt starters (Agency, Clinic, Consultancy, SaaS,
  School, or a blank starter binder) applied instantly, the same templates the
  AI chat assistant can also apply on request. Templates apply **idempotently**
  — re-running skips binders that already exist.

## Account-enabled binders & client access

A binder can turn any of its cards into a **login** for the person or company
that card represents — useful for a client, patient, or student roster:

- In binder settings, **enable accounts** in one of two modes: *agent* (full
  staff-level access — for employees or consultants) or *client* (scoped
  access — for outside people who should only see their own record). This is a
  **Team plan** feature, as is each card invite it enables (see
  [Plans & billing](#plans--billing)); logins already granted keep working if a
  workspace drops to Free.
- Each card in an accounts-enabled binder gets a **Send invite** action. Once
  accepted, that person signs in as a `client` (or `agent`) workspace member
  tied back to the card they were invited from.
- A **client** sees only their own card plus cards directly linked to it (one
  relation hop — e.g. their invoices or projects), never anything beyond that,
  and never other clients' records. They share the normal workspace UI but
  with staff-only controls (the view-kind switcher, view configuration,
  member management, search, export, AI chat, other binders) hidden.
- Signing in lands a client on the [portal home](#client-portal-home) rather
  than the staff dashboard.

## Binders & cards

- A **binder** is a container of cards (a board/project). Admins create, rename,
  reorder (drag-and-drop), and archive binders — all from the sidebar, which is
  also where binders are created and managed (there's no separate binders list
  page).
- A **card** has a title, a Markdown **description**, an optional **assignee**
  (a workspace member), a **status**, and any custom field values. Deadlines
  are not built in: a binder that needs one declares a **date** custom field
  (the workspace templates ship a "Due date" field where it makes sense).
- Clicking a card in a binder opens its editor **instantly**, as a modal: every
  visible card's editor is rendered with the view, so there's no round trip.
  The editor **auto-saves** each field change; the description uses a rich
  `contenteditable` editor. Creating a *new* card uses its own quick modal
  (shortcut: press **c** anywhere in a binder).
- Each card also has its own **URL** (`/w/<ws>/b/<binder>/c/<card>`), which
  renders the same editor as a full page. That's what deep links from
  notifications, email, search, and cross-binder relation chips point at.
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
filters/sort/grouping. A segmented icon group in the toolbar switches the kind
(a compact dropdown on mobile):

- **List** *(default)* — dense, groupable listing; grouped by **tag** by default.
- **Board** — kanban columns grouped by status (or another field).
- **Table** — rows with inline editing and selectable visible columns.
- **Markdown** — the whole binder as one editable Markdown document
  (see below).

[Client](#account-enabled-binders--client-access) accounts don't see the
kind switcher or view configuration — they get the binder's default view.

The view's configuration covers:

- **Grouping** — by tag, status, assignee, or a custom field.
- **Sorting** — by title, created/updated time, or position; asc/desc.
- **Filters** — tag, status, assignee (including a "me" alias), select &
  multi-select field values, and relation links.

The binder's **tags** appear in the toolbar as filter chips (replacing the old
list of saved views). URL query parameters can override the saved filters for an
ad-hoc look (e.g. `?tag=` or `?status=` without saving).

## Markdown view

The Markdown view renders a binder as a single document and edits back to the
cards. The grammar: `# heading` → **tag**, `## heading` → **card title**, the
body under a card → its **description** (full Markdown), and `key = value` lines
→ **fields** (`assignee` or any custom field by name).

**Status** is left out of the document: it's a system field, set from the board
or the card detail. A `status = …` line you type yourself is still applied, and
any field omitted from the document is left untouched (never cleared).

Saving is a **full sync**: cards are matched by title; a new `##` block creates a
card, a dropped block archives one, and card order follows the document. Editing
is beside a live, formatted preview. Saving reports what changed
(created / updated / archived).

## Dashboard

A per-user, per-workspace dashboard of widgets:

- **Status summary** — card counts by status category, per binder.
- **Assigned to me** — your open cards.
- **Recent** — cards you opened most recently.
- **Pinned** — cards you pinned from the card header.

The widget layout is stored per user, so each member gets their own dashboard.
Recent and Pinned are private to you: pinning a card changes nobody else's
dashboard.

The dashboard also has a **quick capture** box: type or paste a free-text
note and the AI reads the workspace's binders (their statuses, tags, and
fields) to file it as a new card in the best-fitting binder — inferring
title, status, tag, and field values, and falling back to a "Notes" binder
if nothing fits.

## Client portal home

[Client](#account-enabled-binders--client-access) accounts don't get the staff
dashboard — they land on a **portal home** built for the questions a client
actually signs in with. It's a fixed layout with nothing to configure,
composed entirely from their own card and the cards one relation hop away:

- **Hi *name* — here's where everything stands**, with a link to their own
  record.
- **Needs your attention** — cards assigned to them, so the chasing happens in
  the portal instead of your inbox.
- **Where things stand** — their related cards grouped by binder, each with its
  current status.
- **Recent updates** — status changes, messages and files on their cards, newest
  first, with their own actions left out.
- **Your files** — every attachment shared with them, across all their cards, in
  one place.
- **Recent** and **Pinned** — the same private per-user signals staff get; the
  card header's pin button works for clients too.

Sections with nothing in them are omitted rather than shown empty. Every query
is filtered through the same one-hop visibility rule as the rest of the app, so
the portal can never surface another client's records.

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
- **linked** — one of your cards was linked from another.

An unread badge is shown in the UI; opening a notification marks it read and
jumps to the card. Every notification is raised by something a person did —
there are no scheduled or time-based notifications.

## Automations

Per-binder rules with **trigger → (optional) condition → actions**:

- **Triggers** — `card_created`, `status_changed` (optionally to a specific
  status), or `field_changed` (for a specific field). Every trigger fires off a
  card edit; there is no time-based trigger.
- **Condition** — an optional formula expression (same engine as formula fields)
  that must be true for the actions to run.
- **Actions** (one or more) — set status, set a field value, notify the
  assignee, or send an email.
- A recursion guard prevents automations from triggering each other in a loop,
  and each automation tracks its last-fired time and run count.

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
  assignee, description, and every custom field — with relations
  rendered as linked-card titles and formula/rollup values computed.

## Search & command palette

- A **⌘K command palette** searches binders (by name) and cards across the
  workspace; pressing Enter jumps straight to the top result.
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
- **Date-aware** — today's date is part of its context, so it resolves
  relative phrases ("next Monday", "in 3 days") to real dates. Ask it "what's
  due next week?" or tell it "remind me to follow up with Acme on Friday" and
  it creates (or reuses) a Reminders binder, a due-dated card, and a one-time
  automation that notifies you when the date hits — no manual setup.
- **Confirmation** — destructive actions (e.g. archiving a binder) are held as
  *pending* and rendered with Apply / Cancel buttons; nothing happens until you
  confirm.
- **Threads & citations** — conversations are saved as threads; assistant
  messages cite the cards used as context, and a rolling window of recent
  messages is kept for continuity.

## Settings & appearance

- **Settings** (`/w/<slug>/settings`) lets a user switch the **theme**
  (dark/light) and change/set their **password**. Google-only accounts see a
  "Set a password" form (no current password required); password accounts see a
  "Change password" form that requires the current one.
- The theme preference is stored per-device in `localStorage` and applied to the
  page before first paint (no flash).
- Admins and owners also see a **Plan & billing** row pointing at the
  workspace's billing page (below).

## Plans & billing

- Two plans, priced per workspace: **Personal** (free, one person) and **Team**
  (**$20/month flat**, any number of staff members — client portal logins are
  free and never count as seats). The landing page's pricing table reads its
  headline price from the same constant Stripe charges, so the two can't drift.
- **Billing** (`/w/<slug>/billing`, admins and owners only) shows the current
  plan, its renewal date, and one button: *Upgrade to Team* or *Manage billing*.
- Upgrading opens a **Stripe Checkout** session in subscription mode; Binders
  never sees card details. Returning from a completed checkout syncs the plan
  immediately, so it's already Team when the page renders.
- Everything after that first payment — renewals, failed payments, card
  changes, cancellation, invoices — is Stripe's **Customer Portal** plus a
  **webhook** (`POST /billing/webhook`). Cancelling keeps Team features until
  the end of the paid period; a `past_due` subscription keeps access while
  Stripe retries the card.
- Stripe is the source of truth: every sync re-reads the subscription from the
  API rather than trusting an event payload, which makes out-of-order webhook
  delivery harmless. The local `Subscription` row is only ever a mirror.
- Configuration lives in the environment (`STRIPE_SECRET_KEY`,
  `STRIPE_PUBLIC_KEY`, `STRIPE_WEBHOOK_SECRET`, optionally `STRIPE_PRICE_ID` —
  see `.env.example`). With no keys set, the Billing page says so and the rest
  of the app is unaffected. In test mode the $20/month price is created in the
  sandbox on first checkout; live mode requires an explicit price.
- **What Free doesn't include is other people.** Everything about the workspace
  itself — unlimited binders, cards, fields, views, formulas, rollups,
  automations, AI, imports, exports, forms, dashboards, search — is
  unrestricted on Free. Team buys **staff seats** and **client/agent logins**:
  - inviting a workspace member (and re-sending such an invite),
  - accepting any workspace invite,
  - switching a binder into an identity source (agent/client accounts),
  - sending a card's account invite.
- The gates sit where a seat or login is **created**, never where one is used.
  A workspace that lands on Free keeps every member and client login it already
  has — they keep signing in, and client portals stay up — it just can't add
  another. Switching accounts *off* is always allowed, so a lapsed workspace is
  never stuck with a setting it can't undo. Pending invites from a Team period
  show as *Paused* and are refused at the registration link until the plan has
  room again.
- Each gate is one call — `services.billing.gate(workspace, feature)` returns
  the sentence to show, or `None` when it's allowed — and the same sentence is
  rendered inline by `_partials/upgrade_nudge.html` where the form would be
  (with an Upgrade button for admins). `billing.is_team(workspace)` is in the
  shell's template context as `is_team`.

## Interface & behavior

- **Turbo Drive** gives SPA-like navigation without a full page reload.
- **`oat.js`** wires UI behavior through data attributes; small inline scripts
  handle specifics (auto-save, drag-drop, theme, command palette).
- **Drag-and-drop** reorders binders, statuses, fields, and moves cards between
  board columns (recording activity and firing automations).
- **Card auto-save** posts each field change over `fetch` and keeps the editor
  open.
- **Mobile layout** collapses the sidebar/header into a single topbar (binder
  name, a New Card FAB, a compact view-kind dropdown in place of the desktop
  segmented switcher).
- Themed **404/403/500** error pages; the 500 page stays up even if the
  triggering error left the database session in a broken transaction.
- Installable as a **PWA** (manifest + icons).

---

## Data model reference

The Peewee models in `models.py`:

| Model | Purpose |
| --- | --- |
| `User` | Account: email, name, password hash (empty for Google-only) |
| `Workspace` | Top-level tenant; slug, name, owner, locale/currency |
| `WorkspaceMember` | User ↔ workspace membership with a role (owner/admin/member/client), optionally tied to a card |
| `Binder` | A board/project within a workspace; `accounts_enabled` (off/agent/client) |
| `Status` | A binder's status column (name, color, category, order) |
| `Tag` | A binder's grouping tag (name, color, order); a card has at most one |
| `Card` | An item: title, description, status, tag, assignee |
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
| `Invite` | A pending workspace invitation token, optionally tied to a card (client/agent invites) |
| `PasswordReset` | A single-use, expiring password-reset token |
| `ChatThread` | An AI chat conversation |
| `ChatMessage` | A message within a chat thread (with citations/pending action) |
| `Automation` | A per-binder trigger → condition → actions rule |
| `Subscription` | A workspace's plan (free/team) mirrored from Stripe: customer/subscription ids, status, period end |
