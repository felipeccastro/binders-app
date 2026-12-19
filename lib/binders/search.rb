# frozen_string_literal: true

module Binders
  # Full-text search over records and binders: SQLite FTS5 or a Postgres
  # tsvector column, behind one interface. Rows keep themselves fresh through
  # the Searchable concern; results are filtered through each model's
  # `visible_to` scope so search never leaks across roles.
  module Search
    Hit = Data.define(:record, :snippet) do
      def kind = record.class.entity
    end

    module_function

    def conn = ActiveRecord::Base.connection
    def postgres? = Database.postgres?

    def create_index!
      if postgres?
        conn.execute(<<~SQL)
          CREATE TABLE IF NOT EXISTS search_index (
            kind TEXT NOT NULL, ref_id BIGINT NOT NULL, org_id BIGINT NOT NULL,
            title TEXT NOT NULL, body TEXT,
            doc tsvector GENERATED ALWAYS AS (
              setweight(to_tsvector('simple', coalesce(title, '')), 'A') ||
              setweight(to_tsvector('simple', coalesce(body, '')), 'B')) STORED,
            PRIMARY KEY (kind, ref_id));
          CREATE INDEX IF NOT EXISTS idx_search_doc ON search_index USING GIN (doc);
        SQL
      else
        conn.execute(<<~SQL)
          CREATE VIRTUAL TABLE IF NOT EXISTS search_index USING fts5(
            kind UNINDEXED, ref_id UNINDEXED, org_id UNINDEXED, title, body,
            tokenize = 'unicode61 remove_diacritics 2')
        SQL
      end
    end

    def index(record)
      kind, id = record.class.entity, record.id
      title, body = record.to_label, record.search_text.to_s
      if postgres?
        conn.exec_query(<<~SQL, "search", [kind, id, record.org_id, title, body])
          INSERT INTO search_index (kind, ref_id, org_id, title, body) VALUES ($1, $2, $3, $4, $5)
          ON CONFLICT (kind, ref_id) DO UPDATE SET title = EXCLUDED.title, body = EXCLUDED.body, org_id = EXCLUDED.org_id
        SQL
      else
        remove(record)
        conn.exec_query("INSERT INTO search_index (kind, ref_id, org_id, title, body) VALUES (?, ?, ?, ?, ?)",
                        "search", [kind, id, record.org_id, title, body])
      end
    end

    def remove(record)
      sql = postgres? ? "DELETE FROM search_index WHERE kind = $1 AND ref_id = $2" : "DELETE FROM search_index WHERE kind = ? AND ref_id = ?"
      conn.exec_query(sql, "search", [record.class.entity, record.id])
    end

    def reindex_all!
      conn.execute("DELETE FROM search_index")
      ENTITIES.each_value { |model| model.find_each { index(_1) } }
    end

    # Prefix-matches every word: "acm des" finds "Acme Design".
    #
    # Every word has to match — that is what makes two words a *narrower*
    # search. But a pile of near-synonyms ("payment billing invoice charge",
    # the shape a model reaches for) then matches nothing at all, which reads
    # as "you have none" rather than "say it in fewer words". So when matching
    # all of them finds nothing, we fall back to matching any of them.
    def query(membership, q, limit: 12)
      words = q.to_s.downcase.scan(/[[:alnum:]]+/).first(8)
      return [] if words.empty?

      rows = rows_for(membership, words, limit, all: true)
      rows = rows_for(membership, words, limit, all: false) if rows.empty? && words.size > 1

      rows.group_by { _1["kind"] }.flat_map do |kind, hits|
        model = ENTITIES[kind] or next []
        scope = model.visible_to(membership).where(id: hits.map { _1["ref_id"] })
        scope = scope.includes(:binder) if model.reflect_on_association(:binder) # a record's link names its binder
        visible = scope.index_by(&:id)
        hits.filter_map { |h| (r = visible[h["ref_id"].to_i]) && Hit.new(r, sanitize_snippet(h["snippet"])) }
      end.first(limit)
    end

    def rows_for(membership, words, limit, all:)
      if postgres?
        tsq = words.map { "#{_1}:*" }.join(all ? " & " : " | ")
        conn.exec_query(<<~SQL, "search", [membership.org_id, tsq, limit * 3]).to_a
          SELECT kind, ref_id, ts_headline('simple', coalesce(body, ''), to_tsquery('simple', $2),
                 'MaxWords=14, MinWords=4, StartSel=<mark>, StopSel=</mark>') AS snippet
          FROM search_index WHERE org_id = $1 AND doc @@ to_tsquery('simple', $2)
          ORDER BY ts_rank(doc, to_tsquery('simple', $2)) DESC LIMIT $3
        SQL
      else
        match = words.map { %("#{_1}"*) }.join(all ? " " : " OR ")
        conn.exec_query(<<~SQL, "search", [membership.org_id, match, limit * 3]).to_a
          SELECT kind, ref_id, snippet(search_index, 4, '<mark>', '</mark>', '…', 10) AS snippet
          FROM search_index WHERE org_id = ? AND search_index MATCH ?
          ORDER BY bm25(search_index, 0, 0, 0, 10.0, 1.0) LIMIT ?
        SQL
      end
    end

    # The index stores raw text; escape it and then restore only our <mark> tags.
    def sanitize_snippet(s) = CGI.escapeHTML(s.to_s).gsub("&lt;mark&gt;", "<mark>").gsub("&lt;/mark&gt;", "</mark>")
  end
end
