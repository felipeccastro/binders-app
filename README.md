# Binders

A small operating system for a service business: **clients**, the **requests** you do for them, and the **team** that does the work. It's Sinatra with server-rendered ERB, ActiveRecord on SQLite or Postgres, one `lib.css` and one `lib.js`. It's meant to stay small enough that you can read the whole thing and build your own business on top of it.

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
| `demo@example.com` | Admin | everything |
| `support@example.com` | Support | `help` requests, plus their own clients and work |
| `engineer@example.com` | Engineering | `bug` and `feature` requests, plus their own work; one request is freshly assigned to them |
| `client@example.com` | Client | the client portal for Harbor Coffee Co. |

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

## What's in it

- **Requests board.** Requests open as a kanban board with Backlog, Triage, In progress, Blocked and Done columns; Cancelled and Archived requests appear only in the list view when you filter for them. Drag a card by its grip to another column to change its status, or within a column to reprioritize. The list view can be reordered the same way. Tags are picked from Feature, Bug and Help.
- **Assignment with a comment.** *Assign* opens a dialog where you pick a team member and add a note. They get an email with the note and are subscribed to the request. Until they open it, the request glows on their board and list with "Assigned to you" and the comment. That highlight replaces in-app notifications.
- **Subscriptions.** Anyone can subscribe to a request and gets an email when its status changes, unless they made the change themselves. Creators and assignees are subscribed automatically.
- **Lists remember you.** Each list keeps the filters and view you last used, and `/` opens the last list you were on. The tile dashboard is always at `/dashboard`, linked from the logo. Clients default to the *Active* list; *Leads* switches to a pipeline board (Lead → Qualified → Proposal → Onboarding); *All* shows everything. Requests have an *Assigned to me* filter.
- **Team.** Admins invite people by email with a role: Admin, Support or Engineering. The role decides which requests a person sees beyond their own and their reports' work. Deactivating someone turns off their sign-in and removes them from assignment pickers; reactivating restores both. Client portal access is an emailed invite too.
- **Detail pages** are a single scrolling page. A section nav sits on the left on desktop (along the top on phones) and highlights the section you're reading.
- **Edit in dialogs.** Edit, New, Assign and Invite open in a dialog. Without JavaScript they fall back to full pages.
- **Command bar.** It's docked at the bottom of every page; ⌘K / Ctrl+K or `/` focuses it. Typing searches clients, requests, team members and actions. Enter runs commands such as *my requests*, *urgent requests*, *clients in onboarding* or *add team member Ana Lima*, and answers appear on the same page. Typing *requests by tag* or *clients by status* draws a chart. Results print into the page itself, not into a pop-up over it; only a form or a one-line reply stays docked in the bar. Anything else goes to the model when it's enabled. Drop a CSV on it to import, or other files to attach them.
- **Charts the model can't fake.** A distribution (*make a chart of the tag split*, *how is work split across the team?*) comes back as a donut with a legend: the model picks the entity, the grouping and the filters, and the server does the tallying through the same visibility scopes as any list, so the numbers are never the model's guess. Five colour-blind-safe series colours in both themes, then an *other* bucket.
- **The list on screen is the subject.** Whatever list you are looking at — a real list page or a set the omnibar just printed — is what the next thing you type refers to. *only the urgent ones*, *just mine*, *now chart those by priority*, *which of those is the oldest?* all narrow what is already there instead of starting over. Built-in refinements run offline; anything else goes to the model, which is told what is on screen.
- **Answers that are lists, not prose.** A question filters can express (*urgent requests*, *clients in onboarding*) comes back as a records list the server queried. One they can't — *anything about coffee, beans or opening hours?* — comes back as a **list block**: the model names the records it found with the read tools, mixed across clients, requests and team members, and the server re-fetches every id through that person's own scopes before rendering them in the same rows search uses.
- **AI that can't write on its own.** The model reads through the same permission scopes as the person asking. To change anything it renders a form: either a registered action prefilled, or a signed *custom form* made of registered actions. Every step re-checks permissions when it runs.
- **Search narrows, then widens.** Every word has to match, so two words search narrower. When no record matches them all — a pile of near-synonyms, the shape a model reaches for — it falls back to matching any of them rather than reporting nothing.
- **Messaging with a filter.** Outgoing messages that contain card numbers, SSNs or credentials are held for a second look. Incoming client messages are triaged, and urgent ones email the client's owner.
- **Also:** Markdown descriptions with image drop and paste; CSV/JSON export of any filtered list, and CSV import; a profile page for contact details, password and organizations; and `bin/console`, a REPL with every model loaded (`as "email"`, `visible(Request)`, `run :assign_request, …`).

## How it's built

```
app.rb                     routes: thin, fragment-aware
lib/binders/models.rb      entities, `field` declarations, `visible_to` scopes
lib/binders/actions.rb     the verbs: one registry for forms, omnibar, AI and console
lib/binders/commands.rb    plain-language omnibar commands (no AI needed)
lib/binders/ai.rb          OpenAI tool loop: read tools + render blocks
lib/binders/charts.rb      distributions behind `chart` blocks (donut geometry + palette slots)
lib/binders/search.rb      FTS5 / tsvector behind one interface
lib/binders/csv_io.rb      import/export
lib/binders/message_filter.rb
lib/binders/mailer.rb      SMTP or local outbox
views/                     ERB with escape-by-default (<%= %> escapes, <%== %> is raw)
public/lib.css, lib.js     custom elements: <omni-bar> <kanban-board> <tab-nav> <md-editor> <drop-zone> …
test/journeys_test.rb      end-to-end user journeys (Rack::Test)
```

**Adding a field:** add the column in `lib/binders/database.rb` and a `field` line on the model. The form, CSV columns, AI schema and validation-safe params all come from that one declaration.

**Adding a verb:** call `Binders::Actions.define :name, title:, description:, roles:, params:` in `actions.rb`. It shows up in omnibar search, gets an auto-generated form at `/actions/name`, and becomes available to the AI and the console.

**Who sees what** is defined only in each model's `visible_to(membership)` scope. Lists, search, exports, the AI tools and file downloads all go through it.

## Tests

```sh
ruby -Itest test/journeys_test.rb
DATABASE_URL=postgres://localhost/binders_test ruby -Itest test/journeys_test.rb
```

The 13 journeys cover:

- an admin running the business end to end
- remembered filters and views, and the last list becoming home
- drag-and-drop reordering and moving cards between columns
- invites by email with roles, Support vs Engineering scopes, assignment with a comment, the "assigned to you" highlight and subscription emails
- deactivating and reactivating a team member
- a team member limited to their own book
- a client using the portal while the message filter holds a leaked card number
- edit-dialog fragments
- profile and organizations
- an AI-generated custom form, including a tampered plan being rejected
