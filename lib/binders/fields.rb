# frozen_string_literal: true

module Binders
  # Declarative field metadata on a model. One declaration drives the record
  # form, CSV import/export columns, list filters and the AI tool schemas:
  #
  #   field :name, required: true
  #   field :status, :select, options: PRIORITIES
  #   field :assignee_id, :ref, to: "User", label: "Assignee"
  #
  # Types: string text markdown email tel url select tags ref date
  #
  # Options can depend on context (a record's statuses come from its binder),
  # so a declared field is copied with `field.with(options: ...)` where needed.
  module Fields
    Field = Data.define(:name, :type, :label, :options, :required, :to, :hint, :client_editable, :ordered) do
      # Most fields are built positionally and don't care about order, so it
      # is the one member with a default.
      def initialize(ordered: false, **rest) = super
      def ref? = type == :ref
      def ref_class = to.constantize

      def json_schema
        base = case type
               when :select then options.present? ? { type: "string", enum: options } : { type: "string" }
               when :tags then { type: "string", description: ["comma-separated", ("in order" if ordered), options.presence&.then { "one or more of #{_1.join(", ")}" }].compact.join("; ") }
               when :ref then { type: "integer", description: "id of a #{to}" }
               when :date then { type: "string", description: "YYYY-MM-DD" }
               else { type: "string" }
               end
        hint ? base.merge(description: [base[:description], hint].compact.join("; ")) : base
      end
    end

    extend ActiveSupport::Concern

    included do
      class_attribute :fields, instance_writer: false, default: []
    end

    class_methods do
      # `ordered:` marks a list whose order carries meaning — a workflow runs
      # start to finish, a vocabulary is just a set — so the form can edit the
      # two differently.
      def field(name, type = :string, label: nil, options: nil, required: false, to: nil, hint: nil, client_editable: false, ordered: false)
        self.fields = fields + [Field.new(name.to_sym, type, label || name.to_s.delete_suffix("_id").humanize,
                                          options, required, to, hint, client_editable, ordered)]
      end

      def field_named(name) = fields.find { _1.name == name.to_sym }
      def field_names = fields.map(&:name)

      # Strips unknown keys and blank refs; tags arrays become comma strings.
      def permit(params)
        params = params.to_h.stringify_keys
        fields.each_with_object({}) do |f, out|
          next unless params.key?(f.name.to_s)
          v = params[f.name.to_s]
          v = v.join(", ") if v.is_a?(Array)
          v = v.to_s.strip
          v = nil if v.empty?
          v = v&.to_i if f.ref?
          out[f.name] = v
        end
      end

      def json_schema(required: true)
        {
          type: "object",
          properties: fields.to_h { [_1.name, _1.json_schema] },
          required: required ? fields.select(&:required).map(&:name) : []
        }
      end
    end
  end
end
