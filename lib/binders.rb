# frozen_string_literal: true

# Boot file: loads gems, connects the database, loads the domain.
# Everything (app, console, tests, seeds) starts with `require_relative "lib/binders"`.

# Local secrets and settings live in .env (gitignored). Loaded here without a
# gem; anything already in the real environment wins.
File.foreach(File.expand_path("../.env", __dir__)) do |line|
  key, value = line.match(/\A\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*\z/)&.captures
  ENV[key] ||= value.sub(/\A(["'])(.*)\1\z/m, '\2') if key
end if File.exist?(File.expand_path("../.env", __dir__))

# ActiveRecord parses DATABASE_URL on load and only understands `sqlite3:path`,
# so accept the friendlier `sqlite://path` and translate it first.
ENV["DATABASE_URL"] = ENV["DATABASE_URL"].sub(%r{\Asqlite3?://}, "sqlite3:") if ENV["DATABASE_URL"]&.start_with?("sqlite")

require "active_record"
require "active_support/all"
require "securerandom"
require "json"
require "csv"
require "fileutils"

module Binders
  # Said out loud in one place only: the MCP handshake, where a server has to
  # name itself and its version to whatever is connecting.
  VERSION = "1.0"
  ROOT = File.expand_path("..", __dir__)

  def self.root(*parts) = File.join(ROOT, *parts)
  def self.uploads_dir = ENV.fetch("UPLOADS_DIR", root("data", "uploads"))
  def self.secret = ENV["SESSION_SECRET"] || (@secret ||= load_or_create_secret)

  def self.load_or_create_secret
    path = root("data", ".session_secret")
    return File.read(path) if File.exist?(path)
    FileUtils.mkdir_p(File.dirname(path))
    SecureRandom.hex(64).tap { File.write(path, _1) }
  end
end

require_relative "binders/database"
require_relative "binders/markdown"
require_relative "binders/mailer"
require_relative "binders/fields"
require_relative "binders/models"
require_relative "binders/search"
require_relative "binders/actions"
require_relative "binders/demo"
require_relative "binders/templates"
require_relative "binders/charts"
require_relative "binders/commands"
require_relative "binders/ai"
require_relative "binders/message_filter"
require_relative "binders/csv_io"
require_relative "binders/forms"
require_relative "binders/mentions"
require_relative "binders/extract"
require_relative "binders/mcp"
