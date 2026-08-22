
. remove due date
. add recent and pinned
. search description
. portal
. bugs
. support
. SECRET_KEY
. stripe
. tiers
. postgres
. logo
. starter
. backblaze
. stripe test
. stripe brl/usd price ids
- archive/restore
- backup
- launch
---

. fix markdown <p>
. hide notifications from free
. block public form from free
. remove assignee from free

. ask user where did he come from
. put credit AI
. better description, hide comments, move activity below
. bigger mobile menu
. google analytics
. kanban be by status by default
. view type sort by looks like code

. migrate this tasklist to Binders

- reminders as first class
- remind this exists in a week if I haven't changed
- remind me to clean fireplace twice a year
  popup reminder and not go away until action

Binders — the client tracker your clients can log into.

Direction: client operations for service businesses (agencies, consultancies,
studios, clinics, tutors, property managers). Today they glue together a
project board + invoice spreadsheet + email threads + a forms tool, or pay
$30-100/mo for HoneyBook/Dubsado/Copilot. Our wedge: every client card can
become a portal login. Pricing shape: charge staff seats; client logins
unlimited and free.

Decided (reverses some earlier notes below the line):
- Product stays horizontal; MARKETING leads with the portal. The wedge is a
  sequence, not a TAM cap — it picks who we reach first, not who we can ever
  serve. (Fable + ChatGPT converged on this; the only real disagreement was
  what the homepage says.)
- KEEP formulas, rollups, automations — they power invoices ("total unpaid"
  rollup on the client card) and portal views. Client-visible numbers must be
  deterministic, never AI-computed on demand.
- ...but FREEZE the formula surface: no lookups, no pivots, no nested
  formulas, no charts. Refuse the Airtable rabbit hole.
- Due date is NOT a built-in card attribute. A binder that runs on deadlines
  declares a date field (templates ship "Due date"); the card itself stays
  title/description/status/assignee. Repeat cards, the due_date_reached
  trigger, the set_due_offset action, and the nightly overdue/due-soon scan
  all went away with it.
- The "calm text-document" feel stays as the product's texture, not a pivot.

Email — portal table stakes (clients live in email, not in our app)
- Postmark emails to portal clients & staff
    - new comment on your card -> email
    - status change -> email (notify all accounts on the card)
    - reply-by-email threads back in as a comment
- email-to-binder: forward an email, it becomes a card (also = invoice inbox)

Money — must exist before launch
. Stripe setup (Checkout + Customer Portal + webhook; sandbox keys in .env)
- capability tiers, not card caps as the headline:
    shipped as TWO tiers, flat per workspace — Free (solo) and Team ($20/mo,
    any size). No Pro tier, and not per-seat; the paywall is people (staff
    seats + client logins), never card counts. Pro and per-seat pricing below
    are still open questions, not decisions.
    Free — core editing, generous card allowance, basic AI
    Pro — heavy AI (chats, tidy, housekeeping) + power features, so solo
          pros who never invite a client still have a reason to pay
    Team — client accounts, members, permissions
    - card caps only as a backstop; client logins never count as seats
- price Team at $19-49 per staff seat; don't underprice — $9 signals toy,
  incumbents charge $30-100, and trust wins this market, not cheap
- Billing: generate repeat invoices
    . Canonical Binder - Finance

Trust — before people move client data in
- Archived view
- restore option
- Save attachments to Postgres or Backblaze
- Offsite Backup Backblaze
- Help / support
    - contact support modal
    . Canonical Binder - Support

Portal experience — the client view is a product, not the staff UI with holes
The client logs in weekly to answer: what's the status? what do you need from
me? what do I owe? where are my files? Design the portal as those 4 answers.
. client home page (dashboard): /w/<slug>/home — "Hi Chris — here's where
  everything stands", their projects + statuses, recent updates, files.
  Fixed layout from their card + one-hop data, zero configuration.
  (open invoices waits on invoices existing)
. Assigned to Me / Recent / Pinned (clients can pin now — same button)

. "Needs your attention" block at top: cards assigned to the client — the
  portal does the chasing, not your inbox
    - also catch a "waiting on client" status (no such category today)
. "since your last visit" activity feed: status changes, messages, files on
  their cards, their own actions filtered out
    - actually scope it to "since last visit"; same rendering -> digest email

- workspace branding on client-facing views: logo + accent color (agencies
  won't send clients into someone else's product; keep the small footer badge)
- magic-link sign-in for clients (they log in monthly, they WILL forget
  passwords; invites are already email-based)
- client language: comments -> "Messages" on the card itself (the home feed
  already says it); don't leak internal status names ("Blocked") — nudge
  client-friendly names when portal is on, or show the status category
    . a single "Your files" area across all their cards (on the home page)
- later: approvals — a card in "Waiting on approval" shows the client an
  Approve button (proofs, quotes, invoices — one primitive covers all)
Top two for the launch window: client home page + "needs your attention" — both
landed; what's left here is branding, magic links and client language.

