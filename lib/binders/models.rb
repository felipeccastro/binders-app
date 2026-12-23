# frozen_string_literal: true

# The domain. There are only two business entities: a Binder (a named
# collection) and a Record (one thing the business keeps track of). Each
# declares its fields once (see fields.rb); visibility rules live in
# `visible_to(membership)` scopes so every list, search, export, AI tool and
# console query sees the same slice of data.

# Who is acting right now (set per request by the app, or by `as` in the console).
class Current < ActiveSupport::CurrentAttributes
  attribute :membership
  delegate :user, :org, to: :membership, allow_nil: true
end

class ApplicationRecord < ActiveRecord::Base
  self.abstract_class = true
  include Binders::Fields

  def self.entity = model_name.plural # "records"
  def to_label = try(:name) || try(:title) || "#{self.class.name} ##{id}"
end

# ── Concerns ──────────────────────────────────────────────────────────────────

# A comma-separated list in one column, normalized on save. Used for record
# tags and, on a binder, for its vocabularies (statuses and tags).
module Listed
  extend ActiveSupport::Concern

  def self.normalize(value) = Array(value.is_a?(String) ? value.split(",") : value).map { _1.to_s.strip.downcase.squish.tr(" ", "_") }.reject(&:blank?).uniq.join(", ").presence
  def self.split(value) = value.to_s.split(",").map(&:strip).reject(&:blank?)

  class_methods do
    # `list :statuses` gives `status_list` plus normalization on save.
    def list(column, reader: nil)
      before_save { self[column] = Listed.normalize(self[column]) }
      define_method(reader || :"#{column}_list") { Listed.split(self[column]) }
    end
  end
end

module Tagged
  extend ActiveSupport::Concern

  included do
    include Listed
    list :tags, reader: :tag_list
    scope :tagged, ->(tag) { where("(', ' || coalesce(tags, '') || ',') LIKE ?", "%, #{sanitize_sql_like(tag.to_s.downcase.strip)},%") }
  end
end

# Writes `events` rows for creation, status changes and reassignment. This *is*
# the history shown on a record. Records hook `on_status_change` and
# `on_assignment` to email their subscribers.
module Historied
  extend ActiveSupport::Concern

  included do
    has_many :events, -> { order(created_at: :desc, id: :desc) }, as: :subject, dependent: :delete_all
    after_create_commit { log_event("created", note: "#{self.class.name} created") }
    after_update_commit :log_changes
  end

  def log_event(kind, from: nil, to: nil, note: nil)
    events.create!(org_id:, kind:, from_value: from, to_value: to, note:, user_id: Current.user&.id)
  end

  private

  def log_changes
    if (change = saved_change_to_status)
      log_event("status", from: change[0], to: change[1])
      try(:on_status_change, *change)
    end
    if respond_to?(:saved_change_to_assignee_id) && (change = saved_change_to_assignee_id)
      names = change.map { |uid| uid && User.find_by(id: uid)&.name }
      log_event("assigned", from: names[0], to: names[1], note: try(:assignment_note).presence)
      try(:on_assignment, change[1])
    end
  end
end

# Manual ordering by drag and drop: lower position = higher up.
module Positioned
  extend ActiveSupport::Concern

  included do
    before_create { self.position = (self.class.where(org_id:).maximum(:position) || 0) + 1 if position.to_i.zero? }
  end
end

module Searchable
  extend ActiveSupport::Concern

  included do
    after_save_commit { Binders::Search.index(self) }
    after_destroy_commit { Binders::Search.remove(self) }
  end
end

# A slug derived from the title or name, unique within whatever contains it: a
# binder is unique in its organization, a record is unique in its binder — which
# is why a record's address names its binder too.
module Slugged
  extend ActiveSupport::Concern

  included do
    class_attribute :slug_scope, instance_writer: false, default: %i[org_id]
    before_validation :ensure_slug
    validates :slug, presence: true
    validate :slug_is_free
  end

  def to_param = slug

  private

  def siblings = self.class.where(slug_scope.to_h { [_1, self[_1]] }).where.not(id:)

  def slug_is_free
    errors.add(:slug, "is already taken") if slug.present? && siblings.exists?(slug:)
  end

  def ensure_slug
    base = (slug.presence || to_label.to_s).parameterize.first(60).presence || self.class.name.downcase
    candidate, n = base, 1
    candidate = "#{base}-#{n += 1}" while siblings.exists?(slug: candidate)
    self.slug = candidate
  end
end

# ── Accounts ──────────────────────────────────────────────────────────────────

