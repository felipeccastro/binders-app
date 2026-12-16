# frozen_string_literal: true

module Binders
  # CSV, JSON and Markdown export of any filtered list, and CSV import that goes
  # through the same create_/update_ actions as the UI (so permissions and
  # validation hold).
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

    # One Markdown document for the whole list: the binder, then a section per
    # record with its metadata and its own Markdown underneath. The metadata
    # lines are the binder's own fields, so a binder that doesn't schedule has
    # no "Due" line to explain.
    def export_markdown(records, binder)
      names = fields(binder).map { _1.name }
      out = ["# #{binder.name}"]
      out << binder.description.to_s.strip if binder.description.present?
      out << "_#{records.size} #{binder.units(records.size)} · exported #{Date.current.iso8601}_"
      records.each do |r|
        facts = [
          (("**Status** #{r.status.humanize}" if r.status.present?) if names.include?(:status)),
          "**Priority** #{r.priority.humanize}",
          (("**Tags** #{r.tag_list.map(&:humanize).join(", ")}" if r.tag_list.any?) if names.include?(:tags)),
          (("**Assignee** #{r.assignee.name}" if r.assignee) if names.include?(:assignee_id)),
          (("**Due** #{r.due_on.iso8601}" if r.due_on) if names.include?(:due_on)),
          (("**Email** #{r.email}" if r.email.present?) if names.include?(:email))
        ].compact
        out << "## #{r.title}"
        out << facts.join(" · ") if facts.any?
        out << r.body.to_s.strip if r.body.present?
      end
      "#{out.join("\n\n")}\n"
    end

    def import(m, binder, io, source: nil)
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
          result = Actions.run(:create_record, m, clean.merge("binder_id" => binder.id))
          result.record.update_column(:source, source) if source.present?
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
