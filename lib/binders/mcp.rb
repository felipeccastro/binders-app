# frozen_string_literal: true

module Binders
  # The Model Context Protocol server: everything the command bar's assistant
  # can do, offered to whatever else somebody works in — an editor, an agent, a
  # script of their own.
  #
  # It is the same app underneath. Every tool here goes through `Actions.query`,
  # `Actions.run` and each model's `visible_to`, so a key sees exactly what the
  # person it belongs to sees and may do exactly what their role allows. There
  # is no MCP-shaped back door: the verbs are the registry (§7), the filters are
  # the one query builder (§6), and the serialisers are the ones the assistant
  # already answers with.
  #
  # One difference worth stating plainly. The in-app assistant cannot write: it
  # renders a form and a person presses the button. A key *can* — `run_action`
  # runs the verb — because a key is a credential its owner made deliberately
  # and handed to a tool they trust, which is a different act from a model
  # deciding to write on its own.
  #
  # Transport is Streamable HTTP, which needs no runtime of its own: one POST
  # of JSON-RPC per call, authenticated with `Authorization: Bearer <key>`. No
  # session, no server state between calls.
  module MCP
    PROTOCOL = "2025-06-18"
    NAME = "binders"

    module_function

    # ── Protocol ────────────────────────────────────────────────────────────
    # One JSON-RPC message in, one reply out — or nil for a notification, which
    # by definition is not answered.
    def handle(m, message)
      return nil unless message.is_a?(Hash)
      id = message["id"]
      method = message["method"].to_s
      params = message["params"].is_a?(Hash) ? message["params"] : {}
      return nil if id.nil? # a notification: initialized, cancelled, progress

      case method
      when "initialize" then reply(id, initialize_result)
      when "ping" then reply(id, {})
      when "tools/list" then reply(id, { tools: tools(m) })
      when "tools/call" then reply(id, call(m, params["name"].to_s, params["arguments"] || {}))
      when "prompts/list" then reply(id, { prompts: [] })
      when "resources/list" then reply(id, { resources: [] })
      when "resources/templates/list" then reply(id, { resourceTemplates: [] })
      else error(id, -32601, "Unknown method #{method}")
      end
    rescue StandardError => e
      error(message.is_a?(Hash) ? message["id"] : nil, -32603, e.message)
    end

    def reply(id, result) = { jsonrpc: "2.0", id:, result: }
    def error(id, code, message) = { jsonrpc: "2.0", id:, error: { code:, message: } }

    def initialize_result
      { protocolVersion: PROTOCOL, capabilities: { tools: { listChanged: false } },
        serverInfo: { name: NAME, version: Binders::VERSION },
        instructions: <<~TEXT }
          Binders holds a company's work as binders (named collections) and records
          (one thing the business keeps track of: a client, a ticket, a document, an
          invoice). Each binder brings its own vocabulary — its own statuses, which
          may be absent, and its own tags — so never invent a status or a tag: read
          the binder first with get_binder and use its words.

          A record can also be a heading over other records: a company over its
          employees, a project over its tasks. Those are ordinary records with a
          parent, read on the record they hang off rather than in the binder's own
          pages, and a binder says separately what the records on a list are called
          and which statuses and tags they use.

          To change anything, call list_actions to see the verbs this key may run,
          describe_action for what one takes, then run_action. Everything is scoped
          to the person this key belongs to: you cannot read or change anything they
          could not.
        TEXT
    end

    # ── Tools ───────────────────────────────────────────────────────────────

    def tools(m)
      [
        { name: "search",
          description: "Full-text search across the records and binders this key can see. Every word must match, " \
                       "so two or three words search narrower rather than wider.",
          inputSchema: { type: "object", required: ["query"],
                         properties: { query: { type: "string" },
                                       limit: { type: "integer", description: "1-50, default 12" } } } },
        { name: "list_binders",
          description: "Every binder this key can see: name, slug, what it collects, its workflow and its tags.",
          inputSchema: { type: "object", properties: {} } },
        { name: "get_binder",
          description: "One binder: its workflow, its tag vocabulary, the words it uses for records on a list, " \
                       "and how many records it holds.",
          inputSchema: { type: "object", required: ["id"],
                         properties: { id: { type: "string", description: "numeric id, slug or name" } } } },
        { name: "list_records",
          description: "List records with filters. Send only the filters you mean — a placeholder like " \
                       "priority \"normal\" is a real filter and will hide records. `parent` chooses the level: " \
                       "\"none\" for what a binder itself lists, a record id for that record's list, omitted for every record.",
          inputSchema: Actions[:list_records].json_schema },
        { name: "get_record",
          description: "One record in full: its fields, its checklist, the records on its list, what it is " \
                       "related to, its recent history and its last comments.",
          inputSchema: { type: "object", required: ["id"],
                         properties: { id: { type: "string", description: "numeric id or slug" } } } },
        { name: "chart",
          description: "A distribution — how many records by status, tag, priority, assignee or binder. The " \
                       "server tallies it through the same visibility rules as any list, so the counts are not a guess.",
          inputSchema: { type: "object", required: ["group_by"],
                         properties: { group_by: { type: "string", enum: Charts::GROUPINGS },
                                       filters: Actions[:list_records].json_schema.merge(
                                         description: "the same filters as list_records"
                                       ).except(:required) } } },
        { name: "list_actions",
          description: "The verbs this key may run, with what each one is for. The list is the person's role: " \
                       "a key can never do more than they can.",
          inputSchema: { type: "object", properties: {} } },
        { name: "describe_action",
          description: "What one verb takes: every field, its type, whether it is required, and the options it " \
                       "allows. Statuses and tags depend on the binder, so name one.",
          inputSchema: { type: "object", required: ["action"],
                         properties: { action: { type: "string", enum: action_names(m) },
                                       binder: { type: "string", description: "binder slug: record fields depend on it" },
                                       nested: { type: "boolean", description: "true for a record on another record's list" } } } },
        { name: "run_action",
          description: "Run one verb as the person this key belongs to. The role is checked, the params are " \
                       "whitelisted against the verb's own fields, and every record referenced is confirmed " \
                       "visible — the same path a form submission takes. This writes: it is the one tool here that does.",
          inputSchema: { type: "object", required: %w[action params],
                         properties: { action: { type: "string", enum: action_names(m) },
                                       params: { type: "object", description: "field values, from describe_action" } } } }
      ]
    end

    def action_names(m) = Actions.available_to(m).map { _1.name.to_s }

    # ── Calls ───────────────────────────────────────────────────────────────
    # A tool that fails answers with the reason rather than breaking the
    # conversation: the model reads it and tries something else.

    def call(m, name, args)
      args = args.to_h.stringify_keys
      case name
      when "search" then ok(search(m, args))
      when "list_binders" then ok(::Binder.visible_to(m).map { AI.binder_detail(_1) })
      when "get_binder" then ok(AI.binder_detail(find!(m, "binders", args["id"])))
      when "list_records" then ok(records(m, args))
      when "get_record" then ok(AI.detail(find!(m, "records", args["id"])))
      when "chart" then ok(chart(m, args))
      when "list_actions" then ok(Actions.available_to(m).map { verb(_1) })
      when "describe_action" then ok(describe(m, args))
      when "run_action" then ok(run(m, args))
      else failed("Unknown tool #{name}. Call tools/list for what there is.")
      end
    rescue ActiveRecord::RecordNotFound then failed("No such record or binder: #{args["id"].inspect}")
    rescue ActiveRecord::RecordInvalid => e then failed(e.record.errors.full_messages.to_sentence)
    rescue Actions::Denied, ArgumentError => e then failed(e.message)
    end

    def ok(data) = { content: [{ type: "text", text: JSON.pretty_generate(data) }] }
    def failed(message) = { content: [{ type: "text", text: message }], isError: true }

    def find!(m, entity, id)
      Actions.find(m, entity, id.to_s) or raise ActiveRecord::RecordNotFound
    end

    def search(m, args)
      limit = args["limit"].to_i.clamp(1, 50)
      limit = 12 if args["limit"].nil?
      Search.query(m, args["query"], limit:).map do |hit|
        AI.summary(hit.record).merge(matched_on: Markdown.plain(hit.snippet.to_s).truncate(160).presence).compact
      end
    end

    def records(m, args)
      Actions.query(m, "records", args).limit(args["limit"].presence&.to_i&.clamp(1, 500) || 50)
             .includes(:assignee, :binder, :parent).map { AI.summary(_1) }
    end

    def chart(m, args)
      c = Charts.build(m, args["group_by"].to_s, (args["filters"] || {}).to_h)
      { title: c.title, group_by: c.group_by, records: c.records, total: c.total, unit: c.unit,
        note: c.note, slices: c.slices.map { { label: _1.label, count: _1.value, percent: _1.percent } } }.compact
    end

    def verb(action)
      { name: action.name.to_s, title: action.title, description: action.description,
        writes: action.mutating }
    end

    def describe(m, args)
      action = Actions[args["action"]] or raise ArgumentError, "No verb called #{args["action"].inspect}"
      raise Actions::Denied, "This key can't #{action.title.downcase}" unless action.allowed?(m)
      binder = Actions.binder_from(m, args["binder"])
      verb(action).merge(binder: binder&.slug, schema: action.json_schema(binder, nested: !args["nested"].nil? && args["nested"] != false))
    end

    def run(m, args)
      result = Actions.run(args["action"].to_s, m, (args["params"] || {}).to_h)
      { ran: args["action"].to_s, said: result.message,
        record: result.record ? AI.summary(result.record) : nil,
        records: result.records&.map { AI.summary(_1) },
        link: result.link }.compact
    end
  end
end
