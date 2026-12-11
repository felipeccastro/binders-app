# frozen_string_literal: true

module Binders
  # The domain-level verbs of the app. One registry serves four callers:
  # HTML forms (`/actions/:name`), the omnibar's action search, the AI's tools,
  # and the console (`Binders::Actions.run(:create_agent, m, name: "Ana")`).
  #
  # Every run checks the role, whitelists params against the declared fields,
  # and confirms that referenced records are visible to the actor.
  module Actions
    class Denied < StandardError; end

    Action = Data.define(:name, :title, :description, :roles, :mutating, :params, :runner) do
      def allowed?(m) = roles.include?(m.role)
      def path = "/actions/#{name}"
      def fields = params.respond_to?(:call) ? params.call : params

      def json_schema
        props = fields.to_h { [_1.name, _1.json_schema] }
        { type: "object", properties: props, required: fields.select(&:required).map(&:name) }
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

    def define(name, title:, description:, roles: %w[admin agent], mutating: true, params: [], &runner)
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
      clean = action.fields.each_with_object({}) do |f, out|
        next unless params.key?(f.name.to_s)
        v = params[f.name.to_s]
        v = v.join(", ") if v.is_a?(Array)
        v = v.to_s.strip.presence
        if f.ref? && v
          v = v.to_i
          raise Denied, "#{f.label} ##{v} isn't available to you" unless f.ref_class.visible_to(m).exists?(v)
        end
        raise Denied, "#{f.label} must be one of #{f.options.join(", ")}" if v && f.type == :select && !f.options.include?(v)
        if v && f.type == :tags && f.options && (bad = Tagged.normalize(v).to_s.split(", ") - f.options).any?
          raise Denied, "#{f.label} can only be #{f.options.to_sentence(last_word_connector: " or ")} (not #{bad.join(", ")})"
        end
        out[f.name] = v
      end
      missing = action.fields.select { _1.required && clean[_1.name].nil? }
      raise ArgumentError, "#{missing.map(&:label).to_sentence} required" if missing.any?
      ActiveRecord::Base.transaction { action.runner.call(m, clean) }
    end

    # ── Queries ───────────────────────────────────────────────────────────────

    ORDERS = { "manual" => %i[position id], "newest" => { created_at: :desc }, "oldest" => { created_at: :asc },
               "updated" => { updated_at: :desc }, "name" => :name }.freeze
    FILTER_KEYS = %w[view status tag q priority agent_id client_id open mine order].freeze

    # Shared by list pages, exports, the AI and omnibar commands.
    def query(m, entity, filters = {})
      model = Binders.entity(entity)
      f = filters.to_h.stringify_keys.transform_values { _1.is_a?(String) ? _1.strip.presence : _1 }.compact
      f = f.reject { |k, v| k.end_with?("_id") && v.to_i.zero? } # id 0 is "unset", not a filter that matches nothing
      rel = model.visible_to(m)
      if model == ::Client && !f["status"]
        rel = rel.where(status: "active") if f["view"] == "active"
        rel = rel.where(status: ::Client::LEAD_STAGES) if f["view"] == "leads"
      end
      rel = rel.where(status: f["status"]) if f["status"]
      rel = rel.where.not(status: "archived") if model == ::Request && !f["status"] # archived only when asked for
      rel = rel.where(agent_id: m.agent_id || 0) if f["mine"].to_s.in?(%w[1 true]) && model.column_names.include?("agent_id")
      rel = rel.unresolved if f["open"].to_s == "true" && model == ::Request
      rel = rel.tagged(f["tag"]) if f["tag"] && model.method_defined?(:tag_list)
      rel = rel.where(priority: f["priority"]) if f["priority"] && model == ::Request
      rel = rel.where(agent_id: f["agent_id"]) if f["agent_id"] && model.column_names.include?("agent_id")
      rel = rel.where(client_id: f["client_id"]) if f["client_id"] && model.column_names.include?("client_id")
      if f["q"]
        ids = Search.query(m, f["q"], limit: 500).select { _1.kind == model.entity }.map { _1.record.id }
        rel = rel.where(id: ids)
      end
      default = model == ::Request || (model == ::Client && f["view"] == "leads") ? "manual" : "updated"
      order = ORDERS.fetch(f["order"].to_s) { ORDERS[default] }
      order = model == ::Request ? :title : :name if order == :name
      rel = rel.order(order)
      f["limit"] ? rel.limit(f["limit"].to_i.clamp(1, 500)) : rel
    end

    # Drag and drop: `ids` is the new top-to-bottom order of one column (or the
    # whole list). Moved records take over the slots those ids already held, so
    # their order relative to other columns doesn't shift.
    def reorder(m, entity, id:, ids:, status: nil)
      raise Denied, "Only the team can reorder" unless m.staff?
      model = Binders.entity(entity)
      record = model.visible_to(m).find(id)
      if status.present? && status != record.status
        raise Denied, "Unknown status #{status}" unless model::STATUSES.include?(status)
        run(:"update_#{model.model_name.singular}", m, "id" => record.id, "status" => status)
      end
      ordered = ids.map(&:to_i).uniq
      ordered &= model.visible_to(m).where(id: ordered).pluck(:id)
      slots = model.where(id: ordered).order(:position).pluck(:position)
      slots = (slots.min.to_i...slots.min.to_i + slots.size).to_a if slots.uniq.size < slots.size
      ActiveRecord::Base.transaction { ordered.zip(slots).each { |rid, pos| model.where(id: rid).update_all(position: pos) } }
      record.reload
    end

    # Invites someone by email. New people get a link to set their password;
    # people who already have an account are told they've been added.
    def invite!(m, email:, name:, role:, agent: nil, client: nil)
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
      membership.update!(role:, agent_id: agent&.id, client_id: client&.id, deactivated_at: nil)
      link = token ? Mailer.url("/invite/#{token}") : Mailer.url("/login")
      Mailer.deliver(to: email, subject: "#{m.user.name} invited you to #{m.org.name}",
                     body: "#{m.user.name} invited you to #{m.org.name} on Binders#{" as #{role == "client" ? "a client" : (agent&.role_label || role).downcase}" }.\n\n" \
                           "#{token ? "Set your password to join: #{link}" : "Sign in with your existing account: #{link}"}")
      membership
    end

    def find!(m, entity, id)
      model = Binders.entity(entity)
      model == ::Request && id.to_s !~ /\A\d+\z/ ? model.visible_to(m).find_by!(slug: id) : model.visible_to(m).find(id)
    end

    # ── The verbs ─────────────────────────────────────────────────────────────

    define :create_client, title: "Create client", description: "Add a new client to the pipeline",
                           params: -> { ::Client.fields } do |m, p|
      p[:agent_id] = m.agent_id if m.agent?
      c = ::Client.create!(p.merge(org_id: m.org_id))
      Result.ok("Created client #{c.name}", record: c)
    end

    define :update_client, title: "Update client", description: "Change a client's details or pipeline status",
                           params: -> { [field(:id, :ref, to: "Client", label: "Client", required: true)] + optional(::Client.fields) } do |m, p|
      c = ::Client.visible_to(m).find(p.delete(:id))
      p.delete(:agent_id) if m.agent?
      c.update!(p)
      Result.ok("Updated #{c.name}", record: c)
    end

    define :create_agent, title: "Add team member", description: "Add someone to the team", roles: %w[admin],
                          params: -> { ::Agent.fields } do |m, p|
      a = ::Agent.create!(p.merge(org_id: m.org_id))
      Result.ok("Added #{a.name} to the team", record: a)
    end

    INVITE_ROLES = %w[support engineering admin].freeze

    define :invite_member, title: "Invite team member", description: "Email someone an invite to join the team with a role", roles: %w[admin],
                           params: -> {
                             [field(:name, required: true), field(:email, :email, required: true),
                              field(:role, :select, options: INVITE_ROLES, required: true, hint: "admins see everything; support and engineering see their requests")]
                           } do |m, p|
      raise Denied, "#{p[:email]} is already on the team" if ::Membership.joins(:user).where(org_id: m.org_id, users: { email: p[:email].downcase }).where.not(role: "client").exists?
      agent = ::Agent.find_by(org_id: m.org_id, email: p[:email].downcase) ||
              ::Agent.create!(org_id: m.org_id, name: p[:name], email: p[:email].downcase, team_role: (p[:role] unless p[:role] == "admin"))
      invite!(m, email: p[:email], name: p[:name], role: p[:role] == "admin" ? "admin" : "agent", agent:)
      Result.ok("Invited #{p[:name]} — we emailed #{p[:email]}", record: agent)
    end

    define :deactivate_member, title: "Deactivate team member", description: "Turn off someone's access and take them out of assignment", roles: %w[admin],
                               params: -> { [field(:id, :ref, to: "Agent", label: "Team member", required: true)] } do |m, p|
      a = ::Agent.visible_to(m).find(p[:id])
      raise Denied, "You can't deactivate yourself" if a.id == m.agent_id
      a.update!(status: "inactive")
      ::Membership.where(org_id: m.org_id, agent_id: a.id).update_all(deactivated_at: Time.current)
      Result.ok("Deactivated #{a.name}. They can no longer sign in to #{m.org.name}.", record: a)
    end

    define :reactivate_member, title: "Reactivate team member", description: "Restore someone's access", roles: %w[admin],
                               params: -> { [field(:id, :ref, to: "Agent", label: "Team member", required: true)] } do |m, p|
      a = ::Agent.visible_to(m).find(p[:id])
      a.update!(status: "active")
      ::Membership.where(org_id: m.org_id, agent_id: a.id).update_all(deactivated_at: nil)
      Result.ok("Reactivated #{a.name}", record: a)
    end

    define :update_agent, title: "Update team member", description: "Change a team member's profile or status", roles: %w[admin],
                          params: -> { [field(:id, :ref, to: "Agent", label: "Team member", required: true)] + optional(::Agent.fields) } do |m, p|
      a = ::Agent.visible_to(m).find(p.delete(:id))
      a.update!(p)
      Result.ok("Updated #{a.name}", record: a)
    end

    define :create_request, title: "Create request", description: "Open a new request for a client", roles: Membership::ROLES,
                            params: -> { ::Request.fields } do |m, p|
      if m.client?
        p = p.slice(:title, :description, :priority, :tags, :project)
        p[:client_id] = m.client_id
        p[:agent_id] = ::Client.find(m.client_id).agent_id
      end
      p[:agent_id] ||= ::Client.find_by(id: p[:client_id])&.agent_id
      r = ::Request.create!(p.merge(org_id: m.org_id))
      Result.ok("Created request #{r.title}", record: r)
    end

    define :update_request, title: "Update request", description: "Change a request's status, priority or details",
                            params: -> { [field(:id, :ref, to: "Request", label: "Request", required: true)] + optional(::Request.fields) } do |m, p|
      r = ::Request.visible_to(m).find(p.delete(:id))
      r.update!(p)
      Result.ok("Updated #{r.title}", record: r)
    end

    define :assign_request, title: "Assign request", description: "Assign a request to a team member, with a comment for them",
                            params: -> {
                              [field(:request_id, :ref, to: "Request", label: "Request", required: true),
                               field(:agent_id, :ref, to: "Agent", label: "Assign to"),
                               field(:comment, :text, hint: "sent to them with the assignment")]
                            } do |m, p|
      r = ::Request.visible_to(m).find(p[:request_id])
      agent = p[:agent_id] && ::Agent.find(p[:agent_id])
      raise Denied, "#{agent.name} is deactivated" if agent&.deactivated?
      if agent&.id == r.agent_id
        r.log_event("note", note: p[:comment]) if p[:comment]
      else
        r.assignment_note = p[:comment]
        r.update!(agent_id: agent&.id)
      end
      Result.ok(agent ? "Assigned to #{agent.name}" : "Unassigned", record: r)
    end

    define :add_task, title: "Add task", description: "Add a task to a request",
                      params: -> { [field(:request_id, :ref, to: "Request", label: "Request", required: true), field(:title, required: true), field(:due_on, :date, label: "Due")] } do |m, p|
      r = ::Request.visible_to(m).find(p[:request_id])
      t = r.tasks.create!(title: p[:title], due_on: p[:due_on], position: r.tasks.size)
      Result.ok("Added task “#{t.title}”", record: r)
    end

    define :add_note, title: "Add note", description: "Write a note into a record's history",
                      params: -> { [field(:entity, :select, options: ENTITIES.keys, required: true), field(:id, label: "Record id", required: true), field(:note, :text, required: true)] } do |m, p|
      rec = find!(m, p[:entity], p[:id])
      rec.log_event("note", note: p[:note])
      Result.ok("Note added to #{rec.to_label}", record: rec)
    end

    define :send_message, title: "Message client", description: "Send a message to a client (checked by the communications filter)",
                          params: -> { [field(:client_id, :ref, to: "Client", label: "Client", required: true), field(:body, :text, label: "Message", required: true), field(:confirm, :select, options: %w[no yes], label: "Send even if flagged")] } do |m, p|
      client = ::Client.visible_to(m).find(p[:client_id])
      msg = MessageFilter.deliver(m, client, p[:body], confirmed: p[:confirm] == "yes")
      note = msg.held? ? "Held for review: #{msg.filter_note}" : "Message sent to #{client.name}"
      Result.ok(note, record: client, link: "#{client.link}#messages")
    end

    define :list_records, title: "List records", description: "Find clients, requests or team members with filters", mutating: false, roles: Membership::ROLES,
                          params: -> {
                            [field(:entity, :select, options: ENTITIES.keys, required: true),
                             field(:status), field(:tag), field(:priority, :select, options: ::Request::PRIORITIES),
                             field(:agent_id, :ref, to: "Agent", label: "Team member"), field(:client_id, :ref, to: "Client"),
                             field(:q, label: "Text"), field(:open, :select, options: %w[true false], hint: "requests only: unresolved"),
                             field(:mine, :select, options: %w[true false], hint: "only records assigned to the person asking"),
                             field(:order, :select, options: ORDERS.keys), field(:limit, hint: "1-500")]
                          } do |m, p|
      recs = query(m, p[:entity], p.except(:entity))
      Result.ok("#{p[:entity].humanize}", records: recs.to_a)
    end
  end
end
