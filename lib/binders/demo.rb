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
        tag_options: "question, bug, feature_request", capabilities: "assignment, checklist, comments, email, attachments",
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

    module_function

    def [](slug) = EXAMPLE_BINDERS.find { _1[:slug] == slug.to_s }

    # The first-run workspace: connected binders with no records of their own.
    def example_binders(org)
      EXAMPLE_BINDERS.filter_map do |attrs|
        next if ::Binder.exists?(org_id: org.id, name: attrs[:name])
        ::Binder.create!(attrs.except(:slug).merge(org_id: org.id, slug: attrs[:slug]))
      end
    end
  end
end
