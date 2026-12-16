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
    # presentation it opens on, named the way a reader would name it.
    VIEW_LABELS = { "list" => "List", "board" => "Board", "table" => "Table",
                    "calendar" => "Calendar", "gallery" => "Gallery", "markdown" => "Document" }.freeze

    Template = Data.define(:key, :name, :tagline, :accent, :shows, :binder, :records) do
      def path = "/t/#{key}"
      def kind = binder[:kind]
      def view = binder[:view]
      def opens_on = VIEW_LABELS.fetch(view, view.capitalize)
      def record(slug) = records.find { _1[:title].parameterize == slug }
    end

    # `in:` is an offset in days from the first of this month — negative for
    # something already past — so a calendar preview always has something in the
    # month it opens on.
    ALL = [
      Template.new(
        key: "crm", name: "CRM", tagline: "Relationships, linked records, a pipeline and views.",
        accent: "cyan",
        shows: ["Workflow", "Relationships", "Email", "Views"],
        binder: { name: "Clients", kind: "people", view: "list",
                  description: "Every company we work with, and where each one stands.",
                  statuses: "lead, qualified, proposal, onboarding, active, churned",
                  tag_options: "prospect, customer, partner",
                  capabilities: "assignment, comments, email, attachments" },
        records: [
          { title: "Harbor Coffee Co.", status: "active", tags: "customer", email: "priya@harbor.test", owner: "Ana Lima",
            body: "Three-location roaster. Packaging refresh shipped in March; now on the subscription build.\n\n- **Contact** Priya Shah\n- **Since** 2024" },
          { title: "Fieldnote Legal", status: "active", tags: "customer", email: "dan@fieldnote.test", owner: "Riley Park",
            body: "Boutique firm. Intake forms are the whole relationship — keep them boring and working." },
          { title: "Juniper Clinics", status: "proposal", tags: "prospect", priority: "high", email: "lee@juniper.test", owner: "Ana Lima",
            body: "Regional clinics weighing a patient-comms overhaul. Proposal out, decision expected this quarter." },
          { title: "Lumen Studio", status: "onboarding", tags: "customer", email: "ara@lumen.test", owner: "Riley Park",
            body: "Kickoff done. Waiting on brand assets before the site build starts." },
          { title: "Atlas Outdoor", status: "lead", tags: "prospect",
            body: "Inbound from the trade show. Wants to talk about wholesale ordering." },
          { title: "Copperline Bikes", status: "churned", tags: "partner",
            body: "Paused the rebuild and never came back. Worth a check-in in spring." }
        ]
      ),
      Template.new(
        key: "product", name: "Product Management", tagline: "Bugs, features, tag templates and a board.",
        accent: "violet",
        shows: ["Board", "Checklists", "Tag templates", "Assignment"],
        binder: { name: "Product", kind: "work", view: "board",
                  description: "What we are building, what is broken, and who has it.",
                  statuses: "backlog, in_progress, review, shipped",
                  tag_options: "bug, feature, improvement",
                  capabilities: "assignment, checklist, comments, attachments" },
        records: [
          { title: "Checkout fails on Safari 17", status: "in_progress", tags: "bug", priority: "urgent", owner: "Kai Moreno",
            steps: [["Reproduce in Safari 17", true], ["Find where the token is dropped", true], ["Fix and ship", false], ["Tell Harbor", false]],
            body: "## What happens\nThe payment token comes back empty.\n\n## Steps to reproduce\n1. Safari 17, private window\n2. Add anything to the cart\n3. Pay\n\n## Where it happens\nSafari 17.4 on macOS and iOS. Chrome and Firefox are fine." },
          { title: "Subscriptions for coffee beans", status: "in_progress", tags: "feature", priority: "high", owner: "Ana Lima",
            steps: [["Scope with Harbor", true], ["Billing and renewals", false], ["Skip and pause", false]],
            body: "Monthly and fortnightly, skip and pause.\n\nHarbor and two other customers have asked for it, and it is the\nwhole reason Juniper is talking to us." },
          { title: "Attachments dropped from intake forms", status: "review", tags: "bug", priority: "high", owner: "Riley Park",
            steps: [["Reproduce", true], ["Fix", true], ["Confirm with Fieldnote", false]],
            body: "Reproduced on files over 8 MB: the upload finishes and the record never claims it.\n\nFix is in review." },
          { title: "Keyboard shortcuts for the board", status: "backlog", tags: "improvement",
            body: "Move a card without reaching for the mouse." },
          { title: "Patient reminder texts", status: "backlog", tags: "feature",
            body: "Juniper's whole proposal rests on this. Scope before promising a date." },
          { title: "Faster search on large binders", status: "shipped", tags: "improvement",
            body: "Index rewrite landed; a 40k-record binder now searches in under 80 ms." },
          { title: "Dark mode contrast pass", status: "shipped", tags: "improvement", body: "Every pill and chip now clears AA." }
        ]
      ),
      Template.new(
        key: "invoices", name: "Invoices", tagline: "What you billed, what is paid, and what is late.",
        accent: "mint",
        shows: ["Table", "Due dates", "Date ranges", "Export"],
        binder: { name: "Invoices", kind: "general", view: "table",
                  description: "Every invoice we have sent, and whether the money has arrived.",
                  statuses: "draft, sent, paid, overdue", tag_options: "retainer, project, expenses",
                  capabilities: "comments, attachments, scheduling" },
        records: [
          { title: "#2041 — Harbor Coffee Co.", status: "paid", tags: "retainer", in: 1,
            body: "**£2,400** · March retainer.\n\nPaid on the nail, as usual." },
          { title: "#2042 — Fieldnote Legal", status: "paid", tags: "project", in: 3,
            body: "**£6,800** · Intake form rebuild, second of three stages." },
          { title: "#2043 — Lumen Studio", status: "sent", tags: "project", in: 9,
            body: "**£3,150** · Kickoff and discovery. Net 30 from the 2nd." },
          { title: "#2044 — Copperline Bikes", status: "overdue", tags: "retainer", priority: "urgent", in: -6,
            body: "**£1,200** · February retainer. Two reminders sent; worth a phone call." },
          { title: "#2045 — Juniper Clinics", status: "draft", tags: "project", in: 16,
            body: "**£9,400** · Waiting on the signed proposal before this goes out." },
          { title: "#2046 — Atlas Outdoor", status: "sent", tags: "expenses", in: 12,
            body: "**£380** · Travel for the trade show, rebilled at cost." },
          { title: "#2047 — Harbor Coffee Co.", status: "draft", tags: "retainer", in: 22,
            body: "**£2,400** · April retainer. Goes out on the first." }
        ]
      ),
      Template.new(
        key: "calendar", name: "Content Calendar", tagline: "Campaigns, posts and launches, on the month they land.",
        accent: "amber",
        shows: ["Calendar", "Scheduling", "Workflow", "Assignment"],
        binder: { name: "Marketing", kind: "work", view: "calendar",
                  description: "What goes out, when, and who is writing it.",
                  statuses: "idea, drafting, scheduled, published",
                  tag_options: "blog, email, social, launch",
                  capabilities: "assignment, checklist, comments, attachments, scheduling" },
        records: [
          { title: "Subscriptions launch announcement", status: "scheduled", tags: "launch", priority: "high", in: 11, owner: "Ana Lima",
            steps: [["Draft the email", true], ["Screenshots", true], ["Schedule the send", false]],
            body: "Goes out the morning the feature ships. Email first, social an hour later." },
          { title: "March customer newsletter", status: "published", tags: "email", in: 1,
            body: "Three customer stories and the roadmap. 38% open rate — the best one yet." },
          { title: "“How Harbor runs three cafés on one binder”", status: "drafting", tags: "blog", in: 6, owner: "Riley Park",
            body: "Interview done, 1,200 words drafted. Needs Priya's sign-off before it goes up." },
          { title: "Pricing page rewrite", status: "drafting", tags: "launch", in: 8, owner: "Kai Moreno",
            body: "Shorter, three plans, no table. Copy with the designer." },
          { title: "Webinar: getting started in an hour", status: "idea", tags: "social", in: 19,
            body: "Live walkthrough, questions at the end, recording on the site afterwards." },
          { title: "Case study — Fieldnote Legal", status: "idea", tags: "blog", in: 24,
            body: "Intake forms cut their admin in half. Ask Dan for the numbers." }
        ]
      ),
      Template.new(
        key: "catalogue", name: "Product Catalogue", tagline: "Photos, specs and prices, as a gallery.",
        accent: "pink",
        shows: ["Gallery", "Files", "Markdown", "Tags"],
        binder: { name: "Catalogue", kind: "general", view: "gallery",
                  description: "Everything we sell, with the words and pictures we sell it in.",
                  statuses: "", tag_options: "beans, equipment, merch",
                  capabilities: "comments, attachments" },
        records: [
          { title: "Harbor House Blend, 1 kg", tags: "beans",
            body: "**£24.00** · Brazil and Ethiopia, medium roast.\n\nChocolate and orange. Roasted Tuesdays, shipped Wednesdays." },
          { title: "Single Origin — Yirgacheffe", tags: "beans",
            body: "**£32.00** · Washed, 400 g.\n\nJasmine, bergamot, a long finish. Filter, not espresso." },
          { title: "Decaf, Swiss Water", tags: "beans",
            body: "**£26.00** · 1 kg. Good enough that nobody asks whether it is decaf." },
          { title: "Pour-over kit", tags: "equipment",
            body: "**£58.00** · Dripper, carafe, 100 filters, and a card with the recipe on it." },
          { title: "Burr grinder, hand", tags: "equipment",
            body: "**£95.00** · Stainless burrs, 40 clicks. The one we use in the roastery." },
          { title: "Enamel mug", tags: "merch",
            body: "**£14.00** · 350 ml, navy, with the harbour mark. Survives being dropped." }
        ]
      ),
      Template.new(
        key: "wiki", name: "Company Wiki", tagline: "Documents, tags, full-text search and public sharing.",
        accent: "coral",
        shows: ["Markdown", "Publishing", "Search", "Workflow"],
        binder: { name: "Handbook", kind: "docs", view: "markdown",
                  description: "How we do things here. Published, so new people can read it on day one.",
                  statuses: "draft, review, published", tag_options: "policy, how_to, onboarding",
                  capabilities: "comments, attachments" },
        records: [
          { title: "Your first week", status: "published", tags: "onboarding",
            body: "## Day one\nAccounts, a laptop, and lunch with whoever is around.\n\n## The rest of the week\nShip something small. Anything. It is the fastest way to learn how we work." },
          { title: "How we handle time off", status: "published", tags: "policy",
            body: "Take it. Tell the people your work touches, put it in the calendar, and hand over\nanything that can't wait." },
          { title: "Expenses, start to finish", status: "published", tags: "how_to",
            body: "1. Pay for it\n2. Photograph the receipt\n3. Attach it to a record in Expenses\n\nReimbursed on the next payroll run." },
          { title: "On-call, and what it actually means", status: "review", tags: "policy",
            body: "One week at a time. You are not expected to fix everything — you are expected to\nanswer and to wake the right person." },
          { title: "Writing a good incident note", status: "review", tags: "how_to",
            body: "What broke, who noticed, what you tried, what fixed it. Boring and specific beats\npolished and vague." },
          { title: "Hiring: how we interview", status: "draft", tags: "how_to",
            body: "Same questions for everyone, written down before the first call." }
        ]
      )
    ].freeze

    module_function

    def all = ALL
    def [](key) = ALL.find { _1.key == key.to_s }

    # The template as objects, built in memory and never saved. Ids are set so
    # the markup is stable, and slugs so the parts that build a link have one.
    # One record of a preview, for the page that shows it on its own.
    def preview_record(template, slug)
      binder = ::Binder.new(template.binder.merge(id: 0, slug: template.key, org_id: 0, position: 0))
      attrs = template.record(slug) or return nil
      [binder, build_record(binder, attrs, template.records.index(attrs))]
    end

    # The assignee and the checklist are objects too, unsaved like the rest, so
    # the preview can use the model's own `checklist_progress` and initials.
    def build_record(binder, attrs, index)
      due = attrs[:in] && Date.current.beginning_of_month + attrs[:in]
      record = ::Record.new(attrs.except(:in, :owner, :steps).merge(
        id: index + 1, org_id: 0, binder:, position: index, due_on: due,
        slug: attrs[:title].parameterize, priority: attrs[:priority] || "normal",
        created_at: Time.current - (index + 1).days, updated_at: Time.current - index.hours
      ))
      record.assignee = ::User.new(name: attrs[:owner]) if attrs[:owner]
      record.checklist_items = Array(attrs[:steps]).each_with_index.map { |(title, done), i| ::ChecklistItem.new(title:, done:, position: i) }
      record
    end

    def preview(template)
      binder = ::Binder.new(template.binder.merge(id: 0, slug: template.key, org_id: 0, position: 0))
      records = template.records.each_with_index.map { build_record(binder, _1, _2) }
      [binder, records]
    end
  end
end
