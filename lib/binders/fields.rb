# frozen_string_literal: true

module Binders
  # Declarative field metadata on a model. One declaration drives the record
  # form, CSV import/export columns, list filters and the AI tool schemas:
  #
  #   field :name, required: true
  #   field :status, :select, options: STATUSES
  #   field :agent_id, :ref, to: "Agent", label: "Agent"
  #
  # Types: string text markdown email tel url select tags ref date
  module Fields
    Field = Data.define(:name, :type, :label, :options, :required, :to, :hint, :client_editable) do
      def ref? = type == :ref
      def ref_class = to.constantize

      def json_schema
        base = case type
               when :select then { type: "string", enum: options }
               when :tags then { type: "string", description: "comma-separated" }
               when :ref then { type: "integer", description: "id of a #{to}" }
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
      def field(name, type = :string, label: nil, options: nil, required: false, to: nil, hint: nil, client_editable: false)
        self.fields = fields + [Field.new(name.to_sym, type, label || name.to_s.delete_suffix("_id").humanize,
                                          options, required, to, hint, client_editable)]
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