class Org < ApplicationRecord
  has_many :memberships, dependent: :destroy
  has_many :users, through: :memberships
  has_many :binders, -> { order(:position, :id) }, dependent: :destroy
  has_many :records, dependent: :destroy
  validates :name, presence: true
end

class User < ApplicationRecord
  # Dark, light, or whatever the browser says. Nobody is asked when they sign
  # up: "system" is the answer that is already right.
  THEMES = %w[system light dark].freeze
  has_secure_password
  has_many :memberships, dependent: :destroy
  has_many :orgs, through: :memberships
  has_many :subscriptions, dependent: :delete_all

  normalizes :email, with: -> { _1.strip.downcase }
  validates :name, presence: true
  validates :email, presence: true, uniqueness: true, format: { with: /\A[^@\s]+@[^@\s]+\z/ }
  validates :password, length: { minimum: 8 }, allow_nil: true
  validates :theme, inclusion: { in: THEMES }, allow_nil: true

  # What to stamp on the page, or nothing at all when the browser decides.
  def theme_choice = THEMES.include?(theme) ? theme : "system"
  def forced_theme = theme_choice == "system" ? nil : theme_choice

  # Team members are platform users, not business records: the people a record
  # can be assigned to are the staff of this org.
  scope :visible_to, lambda { |m|
    joins(:memberships).where(memberships: { org_id: m.org_id, role: %w[admin member], deactivated_at: nil }).distinct
  }
  scope :assignable_in, ->(org_id) { joins(:memberships).where(memberships: { org_id:, role: %w[admin member], deactivated_at: nil }).distinct }

  def invited? = invite_token.present?
  def active_memberships = memberships.where(deactivated_at: nil)
  def initials = name.to_s.split.map(&:first).first(2).join.upcase
  def to_label = name
end

class Membership < ApplicationRecord
  ROLES = %w[admin member guest].freeze
  belongs_to :user
  belongs_to :org
  belongs_to :record, optional: true # a guest acts on behalf of this record
  validates :role, inclusion: { in: ROLES }

  scope :active, -> { where(deactivated_at: nil) }
  scope :staff, -> { where(role: %w[admin member]) }

  ROLES.each { |r| define_method(:"#{r}?") { role == r } }
  def staff? = admin? || member?
  def active? = deactivated_at.nil?

  has_many :api_tokens, dependent: :destroy

  # Small per-person settings (last binder opened, filters per binder).
  def prefs = @prefs ||= (JSON.parse(preferences.to_s) rescue {}) || {}
  def pref(*path) = prefs.dig(*path.map(&:to_s))

  def remember!(*path, value)
    keys = path.map(&:to_s)
    target = keys[0..-2].reduce(prefs) { |h, k| h[k] ||= {} }
    return if target[keys.last] == value
    target[keys.last] = value
    update_column(:preferences, prefs.to_json)
  end

  # A guest sees their own record and everything linked to it — the client
  # portal falls out of ordinary visibility rules instead of being its own app.
  def guest_record_ids
    return [] unless record_id
    @guest_record_ids ||= [record_id] + RecordLink.linked_ids(record_id)
  end
end

# ── Binders ───────────────────────────────────────────────────────────────────

