# frozen_string_literal: true

module Binders
  # The domain-level verbs of the app. One registry serves four callers:
  # HTML forms (`/actions/:name`), the omnibar's action search, the AI's tools,
  # and the console (`Binders::Actions.run(:create_record, m, title: "Acme")`).
  #
  # Every run checks the role, whitelists params against the declared fields,
  # and confirms that referenced records are visible to the actor.
  #
  # Fields can depend on context: a record's statuses and tags come from its
  # binder — and from whether it is nested, because a record on a list speaks
  # the vocabulary the binder set up for lists. `action.fields(binder, nested:)`
  # is what a form or a validation uses.
  module Actions
    class Denied < StandardError; end

    Action = Data.define(:name, :title, :description, :roles, :mutating, :params, :runner) do
      def allowed?(m) = roles.include?(m.role)
      def path = "/actions/#{name}"

      def fields(context = nil, nested: false)
        return params unless params.respond_to?(:call)
        case params.arity
        when 0 then params.call
        when 1 then params.call(context)
        else params.call(context, nested)
        end
      end

      def json_schema(context = nil, nested: false)
        list = fields(context, nested:)
        { type: "object", properties: list.to_h { [_1.name, _1.json_schema] }, required: list.select(&:required).map(&:name) }
      end
    end

    Result = Data.define(:message, :record, :records, :link) do
      def self.ok(message, record: nil, records: nil, link: nil) = new(message, record, records, link || record.try(:link))
    end

    REGISTRY = {}
    F = Fields::Field

    module_function

    def field(name, type = :string, **o) = F.new(name, type, o[:label] || name.to_s.delete_suffix("_id").humanize, o[:options], o[:required] || false, o[:to], o[:hint], false)

    # Updates change only what's sent, so no model field is required there.
    def optional(fields) = fields.map { _1.with(required: false) }

    def define(name, title:, description:, roles: %w[admin member], mutating: true, params: [], &runner)
      REGISTRY[name.to_sym] = Action.new(name.to_sym, title, description, roles, mutating, params, runner)
    end

    def [](name) = REGISTRY[name.to_s.to_sym]
    def available_to(m) = REGISTRY.values.select { _1.allowed?(m) }

    def search(m, q)
      words = q.to_s.downcase.split
      return [] if words.empty?
      available_to(m).select { |a| words.all? { |w| "#{a.title} #{a.description} #{a.name}".downcase.include?(w) } }.first(4)
    end

    def run(name, m, params = {})
      action = self[name] or raise Denied, "Unknown action #{name}"
      raise Denied, "You can't #{action.title.downcase}" unless action.allowed?(m)
      params = params.to_h.stringify_keys
      fields = action.fields(context_for(m, params), nested: nested_for(m, params))
      clean = fields.each_with_object({}) do |f, out|
        next unless params.key?(f.name.to_s)
        v = params[f.name.to_s]
        v = v.join(", ") if v.is_a?(Array)
        v = v.to_s.strip.presence
        if f.ref? && v
          v = v.to_i
          raise Denied, "#{f.label} ##{v} isn't available to you" unless f.ref_class.visible_to(m).exists?(v)
        end
        if v && f.type == :select && f.options && !f.options.include?(v)
          raise Denied, "#{f.label} must be one of #{f.options.join(", ")}"
        end
        if v && f.type == :tags && f.options && (bad = Listed.split(Listed.normalize(v)) - f.options).any?
          raise Denied, "#{f.label} can only be #{f.options.to_sentence(last_word_connector: " or ")} (not #{bad.join(", ")})"
        end
        out[f.name] = v
      end
      missing = fields.select { _1.required && clean[_1.name].nil? }
      raise ArgumentError, "#{missing.map(&:label).to_sentence} required" if missing.any?
      ActiveRecord::Base.transaction { action.runner.call(m, clean) }
    end

    # Whether a set of params is about a record on a list: one being made under
    # a parent, or one that is already nested. With the binder, it is what
    # decides which statuses and tags are allowed.
    def nested_for(m, params)
      return true if params["parent_id"].present? || params["to_parent_id"].present?
      id = params["id"].presence || params["record_id"].presence ||
           Array(params["ids"]).join(",").split(",").first.to_s.strip.presence
      id.present? && find(m, "records", id)&.nested? || false
    end

    # The binder a set of params is about: named outright, or the binder of the
    # record being changed. It decides which statuses and tags are allowed.
    def context_for(m, params)
      if params["binder_id"].present? then ::Binder.visible_to(m).find_by(id: params["binder_id"])
      elsif params["binder"].present? then binder_from(m, params["binder"])
      elsif params["id"].present? then find(m, "records", params["id"])&.binder
      elsif params["record_id"].present? then find(m, "records", params["record_id"])&.binder
      elsif params["ids"].present? then find(m, "records", Array(params["ids"]).join(",").split(",").first.to_s.strip)&.binder
      end
    end

    # ── Queries ───────────────────────────────────────────────────────────────

    ORDERS = { "manual" => %i[position id], "newest" => { created_at: :desc }, "oldest" => { created_at: :asc },
               "updated" => { updated_at: :desc }, "title" => :title, "due" => { due_on: :asc } }.freeze
    # Which date a `from`/`to` range is about. `due` is a date, the other two are
    # timestamps, so a range on them covers whole days.
    DATE_FIELDS = { "due" => :due_on, "created" => :created_at, "updated" => :updated_at }.freeze
    FILTER_KEYS = %w[view binder kind status tag q priority assignee_id mine unassigned open order date from to month].freeze

    def truthy?(v) = v.to_s.downcase.in?(%w[1 true yes on])

    # A bound of a date range: an ISO date, or the words today / yesterday /
    # tomorrow. Anything else is no bound at all rather than an error.
    def to_date(value)
      v = value.to_s.strip.downcase
      return nil if v.blank?
      return Date.current if v == "today"
      return Date.current - 1 if v == "yesterday"
      return Date.current + 1 if v == "tomorrow"
      Date.iso8601(v)
    rescue Date::Error
      nil
    end

    # `from`/`to` (either side optional) narrow one of DATE_FIELDS. Which one is
    # named by `date`; a binder that schedules defaults to due dates, anything
    # else to when the record was created.
    def date_range(rel, f, binder)
      from, to = to_date(f["from"]), to_date(f["to"])
      return rel if from.nil? && to.nil?
      key = DATE_FIELDS.key?(f["date"].to_s) ? f["date"].to_s : (binder&.workflow? ? "due" : "created")
      column = DATE_FIELDS.fetch(key)
      whole_days = column != :due_on
      rel = rel.where(rel.table[column].gteq(whole_days ? from.beginning_of_day : from)) if from
      rel = rel.where(rel.table[column].lteq(whole_days ? to.end_of_day : to)) if to
      rel
    end

    def binder_from(m, value)
      return value if value.is_a?(::Binder)
      return nil if value.blank?
      scope = ::Binder.visible_to(m)
      value.to_s.match?(/\A\d+\z/) ? scope.find_by(id: value) : (scope.find_by(slug: value) || scope.find_by("lower(name) = ?", value.to_s.downcase))
    end

    # Shared by list pages, exports, the AI and omnibar commands.
    def query(m, entity, filters = {})
      model = Binders.entity(entity)
      f = filters.to_h.stringify_keys.transform_values { _1.is_a?(String) ? _1.strip.presence : _1 }.compact
      f = f.reject { |k, v| k.end_with?("_id") && v.to_i.zero? } # id 0 is "unset", not a filter that matches nothing
      rel = model.visible_to(m)
      binder = nil

      if model == ::Record
        binder = binder_from(m, f["binder"])
        rel = rel.in_binder(binder) if binder
        # A record nested under another one is read on that record, so a caller
        # can say which level it means: `none` for the records that hang off
        # nothing, or a record for its list. Said nothing, it means all of them —
        # a search, an export or a count is about what the binder holds.
        rel = rel.where(parent_id: nil) if f["parent"].to_s == "none"
        rel = rel.where(parent_id: f["parent"]) if f["parent"].to_s.match?(/\A\d+\z/)
        rel = rel.where(status: f["status"]) if f["status"]
        rel = rel.unresolved if truthy?(f["open"])
        rel = rel.tagged(f["tag"]) if f["tag"]
        rel = rel.where(priority: f["priority"]) if f["priority"]
        rel = rel.where(assignee_id: f["assignee_id"]) if f["assignee_id"]
        rel = rel.where(assignee_id: m.user_id || 0) if truthy?(f["mine"])
        rel = rel.where(assignee_id: nil) if truthy?(f["unassigned"])
        rel = date_range(rel, f, binder)
      else
        rel = rel.where(kind: f["kind"]) if f["kind"]
        rel = rel.where(visibility: f["visibility"]) if f["visibility"]
      end

      if f["q"]
        ids = Search.query(m, f["q"], limit: 500).select { _1.kind == model.entity }.map { _1.record.id }
        rel = rel.where(id: ids)
      end

      default = binder&.presentation == "board" ? "manual" : "updated"
      order = ORDERS.fetch(f["order"].to_s) { ORDERS[default] }
      order = :name if order == :title && model == ::Binder
      rel = rel.reorder(order)
      f["limit"] ? rel.limit(f["limit"].to_i.clamp(1, 500)) : rel
    end

    # Drag and drop: `ids` is the new top-to-bottom order of one column (or the
    # whole list). Moved records take over the slots those ids already held, so
    # their order relative to other columns doesn't shift.
    def reorder(m, id:, ids:, status: nil)
      raise Denied, "Only the team can reorder" unless m.staff?
      record = ::Record.visible_to(m).find(id)
      run(:update_record, m, "id" => record.id, "status" => status) if status.present? && status != record.status
      ordered = ids.map(&:to_i).uniq
      ordered &= ::Record.visible_to(m).where(id: ordered).pluck(:id)
      slots = ::Record.where(id: ordered).order(:position).pluck(:position)
      slots = (slots.min.to_i...slots.min.to_i + slots.size).to_a if slots.uniq.size < slots.size
      ActiveRecord::Base.transaction { ordered.zip(slots).each { |rid, pos| ::Record.where(id: rid).update_all(position: pos) } }
      record.reload
    end

    # Invites someone by email. New people get a link to set their password;
    # people who already have an account are told they've been added.
    def invite!(m, email:, name:, role:, record: nil)
      email = email.to_s.strip.downcase
      raise ArgumentError, "Email required" if email.blank?
      user = ::User.find_by(email:)
      token = nil
      unless user
        token = SecureRandom.urlsafe_base64(24)
        user = ::User.create!(name: name.presence || email.split("@").first.titleize, email:, password: SecureRandom.base58(24), invite_token: token)
      end
      token ||= user.invite_token
      membership = ::Membership.find_or_initialize_by(user:, org_id: m.org_id)
      membership.update!(role:, record_id: record&.id, deactivated_at: nil)
      link = token ? Mailer.url("/invite/#{token}") : Mailer.url("/login")
      as = role == "guest" ? "a guest#{" for #{record.to_label}" if record}" : role == "admin" ? "an admin" : "a team member"
      Mailer.deliver(to: email, subject: "#{m.user.name} invited you to #{m.org.name}",
                     body: "#{m.user.name} invited you to #{m.org.name} on Binders as #{as}.\n\n" \
                           "#{token ? "Set your password to join: #{link}" : "Sign in with your existing account: #{link}"}")
      membership
    end

    def find(m, entity, id)
      model = Binders.entity(entity)
      id.to_s.match?(/\A\d+\z/) ? model.visible_to(m).find_by(id:) : model.visible_to(m).find_by(slug: id)
    end

    def find!(m, entity, id) = find(m, entity, id) || raise(ActiveRecord::RecordNotFound, "No #{entity.to_s.singularize} #{id}")

    # ── The verbs ─────────────────────────────────────────────────────────────

    define :create_binder, title: "Create binder", description: "Start a new collection of records", roles: %w[admin],
                           params: -> { ::Binder.fields } do |m, p|
      b = ::Binder.create!(p.merge(org_id: m.org_id))
      Result.ok("Created the #{b.name} binder", record: b)
    end

    define :update_binder, title: "Update binder", description: "Rename a binder, or change its tags, workflow or capabilities", roles: %w[admin],
                           params: -> { [field(:id, :ref, to: "Binder", label: "Binder", required: true)] + optional(::Binder.fields) } do |m, p|
      b = ::Binder.visible_to(m).find(p.delete(:id))
      b.update!(p)
      Result.ok("Updated #{b.name}", record: b)
    end

    # The word you wanted wasn't in the binder's vocabulary. Adding it was a trip
    # to the settings page and back, which is a long way to go for one word — so
    # the tag picker on a record offers it, and this is the verb behind that: the
    # word joins the vocabulary and lands on the record in one go.
    #
    # Which vocabulary depends on the record: a record on a list speaks the words
    # the binder set up for lists, so a new tag for an employee joins the
    # employees' list and not the clients'.
    define :add_tag, title: "Add a tag", roles: %w[admin],
                     description: "Add a word to a binder's tag vocabulary and put it on a record",
                     params: -> {
                       [field(:binder_id, :ref, to: "Binder", label: "Binder", required: true),
                        field(:tag, required: true, hint: "one word, which joins the binder's vocabulary"),
                        field(:record_id, :ref, to: "Record", label: "Put it on")]
                     } do |m, p|
      binder = ::Binder.visible_to(m).find(p[:binder_id])
      record = p[:record_id].present? ? ::Record.visible_to(m).find(p[:record_id]) : nil
      word = Listed.normalize(p[:tag].to_s.split(",").first).to_s.gsub(/[^a-z0-9_-]/, "")
      raise ArgumentError, "A tag is a word — letters, numbers, - or _." if word.blank?

      nested = record&.nested? || false
      column = nested ? :child_tag_options : :tag_options
      vocabulary = nested ? binder.child_tag_vocabulary : binder.tag_vocabulary
      binder.update!(column => (vocabulary + [word]).join(", ")) unless vocabulary.include?(word)
      record&.update!(tags: (record.tag_list + [word]).uniq.join(", "))

      where = nested ? "#{binder.name}'s #{binder.child_units}" : binder.name
      Result.ok(record ? "Tagged #{record.to_label} “#{word}”, and added it to #{where}" : "Added “#{word}” to #{where}",
                record: record || binder)
    end

    define :set_template, title: "Set tag template", roles: %w[admin],
                          description: "Write the Markdown a new record with a given tag starts from (blank clears it)",
                          params: ->(binder) {
                            [field(:binder_id, :ref, to: "Binder", label: "Binder", required: true),
                             field(:tag, :select, options: binder&.tag_vocabulary.presence, required: true,
                                                  hint: "one of this binder's tags"),
                             ::Template.field_named(:body)]
                          } do |m, p|
      binder = ::Binder.visible_to(m).find(p[:binder_id])
      t = ::Template.find_or_initialize_by(org_id: m.org_id, binder_id: binder.id, tag: p[:tag])
      if p[:body].blank?
        t.destroy if t.persisted?
        Result.ok("Cleared the #{p[:tag].humanize.downcase} template", link: "#{binder.link}/templates")
      else
        t.update!(body: p[:body])
        Result.ok("Saved the #{t.to_label.downcase} template for #{binder.name}", link: "#{binder.link}/templates")
      end
    end

    # Publishing: private is the default, and staying private is the default of
    # every other action — nothing here publishes as a side effect.
    define :publish_binder, title: "Publish binder", roles: %w[admin],
                            description: "Make a binder and its records readable by anyone with the link, or take it back",
                            params: -> {
                              [field(:id, :ref, to: "Binder", label: "Binder", required: true),
                               field(:public, :select, options: %w[true false], required: true,
                                                       hint: "true publishes it, false makes it private again")]
                            } do |m, p|
      b = ::Binder.visible_to(m).find(p[:id])
      on = truthy?(p[:public])
      b.update!(published_at: on ? Time.current : nil)
      Result.ok(on ? "#{b.name} is public at #{Mailer.url(b.public_link)}" : "#{b.name} is private again", record: b)
    end

    define :open_form, title: "Open the public form", roles: %w[admin],
                       description: "Let anyone with the link submit a record into this binder, or close it again",
                       params: -> {
                         [field(:id, :ref, to: "Binder", label: "Binder", required: true),
                          field(:open, :select, options: %w[true false], required: true,
                                                hint: "true opens the form, false closes it")]
                       } do |m, p|
      b = ::Binder.visible_to(m).find(p[:id])
      on = truthy?(p[:open])
      b.update!(form_at: on ? Time.current : nil)
      Result.ok(on ? "#{b.name} takes submissions at #{Mailer.url(b.form_link)}" : "#{b.name}'s form is closed", record: b)
    end

    # `parent_id` is the one field nobody is asked for: a record is nested by
    # being made from another record's list, which is where the parent comes
    # from, so the form carries it rather than offering it.
    define :create_record, title: "Create record", description: "Add a record to a binder", roles: Membership::ROLES,
                           params: ->(binder, nested) {
                             [field(:binder_id, :ref, to: "Binder", label: "Binder", required: true),
                              field(:parent_id, :ref, to: "Record", label: "On the list on")] + ::Record.fields_for(binder, nested:)
                           } do |m, p|
      binder = ::Binder.visible_to(m).find(p[:binder_id])
      if m.guest?
        raise Denied, "You can't add records to #{binder.name}" unless binder.visibility == "shared"
        p = p.slice(:binder_id, :title, :body, :priority, :tags)
      end
      parent = (::Record.visible_to(m).find(p[:parent_id]) if p[:parent_id].present?)
      r = ::Record.create!(p.merge(org_id: m.org_id, binder_id: binder.id, parent_id: parent&.id))
      parent&.log_event("note", note: "Added “#{r.title}” to the list")
      # A guest's record is linked to the record they act for, so both sides see it.
      r.link_to!(m.record) if m.guest? && m.record && m.record.id != r.id
      Result.ok("Created #{r.title} in #{binder.name}", record: r)
    end

    # `parent_id` moves a record onto another record's list, or off every list
    # when it is sent empty — which is the only way nesting is ever undone.
    define :update_record, title: "Update record", description: "Change a record's status, assignee, tags, details or the record it is nested under",
                           roles: Membership::ROLES,
                           params: ->(binder, nested) {
                             [field(:id, :ref, to: "Record", label: "Record", required: true),
                              field(:parent_id, :ref, to: "Record", label: "On the list on")] + optional(::Record.fields_for(binder, nested:))
                           } do |m, p|
      r = ::Record.visible_to(m).find(p.delete(:id))
      p = p.slice(:title, :body) if m.guest?
      r.update!(p)
      Result.ok("Updated #{r.title}", record: r)
    end

    # Bulk operations: one change applied to a tick-list of records. The fields
    # come from the binder the selection is in, so a status or a tag is held to
    # the same vocabulary a single edit would be. It is all or nothing: a record
    # the change doesn't suit takes the whole batch down rather than leaving
    # half of it applied.
    define :bulk_update, title: "Change several records", roles: %w[admin member],
                         description: "Apply a status, priority, assignee or tag to every selected record, or move them to another binder",
                         params: ->(binder, nested) {
                           statuses = (nested ? binder&.child_status_list : binder&.status_list).presence
                           vocab = (nested ? binder&.child_tag_vocabulary : binder&.tag_vocabulary).presence
                           [field(:ids, required: true, label: "Records", hint: "comma-separated record ids"),
                            field(:status, :select, options: statuses),
                            field(:priority, :select, options: ::Record::PRIORITIES),
                            field(:assignee_id, :ref, to: "User", label: "Assign to"),
                            field(:add_tags, :tags, options: vocab, label: "Add tags"),
                            field(:remove_tags, :tags, options: vocab, label: "Remove tags"),
                            field(:to_binder_id, :ref, to: "Binder", label: "Move to"),
                            field(:to_parent_id, :ref, to: "Record", label: "Onto the list on")]
                         } do |m, p|
      ids = Listed.split(p[:ids]).map(&:to_i).uniq
      records = ::Record.visible_to(m).where(id: ids).includes(:binder).to_a
      raise ArgumentError, "Select some records first" if records.empty?
      target = p[:to_binder_id] && ::Binder.visible_to(m).find(p[:to_binder_id])
      # Moving a set onto another record's list — "put these employees under
      # company B". The records land in that record's binder too, because a list
      # is read on the record it hangs off.
      onto = p[:to_parent_id] && ::Record.visible_to(m).find(p[:to_parent_id])
      target ||= onto&.binder
      add = Listed.split(Listed.normalize(p[:add_tags]))
      drop = Listed.split(Listed.normalize(p[:remove_tags]))
      source = records.first.binder
      changed = 0

      records.each do |r|
        from = r.binder
        binder = target || from
        moving = (target && target.id != from.id) || (onto && onto.id != r.parent_id)
        # Which of the binder's two vocabularies these records will be speaking
        # once they land: its own, or the one it set up for lists.
        on_a_list = onto ? true : r.nested?
        statuses = on_a_list ? binder.child_status_list : binder.status_list
        vocab = on_a_list ? binder.child_tag_vocabulary : binder.tag_vocabulary
        attrs = {}
        attrs[:priority] = p[:priority] if p[:priority]
        attrs[:assignee_id] = p[:assignee_id] if p[:assignee_id]
        attrs[:status] = p[:status] if p[:status] && statuses.include?(p[:status])
        tags = r.tag_list + add - drop
        attrs[:binder_id] = target.id if target && target.id != from.id
        if onto && onto.id != r.parent_id
          raise Denied, "#{onto.to_label} is already on #{r.to_label}'s list" if onto.id == r.id || r.descendant_ids.include?(onto.id)
          attrs[:parent_id] = onto.id
        end
        # Where a record lands owns its vocabulary — another binder, or a list
        # inside one: a status or a tag it doesn't use can't come along.
        if moving
          attrs[:status] = nil unless statuses.include?(attrs.fetch(:status, r.status))
          tags &= vocab if vocab.any? || on_a_list
        end
        attrs[:tags] = tags.uniq.join(", ") if tags.uniq != r.tag_list
        next if attrs.empty?
        r.update!(attrs)
        r.log_event("moved", from: from.name, to: target.name) if attrs[:binder_id]
        onto&.log_event("note", note: "Added “#{r.title}” to the list") if attrs[:parent_id]
        changed += 1
      end

      what = "#{changed} #{"record".pluralize(changed)}"
      moved_to = onto&.to_label || target&.name
      Result.ok(moved_to ? "Moved #{what} to #{moved_to}" : "Updated #{what}", link: (onto || target || source).link)
    end

    define :assign_record, title: "Assign record", description: "Assign a record to a team member, with a comment for them",
                           params: -> {
                             [field(:record_id, :ref, to: "Record", label: "Record", required: true),
                              field(:assignee_id, :ref, to: "User", label: "Assign to"),
                              field(:comment, :text, hint: "sent to them with the assignment")]
                           } do |m, p|
      r = ::Record.visible_to(m).find(p[:record_id])
      user = p[:assignee_id] && ::User.visible_to(m).find_by(id: p[:assignee_id])
      raise Denied, "That person isn't on the team" if p[:assignee_id] && user.nil?
      if user&.id == r.assignee_id
        r.log_event("note", note: p[:comment]) if p[:comment]
      else
        r.assignment_note = p[:comment]
        r.update!(assignee_id: user&.id)
      end
      Result.ok(user ? "Assigned to #{user.name}" : "Unassigned", record: r)
    end

    define :add_checklist_item, title: "Add checklist item", description: "Add an actionable step to a record",
                                params: -> {
                                  [field(:record_id, :ref, to: "Record", label: "Record", required: true),
                                   field(:title, required: true)]
                                } do |m, p|
      r = ::Record.visible_to(m).find(p[:record_id])
      item = r.checklist_items.create!(title: p[:title], position: r.checklist_items.size)
      Result.ok("Added “#{item.title}”", record: r)
    end

    define :link_records, title: "Link records", description: "Relate two records to each other (both sides see the link)",
                          params: -> {
                            [field(:record_id, :ref, to: "Record", label: "Record", required: true),
                             field(:linked_record_id, :ref, to: "Record", label: "Link to", required: true)]
                          } do |m, p|
      a = ::Record.visible_to(m).find(p[:record_id])
      b = ::Record.visible_to(m).find(p[:linked_record_id])
      a.link_to!(b)
      a.log_event("linked", to: b.to_label)
      b.log_event("linked", to: a.to_label)
      Result.ok("Linked #{a.title} and #{b.title}", record: a)
    end

    define :unlink_records, title: "Unlink records", description: "Remove the relationship between two records",
                            params: -> {
                              [field(:record_id, :ref, to: "Record", label: "Record", required: true),
                               field(:linked_record_id, :ref, to: "Record", label: "Unlink from", required: true)]
                            } do |m, p|
      a = ::Record.visible_to(m).find(p[:record_id])
      b = ::Record.visible_to(m).find(p[:linked_record_id])
      a.unlink!(b)
      a.log_event("unlinked", from: b.to_label)
      Result.ok("Unlinked #{b.title}", record: a)
    end

    define :add_comment, title: "Comment", description: "Add a comment to a record's discussion", roles: Membership::ROLES,
                         params: -> { [field(:record_id, :ref, to: "Record", label: "Record", required: true), field(:body, :text, label: "Comment", required: true)] } do |m, p|
      r = ::Record.visible_to(m).find(p[:record_id])
      comment = r.comments.create!(org_id: r.org_id, user: m.user, kind: "comment", body: p[:body])
      # Whoever was named hears about it by name; the person holding the record
      # and everyone following it hear that there is a new comment, once. The
      # rest of the team hears nothing — they didn't ask to.
      Mentions.record!(r, p[:body], by: m.user, comment:)
      named = r.mentions.where(comment_id: comment.id).pluck(:user_id)
      Mailer.notify(r.listeners(except: m.user).reject { named.include?(_1.id) }, subject: "New comment on #{r.title}",
                    body: "#{m.user.name} commented:\n\n“#{p[:body]}”", link: "#{r.link}#comments")
      Result.ok("Comment added", record: r, link: "#{r.link}#comments")
    end

    INVITE_ROLES = %w[member admin].freeze

    define :invite_member, title: "Invite team member", description: "Email someone an invite to join the team", roles: %w[admin],
                           params: -> {
                             [field(:name, required: true), field(:email, :email, required: true),
                              field(:role, :select, options: INVITE_ROLES, required: true, hint: "admins can also manage binders and the team")]
                           } do |m, p|
      raise Denied, "#{p[:email]} is already on the team" if ::Membership.joins(:user).staff.where(org_id: m.org_id, users: { email: p[:email].downcase }).exists?
      invite!(m, email: p[:email], name: p[:name], role: p[:role])
      Result.ok("Invited #{p[:name]} — we emailed #{p[:email]}", link: "/settings#team")
    end

    define :invite_guest, title: "Invite guest", description: "Give someone outside the company access to one record and everything linked to it", roles: %w[admin],
                          params: -> {
                            [field(:record_id, :ref, to: "Record", label: "Record", required: true),
                             field(:email, :email, required: true), field(:name, hint: "defaults to the email name")]
                          } do |m, p|
      r = ::Record.visible_to(m).find(p[:record_id])
      invite!(m, email: p[:email], name: p[:name], role: "guest", record: r)
      Result.ok("Invited #{p[:email]} to #{r.to_label}", record: r)
    end

    define :deactivate_member, title: "Deactivate team member", description: "Turn off someone's access and take them out of assignment", roles: %w[admin],
                               params: -> { [field(:user_id, :ref, to: "User", label: "Team member", required: true)] } do |m, p|
      raise Denied, "You can't deactivate yourself" if p[:user_id] == m.user_id
      mem = ::Membership.active.find_by!(org_id: m.org_id, user_id: p[:user_id])
      mem.update!(deactivated_at: Time.current)
      ::Record.where(org_id: m.org_id, assignee_id: mem.user_id).update_all(assignee_id: nil)
      Result.ok("Deactivated #{mem.user.name}. They can no longer sign in to #{m.org.name}.", link: "/settings#team")
    end

    define :reactivate_member, title: "Reactivate team member", description: "Restore someone's access", roles: %w[admin],
                               params: -> { [field(:user_id, required: true, label: "Team member")] } do |m, p|
      mem = ::Membership.find_by!(org_id: m.org_id, user_id: p[:user_id])
      mem.update!(deactivated_at: nil)
      Result.ok("Reactivated #{mem.user.name}", link: "/settings#team")
    end

    define :list_records, title: "List records", description: "Find records with filters", mutating: false, roles: Membership::ROLES,
                          params: -> {
                            [field(:binder, hint: "a binder name or slug; omit to search every binder"),
                             field(:status), field(:tag), field(:priority, :select, options: ::Record::PRIORITIES),
                             field(:assignee_id, :ref, to: "User", label: "Assignee"),
                             field(:q, label: "Text"), field(:open, :select, options: %w[true false], hint: "only records that aren't finished"),
                             field(:mine, :select, options: %w[true false], hint: "only records assigned to the person asking"),
                             field(:unassigned, :select, options: %w[true false]),
                             field(:date, :select, options: DATE_FIELDS.keys, label: "Date range on",
                                                  hint: "which date `from` and `to` are about"),
                             field(:from, :date, label: "From"), field(:to, :date, label: "To"),
                             field(:parent, label: "On the list on",
                                          hint: "a record id for the records on its list, or \"none\" for the ones no list holds; " \
                                                "omit for every record, nested or not"),
                             field(:order, :select, options: ORDERS.keys), field(:limit, hint: "1-500")]
                          } do |m, p|
      recs = query(m, "records", p)
      Result.ok("Records", records: recs.to_a)
    end
  end
end
