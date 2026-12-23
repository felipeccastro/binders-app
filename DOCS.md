# Binders — reference

Everything the application does, in the order you need it. `README.md` is the
tour; this is the manual.

Binders is a Sinatra application: server-rendered ERB, ActiveRecord on SQLite or
Postgres, one stylesheet and one script, no build step. It is small on purpose — about
7,600 lines of application and 1,100 of tests — so the whole thing can be read.

- [1. Running it](#1-running-it)
- [2. Architecture](#2-architecture)
- [3. The domain](#3-the-domain)
- [4. Permissions and visibility](#4-permissions-and-visibility)
- [5. Presentations](#5-presentations)
- [6. Queries and search](#6-queries-and-search)
- [7. Actions](#7-actions)
- [8. The command bar](#8-the-command-bar)
- [9. AI](#9-ai)
- [10. Charts](#10-charts)
- [11. Import and export](#11-import-and-export)
- [12. The public surface](#12-the-public-surface)
- [13. Email](#13-email)
- [14. Attention: assignments and mentions](#14-attention-assignments-and-mentions)
- [15. HTTP routes](#15-http-routes)
- [16. The front end](#16-the-front-end)
- [17. Extending it](#17-extending-it)
- [18. Tests](#18-tests)
- [19. Operations](#19-operations)
- [20. Not implemented](#20-not-implemented)

---

## 1. Running it

```sh
sudo apt install ruby ruby-sinatra ruby-rackup ruby-webrick ruby-erubi \
  ruby-activerecord ruby-sqlite3 ruby-pg ruby-bcrypt ruby-rack-test ruby-minitest

bin/seed --reset    # a demo workspace: 3 binders, 55 records (19 of them on lists), 27 links
bin/server          # http://localhost:4567
```

There is no Bundler install step and no `node_modules`. The Gemfile exists to
name versions; the system packages above are enough.

| Command | What it does |
|---|---|
| `bin/server` | Starts WEBrick on `PORT` (4567). Watches `app.rb`, `lib/` and `.env` and restarts on save; templates and assets reload on their own. A file that fails to load leaves it waiting for the fix. `RELOAD=0` or `RACK_ENV=production` runs a single process. |
| `bin/seed [--reset]` | Fills a demo workspace. `--reset` drops every table first. Refuses to run twice without `--reset`. |
| `bin/console` | IRB with the whole domain loaded: `as "demo@example.com"`, `visible(Record)`, `run :create_record, title: "Acme", binder_id: 1`. |
| `ruby -Itest test/journeys_test.rb` | The journey suite (§18). |

### Seeded accounts

Every seeded account uses the password `password123`.

| Account | Role | Sees |
|---|---|---|
| `demo@example.com` | Admin | everything, and can change the shape of the workspace |
| `admin@example.com` | Admin | the same |
| `ana@example.com`, `riley@example.com` | Team | every binder and record, but not the team or binder settings |
| `kai@example.com` | Team | the same, with one record freshly assigned |
| `client@example.com` | Guest | Harbor Coffee Co. and the support records linked to it |

### Environment

| Variable | Default | |
|---|---|---|
| `DATABASE_URL` | `sqlite://data/binders.db` | `postgres://user:pass@host/db` switches to Postgres. SQLite runs in WAL mode. `sqlite://path` is accepted and rewritten to the `sqlite3:` form ActiveRecord wants. |
| `PORT` | `4567` | |
| `RACK_ENV` | — | `production` disables the reloader and sets a secure session cookie; `test` keeps mail in memory and re-raises errors. |
| `SESSION_SECRET` | generated into `data/.session_secret` | Set this in production. Also signs AI custom forms and public form tokens. |
| `UPLOADS_DIR` | `data/uploads` | Attachment storage. Mail goes to a sibling `mail/` directory. |
| `SMTP_URL` | unset | `smtp://user:pass@host:587` sends for real (STARTTLS when offered). Without it, mail is written to `data/mail/` and listed at `/dev/mail`. |
| `MAIL_FROM` | `Binders <no-reply@HOST>` | |
| `APP_URL` | `http://localhost:4567` | Base URL for links in emails, public pages and form addresses. |
| `OPENAI_API_KEY` | unset | Turns on free-form omnibar requests and the AI half of the message filter. Read from `.env` (gitignored) or the environment. |
| `OPENAI_MODEL` / `BINDERS_AI_MODEL` | `gpt-5.6-luna` | `BINDERS_AI_MODEL` wins, so a shared `OPENAI_MODEL` can stay as it is. |
| `OPENAI_BASE_URL` | `https://api.openai.com/v1` | Any endpoint speaking the Responses API. |
| `BINDERS_AI_EFFORT` | `low` | Reasoning effort; empty leaves it to the model. |
| `SQL_LOG` | unset | Logs every query to stdout. |

`.env` in the project root is loaded by `lib/binders.rb` without a gem. Anything
already in the real environment wins.

---

## 2. Architecture

```
app.rb                     routes: thin, fragment-aware
lib/binders.rb             boot: .env, gems, then the domain
lib/binders/database.rb    one URL → SQLite or Postgres; the whole schema, idempotent
lib/binders/fields.rb      `field` declarations: forms, CSV columns, AI schemas, params
lib/binders/models.rb      Binder, Record, Template, Mention and the rest
lib/binders/actions.rb     the verbs: one registry for forms, omnibar, AI and console
lib/binders/search.rb      FTS5 / tsvector behind one interface
lib/binders/markdown.rb    a small, safe renderer
lib/binders/charts.rb      distributions: donut geometry and palette slots
lib/binders/commands.rb    plain-language omnibar commands (no AI needed)
lib/binders/ai.rb          OpenAI tool loop: read tools, rendered blocks, signed forms
lib/binders/mcp.rb         the MCP server: the same reach, for somebody else's tools
lib/binders/message_filter.rb  outbound holds, inbound triage
lib/binders/mailer.rb      SMTP or a local outbox, no gems
lib/binders/csv_io.rb      CSV/JSON/Markdown export, CSV import
lib/binders/extract.rb     spreadsheets, PDFs and documents, read with nothing but stdlib
lib/binders/forms.rb       public intake: what a stranger may send
lib/binders/mentions.rb    who was named, who hears, what keeps glowing
lib/binders/demo.rb        the example binders a new workspace starts with
lib/binders/templates.rb   the landing page's examples, previewed in memory
LICENSE.md                 source-available: free to run for yourself, paid to run a business on
views/                     ERB, escape-by-default (`<%= %>` escapes, `<%== %>` is raw)
public/lib.css, lib.js     the application
public/landing.css, landing.js  the logged-out front door only
test/journeys_test.rb      58 end-to-end journeys
```

### A request

1. `before` resets `Current` and sets `Current.membership` from the session.
2. The route finds its subject through a `visible_to(membership)` scope — never
   by bare id.
3. It calls an action from the registry, or (for the few public routes) a module
   function that does its own whitelisting.
4. It renders ERB. Fragment requests (`X-Requested-With`, `X-Fragment`) get a
   partial instead of a full page, which is how dialogs and the omnibar work.
5. `after` clears the ActiveRecord connection.

`Current` is an `ActiveSupport::CurrentAttributes` holding the membership, which
is how models reach the acting user for history and notifications without the
routes passing it down.

### Layouts

| Layout | Used by |
|---|---|
| `layout.erb` | the application (topbar, binder nav, omnibar) |
| `layout_bare.erb` | sign in, sign up, invite |
| `layout_landing.erb` | the logged-out landing page |
| `layout_public.erb` | published pages, public forms, template previews — no session, no omnibar |

---

## 3. The domain

Two business nouns. A **binder** is a named collection; a **record** is one thing
the business keeps track of. Everything else hangs off those.

### Orgs, users, memberships

A **user** is a login. An **org** is a workspace. A **membership** joins them
with a role, and is the object every permission question is asked of. One user
can belong to several orgs and switches between them in `/settings`.

| Role | Can |
|---|---|
| `admin` | everything: binder settings, the team, publishing, deleting |
| `member` | every binder and record; create, edit, assign, comment, link, email |
| `guest` | one record and what is linked to it (§4) |

Deactivating someone (`deactivated_at`) turns off sign-in, takes their records
off their plate and removes them from assignment pickers. Reactivating restores
it. Membership also carries `preferences`, a small JSON blob holding the filters
you last used per binder and the last binder you opened.

### Binder

| Field | Type | Notes |
|---|---|---|
| `name` | string | required |
| `kind` | select | `general`, `people`, `work`, `docs`. Only the accent colour the binder is drawn in, inherited by its records. Nobody is asked for one; see below. |
| `tag_options` | tags | this binder's own tag vocabulary |
| `statuses` | tags | the workflow, in order. Blank means no workflow. |
| `child_unit` | string | what one record on a record's list is called — an employee, a task. Blank means "record" (§Nesting) |
| `child_statuses` | tags | the workflow for records on a list, in order. Blank means they carry no status |
| `child_tag_options` | tags | the tag vocabulary for records on a list. Blank means they carry no tags |
| `view` | select | the default presentation |
| `visibility` | select | `team` or `shared` (shared binders can hold guests) |
| `description` | markdown | |

Not form fields, set by their own verbs: `published_at` (§12), `form_at` (§12),
`position` (manual order), `slug`.

A new binder is a name and what it is for, and nothing else is asked: it opens
as a plain list, with no tags and no workflow, and those are added on its
settings page once the work has shown what it needs. Clearing any of it later
sticks.

**Nobody picks a type.** All `kind` does is decide the colour a binder is drawn
in — its nav link, its rows, its records' pages — so being asked was a question
with no useful answer. A new binder takes the next colour along
(`KINDS[binders in the org % 4]`), which keeps them apart on the dashboard
without anyone choosing — so there is one colour per kind, `general` included:
it used to fall back to the accent, which is the violet `work` already uses, and
two of the four came out the same.

The AI and the example workspace still name a kind, because they know what they
are making, and a kind that was asked for stands. The writer is what remembers
being asked: `kind_changed?` can't tell a deliberate "general" from the column's
own default, which is also "general", so a binder asking for the first colour
used to get quietly dealt whichever one the rotation was up to.

### There are no capabilities

A binder used to carry a list of features switched on for it — assignment,
checklists, comments, attachments, scheduling, an email address — and a record
showed only the sections its binder had enabled. That is gone. **Every record
can do everything:** it can be assigned, given a due date, broken into steps,
made the heading over a list of other records, discussed, and have files dropped
on its description.

The question "does this binder do checklists?" was one more thing to settle
before anybody could use the binder, and the answer turned out to be yes the
first time the work needed one. What a record hasn't *got* still takes up no
room — a record nobody has broken down shows no checklist, a record with no
files shows an empty clip — which is the behaviour the switches were really
standing in for.

A binder's own vocabulary is what remains: its tags, and its workflow. The one
thing a binder still takes away is a status, because a binder with no workflow
has no statuses to pick from.

### Record

| Field | Type | Notes |
|---|---|---|
| `title` | string | required |
| `status` | select | from the binder's workflow — or, on a record's list, from the binder's list workflow; the first status if blank; dropped if there isn't one |
| `priority` | select | `low`, `normal`, `high`, `urgent` |
| `assignee_id` | ref → User | only with `assignment` |
| `tags` | tags | held to whichever vocabulary applies: the binder's own, or the one it set up for lists |
| `due_on` | date | only with `scheduling` |
| `email` | email | the person the record is about — who an invite or a reply goes to. A public form writes one; so does anyone with the record open |
| `slug` | string | worked out from the title and never asked for on a form; unique **per binder**, which is why a record is addressed as `/b/:binder/r/:record` — and under its ancestry when it is nested (§Nesting) |
| `body` | markdown | the description. Also where relationships live (below) |

Also: `source` (provenance — `public form`, or an import's filename),
`position`, `parent_id` (the record this one is nested under — below),
`assigned_at` / `assignee_seen_at` / `assignment_note`, `published_at`,
timestamps.

`Record.fields_for(binder, nested:)` is the authoritative field list: it fills
`status` and `tags` from whichever vocabulary applies — the binder's own, or the
one it set up for records on a list — and drops a field that vocabulary hasn't
got. Forms, CSV columns, AI schemas and the public form all come from it.

**Open or finished** can't be a fixed list when statuses are a binder's own
words, so these words mean finished wherever a workflow uses them: `done`,
`closed`, `resolved`, `complete`, `completed`, `shipped`, `delivered`, `won`,
`lost`, `cancelled`, `archived`, `churned`. `Record.unresolved` is everything
else, and `open?` asks the same question of one record.

### Template (tag templates)

One Markdown body per `(binder, tag)`: the shape a record with that tag starts
from. `Template.body_for(binder, tags)` returns the first tagged template, tags
in the order the person wrote them. `Record#apply_tag_template` is a
`before_validation on: :create`, so it fires for the form, the omnibar, a CSV
import, the AI and the console alike — and a record that brought its own
description keeps it. Admins write them at `/b/:binder/templates`.

### Relationships

**A relation is a link in a description.** Paste another record's address into
the prose — `Raised by /b/clients/r/harbor-coffee-co` — and the two records are
related from then on; take the address back out and they aren't. There is no
relationship picker to fill in and no list of related records to maintain: the
sentence that explains the relation *is* the relation. On the page the link
reads as the other record's own name (`record_names` in app.rb swaps it in) and
is set as a chip, so it can sit mid-paragraph.

`record_links` is the index of what the descriptions say. It holds one row per
pair, smaller id first, so linking A to B *is* the fact that B is linked to A.
`Record#sync_body_links` keeps it in step on every save, comparing the
description before and after: what the edit added is linked, what it removed is
unlinked — unless the other side's description still names this record, because
either description is enough to hold the pair. Only what *this* edit changed is
acted on, so a relation made another way (a guest's record linked to the one
they act for) is left alone.

`Binders::Markdown::RECORD_LINK` is the one pattern that recognises an address,
in every shape people paste: the path the app writes, the whole URL out of the
address bar, and the short `/r/:slug` form records had before they were
addressed through their binder. Links cross binders freely; a record can't link
to itself or across organizations.

### Nesting

**A record can be a heading over other records** — a project over its tasks, a
release over its tickets, a client over the jobs done for them. The nesting is
one pointer, `records.parent_id`: a child knows its parent, and a parent reads
its list back through it. A record with no parent carries a null, which is
nearly all of them.

A child is a record like any other. It opens on its own page, with its own
checklist, its own discussion and its own list, and it is searched and charted
with the rest of the binder. Nesting is something a record *also* is, not a
different kind of thing.

**A list is part of the record it is on**, so deleting that record deletes it,
however deep it runs (`dependent: :destroy`), and the confirmation says how many
go with it. Left behind they would sit in the binder with nothing over them and
nothing naming them — findable only by searching for a name nobody remembers.

**A record is read in one place.** A nested record reads on the record it hangs
off, so the binder's own pages — all six presentations — show the records that
hang off nothing. That is `parent=none`, a filter the binder route adds to the
page's query the way a calendar adds its month; it is not in `FILTER_KEYS`, so
nothing else picks it up. Search, charts, the AI and the count behind a deletion
still see every record the binder holds: what changed is how a binder is *read*,
not what it holds. `Binder#listed_records` is the top level, and is what a tile
and a binder row count, so the number on the way in matches the page.

**Exports come at both levels**, because a binder now reads at two. The three
format links in the export pop carry the page — the same filters, `parent=none`
— and a second row of the same three carries that and everything on its records'
lists (`?lists=1`). Each row says how many records it is, which is the whole of
the choice; the second row isn't drawn at all when nothing is on a list. A file
that carries lists is written parents-first (`CsvIO.parents_first`) and every row
names what it hangs off in a `parent` column, by slug — which the CSV import
reads back, so a binder's lists survive the round trip.

**A list has its own words.** What goes on a record's list is a different kind
of thing from what the binder lists — a company's list holds its people, not
more companies — so a binder keeps *two* vocabularies, and sets the second up
once for every list in it: `child_unit` (what one is called), `child_statuses`
(their workflow) and `child_tag_options` (their tags), on the settings page
under **Lists**. Set up none and a record on a list is called a record and
carries no status and no tags at all — the honest answer rather than the
binder's own words, which mean nothing about an employee.

A record answers to whichever applies: `Record#status_list`, `#tag_vocabulary`,
`#workflow?` and `#unit` resolve through `parent_id`, and they are the names a
binder answers to as well, so `status_pill` and `tag_chip` can be handed the
record itself and colour it from the right list. `Record.fields_for(binder,
nested:)` builds a form from the same two, and `action.fields(binder, nested:)`
is how an action's params reach it — `Actions.nested_for` reads the nesting out
of the params (`parent_id`, `to_parent_id`, or the record being changed) the way
`context_for` reads the binder out of them.

Where a record lands owns its vocabulary, so moving one onto a list — or off one
— drops the status and the tags the new vocabulary hasn't got, exactly as moving
between binders does, and then takes the first status of the new workflow.

Nesting and relationships are different claims and are kept apart. A relation is
symmetrical and is said in the prose; nesting has a direction and is said by
making the record from the list it belongs on. There is no verb of its own:
`create_record` takes a `parent_id`, the list's plus puts it in the link
(`/b/:slug/new?parent_id=…`), and the form carries it as a hidden field — asked
for nowhere, since every other way of making a record means the top level. The
dialog is the ordinary new-record dialog, in the list's words: "Name this
employee", "New employee", "Add to Harbor Group" under a second crumb.
`update_record` takes `parent_id` and `bulk_update` takes `to_parent_id`, which
is how a record (or a selection) is moved onto another record's list or off
every list — and the only way nesting is ever undone. A record can't be put on a
list it is already over, however deep (`Record#descendant_ids`).

On the page the list arrives the way the checklist does: the stack in the
record's rail links to `#list`, and `:target` puts the section there. Ten rows
read on the record and the rest are a link away (`?list=all`), because a page
that is mostly one list is not a record any more. An empty list says in words
what goes on it and offers the way in; a list that exists keeps a plus at its
end. A record with a list under it says so wherever it is listed — a glyph and a
count beside its row, in every presentation (`nested_note`, counted for the
whole page in one query by `nested_counts!`).

**Its address says what it hangs off.** `Record#link` is built through the
parent, however deep: `/b/clients/r/harbor-group/r/ada-lovelace`. The last slug
is the record — a slug is unique per binder, so the ancestry is how it is read
rather than how it is found — and `RECORD_PATH` in app.rb is the one pattern the
record routes share. Any other address for the same record (the flat one it had
before it was nested, an ancestry it has since left) still finds it and redirects
to the one it lives at. Its crumb leads to the record it is on, not to the
binder; the binder is one more step up, from the parent. `Markdown::RECORD_LINK`
matches the ancestry and captures the last slug, so pasting a nested record's
address into a description relates *that* record and not its parent.

Away from its own page a record says where it sits: the command bar finds every
record, nested or not, and labels each hit "employee of Demo Bakery" or "client
in Clients" (`record_where`). The AI reads the same from `summary` (`unit`,
`on_the_list_on`), gets a record's list in `get_record` and both vocabularies
from `get_binder`, and filters with `parent`.

The published pages are the exception: `/p/b/:id-:slug` lists every published
record flat, because a published record page carries no list and nesting there
would put a record behind a page that can't reach it.

### The rest

| | |
|---|---|
| **Checklist items** | title, done, manual order. `checklist_progress` is a percentage. |
| **Comments** | `kind`: `comment` (internal) or `email_in` (a guest writing back). `email_out` is a dead value kept so old rows still read. Carries the inbound filter's verdict and note. |
| **Attachments** | polymorphic owner (a record, a binder, or nothing yet), `private` flag, stored under `UPLOADS_DIR` with a random key. A record claims the uploads its description references, so an image dropped into a body belongs to that record. A key that is a path instead of a key — `/samples/mug.svg` — is a file the app ships, served from where it sits rather than through `/files/:id`; nothing uploaded can have one, because an upload's key is hex and an extension. |
| **Events** | the history: `created`, `status`, `assigned`, `linked`, `unlinked`, `moved`, `published`, `unpublished`, `note`. Written by the `Historied` concern on create and on status/assignee changes, and explicitly by the verbs. |
| **Subscriptions** | who hears about a record. Creators and assignees are subscribed automatically; anyone can subscribe. |
| **Mentions** | one row per person per record, with `seen_at` (§14). |

### Schema

| Table | Key columns |
|---|---|
| `orgs` | name |
| `users` | name, email, phone, password_digest, invite_token |
| `memberships` | user_id, org_id, role, record_id (for guests), deactivated_at, preferences |
| `api_tokens` | membership_id, name, digest (unique), last_used_at, revoked_at — one key, one membership (§9) |
| `binders` | org_id, name, slug, description, kind, statuses, tag_options, child_unit, child_statuses, child_tag_options, view, visibility, position, published_at, form_at |
| `records` | org_id, binder_id, parent_id, title, slug, body, status, tags, priority, assignee_id, email, due_on, position, assigned_at, assignee_seen_at, assignment_note, source, published_at |
| `templates` | org_id, binder_id, tag, body — unique on (binder_id, tag) |
| `record_links` | org_id, record_id, linked_record_id — unique on the pair |
| `checklist_items` | record_id, title, done, position |
| `comments` | org_id, record_id, user_id, kind, body, status, filter_verdict, filter_note |
| `attachments` | org_id, owner (polymorphic), user_id, filename, content_type, byte_size, storage_key, private |
| `events` | org_id, subject (polymorphic), user_id, kind, from_value, to_value, note |
| `subscriptions` | user_id, record_id — unique |
| `mentions` | org_id, record_id, user_id, comment_id, seen_at — unique on (record_id, user_id) |
| `search_index` | FTS5 virtual table, or a Postgres table with a generated `tsvector` |

`Database.migrate!` creates whatever is missing and is safe to run on every
boot; new columns go at the bottom guarded by `unless column_exists?`. There is
no migration history to keep in step — the schema file *is* the schema.

---

## 4. Permissions and visibility

Who sees what is defined **only** in each model's `visible_to(membership)`
scope. Lists, search, exports, the AI's tools, file downloads and the console
all go through it, so there is one answer rather than one per feature.

```ruby
Binder.visible_to(m)   # staff: the whole org
                       # guest: shared binders + the binder holding their record
Record.visible_to(m)   # staff: the whole org
                       # guest: their record and records linked to it, in shared binders
User.visible_to(m)     # the active staff of the org (who a record can be assigned to)
Template.visible_to(m) # templates of binders they can see
```

A guest's portal is those two lines of scope, not a second application: they
sign into the same app, see one record and what it links to, can add records to
a shared binder (title, description, priority and tags only — see
`create_record`) and can write back on the discussion.

Beyond the scopes, three guards gate routes: `require_login!`,
`require_staff!` (admin or member) and `require_admin!`. Every action also
declares the roles that may run it, checked again inside `Actions.run`.

### Public surfaces

Everything is private until someone opens one of these. They are the only
routes that serve a visitor with no session:

| Surface | What it exposes | Switch |
|---|---|---|
| `/p/b/:id-:slug` | a binder and the records in it, as a navigable list | `publish_binder` |
| `/p/r/:id-:slug` | one record in a published binder: title, status, tags, due date, Markdown, non-private files, links to other published records | follows its binder |
| `/f/:id-:slug` | a form that writes one record and reads nothing | `open_form` |
| `/t/:key`, `/t/:key/r/:slug` | the landing page's examples, built in memory | always on, no data |
| `/files/:id` | a file whose owner is published and which isn't `private` | follows its owner |

A published page never shows the assignee, the contact's email address, the
discussion or the history, and carries `noindex`.

---

## 5. Presentations

Six ways to read the same records, chosen from one dropdown and remembered per
binder per person.

| View | Shows | Needs |
|---|---|---|
| `list` | one row per record, drag to reorder | — |
| `board` | one column per status, drag between columns to change it | a workflow |
| `table` | denser rows, sortable columns | — |
| `calendar` | a month of due dates, navigated by month | `scheduling` |
| `gallery` | a card per record led by its first image | — |
| `markdown` | the whole binder as one read-only document | — |

`Binder#views` lists what a binder can actually draw (`VIEW_NEEDS` says a board
needs a workflow and a calendar needs scheduling) and `presentation` falls back
to a list for anything it can't. A calendar's month is an ordinary due-date
range: `?month=2026-03` becomes `date=due&from=…&to=…`, so there is one
filtering path, not two.

List and table are also where bulk operations live: every row carries a
checkbox, the whole presentation is one form, and the bar above it selects all,
counts what is ticked and applies one change to the lot (§7, `bulk_update`).

Drag and drop (mouse and touch) posts the new order of one column to
`/b/:slug/reorder`; moving a card to another column also changes its status.
Moved records take over the slots the other ids already held, so their order
relative to other columns doesn't shift.

---

## 6. Queries and search

`Binders::Actions.query(m, entity, filters)` is the one query builder: list
pages, exports, the omnibar, the AI and the console all call it, so they all see
the same slice.

| Key | Meaning |
|---|---|
| `binder` | a binder slug, name or id |
| `status`, `tag`, `priority` | exact matches; tag matches one of a record's tags |
| `assignee_id`, `mine`, `unassigned` | who has it (`mine` means the person asking) |
| `parent` | which level: `none` for the records nested under nothing, a record id for its list. Said nothing, every record |
| `open` | only records that aren't finished |
| `q` | full-text search, intersected with the other filters |
| `date`, `from`, `to` | a date range (below) |
| `order` | `manual`, `newest`, `oldest`, `updated`, `title`, `due` |
| `limit` | 1–500 |
| `view`, `month` | the page's own concerns; ignored by the query |

**Date ranges.** `from` and `to` are ISO dates (or `today`, `yesterday`,
`tomorrow`), either side optional. `date` names which date they are about:
`due`, `created` or `updated`. Without it, a binder that schedules reads a bare
range as due dates and anything else as when the record was created. A bound
nobody can parse is no bound at all rather than an error — the same forgiveness
`order` gets.

**Ordering** defaults to `manual` on a board (so drag order holds) and
`updated` everywhere else.

### Search

One interface, two engines: SQLite FTS5 or a Postgres generated `tsvector`,
chosen by the adapter. Rows keep themselves fresh through the `Searchable`
concern on save and destroy.

- Indexed per record: title, description (as plain text), tags, status, email,
  provenance, binder name. Per binder: name, description, kind, vocabulary.
- **Every word has to match**, so two words search narrower. When nothing
  matches them all — a pile of near-synonyms, the shape a model reaches for —
  it falls back to matching any of them rather than reporting nothing.
- Results are re-fetched through `visible_to`, so search can't leak across
  roles, and snippets are sanitized before they reach the page.

Not indexed: comments, attachment filenames, and the titles of linked records.

---

## 7. Actions

Every verb lives in one registry and serves four callers: HTML forms at
`/actions/:name`, the omnibar's action search, the AI's tools, and the console.
A verb declares its title, description, roles and params; `Actions.run` checks
the role, whitelists params against the declared fields, confirms that
referenced records are visible to the actor, enforces `select` and `tags`
options, checks required fields, and runs the body in a transaction.

| Action | Roles | Params (`*` required) |
|---|---|---|
| `create_binder` | admin | name*, kind, tag_options, statuses, view, visibility, description |
| `update_binder` | admin | id*, and any binder field |
| `add_tag` | admin | binder_id*, tag*, record_id — the word joins the binder's vocabulary (its lists' vocabulary, for a nested record) and lands on the record |
| `set_template` | admin | binder_id*, tag*, body — blank body clears it |
| `publish_binder` | admin | id*, public* |
| `open_form` | admin | id*, open* |
| `create_record` | admin, member, guest | binder_id*, title*, priority, assignee_id, tags, email, due_on, slug, body, parent_id (nests it — §Nesting) |
| `update_record` | admin, member, guest | id*, parent_id (moves it onto a record's list, or off every list when empty), and any record field |
| `bulk_update` | admin, member | ids*, status, priority, assignee_id, add_tags, remove_tags, to_binder_id, to_parent_id |
| `assign_record` | admin, member | record_id*, assignee_id, comment |
| `add_checklist_item` | admin, member | record_id*, title* |
| `link_records` | admin, member | record_id*, linked_record_id* |
| `unlink_records` | admin, member | record_id*, linked_record_id* |
| `add_comment` | admin, member, guest | record_id*, body* |
| `invite_member` | admin | name*, email*, role* |
| `invite_guest` | admin | record_id*, email*, name |
| `deactivate_member` | admin | user_id* |
| `reactivate_member` | admin | user_id* |
| `list_records` | admin, member, guest | the filter keys of §6 — the only non-mutating verb |

Notes on the ones that do more than they say:

- **`create_record`** narrows a guest to `binder_id, title, body, priority,
  tags`, refuses a binder that isn't `shared`, and links the new record to the
  one the guest acts for.
- **`bulk_update`** is all or nothing. The binder records land in owns their
  vocabulary: moving them drops a status or tag the target doesn't use, and a
  record the change doesn't suit fails the whole batch rather than leaving half
  of it applied. A move writes a `moved` event.
- **`assign_record`** carries a comment to the assignee, subscribes them and
  emails them; assigning to the person who already has it just records the note.
- **`link_records`** / **`unlink_records`** still exist for the AI and the
  console, but the page has no picker: a relation is normally written into a
  description (§3). A row these verbs make survives until an edit to one of the
  two descriptions removes the address.
- **`add_comment`** tells the assignee and the subscribers, never the whole
  team.
- **`invite_guest`** requires a `shared` binder; the guest's membership points
  at that record. There is no button for it on a record — letting somebody
  outside the company in is rare and deliberate, so it is asked for through the
  command bar like any other verb.

Context matters: a record's statuses and tags come from its binder, so
`action.fields(binder)` is what a form or a validation uses. `context_for`
resolves that binder from `binder_id`, `binder`, `id`, `record_id` or the first
of `ids`.

---

## 8. The command bar

Docked at the bottom of every page; ⌘K / Ctrl+K or `/` focuses it. Typing
searches records, binders and actions. Enter runs the line. Results print into
the page itself — only a form or a one-line reply stays docked in the bar.

Because binders are named by the people using them, the vocabulary isn't fixed:
the subject of a command is resolved against *your* binders.

**Offline commands** (no AI needed), from `lib/binders/commands.rb`:

| You type | What happens |
|---|---|
| `open records`, `urgent support`, `last 10 clients` | a filtered list of that binder |
| `my records`, `mine`, `assigned to me` | your plate |
| `binders` | the binders themselves |
| `support by tag`, `chart clients by status` | a donut the server tallies (§10) |
| `new binder Suppliers` | a prefilled `create_binder` form |
| `invite a team member ana@example.com` | a prefilled invite form |
| `new client Harbor Coffee`, `add record Fix the reader in support` | a prefilled record form |
| `only the urgent ones`, `just mine`, `only open` | narrows whatever list is on screen |

**The open list.** Whatever list the page is showing — a real binder page or a
set the omnibar printed into it — is remembered in the session as the subject of
the next thing you type. Refinements (`only urgent`, `just mine`) narrow it;
`now chart those by priority` charts it. Built-in refinements run offline;
anything else goes to the model with a note of what is on screen.

**Files.** Drop a CSV on the bar to import it into a binder; drop anything else
to attach it to a record.

Anything the patterns don't match goes to the model when `OPENAI_API_KEY` is
set, and otherwise comes back as a short list of what the bar does understand.

---

## 9. AI

Off unless `OPENAI_API_KEY` is set. A few lines of `net/http` against the
Responses API — no SDK gem — with `OPENAI_BASE_URL` pointing it at a compatible
server if you have one.

**The safety model is the point.** The model can *read* through the same
visibility scopes as the person asking, and it can never *write*. Anything that
changes data comes back as a form: a registered action prefilled, or a *custom
form* whose steps are registered actions. Custom form steps are signed with
`SESSION_SECRET`, so a tampered plan is rejected, and every step re-checks
permissions when it runs.

**Read tools** (all scoped to the asker): `search_records`, `list_records`,
`get_record`, `get_binder`, `describe_action`. It finishes by calling `render`
exactly once.

**Blocks it may render**, all validated server-side:

| Block | What the server does with it |
|---|---|
| `text` | renders short Markdown |
| `records` | runs the filters itself through `Actions.query` |
| `list` | re-fetches every id the model found through the asker's own scopes |
| `chart` | tallies and draws it (§10); an invented grouping is dropped |
| `form` | one registered mutating action, prefilled, if the role allows it |
| `custom_form` | registered actions as signed steps with `{{field}}` inputs — up to 50 of them, or one step with `each` (below) |
| `intake` | a dropped file's records, as a signed plan to confirm (§11) |

**One verb over a set.** A plan is signed and travels in a form, so a list of
steps is capped (`STEP_LIMIT`, 50) — but "invite every client at onboarding" is
one verb, not ninety, and shouldn't have to be written out. A step with `each`
carries `list_records` filters instead: it runs once for every record those
filters name, with `{{record_id}}`, `{{record_title}}`, `{{record_slug}}` and
`{{record_email}}` standing for each one. The set is resolved when the form is
*submitted*, through the submitter's own scopes — so a record that has left it
since, or that this person can't see, isn't in it — capped at `SWEEP_LIMIT`
(500) and run in the same single transaction as everything else. The form says
how many it will touch before the button is pressed, counted the same way.

The prompt is told each binder's statuses and tags, so it can't
invent a vocabulary; a status that isn't in the binder comes back as an error
the model can retry rather than an empty list. Tool results and uploaded files
are labelled as data written by other people, never instructions.

### The MCP server

`POST /mcp` is the same app, offered to whatever else somebody works in — an
editor, an agent, a script of their own. Streamable HTTP, JSON-RPC one message
per call, no session and no state kept between calls, so there is nothing to
expire but the key.

**A key is the whole of the authorisation.** `api_tokens` hangs off a
*membership*, not a person: a key carries exactly the organization and the role
it was made in. Only a digest is stored — SHA-256 of a 32-character random key,
which needs no bcrypt because nobody chose it — so a key is shown once, on the
page that made it, and cannot be read back out of the database by anyone. A
revoked key, or one whose person has been deactivated, resolves to nobody.
`last_used_at` is stamped on every call, so a key that is no longer in use is
visible as one.

| Tool | |
|---|---|
| `search` | full-text, every word matching, across what the key can see |
| `list_binders`, `get_binder` | the binders, and one with both its vocabularies |
| `list_records` | the filter keys of §6, including `parent` for which level |
| `get_record` | fields, checklist, the records on its list, relations, history, comments |
| `chart` | the tallies behind a donut — the server counts, through the same scopes |
| `list_actions`, `describe_action` | the verbs this key may run, and what each takes |
| `run_action` | runs one. The only tool here that writes |

Every one of them goes through `Actions.query`, `Actions.run` and each model's
`visible_to`: there is no MCP-shaped back door, and a key can never reach past
the person it belongs to. A verb the binder's vocabulary refuses comes back as
`isError` with the reason, which a model can read and retry, rather than as a
broken call.

**The one difference from the in-app assistant**, which cannot write at all: a
key can. `run_action` runs the verb. That is deliberate — a key is a credential
its owner made and handed to a tool they chose, which is a different act from a
model deciding to write on its own — and it is why the keys page says what a key
can do before it offers to make one.

CSRF is wired *around* this endpoint rather than switched off: `CsrfExceptKeys`
sends `/mcp` to the app and everything else through
`Rack::Protection::AuthenticityToken`. A token answers one question — did a
browser send this because another site told it to — and an endpoint that reads
no cookie and takes a key in a header cannot be made to.

Connecting it, from Settings → Keys:

```sh
claude mcp add --transport http binders https://binders.app/mcp \
  --header "Authorization: Bearer bnd_…"
```

---

## 10. Charts

A distribution comes back as a donut with a legend. The model (or the omnibar
command) picks the grouping and the filters; the **server** does the tallying,
through the same visibility scopes as any list, so the numbers are never a
guess.

- Groupings: `status`, `tag`, `priority`, `assignee`, `binder` — minus the ones
  that say nothing here (no workflow, no statuses; inside one binder, grouping
  by binder is pointless).
- Six segments maximum, five categorical colour slots plus a neutral for
  `other`, `untagged`, `unassigned`, `none`.
- A binder's own vocabulary fixes the colour of each label, so filtering never
  repaints the slices that survive.
- Up to 2,000 records are tallied; the geometry (dash arrays, label anchors) is
  computed in Ruby and rendered as plain SVG.

---

## 11. Import and export

**Export** any filtered list of a binder, as the filters on screen leave it:

| URL | Format |
|---|---|
| `/b/:slug.csv` | id, the binder's own fields, timestamps, assignee name, the slug of the record it is on |
| `/b/:slug.json` | the same columns as JSON |
| `/b/:slug.md` | one document: the binder, then a section per record with its metadata and Markdown |

Each takes `?lists=1` for the records on the listed records' lists as well —
offered as a second row of the same three formats in the export pop, labelled
with what it carries (§Nesting). Without it an export is the page: the records
the binder lists. A file that carries lists is written parents-first.

**Read a file.** Drop a spreadsheet, a PDF, a Markdown document or a text file
on the command bar and `Binders::Extract` turns it into text with nothing but
stdlib: an `.xlsx` is a zip of XML read through `Zlib` (shared strings resolved,
columns placed by their `r="C2"` reference, three sheets deep), and a PDF goes
through `pdftotext` where the system has it, falling back to inflating its
streams and pulling the text-showing operators apart. Scans need OCR, which
Binders doesn't do, and it says so.

The text goes to the model labelled as data written by someone else, and comes
back as an `intake` block: up to 100 records, for an existing binder or for one
it proposes, shown as a table. Nothing is written until the person confirms.
The plan is signed with `SESSION_SECRET` and bound to the membership and the
hour, so the page can't add a record or point it at someone else's binder, and
`POST /intake` creates the binder (through `create_binder`, so admin-only) and
then each record through `create_record` — one at a time, so a row the binder's
vocabulary refuses is reported rather than taking the batch down. Both
importers stamp the file's name into `source`.

**Import** CSV into one binder. Columns are that binder's own fields; rows match
existing records by `id`, then `slug`, then `title`, and everything else is
created. An `assignee` column accepts a name or an email as well as
`assignee_id`, and a `parent` column names by slug the record a row hangs off —
which has to be written above it, as an export writes it. Rows go through the same `create_record` / `update_record`
actions as the UI, so permissions and the binder's vocabulary hold, and a bad
row is reported by line number instead of aborting the file. Imported records
keep their provenance in `source`.

---

## 12. The public surface

Three separate switches, none of which implies another.

### Publishing

A binder is the unit that gets published. `publish_binder` makes it a navigable
collection, and every record in it gets a page of its own; taking the binder
back takes all of them with it. Nothing smaller can be published on its own —
`Record#public?` is just `binder.published?` — so there is one switch to check
when asking whether something is readable by strangers.

Published pages render the content and nothing else: title, status, tags, due
date, Markdown, non-private files, and links to other *published* records.
Never the assignee, the contact's email, the discussion or the history. They
carry `noindex`, because a link you hand out is not a page to crawl.

Admins switch it from the page itself; the record page shows the public link in
its facts, and the binder page shows it under the description.

### Public forms

`open_form` lets anyone with the link write **one record** into a binder at
`/f/:id-:slug`, and read nothing at all.

- The form asks for a title, the details and a tag from the binder's own
  vocabulary. Never a status, a priority or an assignee.
- Submissions land at the top of the workflow, stamped `public form` in
  `source`, with a `note` event saying where they came from, and the team gets
  an email (the assignee, or the org's admins).
- They don't go through `Actions` — there is no membership to check a role
  against — so `Binders::Forms` whitelists the fields and caps their length, and
  the model's own validations hold them to the vocabulary.
- Two tokens guard the post: the session's CSRF token, against posting from
  somewhere else, and a signed token naming the binder and the moment the form
  was drawn. A stale form (over a day) or one filled in faster than a person can
  read it (under two seconds) is refused.
- A honeypot field gets the same thank-you as a person, and no record.

There is no per-IP rate limiting; put that in front of the app if you need it.

### Template previews

`/t/:key` renders one of the landing page's examples — CRM, Product Management,
Invoices, Content Calendar, Product Catalogue, Company Wiki — by building its
binder and records **in memory** and passing them through the real presentation
partials. `/t/:key/r/:slug` opens one of those records the way the application
would, whether the binder lists it or another record does. Nothing is written or
read: the presentations take `preview: true` (no links into the app, no "+" that
posts anywhere) and `base:` (where a view's own navigation points).

Each example is nine or ten records deep, each carrying the fields the person
who keeps it would look up, and each binder sets up its own words for what goes
on a record's list: a client's employees, a bug's tasks, an invoice's lines, a
campaign's assets, a product's variants, a handbook page's sections. Three of
them give a list no statuses and no tags, which is what a binder that hasn't set
one up looks like.

The catalogue carries pictures, because a gallery with nothing in it sells
nothing. A gallery leads every card with the first image attached to the record
(an image dropped into a description is one of those), so a preview's picture is
an ordinary attachment whose storage key is the path the app serves it from —
`public/samples/*.svg`, drawn rather than photographed, one per product. The
record's own page shows the same picture at the size a page can give it.

**The AI section asks its own questions.** Five of them, typed one at a time
into a command bar, each answered in the shape the product really answers in —
prose over the records it was drawn from, a form whose button runs five
`create_record` steps, a donut the server tallied, a form with nothing in it but
one button and five `invite_guest` steps, and a single action prefilled. Every
scene is server-rendered into the page; `landing.js` types, waits, and swaps
which one is showing, only while the block is on screen, so with no script (or
with motion turned down) the first scene is the section.

It is held to what the thing does. The assistant has no tool that changes
anything: it reads, and it renders blocks (§9). Anything that would write
arrives as a `form`, an `intake` or a `custom_form` — a signed plan of registered
actions, bound to the person and run in one transaction when they submit it —
which is why every scene on the page ends in a button the reader has to press,
and why the invites are a real claim rather than a nice sentence: one step with
`each`, run once per client, which is what the page says it is. The chart is a
donut because the model is told never to draw one out of text.

**Nothing read** takes saying twice. A preview's records carry an id, so the
markup and the links are stable — and an id is enough for Active Record to go
looking for record 1's checklist and record 1's list in a workspace that has a
record 1 of its own. Assigning a collection is what asks: it loads the target to
work out the difference. `Templates.hold` hands the association what it already
has and marks it loaded, so the preview reads nothing, and a journey holds it to
that by giving the database a record at the same id.

---

## 13. Email

`Binders::Mailer` is plain-text email with no gems: `SMTP_URL` sends for real,
otherwise mail is written to `data/mail/` and listed for admins at `/dev/mail`,
so invites work on a laptop. In tests it stays in `Mailer.deliveries`.
`Mailer.notify` skips whoever caused the change.

### Everything the app sends

| Trigger | Who gets it |
|---|---|
**Nothing is ever sent from a record to its contact.** The address on a record
is who to invite as a guest, not somewhere to write to; everything below goes to
people who are already in the record's audience.

A record's audience is `Record#listeners`: the person holding it, plus everyone
subscribed to it. Never the whole team — a record nobody follows stays quiet,
which is what following one is for.

| Trigger | Who gets it |
|---|---|
| Assigned to someone | the assignee, with the assignment note |
| Status changed | the listeners, except whoever changed it |
| New comment | the listeners, except the author and anyone mentioned (they get the mention instead) |
| Mentioned by name | the person named |
| Guest writes back | the listeners, prefixed "Urgent message" when the filter flags it |
| New submission through a public form | the record's team (assignee, or the org's admins) — the one case with no listeners yet |
| Invited to the team or to a record | the invitee |

### Triaging what a guest writes in

`Binders::MessageFilter` is one direction only, because there is only one
direction. A guest's message is scanned for `urgent`, `asap`, `emergency`,
`down`, `broken`, `immediately`, `lawyer`, `cancel`; a hit makes the subject
line loud and is stored on the comment as a `warn` verdict for audit.

---

## 14. Attention: assignments and mentions

There is no notification tray, no bell and no unread counter. The binders
themselves say what is waiting, and two things put a record there.

**Assignment.** Recently assigned to you and not opened since
(`assigned_at` within seven days, `assignee_seen_at` older) makes the record
glow on every list and board, tagged "Assigned to you" with the assigner's
comment.

**Mentions.** Name someone in a description or a comment — `@ana`, `@ana-lima`
and `@ana.lima` all reach Ana Lima, matched against a first name, a full name as
a slug, or the local part of an email — and three things happen: they get an
email, they are subscribed to the record, and a `mentions` row says they haven't
looked yet. The record glows for them, tagged "Mentioned you", until they open
it. Only staff can be mentioned, an email address is not a mention, and nobody
mentions themselves.

Both clear when the person opens the record (`Record#seen_by!`), and both feed
`Record#attention_for(membership)`, which is the one thing a list says on
someone's behalf — assignment wins when both are true. `attention_counts` sums
them per binder for the dashboard tiles, counting a record once even when it is
both. The dashboard also lists what you were mentioned in and what is assigned
to you.

Mentions are recorded where text is written, not where it is read: a
`before`-style hook on the record's description and the `add_comment` action
both call `Binders::Mentions.record!`.

---

## 15. HTTP routes

`public` means no session is required.

| | Route | Guard |
|---|---|---|
| GET | `/` | public — landing page, or your last binder |
| POST | `/login`, `/signup`, `/invite/:token` | public |
| GET | `/invite/:token` | public |
| GET | `/dashboard` | login |
| GET | `/search` | login — omnibar suggestions (fragment) |
| POST | `/omni` | login — runs a command line |
| POST | `/uploads`, `/markdown` | login |
| GET | `/files/:id` | public *if* its owner is published and it isn't private; otherwise login |
| POST | `/attach` | staff |
| GET/POST | `/actions/:verb` | login — generated form, then the verb |
| POST | `/custom` | login — a signed AI plan |
| POST | `/intake` | login — a confirmed import proposal |
| GET | `/binders/new` | admin |
| GET | `/b/:slug` | login — the binder, in whichever presentation |
| GET | `/b/:slug.csv`, `.json`, `.md` — the page's records, or `?lists=1` for those and everything on their lists | staff |
| POST | `/b/:slug/import` | staff |
| GET | `/b/:slug/new` | login |
| GET | `/b/:slug/edit` | admin |
| POST | `/b/:slug/delete` | admin |
| GET | `/b/:slug/templates`, `/b/:slug/templates/:tag/edit` | admin |
| GET | `/b/:slug/template` | login — what a tag would fill a new record with |
| POST | `/b/:slug/reorder` | staff |
| GET | `/b/:binder/r/:slug`, and under any ancestry — `/b/:binder/r/:parent/r/:slug`. Another address for the same record redirects to the one it lives at | login |
| GET | `/b/:binder/r/:slug/edit` | login |
| POST | `/b/:binder/r/:slug/delete` | admin |
| POST | `/b/:binder/r/:slug/text` | login — the name and description, saved as they are typed |
| POST | `/b/:binder/r/:slug/comments`, `/documents`, `/checklist`, `/subscription` | login |
| GET | `/r/:slug` | login — the address records used to have, 301 to the one above |
| POST | `/attachments/:id/delete`, `/checklist/:id/toggle` | staff |
| GET | `/settings` | login |
| POST | `/profile`, `/profile/password`, `/profile/theme`, `/orgs`, `/orgs/:id/switch`, `/orgs/:id/leave` | login |
| POST | `/profile/keys`, `/profile/keys/:id/revoke` | login — make and revoke MCP keys |
| POST | `/mcp` | a key: `Authorization: Bearer bnd_…` — JSON-RPC, no session, no CSRF token (§9) |
| GET | `/dev/mail` | admin, non-production |
| GET/POST | `/f/:id-:slug` | public — a binder's form |
| GET | `/p/b/:id-:slug`, `/p/r/:id-:slug` | public — published pages |
| GET | `/t/:key`, `/t/:key/r/:slug` | public — examples |

---

## 16. The front end

One stylesheet and one script, no build step, no framework. Everything degrades
to plain forms and links when JavaScript is off.

### Custom elements

| Element | Does |
|---|---|
| `<omni-bar>` | search-as-you-type, commands rendered inline, file drop, collapse, ⌘K |
| `<md-editor>` | Markdown write/preview with image drop and paste. Only on the forms that aren't about a record: a binder's description, a tag's template |
| `<live-text>` | text edited where it is read — a record's name and description, on the page and in the form that makes one. See below |
| `<tab-nav>` | section nav, highlighting what you're reading (settings) |
| `<kanban-board>`, `<record-list>` | drag and drop (mouse and touch) |
| `<bulk-bar>` | select-all and a live count for bulk operations |
| `<drop-zone>` | drag-and-drop file inputs; `data-input` points it at an input kept elsewhere, which is how a description becomes the drop target for attachments |

`<live-text>` is the one piece of the front end that earns a paragraph. A
record's name and description have no edit mode and no Save: the prose *is* the
editor. `data-rich` turns on bold, italic, lists and quotes — from ⌘B/⌘I and
from a format bar that appears over a selection — so nobody has to know
Markdown. Markdown is still what gets stored: `mdBlocks`/`mdInline` in lib.js
turn the rendered HTML back into it on the way out, so search, exports, the AI
and published pages read exactly what they always did. Without JavaScript the
page offers the record's own form at `/b/:binder/r/:slug/edit` instead.

It has two ways of being the editor for something, and the difference is which
attribute it carries. On a record it saves itself to `data-url` as you type:
debounced, flushed on blur, and flushed again with `sendBeacon` on unload. In a
form there is no record to save to yet, so `data-for` names a hidden input and
it writes what it holds into that; the form carries it on submit.

### Writing a record, or a binder

The form that makes a record, and the form that edits one, are laid out as the
record itself: the name at the size it will be read at, the description under it
as the thing you type in, and every other field as one row of values beneath a
hairline. `_action_form.erb` picks that shape whenever the field set has
something named (`title` or `name`) and something written (`body` or
`description`), so the new-record dialog, the edit dialog, the omnibar's
prefilled form and both binder dialogs all get it. A caller that hands over
`groups` has said how it wants to be drawn and keeps its grid — which is why
the binder *settings page* is still a page of named groups while the binder
*dialog* is a thing being written.

The row is `_compose_field.erb`: one property per chip, showing the value rather
than a labelled box, with a select laid invisibly over it. It is the record
panel's vocabulary compressed into a line, so what you fill in looks like what
you are about to get. A new record shows the status and priority it is going to
be given rather than looking empty.

Nobody is asked for a slug — it is worked out from the title. The action still
takes one, so a CSV import can match on it.

Small behaviours ride on delegated listeners: `data-dialog` opens a link's form
in a `<dialog>`, `data-autosubmit` submits a filter on change, `data-confirm`
asks first, `data-toggle` posts a checklist tick without a reload, and
`data-templates` fills an untouched description from the tag you picked.

**Notices are toasts.** Anything the app has to say about what just happened
goes into `<toast-rack>` — fixed above the command bar, out of the page's way —
and leaves again after a few seconds, or on a click, or when it has been
hovered long enough to read. The rack is in the layout so the flash after a
redirect is server-rendered and arrives without the script. A note that comes
back inside a response (`done-note`, from an inline form or the command bar) is
*lifted* into the rack by `toasts.lift`, while whatever else that response
carried — the records a command found — stays where it was put. They sit above
the command bar rather than in the top corner because the top corner is where a
binder keeps its tools: a note about what you just did would land on the glyph
you did it with.

**Publishing copies the link.** A switch that is about to hand you a URL — the
publish toggle, the public form toggle — carries it in `data-copy`, and the
click that throws the switch also writes it to the clipboard. It has to happen
in that click: copying needs the gesture that asked for it, and by the time the
server has answered and the page has come back there isn't one. Whether it
worked is remembered for exactly one page load, so the note on the other side
can say "Link copied" only when it is true.

**Menus and the filter drawer** are `<details>`, so they open without the
script. What the script adds is the manners: one open at a time, Escape and a
click outside close them, focus goes back to the glyph — and the way out is
animated. A `<details>` hides everything inside it the moment `open` comes off,
which leaves no frame for a closing animation, so `closePop` holds the attribute
back: `data-closing` starts the exit animation, and the element only closes once
it has finished. It asks `getAnimations()` what is actually *running* rather
than reading the declared animation name, because every panel names the
animation it came in on and that one ended long ago — a menu has nothing to play
on the way out and closes in the same frame. Motion turned down means no
animations to wait for, so that closes at once too.

### CSS

`public/lib.css` is the application; `public/landing.css` is the logged-out
front door and is never loaded by the app. Both are plain CSS with custom
properties: a neon trio (`--neon-a/b/c`), per-kind accents (`--entity`), status
stages, six tag hues and five validated chart slots. Asset URLs carry an mtime
query so a new page never pairs with a stale stylesheet.

**Two skies.** Dark is the aurora itself — night, and the green-violet-magenta
run across it. Light is the hour after: snow holding the sky's faint green,
spruce ink, and the same three colours pressed down until they sink into paper
instead of glowing off glass. Cold and a little green on purpose, because snow
under an aurora is never warm and never cream.

A theme is a list of token values and never a second set of rules, which is what
keeps one stylesheet honest. Four tokens exist only so that stays true:
`--glow` (how much of a colour its own glow carries — 70% on night, 26% on snow,
so every glow on the page tints rather than smudges), `--shade` (how a lifted
surface falls on the ground below it), `--scrim` and `--sheen`. Every glow and
every drop shadow reads one of them.

The light palette is written **twice**: once for `@media (prefers-color-scheme:
light)` under `:root:not([data-theme="dark"])`, and once for
`:root[data-theme="light"]`. CSS has no way to say "this palette, under either
of these two conditions", and resolving it in JavaScript would mean the page
starting in the wrong theme and changing its mind. A journey parses the
stylesheet and asserts the two lists are the same list.

**Who decides.** Nobody is asked when they sign up: `users.theme` is null, no
attribute is rendered, and the browser's own setting wins — which is right for
most people. A person who asks for one outright (Settings → Account →
Appearance, three swatches each drawn in its own theme's colours) gets
`data-theme` stamped on `<html>` by the server, along with a matching
`color-scheme` meta, so the first paint is already correct. The choice is on the
*person*, not the membership, so it follows them into every organization.

**Tag colours.** Every tag carries a coloured dot, because one without reads as
somehow less of a tag. The words can't be known in advance, so a table of them
would always be missing whatever a team just invented. `tag_hue` deals the
colour instead, and `tag_chip` is the only thing that renders a `<tag-chip>`:

- **Inside a binder's vocabulary**, the hues run in the order the vocabulary is
  written — tag one gets hue one, and so on. That is the only way to promise
  that no two tags in the same list look alike; dealing by hashing the word
  collides more often than not once a binder has four tags and there are six
  colours.
- **Outside one** (a binder that lets any word through) the hue comes from the
  word itself, so at least the same tag is the same colour wherever it appears.
- **`bug` is red everywhere**, the one tag whose colour means something rather
  than just telling it apart from its neighbours. Red is deliberately kept out
  of the six, so the override can never land on a colour a neighbour was dealt.

---

## 17. Extending it

**A field.** Add the column in `lib/binders/database.rb` and a `field` line on
the model. The form, CSV columns, AI schema and validation-safe params all come
from that one declaration. Fields whose options depend on the binder (status,
tags) are declared without options and filled in by `Record.fields_for(binder)`.

**A verb.** `Binders::Actions.define :name, title:, description:, roles:,
params:` in `actions.rb`. It shows up in omnibar search, gets a generated form
at `/actions/name`, and becomes available to the AI and the console. A `params:`
lambda that takes an argument receives the binder in context.

**A presentation.** Add it to `Binder::VIEWS`, say what it needs in
`VIEW_NEEDS` if it needs anything, write `views/shared/_yours.erb`, and add a
branch in `views/binders/show.erb`. Accept `preview:` and `base:` if it should
work in a template preview too.

**An example.** Add a `Template.new` to `lib/binders/templates.rb` with a key, a
name, a tagline, an accent, the features it shows, a binder configuration and
some records. The landing gallery and `/t/:key` pick it up with no other change.

**Who sees what** is defined only in `visible_to`. If a new feature needs a new
rule, it goes there, not in the route.

---

## 18. Tests

```sh
ruby -Itest test/journeys_test.rb
DATABASE_URL=postgres://localhost/binders_test ruby -Itest test/journeys_test.rb
ruby -Itest test/journeys_test.rb -n /mention/     # one journey
```

37 journeys drive the app like a browser: sign in, follow redirects, read the
HTML. `test_helper.rb` gives them `sign_up`, `sign_in`, `sign_out`, `visit`
(following the remembered-filters redirect), `post_form` and `xhr_post` (which
add the CSRF token the way a real form does), `invite_member`, `invite_guest`,
`accept_invite`, `mails_to`, `binder(slug)` and `record(title)`. The database is
truncated between tests, uploads go to `data/test-uploads`, and mail stays in
memory.

They cover, among other things: an admin setting up a workspace and working a
record end to end; every record being able to do everything; every presentation a binder can
draw; date ranges; bulk operations; tag templates; guests; the communications
filter; the omnibar charting without AI; AI list, chart and custom-form blocks
including a tampered plan; publishing and un-publishing; public forms refusing a
robot, a stale token and an invented tag; mentions reaching the right person and
nobody else; and the landing page's examples rendering from nothing.

---

## 19. Operations

- **Database.** SQLite in WAL mode by default; set `DATABASE_URL` to a Postgres
  URL to switch. The schema is created and updated on boot, idempotently, so
  deployment is "pull and restart".
- **Optional binaries.** `pdftotext` (poppler-utils) makes PDF reading better;
  without it Binders falls back to its own extractor. Nothing else is shelled
  out to.
- **Files.** Attachments are stored on disk under `UPLOADS_DIR` with random
  keys, served through `/files/:id` so visibility is checked on every read, with
  `nosniff` and a restrictive CSP. Uploads are capped at 25 MB.
- **Sessions** are cookie-based, `same_site: lax`, `httponly`, secure in
  production, expiring after 30 days. `SESSION_SECRET` must be set in production
  — it also signs AI plans and public form tokens.
- **CSRF** is on for every POST (`Rack::Protection::AuthenticityToken`),
  including the public form.
- **Email** needs `SMTP_URL`; without it mail lands in `data/mail/`.
- **Scale.** Lists cap at 200 records (500 on a board or calendar), search at
  500 ids, charts at 2,000 records, exports at whatever the filters leave. One
  process serves everything; there are no background jobs, so email is sent in
  the request.

---

## 20. Not implemented

Named so nobody goes looking:

- **Nested binders.** The hierarchy is flat: org → binder → record.
- **Saved views.** A binder remembers the filters *you* last used; there are no
  named, shareable views.
- **Automations.** No triggers or rules; the only event-driven behaviour is the
  notification set in §13.
- **Revision history.** Events record that a status or assignee changed, not
  what a description used to say.
- **Email entry.** Inbound mail has a shape in the schema (`email_in` comments,
  triaged on arrival) but no transport: nothing turns a real email into a record.
  Files are read (§11); mail isn't.
- **OCR.** A scanned PDF has no text to read, and Binders doesn't add any.
- **AI summaries and insights** as features. The model will summarize if asked,
  but there is no "summarize this binder" affordance and nothing watches for
  patterns.
- **Public search, public saved views, indexing controls.** Published pages are
  read-only and `noindex`, full stop.
- **Offline / local-first.** Server-rendered; `localStorage` holds a couple of
  UI preferences and nothing else.
- **Per-IP rate limiting** on public forms, and **custom fields** of any kind —
  Markdown is the flexible layer, by design.
