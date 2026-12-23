# Binders

**Run your business, simply.** A flexible workspace built out of two things: a
**binder** (a named collection) and a **record** (one thing the business keeps
track of). Clients, support tickets, bugs, documentation, suppliers, invoices
— all the same two nouns, and every record can do everything.

It's Sinatra with server-rendered ERB, ActiveRecord on SQLite or Postgres, one
`lib.css` and one `lib.js`. It's meant to stay small enough that you can read
the whole thing and build your own business on top of it.

This file is the tour. [`DOCS.md`](DOCS.md) is the manual: every model, scope,
verb, route and switch, and an honest list of what isn't built.

## Run it

```sh
sudo apt install ruby ruby-sinatra ruby-rackup ruby-webrick ruby-erubi \
  ruby-activerecord ruby-sqlite3 ruby-pg ruby-bcrypt ruby-rack-test ruby-minitest

bin/seed --reset    # demo data
bin/server          # http://localhost:4567
```

`bin/server` watches `app.rb`, `lib/` and `.env` and restarts itself when you save, so code changes need no manual restart (templates and assets already reload on their own). A file that fails to load leaves it waiting for the fix. `RELOAD=0 bin/server` runs a single process without watching; `RACK_ENV=production` does too.

Every seeded account uses the password `password123`:

| Account | Role | Sees |
|---|---|---|
| `demo@example.com` | Admin | everything, and can change the shape of the workspace |
| `ana@example.com` | Team | every binder and record, but not the team or the binder settings |
| `kai@example.com` | Team | the same, with one record freshly assigned to them |
| `client@example.com` | Guest | Harbor Coffee Co. and the support records linked to it |

| Variable | Default | |
|---|---|---|
| `DATABASE_URL` | `sqlite://data/binders.db` | `postgres://user:pass@host/db` switches to Postgres. SQLite runs in WAL mode. |
| `SMTP_URL` | unset | `smtp://user:pass@host:587` sends email for real. Without it, emails go to `data/mail/`, and admins can read them at `/dev/mail`. |
| `MAIL_FROM`, `APP_URL` | `no-reply@…`, `http://localhost:4567` | Sender address, and the base URL used for links in emails. |
| `OPENAI_API_KEY` | unset | Turns on free-form omnibar requests and the AI half of the message filter. Read from `.env` (gitignored) or the environment; no SDK gem needed. |
| `OPENAI_MODEL` / `BINDERS_AI_MODEL` | `gpt-5.6-luna` | The model for both. `BINDERS_AI_MODEL` wins, so a shared `OPENAI_MODEL` can stay as it is. |
| `OPENAI_BASE_URL` | `https://api.openai.com/v1` | Any endpoint that speaks the Responses API (Azure, a gateway). |
| `BINDERS_AI_EFFORT` | `low` | Reasoning effort; empty leaves it to the model's default. |
| `SESSION_SECRET` | generated into `data/` | Set this in production. |
| `UPLOADS_DIR` | `data/uploads` | |

## The model

- **A binder** is a name and the records in it. It also carries a *type*
  (general, people, work, docs) that its records inherit, its own **tags**, an
  optional **workflow** (statuses, in order), a default presentation, and
  whether guests can see it.
- **A record** has a title, a description, tags, a priority, an optional status
  from its binder's workflow, an assignee, a due date, a checklist, a list of
  records nested under it — its employees, its tasks, whatever the binder says a
  list holds — files and a discussion. **Every record can do all of it** — there is nothing to switch on
  first, and what a record hasn't got takes up no room on the page. There is no
  custom-field designer and no schema to draw. It lives inside its binder and is
  addressed through it — `/b/clients/r/harbor-coffee-co` — so two binders can
  each hold an "Onboarding".
- **Relationships are links in a description.** Paste another record's address
  mid-sentence — "raised by …", "blocked on …" — and the two records are
  related from then on; take it out and they aren't. The link reads as that
  record's own name, so the sentence explaining the relation *is* the relation.
  There is nothing to fill in and no list to maintain.
- **Publishing** is one switch on a binder, off until an admin turns it on; its
  records are public with it and private again when it is. It is not the same
  as sharing with a guest: a published page needs no account at all.
- **A mention** is someone's name in a description or a comment. It emails
  them, subscribes them, and leaves the record glowing on their lists until
  they have looked at it.
- **A template** is the Markdown a tag starts a record from: one per tag, per
  binder. A binder's vocabulary carries the *shape* of what it collects as
  well as the name of it.

## What's in it