class Binder < ApplicationRecord
  include Listed, Searchable, Positioned, Slugged

  # The binder's general purpose, inherited by its records.
  KINDS = %w[general people work docs].freeze
  # How a binder presents its records. Some need something to work with: a board
  # needs a workflow to draw columns from, a calendar needs due dates.
  VIEWS = %w[list board table calendar gallery document].freeze
  VIEW_NEEDS = { "board" => :workflow? }.freeze
  # The one long read-only page of a binder's records was called "markdown"
  # after the thing it is written in rather than the thing it is. Saved
  # filters, bookmarks and rows that still say so are read as what they meant.
  VIEW_ALIASES = { "markdown" => "document" }.freeze
  def self.view_key(v) = VIEW_ALIASES.fetch(v.to_s, v.to_s)
  # There are no capabilities to switch on any more. Every record can be
  # assigned, scheduled, discussed, broken into steps and have files dropped on
  # it — the question "does this binder do checklists?" was one more thing to
  # set up before anybody could use it, and the answer was always yes once the
  # work turned out to need one. A record shows what it has; what it hasn't
  # got takes up no room.
  #
  # A new binder is a plain collection: a name, and what goes in it. Statuses,
  # tags and how it opens are settings, added once the work has shown what it
  # needs. Richer starting points live in Templates.

  field :name, required: true
  # Nobody is asked what type a binder is. All it decides is the colour the
  # binder is drawn in — its nav link, its rows, its records' pages — so a new
  # one simply takes the next colour along and the question never comes up.
  # The AI and the example workspaces still name one, because they know.
  field :kind, :select, options: KINDS, label: "Type", hint: "the colour it is drawn in; dealt out on its own"
  field :tag_options, :tags, label: "Tags", hint: "the only words records here may be tagged with"
  field :statuses, :tags, label: "Workflow", ordered: true,
                          hint: "the stages a record moves through, in order — leave it empty for a plain collection"
  # What goes on a record's list is a different kind of thing from what the
  # binder lists — a company's list holds its people — so a list has its own
  # words, set up once here for every list in the binder. Left empty, a record
  # on a list is called a record and carries no status and no tags.
  field :child_unit, label: "What a record on a list is", hint: "an employee, a task — blank means “record”"
  field :child_tag_options, :tags, label: "Tags for a list", hint: "the only words a record on a list may be tagged with"
  field :child_statuses, :tags, label: "Workflow for a list", ordered: true,
                                hint: "the stages a record on a list moves through, in order"
  field :view, :select, options: VIEWS, label: "Default view"
  field :visibility, :select, options: %w[team shared], hint: "shared binders are visible to external people too"
  field :description, :markdown

  list :statuses, reader: :status_list
  list :tag_options, reader: :tag_vocabulary
  list :child_statuses, reader: :child_status_list
  list :child_tag_options, reader: :child_tag_vocabulary

  belongs_to :org
  has_many :records, -> { order(:position, :id) }, dependent: :destroy
  # What the binder lists. A record nested under another one is read on that
  # record, so it is counted there rather than twice — `records` is still
  # everything the binder holds, which is what a deletion and an export mean.
  has_many :listed_records, -> { where(parent_id: nil).order(:position, :id) }, class_name: "Record"
  has_many :documents, -> { order(created_at: :desc) }, class_name: "Attachment", as: :owner, dependent: :destroy
  has_many :templates, -> { order(:tag) }, dependent: :delete_all

  validates :name, presence: true
  validates :kind, inclusion: { in: KINDS }
  validates :view, inclusion: { in: VIEWS }
  validates :visibility, inclusion: { in: %w[team shared] }
  before_validation :apply_defaults

  # A guest sees the shared binders, plus the binder holding the record they
  # act for — otherwise their own record would have nowhere to sit.
  scope :visible_to, lambda { |m|
    base = where(org_id: m.org_id).order(:position, :id)
    next base if m.staff?
    base.where("binders.visibility = 'shared' OR binders.id IN (SELECT binder_id FROM records WHERE id = :own)", own: m.record_id || 0)
  }
  scope :shared, -> { where(visibility: "shared") }
  # Publishing is a separate act from sharing with a guest: a published binder
  # is readable by anyone with the link, signed in or not.
  scope :published, -> { where.not(published_at: nil) }
  # An open form is the other direction: anyone with the link can write one
  # record into the binder, and read nothing at all.
  scope :form_open, -> { where.not(form_at: nil) }

  def workflow? = status_list.any?
  # A view the binder can't draw falls back to a list.
  def presentation = views.include?(k = ::Binder.view_key(view)) ? k : "list"
  def views = VIEWS.select { |v| (need = VIEW_NEEDS[v]).nil? || public_send(need) }
  def link = "/b/#{slug}"
  def published? = published_at.present?
  def public_link = "/p/b/#{id}-#{slug}"
  def form_open? = form_at.present?
  def form_link = "/f/#{id}-#{slug}"
  # What one of these is called. A plural name ("Clients") gives a good
  # singular; a name that is already singular ("Support", "Documentation")
  # doesn't, so those fall back to "record".
  def plural_name? = name.to_s.singularize.downcase != name.to_s.downcase
  def unit = plural_name? ? name.to_s.singularize.downcase : "record"
  # What one record on a list in this binder is called, and whether a list has a
  # workflow of its own.
  def child_unit_name = child_unit.to_s.strip.presence&.downcase&.singularize || "record"
  def child_units(count = 2) = child_unit_name.pluralize(count)
  def child_workflow? = child_status_list.any?
  def units(count = 2) = unit.pluralize(count)
  def search_text = [Binders::Markdown.plain(description), kind, tag_options, statuses].join(" ")

  # Nobody is asked what kind a binder is, but a caller that knows can say — the
  # AI, and the example workspace. `kind_changed?` can't tell a deliberate
  # "general" from the column's own default, which is also "general", so the
  # writer is what remembers having been told; otherwise a binder asking for the
  # first colour quietly got whichever one the rotation was up to.
  def kind=(value)
    @kind_given = value.present?
    super
  end

  private

  # Defaults are a starting point, not a rule: they fill in only what a new
  # binder didn't say. Clearing a workflow or a capability later has to stick.
  def apply_defaults
    self.kind = KINDS[::Binder.where(org_id:).count % KINDS.size] if new_record? && !@kind_given
    self.view = "list" if view.blank?
  end
