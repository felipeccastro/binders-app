# frozen_string_literal: true

module Binders
  # The template gallery on the landing page: what a binder can be, shown as
  # six of them. A template is a binder's configuration plus enough records to
  # make the shape legible — it is *not* something the app creates from, and
  # nothing here is ever written to the database. `/t/:key` builds the binder
  # and its records in memory and renders them through the real presentations,
  # so the preview is the product rather than a picture of it.
  module Templates
    Template = Data.define(:key, :name, :tagline, :shows, :binder, :records) do
      def path = "/t/#{key}"
      def kind = binder[:kind]
      def view = binder[:view]
    end

    # `in:` is an offset in days from the first of this month, so a calendar
    # preview always has something in the month it opens on.
    ALL = [
      Template.new(
        key: "crm", name: "CRM", tagline: "Relationships, linked records, a pipeline and views.",
        shows: ["Workflow", "Relationships", "Email", "Views"],
        binder: { name: "Clients", kind: "people", view: "list",
                  description: "Every company we work with, and where each one stands.",
                  statuses: "lead, qualified, proposal, onboarding, active, churned",
                  tag_options: "prospect, customer, partner",
                  capabilities: "assignment, comments, email, attachments" },
        records: [
          { title: "Harbor Coffee Co.", status: "active", tags: "customer", email: "priya@harbor.test",
            body: "Three-location roaster. Packaging refresh shipped in March; now on the subscription build.\n\n- **Contact** Priya Shah\n- **Since** 2024" },
          { title: "Fieldnote Legal", status: "active", tags: "customer", email: "dan@fieldnote.test",
            body: "Boutique firm. Intake forms are the whole relationship — keep them boring and working." },
          { title: "Juniper Clinics", status: "proposal", tags: "prospect", priority: "high", email: "lee@juniper.test",
            body: "Regional clinics weighing a patient-comms overhaul. Proposal out, decision expected this quarter." },
          { title: "Lumen Studio", status: "onboarding", tags: "customer", email: "ara@lumen.test",
            body: "Kickoff done. Waiting on brand assets before the site build starts." },
          { title: "Atlas Outdoor", status: "lead", tags: "prospect",
            body: "Inbound from the trade show. Wants to talk about wholesale ordering." },
          { title: "Copperline Bikes", status: "churned", tags: "partner",
            body: "Paused the rebuild and never came back. Worth a check-in in spring." }
        ]
      ),
      Template.new(
        key: "product", name: "Product Management", tagline: "Bugs, features, tag templates and a board.",
        shows: ["Board", "Checklists", "Tag templates", "Assignment"],
        binder: { name: "Product", kind: "work", view: "board",
                  description: "What we are building, what is broken, and who has it.",
                  statuses: "backlog, in_progress, review, shipped",
                  tag_options: "bug, feature, improvement",
                  capabilities: "assignment, checklist, comments, attachments" },
        records: [
          { title: "Checkout fails on Safari 17", status: "in_progress", tags: "bug", priority: "urgent",
            body: "## What happens\nThe payment token comes back empty.\n\n## Steps to reproduce\n1. Safari 17, private window\n2. Add anything to the cart\n3. Pay" },
          { title: "Subscriptions for coffee beans", status: "in_progress", tags: "feature", priority: "high",
            body: "Monthly and fortnightly, skip and pause. Harbor and two other customers have asked." },
          { title: "Attachments dropped from intake forms", status: "review", tags: "bug", priority: "high",
            body: "Reproduced on files over 8 MB. Fix is in review." },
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
        key: "second-brain", name: "Second Brain", tagline: "Markdown notes, the links between them, and full-text search.",
        shows: ["Markdown", "Backlinks", "Search", "Tags"],
        binder: { name: "Notes", kind: "docs", view: "markdown",
                  description: "Things worth keeping, in the words I wrote them in.",
                  statuses: "", tag_options: "idea, reference, question",
                  capabilities: "attachments" },
        records: [
          { title: "Writing is thinking, twice", tags: "idea",
            body: "A note you can't write down you don't understand yet. The second pass is where the\nthinking actually happens — the first one is just collection.\n\n> “I write to find out what I think.”" },
          { title: "How compound interest actually feels", tags: "reference",
            body: "Nothing, nothing, nothing, then everything at once. The curve is boring for the first\nthird of its life, which is exactly the part most people quit in." },
          { title: "What makes a tool feel fast?", tags: "question",
            body: "Not milliseconds — **predictability**. A consistent 200 ms beats a jumpy 50–400 ms.\nWorth testing on the record list." },
          { title: "Kitchen notes: salt, fat, acid", tags: "reference",
            body: "Season in layers. Acid at the end, never only at the start. Fat carries flavour; it is\nnot the flavour." },
          { title: "The two-list problem", tags: "idea",
            body: "Everyone keeps two lists: the one they show people and the one they actually work\nfrom. Tools that only model the first one get abandoned by Thursday." }
        ]
      ),
      Template.new(
        key: "travel", name: "Travel Planner", tagline: "Destinations, bookings, due dates and a calendar.",
        shows: ["Calendar", "Checklists", "Files", "Workflow"],
        binder: { name: "Japan, spring", kind: "general", view: "calendar",
                  description: "Flights, stays and the things worth leaving the hotel for.",
                  statuses: "idea, booked, done", tag_options: "flight, stay, activity, food",
                  capabilities: "checklist, comments, attachments, scheduling" },
        records: [
          { title: "Flight out — 11:40, Terminal 2", status: "booked", tags: "flight", in: 2,
            body: "Aisle seats booked. Passports checked and in the front pocket." },
          { title: "Ryokan in Hakone, two nights", status: "booked", tags: "stay", in: 4,
            body: "Dinner included both nights. Tattoos: private bath reserved for 19:00." },
          { title: "Day trip to Nikko", status: "idea", tags: "activity", in: 7,
            body: "Early train, shrines before the coaches arrive, back for dinner in Tokyo." },
          { title: "Tsukiji breakfast", status: "idea", tags: "food", in: 9,
            body: "Outer market only. Go hungry, go early, bring cash." },
          { title: "Apartment in Kyoto, four nights", status: "booked", tags: "stay", in: 12,
            body: "Self check-in, code arrives the morning of. Laundry in the building." },
          { title: "Fushimi Inari at sunrise", status: "idea", tags: "activity", in: 14,
            body: "The gates are empty before seven. Two hours up and back down." },
          { title: "Flight home — 18:05", status: "booked", tags: "flight", in: 18,
            body: "Leave Kyoto by 13:00 at the latest. Train tickets printed." }
        ]
      ),
      Template.new(
        key: "cookbook", name: "Cookbook", tagline: "Rich Markdown, photos, tags and a gallery.",
        shows: ["Gallery", "Markdown", "Files", "Tags"],
        binder: { name: "Recipes", kind: "general", view: "gallery",
                  description: "The ones that worked, written down before I forget them.",
                  statuses: "", tag_options: "weeknight, baking, vegetarian, celebration",
                  capabilities: "comments, attachments" },
        records: [
          { title: "Miso butter pasta", tags: "weeknight, vegetarian",
            body: "Twelve minutes, one pan.\n\n- 200 g spaghetti\n- 2 tbsp butter\n- 1 tbsp white miso\n\nLoosen the miso with pasta water before it meets the butter, or it clumps." },
          { title: "Overnight focaccia", tags: "baking, vegetarian",
            body: "Mix at nine, bake at noon the next day.\n\n1. 500 g flour, 400 g water, 10 g salt, 2 g yeast\n2. Fold four times, an hour apart\n3. Cold overnight, then dimple and bake at 230 °C" },
          { title: "Roast chicken, buttered leeks", tags: "celebration",
            body: "Dry-brine the bird a day ahead. Leeks go under it halfway through and take the fat." },
          { title: "Black dal", tags: "vegetarian, celebration",
            body: "Four hours, mostly unattended. Butter at the end, then more butter." },
          { title: "Tomato salad worth making", tags: "weeknight, vegetarian",
            body: "Salt the tomatoes first and wait ten minutes. That is the whole recipe." },
          { title: "Brown butter banana bread", tags: "baking",
            body: "Brown the butter, cool it, then treat it like melted butter. Bananas blacker than\nyou think is right." }
        ]
      ),
      Template.new(
        key: "wiki", name: "Company Wiki", tagline: "Documents, tags, full-text search and public sharing.",
        shows: ["Documents", "Publishing", "Search", "Workflow"],
        binder: { name: "Handbook", kind: "docs", view: "list",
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
    def preview(template)
      binder = ::Binder.new(template.binder.merge(id: 0, slug: template.key, org_id: 0, position: 0))
      records = template.records.each_with_index.map do |attrs, i|
        due = attrs[:in] && Date.current.beginning_of_month + attrs[:in]
        ::Record.new(attrs.except(:in).merge(
          id: i + 1, org_id: 0, binder:, position: i, due_on: due,
          slug: attrs[:title].parameterize, priority: attrs[:priority] || "normal",
          created_at: Time.current - (i + 1).days, updated_at: Time.current - i.hours
        ))
      end
      [binder, records]
    end
  end
end