- **Binders you create in seconds.** Name it, say what goes in it, done — that is the whole dialog. It opens as a plain list; tags, a workflow and who can see it are on its settings page, added once the work has shown what it needs. Nobody picks a "type": that only ever decided the colour, so each new binder takes the next colour along. A brand-new workspace arrives with a few example binders (Clients, Support, Engineering) so there is something to look at before anyone has typed anything.
- **Six presentations, one list.** List, board, table, calendar, gallery and markdown are the same records seen differently, picked from one dropdown. A binder only offers what it can draw: no workflow, no board to put columns in. Drag a card by its grip to another column to change its status, or within a column to reprioritize; the list view reorders the same way. The gallery leads each record with its first image, and the markdown view reads the whole binder as one document, top to bottom.
- **Templates that belong to a tag.** Give the *bug* tag the questions a bug should answer, and every bug starts with them. The template is applied when the record is created — through the form, the omnibar, a CSV import or the AI — and the new-record dialog fills itself in as soon as you pick the tag, so you can see what you are getting. Admins write them at `/b/:binder/templates`, one per tag in the binder's vocabulary.
- **A selection is a list, not a mode.** On a list or a table every row carries a checkbox and the whole presentation is one form: tick some (or all), then set a status, add a tag, assign them or move them to another binder in one go. A move is governed by the binder the records land in — a status or a tag it doesn't use is left behind — and a batch is all or nothing, so a record the change doesn't suit takes the whole thing down rather than leaving half of it applied.
- **Assignment with a comment.** *Assign* opens a dialog where you pick a team member and add a note. They get an email with the note and are subscribed to the record. Until they open it, the record glows on their board and list with "Assigned to you" and the comment. That highlight replaces in-app notifications.
- **The binders are the notification tray.** Name someone — `@ana`, `@ana-lima` or `@ana.lima` all reach Ana Lima — and they get an email, a subscription to the record, and the record glowing on every list and board they see it on, tagged "Mentioned you", until they open it. The dashboard tile for each binder carries a count of what is waiting on them there, assignments and mentions together, so "where do I need to be?" is answered by the binders themselves rather than by a bell with a number on it. An email address is not a mention, and you can't mention yourself.
- **Subscriptions.** Anyone can subscribe to a record and gets an email when its status changes, unless they made the change themselves. Creators and assignees are subscribed automatically.
- **Binders remember you.** Each binder keeps the filters and view you last used, and `/` opens the last binder you were in. The tile dashboard is always at `/dashboard`, linked from the logo.
- **Team is a platform concept, not a binder.** Admins invite people by email as Admin or Team under `/settings`. Deactivating someone turns off their sign-in, takes their records off their plate and removes them from assignment pickers; reactivating restores access.
- **Examples you can click around in.** The landing page shows a sample of what the same handful of parts makes — CRM, Product Management, Invoices, Content Calendar, Product Catalogue, Company Wiki — and each opens as a working preview at `/t/:key`, on the presentation that suits what it holds. They are samples, not starter kits: nothing in the app is created from them. A preview builds the binder and its records in memory and renders them through the *real* presentations, so you can switch between board, calendar, gallery and the rest — and click any record through to its own page, with its facts, its Markdown, its checklist, the list of records under it and the workflow it sits in. Each one is a binder's worth of records: a client with the people who work there, a bug with the tasks under it, an invoice with its lines, a product with its variants and its picture. Nothing is written, nothing is read, and no session is involved. Templates are a showcase, not a thing the app creates from: a new workspace still starts with the example binders.
- **A form anyone can fill in.** Open a binder's form and it takes one record from anyone with the link at `/f/:binder` — a customer reporting something, a prospect asking to be called, an employee filing a request. The form asks for a title, the details, a tag from the binder's own vocabulary and a contact address if the binder emails; never a status, a priority or an assignee. Submissions land at the top of the workflow, stamped `public form` in their provenance, and the team gets an email. The page reads nothing the binder holds — publishing and taking submissions are separate switches. A honeypot and a signed, time-stamped form token keep the obvious robots out.
- **Published pages, private by default.** A binder is the unit that gets published: publish it and it becomes a navigable collection, every record in it getting a page of its own at `/p/r/…`. Nothing smaller can be published on its own, so there is one switch to check. A visitor needs no account, and what they get is the content — title, status, tags, due date, Markdown, files, and links to other published records. Not the assignee, not the contact's address, not the discussion, not the history. Taking the binder back takes every record with it. Published pages carry `noindex`, so a link you hand out is not a page search engines crawl.
- **Guests, not a second product.** Invite someone from a record in a binder marked *shared* and they sign in to the same application. They see that record, the records linked to it, and nothing else — ordinary visibility rules rather than a separate client portal.
- **Detail pages** are a single scrolling page. A section nav sits on the left on desktop (along the top on phones) and highlights the section you're reading.
- **Edit in dialogs.** New, Edit, Configure, Assign and Invite open in a dialog. Without JavaScript they fall back to full pages.
- **Command bar.** It's docked at the bottom of every page; ⌘K / Ctrl+K or `/` focuses it. Typing searches records, binders and actions. Enter runs commands such as *open records*, *urgent support*, *last 10 clients*, *my records* or *new binder Suppliers*, and answers appear on the same page. Because binders are named by the people using them, the vocabulary isn't fixed: the subject of a command is resolved against your own binders. Results print into the page itself, not into a pop-up over it; only a form or a one-line reply stays docked in the bar. Anything else goes to the model when it's enabled. Drop a CSV on it to import, or other files to attach them.
- **Charts the model can't fake.** A distribution (*support by tag*, *records by assignee*) comes back as a donut with a legend: the model picks the grouping and the filters, and the server does the tallying through the same visibility scopes as any list, so the numbers are never the model's guess. A binder's own vocabulary fixes the colour of each label, so filtering never repaints the slices that survive.
- **The list on screen is the subject.** Whatever list you are looking at — a real binder page or a set the omnibar just printed — is what the next thing you type refers to. *only the urgent ones*, *just mine*, *now chart those by priority* all narrow what is already there instead of starting over. Built-in refinements run offline; anything else goes to the model, which is told what is on screen.
- **Answers that are lists, not prose.** A question filters can express (*urgent support*, *clients in onboarding*) comes back as a records list the server queried. One they can't — *anything about coffee, beans or opening hours?* — comes back as a **list block**: the model names the records it found with the read tools, mixed across binders, and the server re-fetches every id through that person's own scopes before rendering them in the same rows search uses.
- **AI that can't write on its own.** The model reads through the same permission scopes as the person asking, and is told each binder's statuses and tags so it can't invent a vocabulary. To change anything it renders a form: either a registered action prefilled, or a signed *custom form* made of registered actions. Every step re-checks permissions when it runs.
- **Filters that include time.** Every list takes a date range: which date (due, created, updated), a `from`, a `to`, either side on its own. A binder that schedules reads a bare range as due dates, anything else as when the record was created. A calendar is the same filter with a month's worth of range, navigated a month at a time.
- **Search narrows, then widens.** Every word has to match, so two words search narrower. When no record matches them all — a pile of near-synonyms, the shape a model reaches for — it falls back to matching any of them rather than reporting nothing.
- **Nothing is emailed out of a record.** The address on a record is who to invite as a guest, not somewhere to write to. Comments stay inside, and the only people told about one are the person holding the record and whoever subscribed to it — never the whole team. A guest writing in is triaged, and an urgent message arrives saying so.
- **No edit mode.** A record's name and description are typed where they are read, and saved as you type. Bold, italic and lists come from the keys you already use and from a bar over the selection; nobody has to know Markdown, though Markdown is still what gets stored. Status, priority, tags, who holds it and when it is due are each their own value in the panel beside the prose, and each one is the control for itself. Drop a file anywhere on the description and it attaches.
- **Drop a file and it reads it.** A spreadsheet, a PDF, a Markdown document or a text file dropped on the command bar is read — an `.xlsx` cell by cell, a PDF through its text, no gems and no service — and comes back as a proposal: these records, in this binder, or in a new binder it suggests when nothing fits. Nothing is written until you confirm it, the plan is signed so the page can't add to it, and each record goes in through the same action your own form would use, so a row the binder refuses is reported rather than forced. A CSV whose columns are a binder's columns still takes the deterministic path: matched by id, slug or title, no model involved.
- **Also:** Markdown descriptions with image drop and paste; CSV, JSON and Markdown export of any filtered binder, and CSV import matched by id, slug or title; imported records keep the name of the file they came from; and `bin/console`, a REPL with the whole domain loaded (`as "email"`, `visible(Record)`, `run :create_record, …`).