end

# A Markdown body attached to one of a binder's tags. Records that pick the tag
# start from it, so a binder's vocabulary carries the shape of what it collects
# as well as its name. One template per tag, per binder.
class Template < ApplicationRecord
  field :tag, :select, required: true, hint: "one of this binder's tags"
  field :body, :markdown, label: "Template", hint: "Markdown a new record with this tag starts from"

  belongs_to :org
  belongs_to :binder

  before_validation { self.tag = Listed.normalize(tag)&.split(",")&.first }
  validates :tag, presence: true, uniqueness: { scope: :binder_id }
  validate :tag_within_vocabulary

  scope :visible_to, ->(m) { where(org_id: m.org_id, binder_id: ::Binder.visible_to(m).select(:id)) }

  # The template for the first of these tags that has one: the tags are in the
  # order the person wrote them, so the first one wins.
  def self.body_for(binder, tags)
    return nil if tags.blank?
    found = where(binder_id: binder.id, tag: tags).index_by(&:tag)
    tags.filter_map { found[_1]&.body.presence }.first
  end

  def to_label = tag.to_s.humanize
  def link = "#{binder.link}/templates"
  def summary = Binders::Markdown.plain(body).truncate(90)

  private

  def tag_within_vocabulary
    vocab = binder&.tag_vocabulary
    return if tag.blank? || vocab.blank? || vocab.include?(tag)
    errors.add(:tag, "can only be #{vocab.to_sentence(last_word_connector: " or ")} in #{binder.name}")
  end
end

# ── Records ───────────────────────────────────────────────────────────────────

