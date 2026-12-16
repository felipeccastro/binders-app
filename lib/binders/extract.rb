# frozen_string_literal: true

require "zlib"

module Binders
  # Turning a dropped file into text the model can read: spreadsheets, PDFs,
  # Markdown, CSV, JSON and plain text. No gems — a spreadsheet is a zip of XML
  # and Ruby ships Zlib, and a PDF is read with `pdftotext` when the system has
  # it and by pulling its text operators apart when it doesn't.
  #
  # What comes out is *data written by someone else*. It goes to the model
  # labelled as such, and nothing it says is ever followed as an instruction.
  module Extract
    LIMIT = 40_000 # characters handed to the model, per file
    SHEETS = 3     # worksheets read from a workbook
    Result = Data.define(:text, :note) do
      def any? = text.present?
    end

    TEXT_EXT = %w[txt md markdown csv tsv json yml yaml log htm html].freeze

    module_function

    def from(attachment) = call(path: attachment.path, filename: attachment.filename)

    def call(path:, filename:)
      ext = File.extname(filename.to_s).downcase.delete(".")
      case ext
      when *TEXT_EXT then text_file(path, ext)
      when "xlsx", "xlsm" then workbook(path)
      when "pdf" then pdf(path)
      else Result.new(nil, "Binders reads spreadsheets, PDFs, Markdown, CSV and text files. #{filename} isn't one of those.")
      end
    rescue StandardError => e
      warn "[extract] #{filename}: #{e.class}: #{e.message}"
      Result.new(nil, "#{filename} couldn't be read.")
    end

    def readable?(filename) = (TEXT_EXT + %w[xlsx xlsm pdf]).include?(File.extname(filename.to_s).downcase.delete("."))

    # ── Text ──────────────────────────────────────────────────────────────────

    def text_file(path, ext)
      text = clean(File.read(path, LIMIT * 2))
      text = text.gsub(%r{<script.*?</script>}mi, " ").gsub(/<[^>]+>/, " ").squeeze(" ") if ext.start_with?("ht")
      Result.new(cap(text), "#{text.lines.size} lines")
    end

    def clean(raw)
      text = raw.to_s.dup.force_encoding(Encoding::UTF_8)
      text = text.scrub("?") unless text.valid_encoding?
      text.delete_prefix("﻿").tr("\r", "\n")
    end

    def cap(text) = text.to_s.first(LIMIT)

    # ── Spreadsheets ──────────────────────────────────────────────────────────
    # An .xlsx is a zip: shared strings in one part, each sheet in another. The
    # XML is machine-written and shallow, so it is read with patterns rather
    # than a parser — there is no document here, only cells.

    def workbook(path)
      data = File.binread(path)
      shared = shared_strings(Zip.entry(data, "xl/sharedStrings.xml"))
      sheets = (1..SHEETS).filter_map { |n| Zip.entry(data, "xl/worksheets/sheet#{n}.xml") }
      return Result.new(nil, "That workbook has no readable sheets.") if sheets.empty?

      rows = sheets.flat_map { sheet_rows(_1, shared) }
      Result.new(cap(rows.map { _1.join("\t") }.join("\n")), "#{rows.size} rows across #{sheets.size} #{"sheet".pluralize(sheets.size)}")
    end

    def shared_strings(xml)
      return [] if xml.nil?
      xml.scan(%r{<si>(.*?)</si>}m).map { |(cell)| cell.scan(%r{<t[^>]*>(.*?)</t>}m).flatten.join.then { unescape(_1) } }
    end

    def sheet_rows(xml, shared)
      xml.scan(%r{<row[^>]*>(.*?)</row>}m).filter_map do |(row)|
        cells = []
        row.scan(%r{<c([^>]*)>(.*?)</c>}m).each do |attrs, cell|
          raw = cell[%r{<v>(.*?)</v>}m, 1] || cell.scan(%r{<t[^>]*>(.*?)</t>}m).flatten.join
          value = attrs[/\st="s"/] ? shared[raw.to_i].to_s : unescape(raw)
          # `r="C2"` says which column this is, so an empty cell in the middle
          # doesn't shift everything after it one to the left.
          cells[column(attrs[/\sr="([A-Z]+)/, 1]) || cells.size] = value
        end
        cells.any?(&:present?) ? cells.map(&:to_s) : nil
      end
    end

    # "A" → 0, "B" → 1, … "AA" → 26.
    def column(ref)
      return nil if ref.nil?
      ref.each_char.reduce(0) { |n, c| n * 26 + (c.ord - 64) } - 1
    end

    def unescape(s) = CGI.unescapeHTML(s.to_s)

    # ── PDFs ──────────────────────────────────────────────────────────────────

    def pdf(path)
      text = pdftotext(path)
      text = pdf_operators(File.binread(path)) if text.to_s.strip.length < 40
      return Result.new(nil, "That PDF has no text in it — a scan needs OCR, which Binders doesn't do.") if text.to_s.strip.empty?
      Result.new(cap(text), "#{text.split(/\f/).size} #{"page".pluralize(text.split(/\f/).size)}")
    end

    # poppler-utils if the system has it: it knows about fonts and columns.
    def pdftotext(path)
      out = IO.popen(["pdftotext", "-layout", "-q", path, "-"], err: File::NULL, &:read)
      $?&.success? ? clean(out) : nil
    rescue Errno::ENOENT, Errno::EPIPE
      nil
    end

    # Without it: inflate what can be inflated and pull the text-showing
    # operators out. Enough for ordinary text PDFs, nothing for scans.
    def pdf_operators(data)
      streams = data.scan(/stream\r?\n(.*?)endstream/m).flatten.map do |raw|
        Zlib::Inflate.inflate(raw)
      rescue Zlib::Error
        raw
      end
      streams.flat_map { |s| s.scan(/\((?:\\.|[^\\)])*\)\s*(?:Tj|TJ|')/) }
             .map { |op| op[/\((.*)\)/m, 1].to_s.gsub(/\\([()\\])/, '\1') }
             .reject(&:empty?).join("\n")
    end

    # ── A zip, with what Ruby already has ────────────────────────────────────

    module Zip
      module_function

      # One entry by name, found through the central directory and inflated if
      # it was deflated. Returns nil when the archive hasn't got it.
      def entry(data, name)
        eocd = data.rindex("PK\x05\x06".b) or return nil
        count = data[eocd + 10, 2].unpack1("v")
        pos = data[eocd + 16, 4].unpack1("V")
        count.times do
          break unless data[pos, 4] == "PK\x01\x02".b
          method = data[pos + 10, 2].unpack1("v")
          csize = data[pos + 20, 4].unpack1("V")
          nlen, elen, clen = data[pos + 28, 6].unpack("v3")
          local = data[pos + 42, 4].unpack1("V")
          if data[pos + 46, nlen] == name
            lnlen, lelen = data[local + 26, 4].unpack("v2")
            bytes = data[local + 30 + lnlen + lelen, csize]
            return method == 8 ? Zlib::Inflate.new(-Zlib::MAX_WBITS).inflate(bytes) : bytes
          end
          pos += 46 + nlen + elen + clen
        end
        nil
      end
    end
  end
end