## How it's built

```
app.rb                     routes: thin, fragment-aware. /b/:binder, /b/:binder/r/:record, /p/… , /f/… , /t/… , /settings
lib/binders/models.rb      Binder and Record, `field` declarations, `visible_to` scopes
lib/binders/actions.rb     the verbs: one registry for forms, omnibar, AI and console
lib/binders/demo.rb        the example binders a new workspace starts with
lib/binders/templates.rb   the landing page's examples, previewed in memory
lib/binders/commands.rb    plain-language omnibar commands (no AI needed)
lib/binders/ai.rb          OpenAI tool loop: read tools + render blocks
lib/binders/charts.rb      distributions behind `chart` blocks (donut geometry + palette slots)
lib/binders/search.rb      FTS5 / tsvector behind one interface
lib/binders/csv_io.rb      import/export, per binder
lib/binders/forms.rb       public intake: what a stranger may send, and what is refused
lib/binders/extract.rb     spreadsheets, PDFs and documents, read with nothing but stdlib
lib/binders/mentions.rb    who was named, who hears about it, and what keeps glowing
lib/binders/message_filter.rb
lib/binders/mailer.rb      SMTP or local outbox
views/                     ERB with escape-by-default (<%= %> escapes, <%== %> is raw)
public/lib.css, lib.js     custom elements: <omni-bar> <kanban-board> <live-text> <md-editor> <drop-zone> …
test/journeys_test.rb      end-to-end user journeys (Rack::Test)
```