class Record < ApplicationRecord
  include Tagged, Historied, Searchable, Positioned, Slugged

  # Two records in different binders can both be called "Onboarding", so a
  # record's slug is only promised to be unique inside its own binder — and its
  # address carries the binder to say which one it means.
  self.slug_scope = %i[org_id binder_id]

  PRIORITIES = %w[low normal high urgent].freeze
  # Statuses are a binder's own vocabulary, so "is this still open?" can't be a
  # fixed list. These words mean finished wherever a workflow uses them.
  CLOSED = %w[done closed resolved complete completed shipped delivered won lost cancelled archived churned].freeze
  FRESH_FOR = 7.days

  field :title, required: true
  field :status, :select
  field :priority, :select, options: PRIORITIES
  field :assignee_id, :ref, to: "User", label: "Assignee"
  field :tags, :tags
  field :due_on, :date, label: "Due"
  # The person this record is about. A public form has always written one and
  # the lists have always shown it; it took being able to invite everyone at
  # onboarding in one go to notice that nothing could *set* one.
  field :email, :email, hint: "the person this record is about — who an invite or a reply goes to"
  field :slug, hint: "worked out from the title; only a CSV import sets one"
  field :body, :markdown, label: "Description"

  belongs_to :org
  belongs_to :binder
  belongs_to :assignee, class_name: "User", optional: true
  has_many :checklist_items, -> { order(:done, :position, :id) }, dependent: :delete_all
  # A record is sometimes a heading over other records — a project over its
  # tasks, a release over its tickets. A child is a record like any other: it
  # lives in the binder, it is searched and exported with the rest, and it is
  # nested as well — it is only *read* somewhere else.
  #
  # A list is part of the record it is on, so deleting the record deletes it,
  # however deep it runs. Left behind, those records would be in the binder with
  # nothing over them and nothing that named them — found only by searching for
  # a name nobody remembers. The page that deletes one says what goes with it.
  belongs_to :parent, class_name: "Record", optional: true
  has_many :child_records, -> { order(:position, :id) }, class_name: "Record",
                           foreign_key: :parent_id, inverse_of: :parent, dependent: :destroy
  has_many :comments, -> { order(:created_at, :id) }, dependent: :delete_all
  has_many :attachments, -> { order(created_at: :desc) }, as: :owner, dependent: :destroy
  has_many :subscriptions, dependent: :delete_all
  has_many :subscribers, through: :subscriptions, source: :user
  has_many :mentions, dependent: :delete_all
  has_many :memberships, dependent: :nullify
  before_destroy { RecordLink.where(record_id: id).or(RecordLink.where(linked_record_id: id)).delete_all }

  validates :title, presence: true
  validates :priority, inclusion: { in: PRIORITIES }
  validate :status_within_workflow
  validate :parent_is_not_its_own_descendant
  validate :tags_within_vocabulary
  before_validation :inherit_binder_defaults
  before_validation :apply_tag_template, on: :create
  before_save do
    next unless assignee_id_changed?
    self.assigned_at = assignee_id && Time.current
    self.assignment_note = nil unless assignment_note_changed? # a comment belongs to one assignment
  end
  after_create_commit { subscribe(Current.user) }
  after_save_commit :claim_embedded_uploads
  after_save_commit :record_mentions
  # The description as it stood before this transaction started touching it.
  # Relations are worked out by comparing the two, and a record can be saved
  # more than once before the transaction commits — a create followed by a
  # status move, say — so the first value is the one worth keeping.
  before_save do
    next unless will_save_change_to_body?
    @body_before = body_was unless @body_touched
    @body_touched = true
  end
  after_commit :sync_body_links, on: %i[create update]

  scope :unresolved, -> { where(status: nil).or(where.not(status: CLOSED)) }
  # What an anonymous visitor may read: any record in a binder someone
  # published. A binder is the unit that gets published, so nothing smaller is
  # public on its own, and nothing is public by default.
  scope :publicly_visible, -> { where(binder_id: ::Binder.published.select(:id)) }
  scope :in_binder, ->(binder) { where(binder_id: binder.is_a?(::Binder) ? binder.id : binder) }

  # Staff see their whole organization. A guest sees the record they act for,
  # plus the records linked to it that live in a binder marked shared — the
  # client portal is these two rules and nothing more.
  scope :visible_to, lambda { |m|
    base = where(org_id: m.org_id)
    next base if m.staff?
    base.where(id: m.guest_record_ids)
        .where("records.binder_id IN (SELECT id FROM binders WHERE org_id = :org AND visibility = 'shared') OR records.id = :own",
               org: m.org_id, own: m.record_id || 0)
  }

  # The status/tag options a record can take come from its binder, so the form,
  # the CSV columns and the AI schema are all built per binder. Every other
  # field is on every record: a binder with no workflow is the only thing that
  # takes one away.
  def self.fields_for(binder, nested: false)
    statuses = (nested ? binder&.child_status_list : binder&.status_list).to_a
    vocab = (nested ? binder&.child_tag_vocabulary : binder&.tag_vocabulary).to_a
    fields.filter_map do |f|
      case f.name
      when :status then statuses.any? ? f.with(options: statuses) : nil
      # A binder that hasn't said what a record on a list may be tagged with has
      # said it carries none, so there is nothing to ask. Everywhere else a
      # binder with no vocabulary still takes whatever word you type.
      when :tags then nested && vocab.empty? ? nil : f.with(options: vocab.presence)
      else f
      end
    end
  end

  # The words this record may use. A record nested under another one is a
  # different kind of thing from the ones its binder lists, so it speaks the
  # vocabulary the binder set up for lists. A binder that set none up leaves it
  # with no status and no tags — the honest answer, rather than the wrong words.
  #
  # `status_list` and `tag_vocabulary` are the names a binder answers to, so
  # anything that can colour a status or a tag — `status_pill`, `tag_chip` — can
  # be handed the record itself and get the right ones.
  def nested? = parent_id.present?
  def status_list = (nested? ? binder&.child_status_list : binder&.status_list).to_a
  def tag_vocabulary = (nested? ? binder&.child_tag_vocabulary : binder&.tag_vocabulary).to_a
  def workflow? = status_list.any?
  def unit = nested? ? binder&.child_unit_name : (binder&.unit || "record")

  # A record lives inside its binder, and its address says so — and a nested one
  # lives on the record it hangs off, which the address says too, however deep
  # the nesting runs: /b/clients/r/harbor-group/r/ada-lovelace.
  def link = parent_id ? "#{parent.link}/r/#{slug}" : "#{binder&.link || "/b/-"}/r/#{slug}"
  def public? = binder&.published? || false
  def public_link = "/p/r/#{id}-#{slug}"
  def open? = status.blank? || CLOSED.exclude?(status)
  def history = events
  def search_text = [Binders::Markdown.plain(body), tags, status, source, binder&.name].join(" ")
  def kind = binder&.kind || "general"

  # The records a set of [binder slug, record slug] pairs names. A pair with no
  # binder is the short form from before records were addressed through their
  # binder: it matches on the record slug alone.
  def self.resolve_refs(org_id, refs)
    return [] if refs.empty?
    where(org_id:, slug: refs.map(&:last)).includes(:binder).select do |rec|
      refs.any? { |binder_slug, slug| slug == rec.slug && (binder_slug.nil? || binder_slug == rec.binder&.slug) }
    end
  end

  # Whether a piece of prose names this record.
  def named_in?(text)
    Binders::Markdown.record_refs(text).any? { |bs, s| s == slug && (bs.nil? || bs == binder&.slug) }
  end

  def linked_records = ::Record.where(id: RecordLink.linked_ids(id))
  def link_to!(other) = RecordLink.connect!(self, other)
  def unlink!(other) = RecordLink.disconnect!(self, other)

  # Every record under this one, however deep: what a move may not land inside,
  # because a record can't be put on a list it is already over.
  def descendant_ids
    found = []
    frontier = [id]
    until frontier.empty?
      frontier = ::Record.where(parent_id: frontier).pluck(:id) - found
      found.concat(frontier)
    end
    found
  end

  def checklist_progress = checklist_items.empty? ? 0 : (100 * checklist_items.count(&:done) / checklist_items.size)
  def guest_users = memberships.active.includes(:user).map(&:user)
  # Who hears when something happens on this record: the people who asked to,
  # and the person holding it. Never the whole team — a binder nobody follows
  # stays quiet, which is the point of following one.
  def listeners(except: nil)
    ([assignee].compact + subscribers.to_a).uniq.reject { _1.id == except&.id }
  end

  # The exception: a record a stranger just sent in through the public form has
  # nobody following it yet, so somebody has to be told it arrived.
  def team_users = [assignee].compact.presence || Membership.active.where(org_id:, role: "admin").includes(:user).map(&:user)

  # Recently assigned to this person and not opened since: shown highlighted in
  # lists and on the board instead of a notification.
  def fresh_for?(m)
    m&.user_id.present? && assignee_id == m.user_id && assigned_at.present? && assigned_at > FRESH_FOR.ago &&
      (assignee_seen_at.nil? || assignee_seen_at < assigned_at)
  end

  # Named in the description or the discussion, and not looked at since.
  def mentioned?(m) = m&.user_id.present? && mentions.unseen.exists?(user_id: m.user_id)

  # The one thing a list says about a record on someone's behalf. Assignment is
  # the louder of the two, so it wins when both are true.
  def attention_for(m)
    return "Assigned to you" if fresh_for?(m)
    return "Mentioned you" if mentioned?(m)
    nil
  end

  # Looking at the record is what clears both.
  def seen_by!(m)
    update_column(:assignee_seen_at, Time.current) if fresh_for?(m)
    mentions.unseen.where(user_id: m.user_id).update_all(seen_at: Time.current) if m&.user_id
  end
  def subscribed?(user) = user && subscriptions.exists?(user_id: user.id)
  def subscribe(user) = (subscriptions.find_or_create_by!(user_id: user.id) if user)
  def unsubscribe(user) = subscriptions.where(user_id: user.id).delete_all

  def on_status_change(from, to)
    Binders::Mailer.notify(listeners(except: Current.user), subject: "#{title}: #{to.to_s.humanize.downcase}",
                           body: "#{Current.user&.name || "Someone"} moved “#{title}” from #{from.to_s.humanize.downcase} to #{to.to_s.humanize.downcase}.", link:)
  end

  def on_assignment(user_id)
    return unless (user = User.find_by(id: user_id))
    subscribe(user)
    note = assignment_note.presence && "\n\n“#{assignment_note}”"
    Binders::Mailer.notify([user], subject: "Assigned to you: #{title}",
                           body: "#{Current.user&.name || "Someone"} assigned you “#{title}”.#{note}", link:)
  end

  private

  # Someone named in a description hears about it, the same as in a comment.
  def record_mentions
    Binders::Mentions.record!(self, body, by: Current.user) if saved_change_to_body? && body.present?
  end

  # A relation is a link in a description. Paste another record's address into
  # the prose — "caused by /r/checkout-fails-on-safari-17" — and the two records
  # point at each other from then on; take the link back out and they stop.
  #
  # Only what this edit changed is acted on, so a relation made another way (a
  # guest's record linked to the one they act for, the AI's link action) is left
  # alone. A pair is only cut when the other side's description doesn't name
  # this record back, because either description is enough to hold it.
  def sync_body_links
    return unless @body_touched
    was, now = [@body_before, body].map { Binders::Markdown.record_refs(_1) }
    @body_touched, @body_before = false, nil
    self.class.resolve_refs(org_id, now - was).each { link_to!(_1) unless _1.id == id }
    self.class.resolve_refs(org_id, was - now).each do |other|
      unlink!(other) unless other.id == id || named_in?(other.body)
    end
  end

  # An image dropped into a description belongs to the record it was dropped
  # into. Until it is claimed it is only visible to whoever uploaded it, which
  # a page anyone else reads — a teammate's, or a published one — can't live
  # with.
  def claim_embedded_uploads
    return unless saved_change_to_body?
    ids = body.to_s.scan(%r{/files/(\d+)}).flatten.uniq
    return if ids.empty?
    Attachment.where(id: ids, org_id:, owner_id: nil).update_all(owner_type: "Record", owner_id: id)
  end

  def inherit_binder_defaults
    self.priority = "normal" if priority.blank?
    # Moving a record onto a list, or off one, changes which words it may use,
    # because the vocabulary belongs to where it lands. A status or a tag the
    # new one hasn't got can't come along — the same rule as moving between
    # binders — and then the default below fills in what is missing.
    if persisted? && parent_id_changed?
      self.status = nil unless status_list.include?(status)
      self.tags = (tag_list & tag_vocabulary).join(", ") if nested? || tag_vocabulary.any?
    end
    self.status = status_list.first if status.blank? && workflow?
    self.status = nil if status.present? && binder && !workflow?
  end

  # A record can't be nested inside itself, at any remove. Making one always
  # nests it under a record that already exists, so only a move can ask for a
  # loop — and a loop is an address that never ends.
  def parent_is_not_its_own_descendant
    return if parent_id.blank?
    seen = [id].compact
    node = parent
    while node
      return errors.add(:parent_id, "can't be a record this one is already over") if seen.include?(node.id)
      seen << node.id
      node = node.parent
    end
  end

  # A tag can carry a Markdown template. A new record that picks the tag and
  # says nothing itself starts from it — through the form, the omnibar, a CSV
  # import or the AI, because it happens here rather than in a view.
  def apply_tag_template
    return if body.present? || binder.nil?
    self.body = ::Template.body_for(binder, tag_list)
  end

  def status_within_workflow
    return if status.blank? || binder.nil? || !workflow?
    return if status_list.include?(status)
    errors.add(:status, "must be one of #{status_list.to_sentence(last_word_connector: " or ")}")
  end

  def tags_within_vocabulary
    vocab = tag_vocabulary
    if nested? && vocab.blank? && tag_list.any?
      return errors.add(:tags, "aren't something a record on a list in #{binder&.name} carries")
    end
    return if vocab.blank?
    bad = tag_list - vocab
    errors.add(:tags, "can only be #{vocab.to_sentence(last_word_connector: " or ")} in #{binder.name}") if bad.any?
  end
