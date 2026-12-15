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
      { slug: "clients", name: "Clients", kind: "people",
        description: "Customers and prospects, with the history of your relationship.",
        statuses: "lead, qualified, proposal, onboarding, active, paused, churned",
        tag_options: "prospect, customer, partner", capabilities: "comments, email, attachments, assignment",
        view: "list", visibility: "team" },
      { slug: "support", name: "Support", kind: "work",
        description: "Questions and problems customers bring you.",
        statuses: "triage, in_progress, blocked, resolved",
        tag_options: "question, bug, feature_request",
        capabilities: "assignment, checklist, comments, email, attachments, scheduling",
        view: "board", visibility: "shared" },
      { slug: "engineering", name: "Engineering", kind: "work",
        description: "Development work, linked to the support records that asked for it.",
        statuses: "backlog, in_progress, review, done",
        tag_options: "feature, bug, improvement", capabilities: "assignment, checklist, comments, attachments",
        view: "board", visibility: "team" },
      { slug: "documentation", name: "Documentation", kind: "docs",
        description: "Guides, procedures and what you learned from solved problems.",
        statuses: "", tag_options: "guide, procedure, troubleshooting",
        capabilities: "comments, attachments", view: "list", visibility: "team" }
    ].freeze

    # A tag can carry a Markdown template, applied to a new record that picks
    # that tag. The example workspace ships a few so the feature is visible.
    EXAMPLE_TEMPLATES = {
      "support" => {
        "bug" => "## What happens\n\n## What should happen\n\n## Steps to reproduce\n1.\n2.\n\n## Where it happens\nBrowser, device, account:",
        "question" => "## What they asked\n\n## What we told them\n\n## Worth documenting?\n"
      },
      "documentation" => {
        "guide" => "## Who this is for\n\n## Before you start\n\n## Steps\n1.\n2.\n\n## If it goes wrong\n",
        "procedure" => "## When to run this\n\n## Steps\n1.\n2.\n\n## Who to tell afterwards\n"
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
