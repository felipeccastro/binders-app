Binders — the client tracker your clients can log into.

Direction: client operations for service businesses (agencies, consultancies,
studios, clinics, tutors, property managers). Today they glue together a
project board + invoice spreadsheet + email threads + a forms tool, or pay
$30-100/mo for HoneyBook/Dubsado/Copilot. Our wedge: every client card can
become a portal login. Pricing shape: charge staff seats; client logins
unlimited and free.

Decided (reverses some earlier notes below the line):
- KEEP formulas, rollups, repeat cards, automations — they power invoices
  ("total unpaid" rollup on the client card) and portal views.
- KEEP due dates prominent — client work runs on deadlines.
- The "calm text-document" feel stays as the product's texture, not a pivot.

Email — portal table stakes (clients live in email, not in our app)
- Postmark emails to portal clients & staff
    - new comment on your card -> email
    - status change -> email (notify all accounts on the card)
    - reply-by-email threads back in as a comment
- email-to-binder: forward an email, it becomes a card (also = invoice inbox)

Money — must exist before launch
- Stripe setup
- Limits per tier (AI chats, uploads, cards)
    - free up to 300 cards
    - client logins never count as seats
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

Portal & onboarding polish
- "invite your first client" moment after signup (portal-first onboarding)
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
- dashboard: add Recent and Pinned (alongside Overdue/Due Soon, not replacing)

AI
- use a stronger model for the workspace-build step (it's the first impression)
- add attachments to the capture anything input
- extract picture/details from link, auto categorize using title etc
- Automations -> Agent
? ask AI for a specific card: aside column like comments but with chat

Validation & launch
- show to Rachel
- show to 10 people who run client work (agency owners, consultants, tutors)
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