end

# Relationships are symmetrical. One row holds the pair with the smaller id
# first, so linking A to B is the same fact as linking B to A.
class RecordLink < ApplicationRecord
  belongs_to :org
  belongs_to :record
  belongs_to :linked_record, class_name: "Record"

  def self.pair(a, b) = [a.to_i, b.to_i].minmax

  def self.connect!(a, b)
    raise ArgumentError, "A record can't be linked to itself" if a.id == b.id
    raise ArgumentError, "Records must be in the same organization" if a.org_id != b.org_id
    low, high = pair(a.id, b.id)
    find_or_create_by!(org_id: a.org_id, record_id: low, linked_record_id: high)
  end

  def self.disconnect!(a, b)
    low, high = pair(a.id, b.id)
    where(record_id: low, linked_record_id: high).delete_all
  end

  def self.linked_ids(record_id)
    where(record_id:).pluck(:linked_record_id) + where(linked_record_id: record_id).pluck(:record_id)
  end
end

class ChecklistItem < ApplicationRecord
  belongs_to :record, touch: true
  validates :title, presence: true
end

class Comment < ApplicationRecord
  KINDS = %w[comment email_out email_in].freeze
  belongs_to :org
  belongs_to :record, touch: true
  belongs_to :user, optional: true
  validates :body, presence: true
  validates :kind, inclusion: { in: KINDS }
  scope :delivered, -> { where(status: "sent") }
  def held? = status == "held"
  def email? = kind != "comment"
  def inbound? = kind == "email_in"
