# frozen_string_literal: true

module Binders
  # Connects ActiveRecord to SQLite (WAL mode) or Postgres from one URL:
  #
  #   DATABASE_URL=sqlite://data/binders.db         (default)
  #   DATABASE_URL=postgres://user:pass@host/dbname
  module Database
    module_function

    def url = ENV.fetch("DATABASE_URL", "sqlite://data/binders.db")
    def postgres? = ActiveRecord::Base.connection.adapter_name.match?(/postg/i)

    def connect!(url = self.url)
      if url.start_with?("postgres")
        ActiveRecord::Base.establish_connection(url)
      else
        path = url.sub(%r{\Asqlite3?:(//)?}, "")
        FileUtils.mkdir_p(File.dirname(path)) unless path == ":memory:"
        ActiveRecord::Base.establish_connection(
          adapter: "sqlite3", database: path, timeout: 5000,
          pragmas: { journal_mode: "wal", synchronous: "normal", foreign_keys: true }
        )
      end
      ActiveRecord::Base.logger = Logger.new($stdout) if ENV["SQL_LOG"]
      migrate!
    end

    # Drops every table and recreates the schema (tests, `bin/seed --reset`).
    def reset!
      conn = ActiveRecord::Base.connection
      tables = conn.tables - %w[schema_migrations ar_internal_metadata]
      if postgres?
        conn.execute("DROP TABLE IF EXISTS #{tables.map { conn.quote_table_name(_1) }.join(", ")} CASCADE") if tables.any?
      else
        conn.disable_referential_integrity do
          conn.execute("DROP TABLE IF EXISTS search_index")
          (conn.tables - %w[schema_migrations ar_internal_metadata]).each { conn.execute("DROP TABLE IF EXISTS #{conn.quote_table_name(_1)}") }
        end
      end
      migrate!
    end

    # Fast wipe between tests: keeps tables, deletes rows.
    def truncate!
      conn = ActiveRecord::Base.connection
      tables = conn.tables - %w[schema_migrations ar_internal_metadata]
      if postgres?
        conn.execute("TRUNCATE #{tables.map { conn.quote_table_name(_1) }.join(", ")} RESTART IDENTITY CASCADE")
      else
        conn.disable_referential_integrity { (tables - conn.tables.grep(/\Asearch_index_/)).each { conn.execute("DELETE FROM #{conn.quote_table_name(_1)}") } }
      end
    end

    # Idempotent: creates whatever is missing. Add new columns at the bottom with
    # `add_column ... unless column_exists?` so existing databases keep up.
    def migrate!
      ActiveRecord::Migration.verbose = false
      ActiveRecord::Schema.define do
        create_table :orgs, if_not_exists: true do |t|
          t.string :name, null: false
          t.timestamps
        end

        create_table :users, if_not_exists: true do |t|
          t.string :name, null: false
          t.string :email, null: false, index: { unique: true }
          t.string :phone
          t.string :password_digest, null: false
          t.timestamps
        end

        create_table :memberships, if_not_exists: true do |t|
          t.references :user, null: false, foreign_key: { on_delete: :cascade }
          t.references :org, null: false, foreign_key: { on_delete: :cascade }
          t.string :role, null: false, default: "admin" # admin | agent | client
          t.bigint :agent_id
          t.bigint :client_id
          t.timestamps
          t.index %i[user_id org_id], unique: true
        end

        create_table :agents, if_not_exists: true do |t|
          t.references :org, null: false, foreign_key: { on_delete: :cascade }
          t.string :name, null: false
          t.text :bio
          t.string :roles
          t.string :status, null: false, default: "active"
          t.string :tags
          t.string :email
          t.string :phone
          t.string :address
          t.bigint :report_to_id, index: true
          t.timestamps
        end

        create_table :clients, if_not_exists: true do |t|
          t.references :org, null: false, foreign_key: { on_delete: :cascade }
          t.string :name, null: false
          t.text :description
          t.string :address
          t.string :email
          t.string :phone
          t.string :website
          t.string :contact
          t.string :status, null: false, default: "lead"
          t.bigint :agent_id, index: true
          t.timestamps
        end

        create_table :requests, if_not_exists: true do |t|
          t.references :org, null: false, foreign_key: { on_delete: :cascade }
          t.string :title, null: false
          t.text :description
          t.string :slug, null: false
          t.string :tags
          t.string :status, null: false, default: "new"
          t.string :role
          t.string :project
          t.string :priority, null: false, default: "normal"
          t.bigint :agent_id, index: true
          t.bigint :client_id, index: true
          t.timestamps
          t.index %i[org_id slug], unique: true
        end

        create_table :tasks, if_not_exists: true do |t|
          t.references :request, null: false, foreign_key: { on_delete: :cascade }
          t.string :title, null: false
          t.boolean :done, null: false, default: false
          t.date :due_on
          t.integer :position, null: false, default: 0
          t.timestamps
        end

        create_table :onboarding_steps, if_not_exists: true do |t|
          t.references :client, null: false, foreign_key: { on_delete: :cascade }
          t.string :title, null: false
          t.boolean :done, null: false, default: false
          t.integer :position, null: false, default: 0
          t.timestamps
        end

        create_table :attachments, if_not_exists: true do |t|
          t.references :org, null: false, foreign_key: { on_delete: :cascade }
          t.references :owner, polymorphic: true
          t.bigint :user_id
          t.string :filename, null: false
          t.string :content_type
          t.bigint :byte_size
          t.string :storage_key, null: false
          t.boolean :private, null: false, default: false
          t.timestamps
        end

        create_table :events, if_not_exists: true do |t|
          t.references :org, null: false, foreign_key: { on_delete: :cascade }
          t.references :subject, polymorphic: true, null: false
          t.bigint :user_id
          t.string :kind, null: false # created | status | assigned | note
          t.string :from_value
          t.string :to_value
          t.text :note
          t.timestamps
        end

        create_table :notifications, if_not_exists: true do |t|
          t.references :org, null: false, foreign_key: { on_delete: :cascade }
          t.references :user, null: false, foreign_key: { on_delete: :cascade }
          t.string :body, null: false
          t.string :link
          t.datetime :read_at
          t.timestamps
        end

        create_table :messages, if_not_exists: true do |t|
          t.references :org, null: false, foreign_key: { on_delete: :cascade }
          t.references :client, null: false, foreign_key: { on_delete: :cascade }
          t.bigint :user_id
          t.string :direction, null: false # outbound (team -> client) | inbound
          t.text :body, null: false
          t.string :status, null: false, default: "sent" # sent | held
          t.string :filter_verdict # pass | warn | hold
          t.text :filter_note
          t.timestamps
        end
      end
      Search.create_index!
    end
  end
end
