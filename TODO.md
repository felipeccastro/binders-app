. setup binders email
. setup Github
. Permissions
. Postmark emails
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

- hide comments from view by default (remember choice)
    add toggle comments icon in top right corner
    centralize page
    attachments become round button in lower right corner of description
- remove due date from seed fields
    - remove Overdue and Due Soon from dashboard 
    - replace with Recent and Pinned (more binders-like)
- delete becomes archive icon in top right corner

- fields are only title/description/type/status at first
  type/status are only small inline tags (between title and description)
  description is bigger (half page), title in the top
  it looks like a text document for notes

a calm space to work on
but how much of that is an editor and how much of that is AI?
and is the initial page a prompt or an editor?
---------
things I could control there / things I'd like to do with those:
- invoices
one card per day, then copy from markdown
control sent/paid
- product
add one card with list, expand into many cards
- houses
extract picture/details from link, auto categorize using title etc
- loans
remind me in 3 months
- expenses
view how much I spent per type
- links
paste a bunch of links and ask AI to create cards for each
---------

- add attachments to the capture anything input
- extract picture/details from link, auto categorize using title etc
? ask AI for a specific card: aside column like comments but with chat for this card

Admin Binders:
. Register page
    . signup
    . Canonical Binder - Clients
- Help / support
    - contact support modal
    . Canonical Binder - Support
- Billing
    - generate repeat invoices
    . Canonical Binder - Finance
- Stripe setup

- Limits per tier (AI chats, uploads, cards)
    - free up to 300 cards

- Production environment
- Offsite Backup Backblaze
- Save attachments to Postgres or Backblaze
- Wire app domain

- show to Rachel

. Demo site
    . link from landing
    - readonly (save no changes)

Launch
- Hacker News
- Reddit
- Product Hunt