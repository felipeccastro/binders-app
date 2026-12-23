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

      # Pre-pivot databases carry a `subscriptions` table keyed on requests.
      # `create_table ... if_not_exists` would leave it alone, and the new
      # unique index would then name a column the table hasn't got — which
      # SQLite quietly reads as the string literal 'record_id', so the index
      # lands on (user_id, 'record_id') and collides on the second row. Drop
      # it the way the pivot drops every other table it replaced.
      conn = ActiveRecord::Base.connection
      conn.drop_table(:subscriptions) if conn.table_exists?(:subscriptions) && conn.column_exists?(:subscriptions, :request_id)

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
          t.string :invite_token, index: { unique: true }
          t.timestamps
        end

        # role: admin | member (staff) | guest (an external person, tied to one record)
        create_table :memberships, if_not_exists: true do |t|
          t.references :user, null: false, foreign_key: { on_delete: :cascade }
          t.references :org, null: false, foreign_key: { on_delete: :cascade }
          t.string :role, null: false, default: "admin"
          t.bigint :record_id, index: true
          t.datetime :deactivated_at
          t.text :preferences
          t.timestamps
          t.index %i[user_id org_id], unique: true
        end

        # A binder is a named collection of records. `statuses` blank means no
        # workflow (a plain collection); `tag_options` is the binder's own
        # vocabulary; `capabilities` are the features switched on for it.
        create_table :binders, if_not_exists: true do |t|
          t.references :org, null: false, foreign_key: { on_delete: :cascade }
          t.string :name, null: false
          t.string :slug, null: false
          t.text :description
          t.string :kind, null: false, default: "general"
          t.text :statuses
          t.text :tag_options
          t.text :capabilities
          t.string :view, null: false, default: "list"
          t.string :visibility, null: false, default: "team"
          t.integer :position, null: false, default: 0
          t.timestamps
          t.index %i[org_id slug], unique: true
        end

        # A Markdown template attached to one of a binder's tags: a new record
        # that picks the tag starts from this body.
        create_table :templates, if_not_exists: true do |t|
          t.references :org, null: false, foreign_key: { on_delete: :cascade }
          t.references :binder, null: false, foreign_key: { on_delete: :cascade }
          t.string :tag, null: false
          t.text :body
          t.timestamps
          t.index %i[binder_id tag], unique: true
        end

        create_table :records, if_not_exists: true do |t|
          t.references :org, null: false, foreign_key: { on_delete: :cascade }
          t.references :binder, null: false, foreign_key: { on_delete: :cascade }
          t.string :title, null: false
          t.string :slug, null: false
          t.text :body
          t.string :status
          t.string :tags
          t.string :priority, null: false, default: "normal"
          t.bigint :assignee_id, index: true
          t.string :email
          t.date :due_on
          t.integer :position, null: false, default: 0
          t.datetime :assigned_at
          t.datetime :assignee_seen_at
          t.text :assignment_note
          t.text :source # provenance: where an imported record came from
          t.timestamps
          # A record is addressed through its binder — /b/clients/r/acme — so its
          # slug only has to be unique inside the binder it sits in.
          t.index %i[org_id binder_id slug], unique: true
        end

        # Relationships are symmetrical: one row, visible from both records.
        create_table :record_links, if_not_exists: true do |t|
          t.references :org, null: false, foreign_key: { on_delete: :cascade }
          t.bigint :record_id, null: false, index: true
          t.bigint :linked_record_id, null: false, index: true
          t.timestamps
          t.index %i[record_id linked_record_id], unique: true
        end

        create_table :checklist_items, if_not_exists: true do |t|
          t.references :record, null: false, foreign_key: { on_delete: :cascade }
          t.string :title, null: false
          t.boolean :done, null: false, default: false
          t.integer :position, null: false, default: 0
          t.timestamps
        end

        # kind: comment (internal discussion) | email_out | email_in
        create_table :comments, if_not_exists: true do |t|
          t.references :org, null: false, foreign_key: { on_delete: :cascade }
          t.references :record, null: false, foreign_key: { on_delete: :cascade }
          t.bigint :user_id
          t.string :kind, null: false, default: "comment"
          t.text :body, null: false
          t.string :status, null: false, default: "sent" # sent | held
          t.string :filter_verdict
          t.text :filter_note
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
          t.string :kind, null: false # created | status | assigned | linked | note
          t.string :from_value
          t.string :to_value
          t.text :note
          t.timestamps
        end

        # Who has been named in a record's description or discussion, and
        # whether they have looked since. One row per person per record.
        create_table :mentions, if_not_exists: true do |t|
          t.references :org, null: false, foreign_key: { on_delete: :cascade }
          t.references :record, null: false, foreign_key: { on_delete: :cascade }
          t.references :user, null: false, foreign_key: { on_delete: :cascade }
          t.bigint :comment_id
          t.datetime :seen_at
          t.timestamps
          t.index %i[record_id user_id], unique: true
        end

        create_table :subscriptions, if_not_exists: true do |t|
          t.references :user, null: false, foreign_key: { on_delete: :cascade }
          t.references :record, null: false, foreign_key: { on_delete: :cascade }
          t.timestamps
          t.index %i[user_id record_id], unique: true
        end

        # ── The pivot: clients, requests and the team used to be three fixed
        # tables. Everything a business keeps track of is a record now, and
        # team members are platform users rather than business records.
        %i[clients requests agents tasks onboarding_steps messages notifications].each { drop_table _1, if_exists: true }

        # Memberships survive the pivot (people keep their logins), so they are
        # migrated rather than dropped: a guest now points at a record.
        add_column :memberships, :record_id, :bigint unless column_exists?(:memberships, :record_id)
        add_index :memberships, :record_id unless index_exists?(:memberships, :record_id)
        %i[agent_id client_id].each { remove_column :memberships, _1 if column_exists?(:memberships, _1) }

        # Publishing: null means private, which is how everything starts.
        add_column :binders, :published_at, :datetime unless column_exists?(:binders, :published_at)
        add_column :records, :published_at, :datetime unless column_exists?(:records, :published_at)

        # A public intake form, open on a binder. Null means closed.
        add_column :binders, :form_at, :datetime unless column_exists?(:binders, :form_at)

        # Records used to be unique across the whole organization, because they
        # used to be addressed as /r/:slug. Now the binder leads the address, so
        # two binders can each hold an "Onboarding".
        if index_exists?(:records, %i[org_id slug], unique: true)
          remove_index :records, column: %i[org_id slug]
        end
        unless index_exists?(:records, %i[org_id binder_id slug], unique: true)
          add_index :records, %i[org_id binder_id slug], unique: true
        end

        # A checklist is a plain list of steps. Dates belong to the record the
        # list is on, not to the steps inside it.
        remove_column :checklist_items, :due_on if column_exists?(:checklist_items, :due_on)

        # A record nested under another one. One pointer, the child's: a parent
        # reads its list back through it, and a record with no parent — which is
        # nearly all of them — carries a null and nothing else.
        add_column :records, :parent_id, :bigint unless column_exists?(:records, :parent_id)
        add_index :records, :parent_id unless index_exists?(:records, :parent_id)

        # A key somebody's own tools sign in with. It belongs to a membership
        # rather than to a person, because everything in here is scoped by one:
        # a key carries exactly the role and the organization it was made in.
        # Only the digest is kept — the key itself is shown once and never
        # again, because a key you can read back out of a database is a
        # password lying in a table.
        create_table :api_tokens, if_not_exists: true do |t|
          t.references :membership, null: false, foreign_key: { on_delete: :cascade }
          t.string :name, null: false
          t.string :digest, null: false, index: { unique: true }
          t.datetime :last_used_at
          t.datetime :revoked_at
          t.timestamps
        end

        # Dark or light, or whatever the browser is set to. A person's, not a
        # workspace's: the same eyes in every organization they belong to.
        add_column :users, :theme, :string unless column_exists?(:users, :theme)

        # What a record on one of its records' lists is: a company's list holds
        # its people, not more companies, so the words belong to the binder but
        # not to the vocabulary its own records use. Set up once, for every list
        # in the binder; left empty, a record on a list carries no status and no
        # tags rather than borrowing ones that mean nothing.
        add_column :binders, :child_unit, :string unless column_exists?(:binders, :child_unit)
        add_column :binders, :child_statuses, :text unless column_exists?(:binders, :child_statuses)
        add_column :binders, :child_tag_options, :text unless column_exists?(:binders, :child_tag_options)
      end

      # Roles were renamed with the pivot: agents became members of the team,
      # and a client became a guest of one record.
      { "agent" => "member", "client" => "guest" }.each do |from, to|
        conn.exec_update("UPDATE memberships SET role = #{conn.quote(to)} WHERE role = #{conn.quote(from)}")
      end
      # Give pre-existing rows a distinct manual order.
      %w[records binders].each { conn.exec_update("UPDATE #{_1} SET position = id WHERE position = 0") }
      Search.create_index!
    end
  end
end
