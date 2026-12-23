# Binders

**Run your business, simply.**

A workspace built out of two nouns. A **binder** is a named collection. A
**record** is one thing the business keeps track of. Clients, support tickets,
bugs, documentation, suppliers, invoices, the people who work at a client — all
the same two nouns, and every record can do everything.

No custom-field designer. No schema to draw. No per-binder features to switch on
before anybody can use it.

**[binders.app](https://binders.app) · [Click through the examples](https://binders.app/#examples) · [Pricing](#pricing) · [Licence](#licence)**

---

## The two nouns

- **A binder** is a name and the records in it. It carries its own **tags**, an
  optional **workflow** (statuses, in order), the presentation it opens on, and
  whether guests can see it. It also says what a *list* inside it holds — a
  clients binder holds clients, and a client's list holds employees, with their
  own statuses and their own tags.
- **A record** has a title, a description, tags, a priority, a status from its
  binder's workflow, an assignee, a due date, an address, a checklist, a list of
  records nested under it, files, and a discussion. Every record can do all of
  it; what a record hasn't got takes up no room on the page.
- **A relationship is a link in a description.** Paste another record's address
  mid-sentence — "raised by …", "blocked on …" — and the two records are related
  from then on; take it out and they aren't. The link reads as that record's own
  name, so the sentence explaining the relation *is* the relation.
- **A mention is someone's name** in a description or a comment. It emails them,
  subscribes them, and leaves the record glowing on their lists until they look.

## What it does

**One page per record, and no edit mode.** The name and the description are
typed where they are read and saved as you type; bold, italic and lists come
from the keys you already use. Status, priority, tags, who holds it and when it
is due each sit in the panel beside the prose, and each is the control for
itself. Drop a file anywhere on the description and it attaches.

**Six ways to read the same records.** List, board, table, calendar, gallery and
one long document, picked from a dropdown and remembered per binder per person.
A binder only offers what it can draw: no workflow, no board. Cards drag between
columns to change status.

**A command bar, docked at the bottom of every page.** ⌘K focuses it. Typing
searches records, binders and verbs. Enter runs things — *urgent support*, *last
10 clients*, *new binder Suppliers* — and the answer prints into the page you are
already on. The list on screen is the subject of whatever you type next: *only
the urgent ones*, *now chart those by priority*.

**An assistant that cannot write on its own.** It reads through the same
permission scopes as the person asking, and is told each binder's own vocabulary
so it cannot invent a status. Anything that would change something comes back as
a form, a table or a list with a button on it — a signed plan of registered
verbs, run in one transaction when you press it. One step can stand for a whole
set, so *invite every client at onboarding* is one verb over a filter rather than
ninety steps, and the set is read when the button is pressed.

**Your binders, in whatever you already work in.** Binders is an MCP server as
well as an app: make a key in Settings, point Claude Code (or anything else that
speaks MCP) at `/mcp`, and it gets nine tools — search, the binders, one binder,
the records, one record, a chart, the verbs your role allows, what each verb
takes, and running one. A key carries exactly one membership's reach, so it can
read and do precisely what you can, and nothing more.

```sh
claude mcp add --transport http binders https://binders.app/mcp \
  --header "Authorization: Bearer bnd_…"
```

**Charts it can't fake.** A distribution comes back as a donut with a legend:
the model picks the grouping, the server does the tallying, through the same
visibility scopes as any list.

**Drop a file and it reads it.** A spreadsheet, a PDF or a document dropped on
the bar is read — `.xlsx` cell by cell, a PDF through its text, no gems and no
service — and comes back as a proposal: these records, in this binder. Nothing is
written until you confirm it. A CSV whose columns are a binder's columns takes
the deterministic path instead: matched by id, then slug, then title.

**Three ways out, none of which implies another.** Invite a **guest** and they
sign in to the same app, seeing one record and what is linked to it. **Publish** a
binder and its records get public pages that need no account. Open a binder's
**form** and anyone with the link can file one record into it.

**Two skies.** Dark is the aurora — night, and the green-violet-magenta run
across it. Light is the hour after: snow holding the sky's faint green. It
follows your browser unless you pick one in Settings.

[`DOCS.md`](DOCS.md) is the manual: every model, scope, verb, route and switch,
and an honest list of what isn't built.

## Run it

```sh
sudo apt install ruby ruby-sinatra ruby-rackup ruby-webrick ruby-erubi \
  ruby-activerecord ruby-sqlite3 ruby-pg ruby-bcrypt ruby-rack-test ruby-minitest

bin/seed --reset    # a demo workspace: 3 binders, 55 records, 19 of them on lists
bin/server          # http://localhost:4567
```

No build step, no bundler, no asset pipeline: Sinatra with server-rendered ERB,
ActiveRecord on SQLite or Postgres, one `lib.css` and one `lib.js`. `bin/server`
watches the code and restarts itself when you save.

Every seeded account uses the password `password123`:

| Account | Role | Sees |
|---|---|---|
| `demo@example.com` | Admin | everything, and can change the shape of the workspace |
| `ana@example.com` | Team | every binder and record, but not the team or the settings |
| `kai@example.com` | Team | the same, with one record freshly assigned |
| `client@example.com` | Guest | Harbor Coffee Co. and the support records linked to it |

The variables worth knowing — the rest are in [`DOCS.md`](DOCS.md):

| Variable | Default | |
|---|---|---|
| `DATABASE_URL` | `sqlite://data/binders.db` | `postgres://user:pass@host/db` switches to Postgres |
| `SMTP_URL` | unset | without it, mail is written to `data/mail/` and admins read it at `/dev/mail` |
| `OPENAI_API_KEY` | unset | turns on free-form requests in the command bar |
| `SESSION_SECRET` | generated into `data/` | set this in production |

`bin/console` is a REPL with the whole domain loaded: `as "email"`,
`visible(Record)`, `run :create_record, title: "Acme"`.

## How it's built

```
app.rb                     routes: thin, fragment-aware
lib/binders/models.rb      Binder and Record, `field` declarations, `visible_to` scopes
lib/binders/actions.rb     the verbs: one registry for forms, the bar, the AI and the console
lib/binders/ai.rb          the tool loop: read tools in, render blocks out
lib/binders/mcp.rb         the MCP server: the same reach, through a key
lib/binders/templates.rb   the landing page's examples, built in memory
views/                     ERB, escape-by-default
public/lib.css, lib.js     one stylesheet, one script, custom elements
test/journeys_test.rb      57 end-to-end journeys (Rack::Test)
```

**Adding a field:** a column in `lib/binders/database.rb` and a `field` line on
the model. The form, the CSV columns, the AI schema and the whitelisted params
all come from that one declaration.

**Adding a verb:** `Binders::Actions.define :name, title:, description:, roles:,
params:`. It appears in command-bar search, gets a generated form at
`/actions/name`, and becomes available to the assistant and the console.

**Who sees what** lives only in each model's `visible_to(membership)` scope.
Lists, search, exports, the AI's tools and file downloads all go through it. A
guest's whole access is two lines of it.

```sh
ruby test/journeys_test.rb                                   # all of them
ruby test/journeys_test.rb -n test_a_guest_sees_their_record # one
```

## Pricing

| | | |
|---|---|---|
| **Free** | $0 | Up to 1,000 records. Every part of the app, hosted. |
| **Pro** | $10 per person, per month | Records without a limit, hosted and backed up. |
| **Self-Host** | $600 per year, per organization | Your server, your database, this source. |

One self-host licence covers the whole organization: every installation, every
person, every record, and every version released while it runs.

## Licence

**Source-available.** Read it, learn from it, change it, run it for yourself —
free, for as long as you like. Running a business on it needs a commercial
licence: **US$600 a year**, per organization.

Free use covers your own things, evaluation (including a company deciding
whether to buy), teaching, study and research, and use by charities, schools,
public research bodies and government institutions for their own work.
Commercial use is anything you do to earn money, or that a business does to run
itself.

The full terms are in [`LICENSE.md`](LICENSE.md) — written to be read rather than
survived. To buy a licence, or to ask about something it doesn't cover, open an
issue.

*Not a lawyer's licence and not legal advice: if you need certainty for a
compliance review, have counsel read it.*
