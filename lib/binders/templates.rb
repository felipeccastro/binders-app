# frozen_string_literal: true

module Binders
  # The examples on the landing page: what a binder can be, shown as six of
  # them. Each is a binder's configuration plus enough records to make the shape
  # legible — a sample of what the parts make, not a starter kit the app creates
  # from, and nothing here is ever written to the database. `/t/:key` builds the binder
  # and its records in memory and renders them through the real presentations,
  # so the preview is the product rather than a picture of it.
  module Templates
    # `accent` is the card's own colour on the landing page; `view` is the
    # presentation it opens on, which is already named the way a reader would.
    Template = Data.define(:key, :name, :tagline, :accent, :shows, :binder, :records) do
      def path = "/t/#{key}"
      def kind = binder[:kind]
      def view = binder[:view]
      def opens_on = view.capitalize
      def record(slug) = records.find { _1[:title].parameterize == slug }
    end

    # `in:` is an offset in days from the first of this month — negative for
    # something already past — so a calendar preview always has something in the
    # month it opens on. `list:` is the records nested under one: a client's
    # people, an invoice's lines, a document's sections. They are records in
    # their own right, in the binder's own words for what goes on a list.
    ALL = [
      Template.new(
        key: "crm", name: "CRM", tagline: "Relationships, the people behind them, a pipeline and views.",
        accent: "cyan",
        shows: ["Workflow", "Lists", "Relationships", "Email", "Views"],
        binder: { name: "Clients", kind: "people", view: "list",
                  description: "Every company we work with, and where each one stands.",
                  statuses: "lead, qualified, proposal, onboarding, active, churned",
                  tag_options: "prospect, customer, partner",
                  child_unit: "Employee", child_statuses: "new, active, left",
                  child_tag_options: "exec, day-to-day, billing" },
        records: [
          { title: "Harbor Coffee Co.", status: "active", tags: "customer", owner: "Ana Lima",
            body: "Three-location roaster. Packaging refresh shipped in March; now on the subscription build.\n\n" \
                  "- **Industry** Specialty coffee · 3 locations · 40 staff\n" \
                  "- **Contact** Priya Shah, operations\n- **Email** priya@harbor.test\n- **Phone** +1 555 0188\n" \
                  "- **Site** harbor.test\n- **Since** March 2024\n- **Plan** Retainer — 20 hours a month\n- **Renews** 1 April",
            list: [
              { title: "Priya Shah", status: "active", tags: "exec",
                body: "Operations lead. Signs off on anything that touches the shop floor.\n\n" \
                      "- **Role** Head of operations\n- **Email** priya@harbor.test\n- **Phone** +1 555 0188\n- **Based** Portland" },
              { title: "Marcus Hale", status: "active", tags: "day-to-day",
                body: "Runs the webshop day to day and files most of the tickets.\n\n" \
                      "- **Role** E-commerce manager\n- **Email** marcus@harbor.test\n- **Based** Portland" },
              { title: "Tess Okonjo", status: "new", tags: "billing",
                body: "Took over invoices in November. Prefers everything in writing.\n\n" \
                      "- **Role** Finance\n- **Email** accounts@harbor.test\n- **Terms** Net 30, by email" }
            ] },
          { title: "Fieldnote Legal", status: "active", tags: "customer", owner: "Riley Park",
            body: "Boutique firm. Intake forms are the whole relationship — keep them boring and working.\n\n" \
                  "- **Industry** Legal · 12 staff\n- **Contact** Dan Morris, partner\n- **Email** dan@fieldnote.test\n" \
                  "- **Phone** +1 555 0144\n- **Since** September 2024\n- **Plan** Project — phase two scoped",
            list: [
              { title: "Dan Morris", status: "active", tags: "exec",
                body: "Partner, and the only person who answers email after six.\n\n" \
                      "- **Role** Partner\n- **Email** dan@fieldnote.test\n- **Phone** +1 555 0144" },
              { title: "Alice Chen", status: "active", tags: "day-to-day",
                body: "Paralegal. Tests every intake form change before it goes live.\n\n" \
                      "- **Role** Senior paralegal\n- **Email** alice@fieldnote.test" }
            ] },
          { title: "Juniper Clinics", status: "proposal", tags: "prospect", priority: "high", owner: "Ana Lima",
            body: "Regional clinics weighing a patient-comms overhaul. Proposal out, decision expected this quarter.\n\n" \
                  "- **Industry** Healthcare · 6 clinics\n- **Contact** Dr. Nadia Rao\n- **Email** n.rao@juniper.test\n" \
                  "- **Worth** About 60k over a year\n- **Next step** Their board meets on the 18th",
            list: [
              { title: "Dr. Nadia Rao", status: "new", tags: "exec",
                body: "Clinical director, and the person the proposal has to convince.\n\n" \
                      "- **Role** Clinical director\n- **Email** n.rao@juniper.test" },
              { title: "Owen Bright", status: "new", tags: "billing",
                body: "Finance director. Asked for the three-year cost, not the monthly.\n\n" \
                      "- **Role** Finance director\n- **Email** o.bright@juniper.test" }
            ] },
          { title: "Lumen Studio", status: "onboarding", tags: "customer", owner: "Riley Park",
            body: "Kickoff done. Waiting on brand assets before the site build starts.\n\n" \
                  "- **Industry** Architecture · 8 staff\n- **Contact** Marco Reis\n- **Email** marco@lumen.test\n" \
                  "- **Since** This month\n- **Plan** Project — site, then a case-study tool",
            list: [
              { title: "Marco Reis", status: "new", tags: "exec",
                body: "Founder. Has opinions about typography, and they are usually right.\n\n" \
                      "- **Role** Founder\n- **Email** marco@lumen.test" },
              { title: "Hana Weiss", status: "new", tags: "day-to-day",
                body: "Studio manager, and the one who will keep the case studies up to date.\n\n" \
                      "- **Role** Studio manager\n- **Email** hana@lumen.test" }
            ] },
          { title: "Tidewater Dental", status: "active", tags: "customer", owner: "Kai Moreno",
            body: "Two practices sharing one booking system and, until last month, one password.\n\n" \
                  "- **Industry** Healthcare · 2 practices\n- **Contact** Dr. Elise Park\n- **Email** e.park@tidewater.test\n" \
                  "- **Since** January 2025\n- **Plan** Retainer — 8 hours a month",
            list: [
              { title: "Dr. Elise Park", status: "active", tags: "exec",
                body: "Principal dentist. Decides quickly and expects the same back.\n\n" \
                      "- **Role** Principal\n- **Email** e.park@tidewater.test" },
              { title: "Rob Mackie", status: "active", tags: "billing",
                body: "Practice manager across both sites.\n\n" \
                      "- **Role** Practice manager\n- **Email** rob@tidewater.test\n- **Invoices** Monthly, one per practice" }
            ] },
          { title: "Marrow & Sons", status: "qualified", tags: "prospect", owner: "Riley Park",
            body: "Third-generation hardware shop that wants to stop taking orders on paper.\n\n" \
                  "- **Industry** Hardware · 1 shop\n- **Contact** Ben Marrow\n- **Email** ben@marrowandsons.test\n" \
                  "- **Next step** Scope the counter workflow on site",
            list: [
              { title: "Ben Marrow", status: "new", tags: "exec",
                body: "Runs the shop his grandfather opened. Wary of anything with a subscription.\n\n" \
                      "- **Role** Owner\n- **Email** ben@marrowandsons.test" }
            ] },
          { title: "Atlas Outdoor", status: "lead", tags: "prospect",
            body: "Inbound from the trade show. Wants to talk about wholesale ordering.\n\n" \
                  "- **Industry** Outdoor equipment\n- **Contact** Nobody named yet\n- **Source** Trade show, booth 212\n" \
                  "- **Next step** Qualify on a call" },
          { title: "Paper Lantern Press", status: "lead", tags: "prospect", owner: "Ana Lima",
            body: "Small press after a shop front for their back catalogue.\n\n" \
                  "- **Industry** Publishing\n- **Contact** Wren Castellanos\n- **Email** wren@paperlantern.test\n" \
                  "- **Source** Referred by Copperline Bikes" },
          { title: "Copperline Bikes", status: "churned", tags: "partner",
            body: "Paused the rebuild and never came back. Still sends us work, which is why they are a partner.\n\n" \
                  "- **Industry** Retail · 2 shops\n- **Contact** Jo Vance\n- **Email** jo@copperline.test\n" \
                  "- **Was** Retainer — 10 hours a month\n- **Next step** Check in when spring stock lands",
            list: [
              { title: "Jo Vance", status: "left", tags: "exec",
                body: "Owner, and the reason three other clients found us.\n\n" \
                      "- **Role** Owner\n- **Email** jo@copperline.test" }
            ] }
        ]
      ),
      Template.new(
        key: "product", name: "Product Management", tagline: "Bugs, features, the work under each one, and a board.",
        accent: "violet",
        shows: ["Board", "Lists", "Checklists", "Tag templates", "Assignment"],
        binder: { name: "Product", kind: "work", view: "board",
                  description: "What we are building, what is broken, and who has it.",
                  statuses: "backlog, in_progress, review, shipped",
                  tag_options: "bug, feature, improvement",
                  child_unit: "Task", child_statuses: "todo, doing, done",
                  child_tag_options: "frontend, backend, design" },
        records: [
          { title: "Checkout fails on Safari 17", status: "in_progress", tags: "bug", priority: "urgent", owner: "Kai Moreno",
            steps: [["Reproduce in Safari 17", true], ["Find where the token is dropped", true], ["Fix and ship", false], ["Tell Harbor", false]],
            body: "## What happens\nThe payment token comes back empty.\n\n" \
                  "## Steps to reproduce\n1. Safari 17, private window\n2. Add anything to the cart\n3. Pay\n\n" \
                  "## Where it happens\nSafari 17.4 on macOS and iOS. Chrome and Firefox are fine.\n\n" \
                  "- **Reported by** Harbor Coffee Co.\n- **First seen** Three weeks before anyone reproduced it\n" \
                  "- **Cause** Partitioned storage: the token is written in one frame and read in another",
            list: [
              { title: "Hold the token in memory for the checkout", status: "done", tags: "frontend",
                body: "Shipped to staging on Tuesday. Loses the token on a refresh, which is the next problem." },
              { title: "DNS record for the first-party endpoint", status: "doing", tags: "backend",
                body: "The provider's beta needs a record on our side and an amendment on theirs." },
              { title: "Say something on the payment page", status: "todo", tags: "design",
                body: "Wording from support, not from us — they are the ones who hear it." },
              { title: "Test on a real iPhone, not the simulator", status: "doing", tags: "frontend",
                body: "The simulator keeps the old storage behaviour, which is why we missed this." }
            ] },
          { title: "Subscriptions for coffee beans", status: "in_progress", tags: "feature", priority: "high", owner: "Ana Lima",
            steps: [["Scope with Harbor", true], ["Billing and renewals", false], ["Skip and pause", false]],
            body: "Monthly and fortnightly, skip and pause.\n\n" \
                  "Harbor and two other customers have asked for it, and it is the whole reason Juniper is talking to us.\n\n" \
                  "- **Asked for by** Harbor Coffee Co., Tidewater Dental\n- **Depends on** The payment provider's subscription API\n" \
                  "- **Rough size** Two weeks once the Safari work lands",
            list: [
              { title: "Model plans, pauses and skips", status: "doing", tags: "backend",
                body: "A pause is a date range, not a status — that is the part worth getting right." },
              { title: "Checkout flow for a recurring order", status: "todo", tags: "frontend", body: nil },
              { title: "Dunning emails when a card fails", status: "todo", tags: "backend",
                body: "Nobody enjoys this one, and every subscription product needs it." },
              { title: "Plan picker", status: "todo", tags: "design",
                body: "Three plans, one recommended, no table." }
            ] },
          { title: "Attachments dropped from intake forms", status: "review", tags: "bug", priority: "high", owner: "Riley Park",
            steps: [["Reproduce", true], ["Fix", true], ["Confirm with Fieldnote", false]],
            body: "Reproduced on files over 8 MB: the upload finishes and the record never claims it.\n\n" \
                  "- **Reported by** Fieldnote Legal\n- **Affects** Intake forms\n- **Fix** In review",
            list: [
              { title: "Raise the limit to 25 MB", status: "done", tags: "backend", body: nil },
              { title: "Say what the limit is, before the upload", status: "doing", tags: "design", body: nil }
            ] },
          { title: "Wholesale prices show to everyone", status: "in_progress", tags: "bug", priority: "urgent", owner: "Kai Moreno",
            body: "The price list renders for anyone with the link.\n\n" \
                  "- **Reported by** Harbor Coffee Co.\n- **Affects** The shop\n" \
                  "- **Risk** Commercial, not technical — their retail customers can see trade prices" },
          { title: "Keyboard shortcuts for the board", status: "backlog", tags: "improvement",
            body: "Move a card without reaching for the mouse.\n\n- **Asked for by** Two customers and everyone internally" },
          { title: "Patient reminder texts", status: "backlog", tags: "feature", owner: "Ana Lima",
            body: "Juniper's whole proposal rests on this. Scope before promising a date.\n\n" \
                  "- **Asked for by** Juniper Clinics\n- **Unknowns** Which carrier, and who pays per message" },
          { title: "Overlapping booking slots", status: "backlog", tags: "bug", priority: "high",
            body: "Two practices sharing a calendar can double-book the same chair.\n\n" \
                  "- **Reported by** Tidewater Dental\n- **Affects** Bookings" },
          { title: "Faster search on large binders", status: "shipped", tags: "improvement", owner: "Kai Moreno",
            body: "Index rewrite landed; a 40k-record binder now searches in under 80 ms.\n\n" \
                  "- **Before** 1.2 s on the same binder\n- **Shipped** Last Thursday" },
          { title: "Dark mode contrast pass", status: "shipped", tags: "improvement", owner: "Riley Park",
            body: "Every pill and chip now clears AA.\n\n- **Checked** Both themes, all six presentations" },
          { title: "Seasonal banner, scheduled", status: "review", tags: "improvement", owner: "Riley Park",
            body: "A banner with a start and an end date, so nobody has to remember to take it down.\n\n" \
                  "- **Asked for by** Copperline Bikes" }
        ]
      ),
      Template.new(
        key: "invoices", name: "Invoices", tagline: "What you billed, line by line, and what is late.",
        accent: "mint",
        shows: ["Table", "Lists", "Due dates", "Date ranges", "Export"],
        binder: { name: "Invoices", kind: "general", view: "table",
                  description: "Every invoice we have sent, and whether the money has arrived.",
                  statuses: "draft, sent, paid, overdue", tag_options: "retainer, project, expenses",
                  child_unit: "Line", child_statuses: "", child_tag_options: "hours, fixed, expenses" },
        records: [
          { title: "#2041 — Harbor Coffee Co.", status: "paid", tags: "retainer", in: 1,
            body: "**£2,400** · March retainer. Paid on the nail, as usual.\n\n" \
                  "- **Billed to** Harbor Coffee Co.\n- **Terms** Net 30\n- **Paid** On the 9th, by transfer",
            list: [
              { title: "Retainer — 20 hours", tags: "hours", body: "**£2,000** · 20 × £100." },
              { title: "Extra design hours", tags: "hours", body: "**£400** · 4 hours on the packaging artwork." }
            ] },
          { title: "#2042 — Fieldnote Legal", status: "paid", tags: "project", in: 3,
            body: "**£6,800** · Intake form rebuild, second of three stages.\n\n" \
                  "- **Billed to** Fieldnote Legal\n- **Terms** Net 14\n- **Paid** Two days early",
            list: [
              { title: "Stage two — build", tags: "fixed", body: "**£6,000** · Agreed in the appendix." },
              { title: "Accessibility audit", tags: "fixed", body: "**£800** · Third-party, rebilled at cost." }
            ] },
          { title: "#2043 — Lumen Studio", status: "sent", tags: "project", in: 9,
            body: "**£3,150** · Kickoff and discovery. Net 30 from the 2nd.\n\n" \
                  "- **Billed to** Lumen Studio\n- **Terms** Net 30\n- **Sent** On the 2nd",
            list: [
              { title: "Discovery workshop", tags: "fixed", body: "**£1,800** · Two days, both founders in the room." },
              { title: "Research and write-up", tags: "hours", body: "**£1,200** · 12 hours." },
              { title: "Travel", tags: "expenses", body: "**£150** · Train, both days." }
            ] },
          { title: "#2044 — Copperline Bikes", status: "overdue", tags: "retainer", priority: "urgent", in: -6,
            body: "**£1,200** · February retainer. Two reminders sent; worth a phone call.\n\n" \
                  "- **Billed to** Copperline Bikes\n- **Terms** Net 30\n- **Overdue by** 6 days\n- **Chased** Twice, by email",
            list: [
              { title: "Retainer — 10 hours", tags: "hours", body: "**£1,000** · 10 × £100." },
              { title: "Domain renewal", tags: "expenses", body: "**£200** · Three years, rebilled at cost." }
            ] },
          { title: "#2045 — Juniper Clinics", status: "draft", tags: "project", in: 16,
            body: "**£9,400** · Waiting on the signed proposal before this goes out.\n\n" \
                  "- **Billed to** Juniper Clinics\n- **Blocked on** Signature\n- **Terms** 50% up front",
            list: [
              { title: "Phase one — comms audit", tags: "fixed", body: "**£4,200**" },
              { title: "Phase two — build", tags: "fixed", body: "**£5,200** · Starts when phase one signs off." }
            ] },
          { title: "#2046 — Atlas Outdoor", status: "sent", tags: "expenses", in: 12,
            body: "**£380** · Travel for the trade show, rebilled at cost.\n\n" \
                  "- **Billed to** Atlas Outdoor\n- **Terms** Net 14",
            list: [
              { title: "Flights", tags: "expenses", body: "**£240**" },
              { title: "Stand materials", tags: "expenses", body: "**£140**" }
            ] },
          { title: "#2047 — Harbor Coffee Co.", status: "draft", tags: "retainer", in: 22,
            body: "**£2,400** · April retainer. Goes out on the first.\n\n" \
                  "- **Billed to** Harbor Coffee Co.\n- **Terms** Net 30",
            list: [{ title: "Retainer — 20 hours", tags: "hours", body: "**£2,400** · The new rate, agreed in March." }] },
          { title: "#2048 — Tidewater Dental", status: "sent", tags: "retainer", in: 14,
            body: "**£960** · March retainer, split across both practices.\n\n" \
                  "- **Billed to** Tidewater Dental\n- **Terms** Net 30\n- **Note** One invoice, two cost centres",
            list: [
              { title: "Harbourside practice", tags: "hours", body: "**£480** · 4 hours." },
              { title: "Old Mill practice", tags: "hours", body: "**£480** · 4 hours." }
            ] },
          { title: "#2049 — Marrow & Sons", status: "draft", tags: "project", in: 26,
            body: "**£2,800** · Counter workflow, phase one. Not sent until they have seen the scope.\n\n" \
                  "- **Billed to** Marrow & Sons\n- **Terms** 50% up front" }
        ]
      ),
      Template.new(
        key: "calendar", name: "Content Calendar", tagline: "Campaigns, the pieces they are made of, on the month they land.",
        accent: "amber",
        shows: ["Calendar", "Lists", "Scheduling", "Workflow", "Assignment"],
        binder: { name: "Marketing", kind: "work", view: "calendar",
                  description: "What goes out, when, and who is writing it.",
                  statuses: "idea, drafting, scheduled, published",
                  tag_options: "blog, email, social, launch",
                  child_unit: "Asset", child_statuses: "todo, drafting, ready",
                  child_tag_options: "copy, design, video" },
        records: [
          { title: "Subscriptions launch announcement", status: "scheduled", tags: "launch", priority: "high", in: 11, owner: "Ana Lima",
            steps: [["Draft the email", true], ["Screenshots", true], ["Schedule the send", false]],
            body: "Goes out the morning the feature ships. Email first, social an hour later.\n\n" \
                  "- **Audience** Every customer on a retainer\n- **Channel** Email, then social\n" \
                  "- **Depends on** The subscription build shipping",
            list: [
              { title: "Announcement email", status: "ready", tags: "copy", body: "Written, proofread, and in the queue." },
              { title: "Three product screenshots", status: "ready", tags: "design", body: "Light and dark, both." },
              { title: "Social cut-down", status: "drafting", tags: "copy", body: "Two sentences and a link." },
              { title: "30-second demo clip", status: "todo", tags: "video", body: "Screen recording, no voiceover." }
            ] },
          { title: "March customer newsletter", status: "published", tags: "email", in: 1,
            body: "Three customer stories and the roadmap.\n\n- **Sent to** 1,840 people\n- **Open rate** 38% — the best one yet\n- **Clicks** 412" },
          { title: "“How Harbor runs three cafés on one binder”", status: "drafting", tags: "blog", in: 6, owner: "Riley Park",
            body: "Interview done, 1,200 words drafted. Needs Priya's sign-off before it goes up.\n\n" \
                  "- **Interviewee** Priya Shah, Harbor Coffee Co.\n- **Length** 1,200 words\n- **Blocked on** Their sign-off",
            list: [
              { title: "Transcript", status: "ready", tags: "copy", body: "Forty minutes, lightly edited." },
              { title: "Photos of the Portland café", status: "drafting", tags: "design", body: "Shot on the 4th; picking three." },
              { title: "Pull quotes", status: "todo", tags: "copy", body: nil }
            ] },
          { title: "Pricing page rewrite", status: "drafting", tags: "launch", in: 8, owner: "Kai Moreno",
            body: "Shorter, three plans, no table. Copy with the designer.\n\n" \
                  "- **Why** The table answered questions nobody asked\n- **With** Design, this week",
            list: [
              { title: "Plan names and the one-liners", status: "drafting", tags: "copy", body: nil },
              { title: "Page design", status: "todo", tags: "design", body: "Three cards, one recommended." }
            ] },
          { title: "Webinar: getting started in an hour", status: "idea", tags: "social", in: 19,
            body: "Live walkthrough, questions at the end, recording on the site afterwards.\n\n" \
                  "- **Format** 40 minutes and 20 of questions\n- **Host** Not decided" },
          { title: "Case study — Fieldnote Legal", status: "idea", tags: "blog", in: 24,
            body: "Intake forms cut their admin in half. Ask Dan for the numbers.\n\n- **Needs** Their numbers, and a quote" },
          { title: "Spring stock announcement", status: "scheduled", tags: "email", in: 17, owner: "Ana Lima",
            body: "For Copperline, whose season starts in March.\n\n- **Audience** Their mailing list, through their own sender" },
          { title: "Product changelog, March", status: "published", tags: "blog", in: 2,
            body: "Everything that shipped, in the words of whoever it was for.\n\n- **Entries** 11\n- **Written by** Whoever shipped it" },
          { title: "Conference talk proposal", status: "idea", tags: "social", in: 27,
            body: "“Software you can read”: the case for building small.\n\n- **Deadline** The 28th\n- **Length** 300-word abstract" }
        ]
      ),
      Template.new(
        key: "catalogue", name: "Product Catalogue", tagline: "Photos, specs, variants and prices, as a gallery.",
        accent: "pink",
        shows: ["Gallery", "Lists", "Files", "Document", "Tags"],
        binder: { name: "Catalogue", kind: "general", view: "gallery",
                  description: "Everything we sell, with the words and pictures we sell it in.",
                  statuses: "", tag_options: "beans, equipment, merch",
                  child_unit: "Variant", child_statuses: "", child_tag_options: "" },
        records: [
          { title: "Harbor House Blend", tags: "beans", cover: "house-blend",
            body: "Brazil and Ethiopia, medium roast. Chocolate and orange. Roasted Tuesdays, shipped Wednesdays.\n\n" \
                  "- **From** £11.00\n- **Roast** Medium\n- **Tastes of** Chocolate, orange, a little hazelnut\n- **Best for** Everything",
            list: [
              { title: "250 g, whole bean", body: "**£11.00** · The one most people start with." },
              { title: "1 kg, whole bean", body: "**£24.00** · Works out cheaper by the cup." },
              { title: "1 kg, ground for filter", body: "**£24.00** · Ground the morning it ships." }
            ] },
          { title: "Single Origin — Yirgacheffe", tags: "beans", cover: "yirgacheffe",
            body: "Washed Ethiopian, picked in November. Jasmine, bergamot, a long finish.\n\n" \
                  "- **From** £16.00\n- **Roast** Light\n- **Tastes of** Jasmine, bergamot\n- **Best for** Filter, not espresso",
            list: [
              { title: "250 g, whole bean", body: "**£16.00**" },
              { title: "400 g, whole bean", body: "**£32.00** · The size the farm packs." }
            ] },
          { title: "Decaf, Swiss Water", tags: "beans", cover: "decaf",
            body: "Good enough that nobody asks whether it is decaf.\n\n" \
                  "- **From** £13.00\n- **Roast** Medium\n- **Process** Swiss Water, no solvents",
            list: [
              { title: "250 g, whole bean", body: "**£13.00**" },
              { title: "1 kg, whole bean", body: "**£26.00**" }
            ] },
          { title: "Pour-over kit", tags: "equipment", cover: "pour-over",
            body: "Dripper, carafe, 100 filters, and a card with the recipe on it.\n\n" \
                  "- **Price** £58.00\n- **Includes** Dripper, 600 ml carafe, filters, recipe card\n- **Makes** Two cups at a time",
            list: [
              { title: "Glass", body: "**£58.00** · The one in the photograph." },
              { title: "Ceramic", body: "**£64.00** · Holds its heat better; chips if you are careless." }
            ] },
          { title: "Burr grinder, hand", tags: "equipment", cover: "grinder",
            body: "Stainless burrs, 40 clicks. The one we use in the roastery.\n\n" \
                  "- **Price** £95.00\n- **Burrs** 38 mm stainless\n- **Settings** 40 clicks, filter to espresso" },
          { title: "Scales", tags: "equipment", cover: "scales",
            body: "0.1 g, a timer, and nothing else. No app.\n\n- **Price** £42.00\n- **Reads** 0.1 g to 2 kg" },
          { title: "Enamel mug", tags: "merch", cover: "mug",
            body: "350 ml, navy, with the harbour mark. Survives being dropped.\n\n- **Price** £14.00\n- **Holds** 350 ml",
            list: [
              { title: "Navy", body: "**£14.00**" },
              { title: "Cream", body: "**£14.00** · Shows the coffee, which some people like." }
            ] },
          { title: "Subscription — whole bean", tags: "beans", cover: "subscription",
            body: "Whatever we are proudest of that week, every two weeks or every month.\n\n" \
                  "- **From** £22.00 a month\n- **Skip or pause** Any time, from the account page",
            list: [
              { title: "Monthly, 1 kg", body: "**£22.00** a month" },
              { title: "Fortnightly, 500 g", body: "**£24.00** a month · For people who drink it faster." }
            ] },
          { title: "Tote bag", tags: "merch", cover: "tote",
            body: "Heavy cotton, printed one colour. Carries about four kilos of coffee before it complains.\n\n- **Price** £18.00" },
          { title: "Gift card", tags: "merch", cover: "gift-card",
            body: "Any amount from £10. Arrives as a card, not an email.\n\n- **From** £10.00\n- **Valid** Two years" }
        ]
      ),
      Template.new(
        key: "wiki", name: "Company Wiki", tagline: "Documents in sections, tags, full-text search and publishing.",
        accent: "coral",
        shows: ["Document", "Lists", "Publishing", "Search", "Workflow"],
        binder: { name: "Handbook", kind: "docs", view: "document",
                  description: "How we do things here. Published, so new people can read it on day one.",
                  statuses: "draft, review, published", tag_options: "policy, how_to, onboarding",
                  child_unit: "Section", child_statuses: "", child_tag_options: "" },
        records: [
          { title: "Your first week", status: "published", tags: "onboarding",
            body: "## Day one\nAccounts, a laptop, and lunch with whoever is around.\n\n" \
                  "## The rest of the week\nShip something small. Anything. It is the fastest way to learn how we work.\n\n" \
                  "- **Owner** Riley Park\n- **Reviewed** Every January",
            list: [
              { title: "Before you arrive", body: "We send a laptop and a list of accounts. Nothing to install the night before." },
              { title: "Day one", body: "Accounts, a laptop, and lunch with whoever is around. No meetings." },
              { title: "Shipping something small", body: "A typo fix counts. The point is to see the whole path from your machine to production once, while it is still small enough to hold in your head." },
              { title: "Who to ask", body: "Anyone. If you are not sure who, ask in the open channel rather than guessing at a name." }
            ] },
          { title: "How we handle time off", status: "published", tags: "policy",
            body: "Take it. Tell the people your work touches, put it in the calendar, and hand over anything that can't wait.\n\n" \
                  "- **Owner** Ana Lima\n- **Applies to** Everyone, including founders",
            list: [
              { title: "How much", body: "As much as you need, within reason, and at least four weeks — a minimum works where a maximum doesn't." },
              { title: "Telling people", body: "The calendar, and whoever your work touches. Nobody needs a reason." },
              { title: "Handing over", body: "Anything that can't wait gets a name on it before you go." }
            ] },
          { title: "Expenses, start to finish", status: "published", tags: "how_to",
            body: "1. Pay for it\n2. Photograph the receipt\n3. Attach it to a record in Expenses\n\n" \
                  "Reimbursed on the next payroll run.\n\n- **Owner** Ana Lima\n- **Limit** £200 without asking" },
          { title: "On-call, and what it actually means", status: "review", tags: "policy",
            body: "One week at a time. You are not expected to fix everything — you are expected to answer and to wake the right person.\n\n" \
                  "- **Owner** Kai Moreno\n- **Rotation** One week, handed over on Monday",
            list: [
              { title: "What you are answering for", body: "The pager, not the backlog. If it is not waking a customer, it waits for Monday." },
              { title: "Waking someone else", body: "Expected, not a failure. The list of who knows what is in the runbook." },
              { title: "Afterwards", body: "An incident note the same day, while you still remember the order things happened in." }
            ] },
          { title: "Writing a good incident note", status: "review", tags: "how_to",
            body: "What broke, who noticed, what you tried, what fixed it. Boring and specific beats polished and vague.\n\n" \
                  "- **Owner** Kai Moreno\n- **Template** The `incident` tag starts you off" },
          { title: "Hiring: how we interview", status: "draft", tags: "how_to",
            body: "Same questions for everyone, written down before the first call.\n\n" \
                  "- **Owner** Riley Park\n- **Status** Being rewritten after the last two hires",
            list: [
              { title: "The first call", body: "Thirty minutes. What they have built, and what they would change about it." },
              { title: "The work sample", body: "Paid, three hours, and from our own backlog — never a puzzle." },
              { title: "The decision", body: "Everyone who met them writes their view down before anyone says it out loud." }
            ] },
          { title: "How we write", status: "published", tags: "how_to",
            body: "Short sentences. The word the customer uses, not the word the code uses. No exclamation marks in the product.\n\n" \
                  "- **Owner** Ana Lima\n- **Applies to** The product, the docs, and anything a customer reads" },
          { title: "Security basics", status: "published", tags: "policy",
            body: "A password manager, two factors on everything, and a locked screen when you walk away.\n\n" \
                  "- **Owner** Kai Moreno\n- **Reviewed** Every six months" },
          { title: "Working hours and meetings", status: "draft", tags: "policy",
            body: "Four hours of overlap, no meeting without an agenda, and nothing recurring that nobody has cancelled in a year.\n\n" \
                  "- **Owner** Riley Park" }
        ]
      )
    ].freeze

    module_function

    def all = ALL
    def [](key) = ALL.find { _1.key == key.to_s }

    # The template as objects, built in memory and never saved. Ids are set so
    # the markup is stable, and slugs so the parts that build a link have one.
    def preview(template)
      binder = ::Binder.new(template.binder.merge(id: 0, slug: template.key, org_id: 0, position: 0))
      ids = (1..).each
      records = template.records.each_with_index.map { build_record(binder, _1, _2, ids) }
      [binder, records]
    end

    # One record of a preview, for the page that shows it on its own — a record
    # the binder lists, or one on another record's list. The whole preview is
    # built either way: nothing is saved, so it costs a few objects, and it
    # keeps the ids and the lists exactly as the page the link came from had
    # them.
    def preview_record(template, slug)
      binder, records = preview(template)
      found = records.flat_map { |r| [r, *r.child_records] }.find { _1.slug == slug }
      found && [binder, found]
    end

    # The assignee, the checklist and the records on a list are objects too,
    # unsaved like the rest, so the preview can use the model's own
    # `checklist_progress`, initials and nesting.
    def build_record(binder, attrs, index, ids)
      due = attrs[:in] && Date.current.beginning_of_month + attrs[:in]
      record = ::Record.new(attrs.except(:in, :owner, :steps, :list, :cover).merge(
        id: ids.next, org_id: 0, binder:, position: index, due_on: due,
        slug: attrs[:title].parameterize, priority: attrs[:priority] || "normal",
        created_at: Time.current - (index + 1).days, updated_at: Time.current - index.hours
      ))
      record.assignee = ::User.new(name: attrs[:owner]) if attrs[:owner]
      # The gallery leads a card with the first image attached to the record, so
      # a preview's picture is an attachment like any other — one the app ships
      # rather than one anybody uploaded.
      if attrs[:cover]
        hold(record, :attachments, [::Attachment.new(
          org_id: 0, filename: "#{attrs[:cover]}.svg", content_type: "image/svg+xml",
          storage_key: "/samples/#{attrs[:cover]}.svg", private: false
        )])
      end
      hold(record, :checklist_items, Array(attrs[:steps]).each_with_index.map { |(title, done), i| ::ChecklistItem.new(title:, done:, position: i) })
      kids = Array(attrs[:list]).each_with_index.map { build_record(binder, _1, _2, ids) }
      hold(record, :child_records, kids)
      kids.each { _1.parent = record }
      record
    end

    # A preview's records carry an id, so the markup and the links are stable —
    # which is also enough for Active Record to go looking in the database for
    # the checklist and the list belonging to record 1, and a workspace has a
    # record 1 of its own. Assigning the collection is what asks: it loads the
    # target to work out the difference. So the association is handed what it
    # already has and told it is loaded, and the preview reads nothing.
    def hold(record, name, objects)
      record.association(name).target = objects
    end
  end
end