Portal & onboarding polish
- "invite your first client" moment after signup (portal-first onboarding)
- "Powered by Binders" badge on client-facing portal views (free tier) —
  every client who logs in is a prospect; this is the distribution loop
  (how Calendly/HoneyBook grew)
- public read-only share link for a binder (viral loop)
- Notify all accounts in this card when changed to status (in-app; email above)
- hide comments from view by default (remember choice)
    add toggle comments icon in top right corner
    centralize page
    attachments become round button in lower right corner of description
- delete becomes archive icon in top right corner
- Cmd S "smart saves" (with blinking icon color)

Calm feel (texture, not a separate product)
- fields are only title/description/type/status at first
  type/status are only small inline tags (between title and description)
  description is bigger (half page), title in the top
  it looks like a text document for notes
- a single "tidy" AI button that decides how to tidy
  (rephrase for more professional content)
- dashboard: add Recent and Pinned (it's down to Status summary + Assigned to
  me since Overdue/Due Soon were removed)

AI
- use a stronger model for the workspace-build step (it's the first impression)
- suggested AI before ambient AI: notice → ask → one-click Apply ("4 cards
  could be merged", "this looks done", "duplicate sections") — then graduate
  only safe janitor behaviors (formatting, linking, archiving) to ambient.
  Many tiny reliable behaviors, not one do-everything agent.
- add attachments to the capture anything input
- extract picture/details from link, auto categorize using title etc
- Automations -> Agent
? ask AI for a specific card: aside column like comments but with chat

Validation & launch
- show to Rachel
- show to 10 people who run client work (agency owners, consultants, tutors)
- pitch both one-liners to each: "a calm AI workspace that keeps itself
  organized" vs "the client tracker your clients can log into" — whichever
  gets "what does it cost / can I try it" (not polite nodding) wins the
  homepage; rewrite the landing accordingly
- seed the demo to tell the portal story: an agency with clients, one card
  portal-enabled, so a visitor sees "what my client would see" in 60 seconds
. Demo site
    . link from landing
    - readonly (save no changes)
. Production environment
. Wire app domain
- Launch story: "I built a client tracker where every client row can log in"
    - Hacker News
    - Reddit
    - Product Hunt

Later / ideas
- paste a bunch of links and ask AI to create cards for each
- invoices: one card per day, copy from markdown, control sent/paid
- expenses: view how much I spent per type
- houses: extract picture/details from link
- loans: remind me in 3 months

Done
. setup binders email
. setup Github
. Permissions
. Postmark emails (invites)
. Forms - single public form
. AI tools for creating/updating
. auto update cards
. Settings: dark mode
. Forgot password
. Rate limiting
. Settings: change password
. Security
. Terms of Service and Privacy Policy
. Google Signup
. Documentation
. Postgres (different port from default)
. Peewee Migrations
. Landing Page
. login and remember (PWA)
. new workspace name unique (& blank template default)
. update favico to B
. import create fields on demand
. AI landing page creator
. Performance test (large seed)
    . open one card per page instead of load all
. add Demo button to landing page
. Register page
    . signup
    . Canonical Binder - Clients

Principles (advice, 2026-07-31)
- The portal is a hypothesis, not a religion. Talk to 10 client-work people
  THIS WEEK, before building email/Stripe. If they shrug at the portal but
  light up at something else, follow the light.
- Paywall = the portal, not card count. Free for solo/internal use; paid the
  moment you invite your first client. Charges for the differentiator, and
  every paying customer validates the bet.
- Niche down one more level for launch: pick ONE vertical (whichever the 10
  conversations respond to). Vertical landing pages (same template, different
  words/mock) + comparison pages ("Binders vs Dubsado") for high-intent search.
- The scoping logic is the entire brand now. One cross-client leak is
  company-ending. Adversarial test suite for visible_card_ids / one-hop rule:
  every route and surface (search, exports, attachments, notifications, AI RAG
  context) tried as a client. Do a client-role security pass before launch.
- Instrument the moment of truth: workspace created -> first client card ->
  first invite sent -> client logged in. If tracking one thing: invites sent.
- Set a launch date (~6 weeks) and let it cut scope. Email + Stripe are
  required; most of "portal polish" and "calm feel" is not. Anything that
  doesn't serve "a stranger pays for the portal" slips past the date.
- Honesty guardrail: HoneyBook/Dubsado bundle contracts, scheduling, payment
  collection. Sell "your ops board, where clients can log in" — not "a
  HoneyBook replacement" — until the invoicing story is real.
- Mom Test the 10 conversations: ask what they use today and what it costs
  BEFORE showing anything. "Would you pay?" lies; "what do you pay now?"
  doesn't. Pitch only after.
- Do things that don't scale: personally migrate the first ~10 customers'
  spreadsheets (white-glove onboarding). It converts, and it teaches exactly
  where the import wizard hurts.
- Start the audience before the launch: post the build as you go (the
  "Binders tracks its own signups in Binders" dogfooding story is good
  material), so HN/PH day isn't day one of audience-building.
- Answer every support message personally and fast at this stage — early
  users' requests are the roadmap, and small businesses buy from people
  they trust.