end

class Attachment < ApplicationRecord
  belongs_to :org
  belongs_to :owner, polymorphic: true, optional: true
  belongs_to :user, optional: true
  after_destroy_commit { File.delete(path) if File.exist?(path) }

  def self.store!(io:, filename:, content_type:, org:, user:, owner: nil, private: false)
    key = "#{SecureRandom.hex(12)}#{File.extname(filename.to_s).downcase.gsub(/[^.a-z0-9]/, "")}"
    FileUtils.mkdir_p(Binders.uploads_dir)
    size = File.open(File.join(Binders.uploads_dir, key), "wb") { |f| IO.copy_stream(io, f) }
    create!(org:, user:, owner:, private:, filename: File.basename(filename.to_s), content_type:, byte_size: size, storage_key: key)
  end

  def path = File.join(Binders.uploads_dir, storage_key)
  # An upload is served through the app, which checks who may read it. A file
  # the app *ships* — the pictures on the landing page's examples — has a path
  # for a key and is served from where it sits: nothing uploaded can have one,
  # because a key is hex and an extension.
  def url = storage_key.to_s.start_with?("/") ? storage_key : "/files/#{id}"
  def image? = content_type.to_s.start_with?("image/")
  def csv? = filename.to_s.downcase.end_with?(".csv") || content_type.to_s.include?("csv")

  # A file on a published page is readable by anyone, as long as what was
  # published is what owns it and it isn't marked private.
  def publicly_visible?
    return false if private? || owner.nil?
    case owner
    when ::Record then ::Record.publicly_visible.exists?(owner.id)
    when ::Binder then owner.published?
    else false
    end
  end

  # Unattached uploads belong to whoever dropped them; private files are for
  # staff only; everything else follows its owner's visibility.
  def accessible_by?(m)
    return false unless m && m.org_id == org_id
    return user_id == m.user_id if owner.nil?
    return m.staff? if private?
    owner.class.visible_to(m).exists?(owner.id)
  end
