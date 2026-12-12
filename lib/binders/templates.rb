# frozen_string_literal: true

module Binders
  # Binder templates: a name, a vocabulary, a workflow and the capabilities
  # that go with them. They are reusable *configuration*, never anyone's data,
  # so a template can be shared without leaking a business.
  #
  # The same list seeds a brand-new workspace (§10 of the spec) and backs the
  # "start from a template" choices on /binders.
  module Templates
    Template = Data.define(:key, :name, :kind, :description, :statuses, :tag_options, :capabilities, :view, :visibility) do
      def attributes = { name:, kind:, description:, statuses:, tag_options:, capabilities:, view:, visibility: }
    end

    ALL = [
      Template.new(key: "clients", name: "Clients", kind: "people",
                   description: "Customers and prospects, with the history of your relationship.",
                   statuses: "lead, qualified, proposal, onboarding, active, paused, churned",
                   tag_options: "prospect, customer, partner", capabilities: "comments, email, attachments, assignment",
                   view: "list", visibility: "team"),
      Template.new(key: "support", name: "Support", kind: "work",
                   description: "Questions and problems customers bring you.",
                   statuses: "triage, in_progress, blocked, resolved",
                   tag_options: "question, bug, feature_request", capabilities: "assignment, checklist, comments, email, attachments",
                   view: "board", visibility: "shared"),
      Template.new(key: "engineering", name: "Engineering", kind: "work",
                   description: "Development work, linked to the support records that asked for it.",
                   statuses: "backlog, in_progress, review, done",
                   tag_options: "feature, bug, improvement", capabilities: "assignment, checklist, comments, attachments",
                   view: "board", visibility: "team"),
      Template.new(key: "documentation", name: "Documentation", kind: "docs",
                   description: "Guides, procedures and what you learned from solved problems.",
                   statuses: "", tag_options: "guide, procedure, troubleshooting",
                   capabilities: "comments, attachments", view: "list", visibility: "team"),
      Template.new(key: "internal", name: "Internal Requests", kind: "work",
                   description: "What the team needs from the team.",
                   statuses: "new, in_progress, done", tag_options: "it, facilities, finance, people",
                   capabilities: "assignment, comments, attachments", view: "board", visibility: "team"),
      Template.new(key: "suppliers", name: "Suppliers", kind: "people",
                   description: "Who you buy from, and what you buy.",
                   statuses: "", tag_options: "goods, services, software",
                   capabilities: "comments, email, attachments", view: "list", visibility: "team"),
      Template.new(key: "invoices", name: "Invoices", kind: "general",
                   description: "What you have billed, and whether it is paid.",
                   statuses: "draft, sent, paid, overdue", tag_options: "",
                   capabilities: "comments, attachments, scheduling", view: "table", visibility: "team")
    ].freeze

    STARTERS = %w[clients support engineering documentation].freeze

    module_function

    def all = ALL
    def [](key) = ALL.find { _1.key == key.to_s }

    # The first-run workspace: a few connected binders, no records of their own.
    def starter_binders(org)
      STARTERS.filter_map do |key|
        t = self[key]
        ::Binder.create!(t.attributes.merge(org_id: org.id)) unless ::Binder.exists?(org_id: org.id, name: t.name)
      end
    end
  end
end
