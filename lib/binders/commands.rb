# frozen_string_literal: true

module Binders
  # The omnibar's answer is a list of blocks rendered inline on the current page
  # (never a chat thread). Blocks:
  #
  #   { type: "records", binder:, title:, filters: {}, records: [...] }
  #   { type: "form", action:, title:, prefill: {}, note: }
  #   { type: "custom_form", title:, fields: [...], steps: [...], token: }
  #   { type: "text", markdown: }
  #
  # `Commands.interpret` handles everyday phrasings without any AI, so the app
  # works fully offline; anything it doesn't recognise goes to `AI.interpret`.
  #
  # Binders are named by the people using them, so the vocabulary isn't fixed:
  # "open support", "urgent bugs", "last 10 clients" all work by resolving the
  # subject word against this person's own binders.
  module Commands
    ADJECTIVES = /(open|urgent|high|low|normal|unassigned|my|mine|done|blocked)/
    ORDER_WORDS = /(last|latest|recent|newest|oldest|first)/

    module_function

    READ_IT = /\b(import|organi[sz]e|read|records?|turn)\b/i

    def answer(m, q, uploads: [], open: nil)
      q = q.to_s.strip
      # A CSV whose columns are a binder's columns is a job for the importer,
      # which matches rows by id, slug or title and needs no model at all.
      return import_blocks(m, uploads, open) if uploads.any?(&:csv?) && (q.empty? || q.match?(/import/i)) && !q.match?(/organi[sz]e/i)
      # Anything else that can be read — a spreadsheet, a PDF, a document — is
      # read, and what it should become comes back as a proposal to confirm.
      if uploads.any? { Extract.readable?(_1.filename) } && (q.empty? || q.match?(READ_IT))
        proposal = AI.interpret(m, q.presence || "Read the attached file and propose the records it should become.",
                                uploads:, open:)
        return proposal if proposal.present?
      end
      return attach_blocks(m, uploads, q) if uploads.any? && (q.empty? || q.match?(/\battach\b/i))
      interpret(m, q, open:) || AI.interpret(m, q, uploads:, open:) || fallback(m, q)
    end

    # ── The subject of a command ─────────────────────────────────────────────
    # "records" and "binders" are the two universals; any other word is tried
    # against the names, slugs and units of the binders this person can see.
    def subject(m, word)
      w = word.to_s.strip.downcase.squish
      return [:binders, nil] if w.match?(/\Abinders?\z/)
      return [:records, nil] if w.match?(/\A(records?|everything|all)\z/)
      candidates = [w, w.pluralize, w.singularize].uniq
      binder = candidates.filter_map { Actions.binder_from(m, _1) }.first
      binder ||= ::Binder.visible_to(m).find { |b| candidates.include?(b.unit) || candidates.include?(b.name.downcase) }
      binder ? [:records, binder] : nil
    end

    # Narrowing what is already on screen: "only the urgent ones", "just mine".
    REFINE = /\A(?:only|just|keep|narrow(?: it)? to|filter to)\s+(?:the\s+)?#{ADJECTIVES}(?:\s+ones?)?\z/

    def interpret(m, q, open: nil)
      s = q.downcase.squish
      return nil if s.empty?

      if (blocks = create_command(m, q, s))
        return blocks
      end
      if (md = s.match(REFINE)) && (blocks = refine(m, open, md[1]))
        return blocks
      end
      s = "my records" if s.match?(/\A(assigned to me|my work|mine)\z/)
      if (blocks = chart_command(m, s))
        return blocks
      end
      if (blocks = list_command(m, s))
        return blocks
      end
      if (action = Actions.available_to(m).find { s == _1.title.downcase || s == _1.name.to_s.tr("_", " ") })
        return [{ type: "form", action: action.name, title: action.title, prefill: {} }] if action.mutating
      end
      nil
    end

    # ── Lists ────────────────────────────────────────────────────────────────

    LIST_RE = /\A(?:show\s+|list\s+|find\s+)?(?:#{ORDER_WORDS}\s+)?(\d+)?\s*#{ADJECTIVES}?\s*([\w][\w -]*?)(?:\s+(?:in|with status|status|tagged|with tag)\s+([\w-]+))?\z/

    def list_command(m, s)
      md = s.match(LIST_RE) or return nil
      order_word, count, adjective, word, qualifier = md.captures
      found = subject(m, word) or return nil
      kind, binder = found
      return binder_list(m, count) if kind == :binders

      filters = { "limit" => (count || 25).to_i }
      filters["order"] = order_word.in?(%w[oldest first]) ? "oldest" : "newest" if order_word
      filters["binder"] = binder.slug if binder
      case adjective
      when "open" then filters["open"] = "true"
      when "urgent", "high", "low", "normal" then filters["priority"] = adjective
      when "my", "mine" then filters["mine"] = "true"
      when "unassigned" then filters["unassigned"] = "true"
      when "done", "blocked" then filters["status"] = adjective
      end
      if qualifier
        statuses = binder ? binder.status_list : []
        statuses.include?(qualifier) ? filters["status"] = qualifier : filters["tag"] = qualifier
      end
      records = Actions.query(m, "records", filters).to_a
      order_label = { "oldest" => "Oldest", "first" => "Oldest" }.fetch(order_word, "Latest") if order_word
      adjective = "my" if adjective == "mine"
      title = [order_label, adjective, binder&.name || "records", qualifier && "· #{qualifier}"].compact_blank.join(" ")
      [{ type: "records", binder:, title: title.upcase_first, filters: filters.except("limit"), records: }]
    end

    def binder_list(m, count)
      binders = ::Binder.visible_to(m).limit((count || 25).to_i).to_a
      [{ type: "binders", title: "Binders", binders: }]
    end

    # ── Charts ───────────────────────────────────────────────────────────────

    # Words people use for the groupings a chart can slice by.
    GROUPINGS = {
      "tag" => "tag", "tags" => "tag", "label" => "tag", "labels" => "tag", "type" => "tag", "types" => "tag",
      "status" => "status", "statuses" => "status", "stage" => "status", "stages" => "status", "state" => "status",
      "priority" => "priority", "priorities" => "priority",
      "assignee" => "assignee", "assignees" => "assignee", "owner" => "assignee", "owners" => "assignee",
      "team" => "assignee", "team member" => "assignee", "team members" => "assignee", "person" => "assignee",
      "binder" => "binder", "binders" => "binder", "collection" => "binder"
    }.freeze

    CHART_RE = /\A(?:(?:make|show|draw|give me)\s+)?(?:a\s+)?(?:chart|graph|pie|donut|distribution|breakdown|split)\s+(?:of\s+|for\s+)?([\w][\w -]*?)\s+by\s+([\w ]+)\z/
    BY_RE = /\A([\w][\w -]*?)\s+by\s+([\w ]+)\z/

    def chart_command(m, s)
      md = s.match(CHART_RE) || s.match(BY_RE) or return nil
      group_by = GROUPINGS[md[2].strip] or return nil
      found = subject(m, md[1]) or return nil
      _kind, binder = found
      filters = binder ? { "binder" => binder.slug } : {}
      return nil unless Charts.groupings(binder).include?(group_by)
      [{ type: "chart", chart: Charts.build(m, group_by, filters) }]
    rescue ArgumentError
      nil
    end

    # A refinement only makes sense on a list of records; anything else falls
    # through to the AI, which can narrow a picked set too.
    def refine(m, open, word)
      return nil unless open && open["ids"].blank? && open["entity"] == "records"
      filters = (open["filters"] || {}).dup
      case word
      when "open" then filters["open"] = "true"
      when "urgent", "high", "low", "normal" then filters["priority"] = word
      when "my", "mine" then filters["mine"] = "true"
      when "unassigned" then filters["unassigned"] = "true"
      when "done", "blocked" then filters["status"] = word
      end
      records = Actions.query(m, "records", filters.merge("limit" => 50)).to_a
      title = [open["title"], word == "my" ? "mine" : word].join(" · ")
      [{ type: "records", binder: Actions.binder_from(m, filters["binder"]), title:, filters:, records: }]
    end

    # ── Creating things ──────────────────────────────────────────────────────

    NEW_BINDER = /\A(?:create|new|add|make|start)\s+(?:a\s+)?binder(?:\s+(?:named|called))?\s*(.*)\z/
    NEW_MEMBER = /\A(?:invite|add)\s+(?:a\s+)?(?:team member|teammate|member)\s*(.*)\z/
    NEW_IN = /\A(?:create|new|add|make)\s+(?:an?\s+)?record\s+(.+?)\s+in\s+([\w -]+)\z/
    NEW_RECORD = /\A(?:create|new|add|make)\s+(?:an?\s+)?([\w-]+)(?:\s+(?:named|called|titled|for))?\s*(.*)\z/

    def create_command(m, q, s)
      rest = ->(md, i) { q[(q.length - md[i].length)..].to_s.strip }
      if (md = s.match(NEW_BINDER))
        return form(m, :create_binder, md[1].present? ? { "name" => rest.call(md, 1) } : {})
      end
      if (md = s.match(NEW_MEMBER))
        return form(m, :invite_member, md[1].present? ? { "name" => rest.call(md, 1) } : {})
      end
      if (md = s.match(NEW_IN)) && (found = subject(m, md[2])) && found[1]
        return form(m, :create_record, { "binder_id" => found[1].id, "title" => q[/\A\S+\s+(?:an?\s+)?record\s+(.+?)\s+in\s/i, 1].to_s.strip })
      end
      if (md = s.match(NEW_RECORD))
        found = subject(m, md[1])
        return nil unless found
        prefill = {}
        prefill["binder_id"] = found[1].id if found[1]
        prefill["title"] = rest.call(md, 2) if md[2].present?
        return form(m, :create_record, prefill)
      end
      nil
    end

    def form(m, name, prefill)
      action = Actions[name] or return nil
      return [{ type: "text", markdown: "You can't #{action.title.downcase}." }] unless action.allowed?(m)
      [{ type: "form", action: action.name, title: action.title, prefill: }]
    end

    # ── Dropped files ────────────────────────────────────────────────────────

    def import_blocks(m, uploads, open = nil)
      return [{ type: "text", markdown: "Only the team can import records." }] unless m.staff?
      binders = ::Binder.visible_to(m).to_a
      return [{ type: "text", markdown: "Create a binder first, then drop the file on it." }] if binders.empty?
      guess = Actions.binder_from(m, open && open["binder"]) || binders.first
      uploads.select(&:csv?).map do |u|
        header = File.open(u.path, &:gets).to_s.downcase
        named = binders.find { |b| header.include?(b.unit) || b.tag_vocabulary.any? { header.include?(_1) } }
        { type: "import", upload: u, binder: named || guess, binders:, title: "Import #{u.filename}" }
      end
    end

    def attach_blocks(m, uploads, _q)
      [{ type: "attach", uploads:, title: "Attach #{uploads.size} #{"file".pluralize(uploads.size)}" }]
    end

    # ── Nothing matched ──────────────────────────────────────────────────────

    def fallback(m, q)
      hits = Search.query(m, q)
      actions = Actions.search(m, q)
      blocks = []
      blocks << { type: "hits", title: "Matches for “#{q}”", hits: } if hits.any?
      actions.each { |a| blocks << { type: "form", action: a.name, title: a.title, prefill: {} } if a.mutating }
      blocks << { type: "text", markdown: tips(m, q) } if blocks.empty?
      blocks
    end

    def tips(m, q)
      example = ::Binder.visible_to(m).first
      ai = AI.enabled? ? "" : " Set `OPENAI_API_KEY` to let the omnibar handle free-form requests."
      examples = ["*open records*", example && "*last 10 #{example.name.downcase}*", "*new binder Suppliers*",
                  example && "*#{example.name.downcase} by status*"].compact
      "Nothing matched “#{q}”. Try #{examples.to_sentence(last_word_connector: " or ")}.#{ai}"
    end
  end
end
