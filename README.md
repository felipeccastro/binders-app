# Binders

A small operating system for a service business: **clients**, the **requests** you do for them, and the **agents** who do the work. It's Sinatra with server-rendered ERB, ActiveRecord on SQLite or Postgres, one `lib.css` and one `lib.js`. It's meant to stay small enough that you can read the whole thing and build your own business on top of it.

## Run it

```sh
sudo apt install ruby ruby-sinatra ruby-rackup ruby-webrick ruby-erubi \
  ruby-activerecord ruby-sqlite3 ruby-pg ruby-bcrypt ruby-rack-test ruby-minitest

bin/seed            # demo data; --reset to start over
bin/server          # http://localhost:4567
```

Sign in as `demo@example.com` / `password123`. Other seeded logins: `admin@example.com` (admin), `ana@example.com` (agent) and `client@example.com` (client portal).

| Variable | Default | |
|---|---|---|
| `DATABASE_URL` | `sqlite://data/binders.db` | `postgres://user:pass@host/db` switches to Postgres. SQLite runs in WAL mode. |
| `ANTHROPIC_API_KEY` | unset | Turns on free-form omnibar requests and the AI half of the message filter (`gem install anthropic`). |
| `BINDERS_AI_MODEL` | `claude-opus-5-5` | |
| `SESSION_SECRET` | generated into `data/` | Set this in production. |
| `UPLOADS_DIR` | `data/uploads` | |

## What's in it

- **Home.** Clients, Requests and Agents appear as binder dividers above a "How can we help?" omnibar, with notifications and work that needs attention underneath. Agents get the same home page scoped to their own book (themselves plus their direct reports). Clients get a portal with their profile, their requests, their agent and a message thread.
- **Omnibar.** Typing searches agents, clients, requests and actions with full-text search (FTS5 on SQLite, `tsvector` on Postgres). Pressing Enter runs it as a command, and the answer renders on the same page, not as a chat thread: *last 10 clients*, *urgent requests*, *clients in onboarding*, *create agent Ana Lima*, *new request Logo for Harbor*. Anything else goes to Claude when it's enabled. You can drop CSVs onto the omnibar to import them, or other files to attach them. It stays at the top of every page and can be collapsed.
- **AI that can't write on its own.** Claude gets read-only domain tools (search, list, get) that go through the same permission scopes as the person asking. To change anything it renders a form: either a registered action prefilled, or a generated *custom form* whose steps are registered actions. Custom-form plans are signed, so the browser can't edit them, and every step re-checks permissions when it runs.
- **Details pages** use a horizontal tab nav. Clients: overview, onboarding steps, requests, documents, messages, pipeline history. Requests: overview, tasks, attachments, history. Agents: profile, clients, requests, private documents, team, history.
- **Markdown descriptions** with write/preview. You can drop or paste images straight into the editor. Rendering is escaped and only allows safe URLs.
- **Messaging with a filter.** Outgoing messages that contain card numbers, SSNs or credentials are held for a second look. Promises and hostile tone get a warning. Incoming client messages are triaged, and urgent ones notify the agent.
- **Import/export.** Every list exports its current filtered view as CSV or JSON. CSV imports go through the same actions as the UI.
- **Profile.** Contact details, password, and organizations (create, switch, leave).
- **Console.** `bin/console` opens IRB with every model loaded plus helpers: `as "email"`, `visible(Client)`, `run :create_agent, name: "Bo"`, `search "logo"`, `sql "…"`.

## How it's built

```
app.rb                     routes: thin, fragment-aware
lib/binders/models.rb      entities, `field` declarations, `visible_to` scopes
lib/binders/actions.rb     the verbs: one registry for forms, omnibar, AI and console
lib/binders/commands.rb    plain-language omnibar commands (no AI needed)
lib/binders/ai.rb          Claude tool loop: read tools + render blocks
lib/binders/search.rb      FTS5 / tsvector behind one interface
lib/binders/csv_io.rb      import/export
lib/binders/message_filter.rb
views/                     ERB with escape-by-default (<%= %> escapes, <%== %> is raw)
public/lib.css, lib.js     custom elements: <omni-bar> <tab-nav> <md-editor> <drop-zone> …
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

The journeys cover: an admin running the business end to end; an agent limited to their own book; a client using the portal while the message filter holds a leaked card number; profile and organizations; and an AI-generated custom form, including a tampered plan being rejected.
