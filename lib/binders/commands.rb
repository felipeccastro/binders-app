# frozen_string_literal: true

module Binders
  # The omnibar's answer is a list of blocks rendered inline on the current page
  # (never a chat thread). Blocks:
  #
  #   { type: "records", entity:, title:, records: [...] }
  #   { type: "form", action:, title:, prefill: {}, note: }
  #   { type: "custom_form", title:, fields: [...], steps: [...], token: }
  #   { type: "text", markdown: }
  #
  # `Commands.interpret` handles everyday phrasings without any AI, so the app
  # works fully offline; anything it doesn't recognise goes to `AI.interpret`.
  module Commands
    ENTITY = /(clients?|requests?|agents?|team(?: members?)?|members?|teammates?)/
    def self.entity_key(word) = word.match?(/\A(agent|team|member|teammate)/) ? "agents" : word.pluralize

    module_function

    def answer(m, q, uploads: [], open: nil)
      q = q.to_s.strip
      return import_blocks(m, uploads) if uploads.any?(&:csv?) && (q.empty? || q.match?(/import/i))
      return attach_blocks(m, uploads, q) if uploads.any? && (q.empty? || q.match?(/\battach\b/i))
      interpret(m, q, open:) || AI.interpret(m, q, uploads:, open:) || fallback(m, q)
    end

    # Narrowing what is already on screen: "only the urgent ones", "just mine".
    REFINE = /\A(?:only|just|keep|narrow(?: it)? to|filter to)\s+(?:the\s+)?(open|urgent|high|low|unassigned|blocked|mine|my)(?:\s+ones?)?\z/

    def interpret(m, q, open: nil)
      s = q.downcase.squish
      if (md = s.match(/\A(?:create|new|add|make|invite)\s+(?:an?\s+)?(agent|client|request|team member|teammate|member)\b(?:\s+(?:named|called|for|titled))?\s*(.*)\z/))
        kind = md[1].match?(/client|request/) ? md[1] : "agent"
        return create_form(m, kind, q[(q.length - md[2].length)..].to_s.strip)
      end
      if (md = s.match(REFINE)) && (blocks = refine(m, open, md[1]))
        return blocks
      end
      s = "my requests" if s.match?(/\A(assigned to me|my work|mine)\z/)
      if (md = s.match(/\A(?:show\s+|list\s+)?(?:(last|latest|recent|newest|oldest|first)\s+)?(\d+)?\s*(open|urgent|high|low|unassigned|my|blocked)?\s*#{ENTITY}(?:\s+(?:in|with status|status|tagged|with tag)\s+([\w-]+))?\z/))
        return list_blocks(m, md)
      end
      if (md = s.match(/\A(?:(?:make|show|draw|give me)\s+)?(?:a\s+)?(?:chart|graph|pie|donut|distribution|breakdown|split)\s+(?:of\s+|for\s+)?#{ENTITY}\s+by\s+([\w ]+)\z/)) ||
         (md = s.match(/\A#{ENTITY}\s+by\s+([\w ]+)\z/))
        chart = chart_blocks(m, entity_key(md[1]), md[2])
        return chart if chart
      end
      if (action = Actions.available_to(m).find { s == _1.title.downcase || s == _1.name.to_s.tr("_", " ") })
        return [{ type: "form", action: action.name, title: action.title, prefill: {} }] if action.mutating
      end
      nil
    end

    def list_blocks(m, md)
      order_word, count, adjective, entity, qualifier = md.captures
      entity = entity_key(entity)
      filters = { "limit" => (count || 10).to_i, "order" => order_word == "oldest" || order_word == "first" ? "oldest" : "newest" }
      case adjective
      when "open" then filters["open"] = "true"
      when "urgent", "high", "low" then filters["priority"] = adjective
      when "my" then filters["mine"] = "true"
      when "blocked" then filters["status"] = "blocked"
      end
      if qualifier
        statuses = Binders.entity(entity)::STATUSES
        statuses.include?(qualifier) ? filters["status"] = qualifier : filters["tag"] = qualifier
      end
      records = Actions.query(m, entity, filters).to_a
      records = records.select { _1.agent_id.nil? } if adjective == "unassigned"
      noun = entity == "agents" ? "team" : entity
      title = [order_word&.capitalize || "Latest", adjective, noun, qualifier && "· #{qualifier}"].compact.join(" ")
      [{ type: "records", entity:, title:, filters:, records: }]
    end

    # Words people use for the five groupings a chart can slice by.
    GROUPINGS = {
      "tag" => "tag", "tags" => "tag", "label" => "tag", "labels" => "tag", "type" => "tag", "types" => "tag",
      "status" => "status", "statuses" => "status", "stage" => "status", "stages" => "status", "state" => "status",
      "priority" => "priority", "priorities" => "priority",
      "agent" => "agent", "agents" => "agent", "owner" => "agent", "owners" => "agent", "assignee" => "agent",
      "team" => "agent", "team member" => "agent", "team members" => "agent",
      "client" => "client", "clients" => "client", "customer" => "client", "customers" => "client"
    }.freeze

    def chart_blocks(m, entity, word)
      group_by = GROUPINGS[word.to_s.strip]
      return nil unless group_by && Charts.groupings(entity).include?(group_by)
      [{ type: "chart", chart: Charts.build(m, entity, group_by) }]
    end

    # A refinement only makes sense on a filterable list of the right entity;
    # anything else falls through to the AI, which can narrow a picked set too.
    def refine(m, open, word)
      entity = open && open["ids"].blank? && open["entity"]
      return nil unless entity
      filters = (open["filters"] || {}).dup
      case word
      when "open", "urgent", "high", "low", "blocked", "unassigned"
        return nil unless entity == "requests"
        filters["open"] = "true" if word == "open"
        filters["priority"] = word if %w[urgent high low].include?(word)
        filters["status"] = word if word == "blocked"
      when "mine", "my" then filters["mine"] = "true"
      end
      records = Actions.query(m, entity, filters.merge("limit" => 50)).to_a
      records = records.select { _1.agent_id.nil? } if word == "unassigned"
      title = [open["title"], word == "my" ? "mine" : word].join(" · ")
      [{ type: "records", entity:, title:, filters:, records: }]
    end

    def create_form(m, kind, rest)
      action = Actions[:"create_#{kind}"]
      return [{ type: "text", markdown: "You can't #{action.title.downcase}." }] unless action.allowed?(m)
      key = kind == "request" ? "title" : "name"
      prefill = {}
      if kind == "request" && (md = rest.match(/\A(.+?)\s+for\s+(.+)\z/i)) && (c = Client.visible_to(m).find_by("lower(name) = ?", md[2].downcase))
        prefill = { "title" => md[1], "client_id" => c.id }
      elsif rest.present?
        prefill[key] = rest
      end
      [{ type: "form", action: action.name, title: action.title, prefill: }]
    end

    def import_blocks(m, uploads)
      return [{ type: "text", markdown: "Only staff can import records." }] unless m.staff?
      uploads.select(&:csv?).map do |u|
        header = File.open(u.path, &:gets).to_s.downcase
        guess = { "agents" => /bio|roles|report/, "requests" => /title|priority|slug/ }.find { |_, re| header.match?(re) }&.first || "clients"
        { type: "import", upload: u, entity: guess, title: "Import #{u.filename}" }
      end
    end

    def attach_blocks(m, uploads, _q)
      [{ type: "attach", uploads:, title: "Attach #{uploads.size} #{"file".pluralize(uploads.size)}" }]
    end

    def fallback(m, q)
      hits = Search.query(m, q)
      actions = Actions.search(m, q)
      blocks = []
      blocks << { type: "hits", title: "Matches for “#{q}”", hits: } if hits.any?
      actions.each { |a| blocks << { type: "form", action: a.name, title: a.title, prefill: {} } if a.mutating }
      blocks << { type: "text", markdown: tips(q) } if blocks.empty?
      blocks
    end

    def tips(q)
      ai = AI.enabled? ? "" : " Set `OPENAI_API_KEY` to let the omnibar handle free-form requests."
      "Nothing matched “#{q}”. Try *last 10 clients*, *open requests*, *add team member Ana Lima*, or *requests tagged web*.#{ai}"
    end
  end
end