end

# A key for somebody's own tools — an editor, an agent, a script — to act as
# them through the MCP server. One key, one membership: the role it carries and
# the organization it can see are the ones it was made in, and nothing about a
# key widens either.
class ApiToken < ApplicationRecord
  PREFIX = "bnd"
  belongs_to :membership

  validates :name, presence: true
  scope :live, -> { where(revoked_at: nil) }

  # The key is random enough that a digest is all the protection it needs: 160
  # bits, hashed once, never stored and never recoverable. A password needs
  # bcrypt because people choose it; this one nobody chose.
  def self.digest_of(key) = Digest::SHA256.hexdigest("binders-api:#{key}")

  # Returns [token, key]. The key is the only time it exists in the clear.
  def self.issue!(membership, name)
    key = "#{PREFIX}_#{SecureRandom.alphanumeric(32)}"
    [create!(membership:, name: name.to_s.strip.presence || "Untitled key", digest: digest_of(key)), key]
  end

  # The membership a key acts as, or nil. Deactivated people and revoked keys
  # resolve to nobody, so taking someone off the team takes their keys with it.
  def self.membership_for(key)
    return nil if key.to_s.strip.empty?
    token = live.find_by(digest: digest_of(key.to_s.strip))
    return nil unless token&.membership&.active?
    token.update_column(:last_used_at, Time.current)
    token.membership
  end

  def revoke! = update!(revoked_at: Time.current)
  def revoked? = revoked_at.present?
  def tail = "#{PREFIX}_…"
end

class Event < ApplicationRecord
  belongs_to :subject, polymorphic: true
  belongs_to :user, optional: true

  def sentence
    case kind
    when "status" then "moved from #{from_value&.humanize&.downcase || "—"} to #{to_value&.humanize&.downcase}"
    when "assigned" then [to_value ? "assigned to #{to_value}" : "unassigned from #{from_value}", note.presence && "— “#{note}”"].compact.join(" ")
    when "moved" then "moved from #{from_value} to #{to_value}"
    when "published" then "published for anyone with the link"
    when "unpublished" then "made private again"
    when "linked" then "linked to #{to_value}"
    when "unlinked" then "unlinked from #{from_value}"
    else note.presence || kind.humanize
    end
  end
end

# Someone named in a record. Unseen mentions are what make a record glow on
# the lists of the person named, and what the dashboard counts per binder.
class Mention < ApplicationRecord
  belongs_to :org
  belongs_to :record
  belongs_to :user
  belongs_to :comment, optional: true

  scope :unseen, -> { where(seen_at: nil).where(created_at: ::Record::FRESH_FOR.ago..) }
end

class Subscription < ApplicationRecord
  belongs_to :user
  belongs_to :record
end

module Binders
  ENTITIES = { "records" => ::Record, "binders" => ::Binder }.freeze
  def self.entity(name) = ENTITIES.fetch(name.to_s.pluralize.downcase) { raise ArgumentError, "unknown entity #{name}" }
end
