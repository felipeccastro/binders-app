# frozen_string_literal: true

require "cgi"

module Binders
  # A deliberately small, safe Markdown renderer: HTML in the source is always
  # escaped, and only http(s), mailto and same-site URLs survive in links/images.
  # Covers headings, paragraphs, lists, blockquotes, code, bold/italic, links,
  # and inline images (`![alt](/files/12)` from the editor's drop zone).
  module Markdown
    SAFE_URL = %r{\A(https?://|mailto:|/(?!/))}i
    # A record's own address, pasted into a description. Every shape people
    # actually paste names the same record — the path the app writes, the whole
    # address out of the address bar, and the short form from before records
    # were addressed through their binder — and naming it is what relates the
    # two. Record reads its relations with this pattern; keep the two in step.
    RECORD_LINK = %r{(?:https?://[^\s/]+)?(?:/b/([a-z0-9][a-z0-9-]*))?(?:/r/[a-z0-9][a-z0-9-]*)*/r/([a-z0-9][a-z0-9-]*)}i
    RECORD_URL = /\A#{RECORD_LINK.source}\z/i

    module_function

    def render(text)
      return "" if text.blank?
      blocks = text.to_s.gsub("\r\n", "\n").split(/\n{2,}/)
      blocks.map { block(_1) }.join("\n")
    end

    def block(src)
      if src.start_with?("```")
        code = src.sub(/\A```[^\n]*\n?/, "").sub(/\n?```\s*\z/, "")
        return "<pre><code>#{esc(code)}</code></pre>"
      end

      lines = src.split("\n")
      case lines.first
      when /\A(\#{1,4})\s+(.*)/
        level = Regexp.last_match(1).size + 1 # page owns <h1>
        rest = lines.drop(1).join("\n")
        "<h#{level}>#{inline(Regexp.last_match(2))}</h#{level}>" + (rest.present? ? block(rest) : "")
      when /\A\s*[-*]\s+/
        list("ul", lines, /\A\s*[-*]\s+(\[[ xX]\]\s+)?/)
      when /\A\s*\d+[.)]\s+/
        list("ol", lines, /\A\s*\d+[.)]\s+/)
      when /\A>\s?/
        "<blockquote>#{render(lines.map { _1.sub(/\A>\s?/, "") }.join("\n"))}</blockquote>"
      else
        "<p>#{lines.map { inline(_1) }.join("<br>")}</p>"
      end
    end

    def list(tag, lines, marker)
      items = lines.each_with_object([]) do |line, acc|
        if line.match?(marker) then acc << line
        elsif acc.any? then acc[-1] += " #{line.strip}"
        end
      end
      lis = items.map do |item|
        box = item[/\A\s*[-*]\s+\[([ xX])\]/, 1]
        body = inline(item.sub(marker, ""))
        box ? %(<li class="check"><input type="checkbox" disabled#{" checked" if box != " "}> #{body}</li>) : "<li>#{body}</li>"
      end
      "<#{tag}>#{lis.join}</#{tag}>"
    end

    def inline(text)
      codes = []
      s = text.gsub(/`([^`]+)`/) { codes << Regexp.last_match(1); "\u0000#{codes.size - 1}\u0000" }
      s = esc(s)
      s = s.gsub(/!\[([^\]]*)\]\(([^)\s]+)\)/) do
        alt, url = Regexp.last_match(1), CGI.unescapeHTML(Regexp.last_match(2))
        url.match?(SAFE_URL) ? %(<img src="#{esc(url)}" alt="#{alt}" loading="lazy">) : alt
      end
      s = s.gsub(/\[([^\]]+)\]\(([^)\s]+)\)/) do
        label, url = Regexp.last_match(1), CGI.unescapeHTML(Regexp.last_match(2))
        url.match?(SAFE_URL) ? anchor(url, label) : label
      end
      s = s.gsub(%r{(?<![="'>])\bhttps?://[^\s<]+}) { |u| anchor(u, u) }
      s = s.gsub(/\*\*(.+?)\*\*/, '<strong>\1</strong>').gsub(/(?<![*\w])\*(?!\s)(.+?)(?<!\s)\*(?![*\w])/, '<em>\1</em>')
      s = s.gsub(/~~(.+?)~~/, '<del>\1</del>')
      # A named person reads as one, whether or not the name matches anybody:
      # who actually gets told is Binders::Mentions' business, not the
      # renderer's. Its HANDLE pattern is this one — keep the two in step.
      s = s.gsub(/(?<![\w@])@([a-z0-9](?:[\w.-]{0,38}[a-z0-9])?)/i) { %(<span class="mention">@#{Regexp.last_match(1)}</span>) }
      s.gsub(/\u0000(\d+)\u0000/) { "<code>#{esc(codes[Regexp.last_match(1).to_i])}</code>" }
    end

    # A link to another record is set as a chip rather than as a sentence, so a
    # relation can sit mid-paragraph and still be read as one.
    def anchor(url, label)
      klass = url.match?(RECORD_URL) ? %( class="record-link") : ""
      %(<a href="#{esc(url)}"#{klass} rel="noopener nofollow">#{label}</a>)
    end

    # The records a piece of text names, as [binder slug or nil, record slug].
    def record_refs(text)
      text.to_s.scan(RECORD_LINK).map { |binder, slug| [binder&.downcase, slug.downcase] }.uniq
    end

    def esc(s) = CGI.escapeHTML(s.to_s)

    # Plain text for search indexing and previews.
    def plain(text) = text.to_s.gsub(/!\[[^\]]*\]\([^)]*\)/, "").gsub(/[#*_`>~\[\]()]/, " ").squish
  end
end
