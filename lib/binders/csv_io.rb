# frozen_string_literal: true

module Binders
  # CSV/JSON export of any filtered list, and CSV import that goes through the
  # same create_/update_ actions as the UI (so permissions and validation hold).
  #
  # Import always targets one binder, and the columns are that binder's own
  # fields. Rows match existing records by `id`, then `slug`, then `title`;
  # everything else is created. An `assignee` column accepts a name or an
  # email as well as `assignee_id`.
  module CsvIO
    Report = Data.define(:created, :updated, :errors)

    module_function

    def fields(binder) = ::Record.fields_for(binder)
    def columns(binder) = ["id"] + fields(binder).map { _1.name.to_s } + %w[created_at updated_at]

    def export_csv(records, binder)
      cols = columns(binder)
      CSV.generate do |csv|
        csv << cols + ["assignee"]
        records.each { |r| csv << cols.map { format(r[_1]) } + [r.assignee&.name] }
      end
    end

    def export_json(records, binder)
      JSON.pretty_generate(records.map { |r| r.attributes.slice(*columns(binder)).merge("assignee" => r.assignee&.name) })
    end

    def import(m, binder, io)
      created = updated = 0
      errors = []
      # An upload arrives as bytes; read it as UTF-8 (dropping a BOM) so titles
      # and slugs are text rather than binary.
      text = io.read.to_s.dup.force_encoding(Encoding::UTF_8)
      text = text.scrub("?") unless text.valid_encoding?
      rows = CSV.parse(text.delete_prefix("\uFEFF"), headers: true, header_converters: ->(h) { h.to_s.strip.downcase.tr(" ", "_") })
      names = fields(binder).map { _1.name.to_s }
      rows.each.with_index(2) do |row, line|
        attrs = row.to_h.compact_blank
        if attrs["assignee_id"].blank? && attrs["assignee"].present?
          person = ::User.visible_to(m).where("lower(name) = ? OR lower(email) = ?", attrs["assignee"].downcase, attrs["assignee"].downcase).first
          person ? attrs["assignee_id"] = person.id : (errors << "Row #{line}: nobody on the team called “#{attrs["assignee"]}”")
        end
        existing = find_existing(m, binder, attrs)
        clean = attrs.slice(*names)
        if existing
          Actions.run(:update_record, m, clean.merge("id" => existing.id))
          updated += 1
        else
          Actions.run(:create_record, m, clean.merge("binder_id" => binder.id))
          created += 1
        end
      rescue ActiveRecord::RecordInvalid, ArgumentError, Actions::Denied => e
        errors << "Row #{line}: #{e.message}"
      end
      Report.new(created, updated, errors)
    rescue CSV::MalformedCSVError => e
      Report.new(0, 0, ["That file isn't valid CSV: #{e.message}"])
    end

    def find_existing(m, binder, attrs)
      scope = ::Record.visible_to(m).in_binder(binder)
      return scope.find_by(id: attrs["id"]) if attrs["id"].present?
      return scope.find_by(slug: attrs["slug"]) if attrs["slug"].present?
      return scope.find_by("lower(title) = ?", attrs["title"].downcase) if attrs["title"].present?
      nil
    end

    def format(v) = v.respond_to?(:iso8601) ? v.iso8601 : v
  end
end
