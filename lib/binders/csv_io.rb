# frozen_string_literal: true

module Binders
  # CSV/JSON export of any filtered list, and CSV import that goes through the
  # same create_/update_ actions as the UI (so permissions and validation hold).
  #
  # Import matches rows to existing records by `id`, then email (clients,
  # agents) or slug (requests); everything else is created. Reference columns
  # accept an id or a name: `agent` = "Ana Lima" works as well as `agent_id` = 3.
  module CsvIO
    Report = Data.define(:created, :updated, :errors)

    module_function

    def columns(model) = ["id"] + model.field_names.map(&:to_s) + %w[created_at updated_at]

    def export_csv(records, model)
      refs = model.fields.select(&:ref?)
      CSV.generate do |csv|
        csv << columns(model) + refs.map { _1.name.to_s.delete_suffix("_id") }
        records.each do |r|
          csv << columns(model).map { format(r[_1]) } + refs.map { |f| r.public_send(f.name.to_s.delete_suffix("_id"))&.to_label }
        end
      end
    end

    def export_json(records, model)
      JSON.pretty_generate(records.map { |r| r.attributes.slice(*columns(model)) })
    end

    def import(m, model, io)
      created = updated = 0
      errors = []
      rows = CSV.parse(io.read.to_s.delete_prefix("﻿"), headers: true, header_converters: ->(h) { h.to_s.strip.downcase.tr(" ", "_") })
      kind = model.model_name.singular
      rows.each.with_index(2) do |row, line|
        attrs = row.to_h.compact_blank
        model.fields.select(&:ref?).each do |f|
          name_key = f.name.to_s.delete_suffix("_id")
          next if attrs[f.name.to_s] || attrs[name_key].blank?
          column = f.ref_class == ::Request ? "title" : "name"
          ref = f.ref_class.visible_to(m).where("lower(#{column}) = ?", attrs[name_key].downcase).first
          ref ? attrs[f.name.to_s] = ref.id : (errors << "Row #{line}: no #{name_key} named “#{attrs[name_key]}”")
        end
        existing = find_existing(m, model, attrs)
        attrs = attrs.slice(*model.field_names.map(&:to_s))
        if existing
          Actions.run(:"update_#{kind}", m, attrs.merge("id" => existing.id))
          updated += 1
        else
          Actions.run(:"create_#{kind}", m, attrs)
          created += 1
        end
      rescue ActiveRecord::RecordInvalid, ArgumentError, Actions::Denied => e
        errors << "Row #{line}: #{e.message}"
      end
      Report.new(created, updated, errors)
    rescue CSV::MalformedCSVError => e
      Report.new(0, 0, ["That file isn't valid CSV: #{e.message}"])
    end

    def find_existing(m, model, attrs)
      scope = model.visible_to(m)
      return scope.find_by(id: attrs["id"]) if attrs["id"].present?
      return scope.find_by(slug: attrs["slug"]) if model == ::Request && attrs["slug"].present?
      return scope.find_by("lower(email) = ?", attrs["email"].downcase) if model.column_names.include?("email") && attrs["email"].present?
      nil
    end

    def format(v) = v.respond_to?(:iso8601) ? v.iso8601 : v
  end
end
