# frozen_string_literal: true

module Binders
  # The example workspace a brand-new organization starts with: a few connected
  # binders, each with a vocabulary, a workflow and the capabilities that go
  # with it — configuration, never anyone's data.
  #
  # These are *not* a feature of the product: there is no "start from a
  # template" picker any more. They exist so a new workspace has something to
  # look at, and so `bin/seed` has somewhere to hang its demo records.
  module Demo
    EXAMPLE_BINDERS = [
      # A client's list holds the people who work there, which is a different
      # kind of thing from a client — so the binder says what one is called and
      # the words it uses. Support says nothing about lists on purpose: a ticket
      # that is broken into pieces carries no status and no tags on them, which
      # is what a binder that hasn't set a list up looks like.
      { slug: "clients", name: "Clients", kind: "people",
        description: "Customers and prospects, with the history of your relationship.",
        statuses: "lead, qualified, proposal, onboarding, active, paused, churned",
        tag_options: "prospect, customer, partner",
        child_unit: "Employee", child_statuses: "new, active, left",
        child_tag_options: "exec, day-to-day, billing",
        view: "list", visibility: "team" },
      { slug: "support", name: "Support", kind: "work",
        description: "Questions and problems customers bring you.",
        statuses: "triage, in_progress, blocked, resolved",
        tag_options: "question, bug, feature",
        view: "board", visibility: "shared" },
      { slug: "engineering", name: "Engineering", kind: "general",
        description: "Development work, linked to the support records that asked for it.",
        statuses: "backlog, in_progress, review, done",
        tag_options: "feature, bug, improvement, docs",
        child_unit: "Task", child_statuses: "todo, doing, done",
        child_tag_options: "frontend, backend, infra",
        view: "board", visibility: "team" }
    ].freeze

    # A tag can carry a Markdown template, applied to a new record that picks
    # that tag. The example workspace ships a few so the feature is visible.
    EXAMPLE_TEMPLATES = {
      "support" => {
        "bug" => "## What happens\n\n## What should happen\n\n## Steps to reproduce\n1.\n2.\n\n## Where it happens\nBrowser, device, account:",
        "question" => "## What they asked\n\n## What we told them\n\n## Worth documenting?\n"
      }
    }.freeze

    module_function

    def [](slug) = EXAMPLE_BINDERS.find { _1[:slug] == slug.to_s }

    # The first-run workspace: connected binders with no records of their own.
    def example_binders(org)
      EXAMPLE_BINDERS.filter_map do |attrs|
        next if ::Binder.exists?(org_id: org.id, name: attrs[:name])
        binder = ::Binder.create!(attrs.except(:slug).merge(org_id: org.id, slug: attrs[:slug]))
        EXAMPLE_TEMPLATES.fetch(attrs[:slug], {}).each do |tag, body|
          ::Template.create!(org_id: org.id, binder_id: binder.id, tag:, body:)
        end
        binder
      end
    end
  end
end