**Adding a field:** add the column in `lib/binders/database.rb` and a `field` line on the model. The form, CSV columns, AI schema and validation-safe params all come from that one declaration. Fields whose options depend on the binder (status, tags) are declared without options and filled in by `Record.fields_for(binder)`.

**Adding a verb:** call `Binders::Actions.define :name, title:, description:, roles:, params:` in `actions.rb`. It shows up in omnibar search, gets an auto-generated form at `/actions/name`, and becomes available to the AI and the console. A `params:` lambda that takes an argument receives the binder in context.

**Who sees what** is defined only in each model's `visible_to(membership)` scope. Lists, search, exports, the AI tools and file downloads all go through it. A guest's access is two lines of it.

## Tests

```sh
ruby -Itest test/journeys_test.rb
DATABASE_URL=postgres://localhost/binders_test ruby -Itest test/journeys_test.rb
```

The 51 journeys cover:

- an admin setting up a workspace and working a record end to end: a binder from the omnibar, a record with an embedded upload, tags checked against the binder's vocabulary, status history, a checklist, a link read from both ends, filtered export and a round-trip import
- a binder with no workflow behaving as a plain collection, and becoming a board when statuses are added
- every presentation a binder can draw, and a calendar navigated a month at a time
- a date range narrowing a list, and a bound nobody can read being ignored rather than raised
- a tag's Markdown template starting a new record, being written, used and cleared, and refusing a tag the binder doesn't have
- a filtered binder exported as one Markdown document
- every record being able to be assigned, scheduled, broken into steps and discussed, whatever binder it is in
- a checklist arriving only when somebody asks for one
- a record becoming a heading over other records: made from the list through the ordinary new-record dialog, addressed under the record it hangs off, read there rather than in the binder, exported either way, and deleted with the record it is on
- every example binder being drawn in a different colour, a kind that was asked for standing, and one nobody asked for taking the next along
- a list speaking the binder's own words for a list — its employees' workflow and tags, not its companies' — including what a move onto a list leaves behind, and a record that can't be put on a list it is already over
- remembered filters and views, the last binder becoming home, and list, board and table
- a selection tagged, moved to another binder and refused when the change doesn't suit it
- drag-and-drop reordering and moving cards between columns
- invites by email with roles, assignment with a comment, the "assigned to you" highlight, subscription emails, and deactivating and reactivating a team member
- a mention reaching the person named, glowing on their lists and counting on their dashboard until they look
- an email address not being a mention, a name nobody answers to reaching nobody, and nobody mentioning themselves
- a guest seeing their record and what's linked to it and nothing else, raising something new, and writing back
- the template gallery on the landing page, and a preview rendering real presentations over records that are never saved
- the landing page's AI section asking its own questions, in the shapes the assistant really answers in — and naming the verbs its buttons would run
- a generated form running one verb over a whole set, read when the button is pressed rather than when the form was made
- a record inside a preview opening on its own page, with its checklist and its place in the workflow
- a preview reading nothing from the database, even when a real record shares an id with one of its own
- a binder taking a record from a stranger through its public form, and refusing a robot, a stale token and an invented tag
- a binder being private until it is published, its records going public and private with it
- a published page carrying its own files but none of the team's business
- a record never emailing its contact, and a comment staying inside the team
- a name and a description typed into the page and saved as typed, and a blank name refused
- a record addressed through its binder, two binders holding the same slug, and the old address still landing
- edit-dialog fragments, markdown sanitizing, account, password and organizations
- the omnibar charting a distribution with no AI at all
- placeholder filters from a strict tool schema not hiding records, and invented statuses reported back
- search matching all words first, then any
- an AI list block spanning binders and dropping what's out of scope
- an AI chart block tallied by the server, with invented groupings dropped
- an AI-generated custom form, including a tampered plan being rejected
- a dropped spreadsheet read cell by cell, proposed as records, and confirmed into a binder
- an import proposal creating the binder it asked for, refusing a tampered plan, and reporting the row the vocabulary wouldn't take
- refinements narrowing whatever list is on screen
