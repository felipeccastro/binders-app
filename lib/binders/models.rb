# frozen_string_literal: true

# The domain. Each entity declares its fields once (see fields.rb); visibility
# rules live in `visible_to(membership)` scopes so every list, search, export,
# AI tool and console query sees the same slice of data.

# Who is acting right now (set per request by the app, or by `as` in the console).
class Current < ActiveSupport::CurrentAttributes
  attribute :membership
  delegate :user, :org, to: :membership, allow_nil: true
end

class ApplicationRecord < ActiveRecord::Base
  self.abstract_class = true
  include Binders::Fields

  def self.entity = model_name.plural # "clients"
  def to_label = try(:name) || try(:title) || "#{self.class.name} ##{id}"
end

# ── Concerns ──────────────────────────────────────────────────────────────────

module Tagged
  extend ActiveSupport::Concern

  included do
    before_save { self.tags = Tagged.normalize(tags) if has_attribute?(:tags) }
    scope :tagged, ->(tag) { where("(', ' || coalesce(tags, '') || ',') LIKE ?", "%, #{sanitize_sql_like(tag.to_s.downcase.strip)},%") }
  end

  def self.normalize(value) = Array(value.is_a?(String) ? value.split(",") : value).map { _1.to_s.strip.downcase }.reject(&:blank?).uniq.join(", ").presence
  def tag_list = tags.to_s.split(",").map(&:strip).reject(&:blank?)
end

# Writes `events` rows for creation, status changes and reassignment, and
# notifies the people who care. This *is* the pipeline history for clients.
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
      Notification.notify(recipients, "#{to_label} moved to #{change[1].humanize.downcase}", link)
    end
    if respond_to?(:saved_change_to_agent_id) && (change = saved_change_to_agent_id)
      names = change.map { |aid| aid && Agent.find_by(id: aid)&.name }
      log_event("assigned", from: names[0], to: names[1])
      Notification.notify(Membership.where(org_id:, agent_id: change[1]).map(&:user), "You were assigned #{to_label}", link) if change[1]
    end
  end
end

module Searchable
  extend ActiveSupport::Concern

  included do
    after_save_commit { Binders::Search.index(self) }
    after_destroy_commit { Binders::Search.remove(self) }
  end
end

# ── Accounts ──────────────────────────────────────────────────────────────────

class Org < ApplicationRecord
  has_many :memberships, dependent: :destroy
  has_many :users, through: :memberships
  has_many :agents, dependent: :destroy
  has_many :clients, dependent: :destroy
  has_many :requests, dependent: :destroy
  validates :name, presence: true
end

class User < ApplicationRecord
  has_secure_password
  has_many :memberships, dependent: :destroy
  has_many :orgs, through: :memberships
  has_many :notifications, dependent: :delete_all

  normalizes :email, with: -> { _1.strip.downcase }
  validates :name, presence: true
  validates :email, presence: true, uniqueness: true, format: { with: /\A[^@\s]+@[^@\s]+\z/ }
  validates :password, length: { minimum: 8 }, allow_nil: true
end

class Membership < ApplicationRecord
  ROLES = %w[admin agent client].freeze
  belongs_to :user
  belongs_to :org
  belongs_to :agent, optional: true
  belongs_to :client, optional: true
  validates :role, inclusion: { in: ROLES }

  ROLES.each { |r| define_method(:"#{r}?") { role == r } }
  def staff? = admin? || agent?

  # The agent plus everyone who reports to them (agents see their team's work).
  def team_agent_ids
    return [] unless agent_id
    @team_agent_ids ||= [agent_id] + Agent.where(org_id:, report_to_id: agent_id).pluck(:id)
  end
end

# ── Domain ────────────────────────────────────────────────────────────────────

class Agent < ApplicationRecord
  include Tagged, Historied, Searchable

  STATUSES = %w[active away inactive].freeze

  field :name, required: true
  field :roles, :tags, hint: "e.g. designer, accountant"
  field :status, :select, options: STATUSES
  field :email, :email
  field :phone, :tel
  field :address
  field :tags, :tags
  field :report_to_id, :ref, to: "Agent", label: "Reports to"
  field :bio, :markdown

  belongs_to :org
  belongs_to :report_to, class_name: "Agent", optional: true
  has_many :reports, class_name: "Agent", foreign_key: :report_to_id, dependent: :nullify
  has_many :clients, dependent: :nullify
  has_many :requests, dependent: :nullify
  has_many :documents, -> { order(created_at: :desc) }, class_name: "Attachment", as: :owner, dependent: :destroy
  has_many :memberships, dependent: :nullify

  before_save { self.roles = Tagged.normalize(roles) }
  validates :name, presence: true
  validates :status, inclusion: { in: STATUSES }
  validate { errors.add(:report_to_id, "can't be themselves") if report_to_id && report_to_id == id }

  scope :visible_to, lambda { |m|
    base = where(org_id: m.org_id)
    if m.admin? then base
    elsif m.agent? then base.where(id: m.team_agent_ids + [Agent.where(id: m.agent_id).pick(:report_to_id)].compact)
    else base.where(id: Client.where(id: m.client_id).select(:agent_id))
    end
  }

  def role_list = roles.to_s.split(",").map(&:strip).reject(&:blank?)
  def link = "/team/#{id}"
  def recipients = Membership.where(org_id:).where("role = 'admin' OR agent_id = ?", id).includes(:user).map(&:user)
  def search_text = [bio, roles, tags, email, phone, address].join(" ")
  def initials = name.split.map(&:first).first(2).join.upcase
end

class Client < ApplicationRecord
  include Historied, Searchable

  STATUSES = %w[lead qualified proposal onboarding active paused churned].freeze
  DEFAULT_ONBOARDING = ["Kickoff call", "Collect documents", "Sign agreement", "Set up billing", "First deliverable"].freeze

  field :name, required: true
  field :status, :select, options: STATUSES
  field :contact, hint: "primary contact person", client_editable: true
  field :email, :email, client_editable: true
  field :phone, :tel, client_editable: true
  field :website, :url, client_editable: true
  field :address, client_editable: true
  field :agent_id, :ref, to: "Agent", label: "Owner", hint: "the team member who looks after this client"
  field :description, :markdown

  belongs_to :org
  belongs_to :agent, optional: true
  has_many :requests, dependent: :nullify
  has_many :onboarding_steps, -> { order(:position, :id) }, dependent: :delete_all
  has_many :documents, -> { order(created_at: :desc) }, class_name: "Attachment", as: :owner, dependent: :destroy
  has_many :messages, -> { order(:created_at, :id) }, dependent: :delete_all
  has_many :memberships, dependent: :nullify

  validates :name, presence: true
  validates :status, inclusion: { in: STATUSES }
  after_create { DEFAULT_ONBOARDING.each_with_index { |t, i| onboarding_steps.create!(title: t, position: i) } }

  scope :visible_to, lambda { |m|
    base = where(org_id: m.org_id)
    if m.admin? then base
    elsif m.agent? then base.where(agent_id: m.team_agent_ids)
    else base.where(id: m.client_id)
    end
  }

  def pipeline_history = events.where(kind: %w[created status]).reorder(:created_at, :id)
  def onboarding_progress = onboarding_steps.empty? ? 0 : (100 * onboarding_steps.count(&:done) / onboarding_steps.size)
  def link = "/clients/#{id}"
  def recipients = Membership.where(org_id:).where("role = 'admin' OR (agent_id IS NOT NULL AND agent_id = ?)", agent_id).includes(:user).map(&:user)
  def search_text = [Binders::Markdown.plain(description), contact, email, phone, website, address].join(" ")
end

class Request < ApplicationRecord
  include Tagged, Historied, Searchable

  STATUSES = %w[new triaged in_progress waiting done cancelled].freeze
  PRIORITIES = %w[low normal high urgent].freeze
  OPEN = %w[new triaged in_progress waiting].freeze

  field :title, required: true
  field :status, :select, options: STATUSES
  field :priority, :select, options: PRIORITIES
  field :client_id, :ref, to: "Client", label: "Client"
  field :agent_id, :ref, to: "Agent", label: "Assignee"
  field :role, hint: "the kind of expertise needed"
  field :project
  field :tags, :tags
  field :slug, hint: "leave blank to generate from the title"
  field :description, :markdown

  belongs_to :org
  belongs_to :agent, optional: true
  belongs_to :client, optional: true
  has_many :tasks, -> { order(:done, :position, :id) }, dependent: :delete_all
  has_many :attachments, -> { order(created_at: :desc) }, as: :owner, dependent: :destroy

  validates :title, presence: true
  validates :status, inclusion: { in: STATUSES }
  validates :priority, inclusion: { in: PRIORITIES }
  validates :slug, presence: true, uniqueness: { scope: :org_id }
  before_validation :ensure_slug
  after_create_commit { Notification.notify(recipients, "New request: #{title}", link) }

  scope :unresolved, -> { where(status: OPEN) }
  scope :visible_to, lambda { |m|
    base = where(org_id: m.org_id)
    if m.admin? then base
    elsif m.agent? then base.where(agent_id: m.team_agent_ids).or(base.where(client_id: Client.where(agent_id: m.team_agent_ids).select(:id)))
    else base.where(client_id: m.client_id)
    end
  }

  def to_param = slug
  def link = "/requests/#{slug}"
  def open? = OPEN.include?(status)
  def history = events
  def search_text = [Binders::Markdown.plain(description), tags, role, project, slug].join(" ")

  def recipients
    agent_for = agent_id || client&.agent_id
    users = Membership.where(org_id:).where("role = 'admin' OR (agent_id IS NOT NULL AND agent_id = ?)", agent_for).includes(:user).map(&:user)
    users += Membership.where(org_id:, client_id:).includes(:user).map(&:user) if client_id
    users.uniq
  end

  private

  def ensure_slug
    base = (slug.presence || title.to_s).parameterize.first(60).presence || "request"
    candidate, n = base, 1
    candidate = "#{base}-#{n += 1}" while Request.where(org_id:, slug: candidate).where.not(id:).exists?
    self.slug = candidate
  end
end

class Task < ApplicationRecord
  belongs_to :request, touch: true
  validates :title, presence: true
end

class OnboardingStep < ApplicationRecord
  belongs_to :client, touch: true
  validates :title, presence: true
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
  def url = "/files/#{id}"
  def image? = content_type.to_s.start_with?("image/")
  def csv? = filename.to_s.downcase.end_with?(".csv") || content_type.to_s.include?("csv")

  # Private documents (agents') are visible to admins and the agent alone;
  # unattached uploads only to the person who dropped them.
  def accessible_by?(m)
    return false unless m && m.org_id == org_id
    return user_id == m.user_id if owner.nil?
    return m.admin? || m.agent_id == owner_id if private? || owner_type == "Agent"
    owner.class.visible_to(m).exists?(owner.id)
  end
end

class Event < ApplicationRecord
  belongs_to :subject, polymorphic: true
  belongs_to :user, optional: true

  def sentence
    case kind
    when "status" then "moved from #{from_value&.humanize&.downcase || "—"} to #{to_value&.humanize&.downcase}"
    when "assigned" then to_value ? "assigned to #{to_value}" : "unassigned from #{from_value}"
    else note.presence || kind.humanize
    end
  end
end

class Notification < ApplicationRecord
  belongs_to :org
  belongs_to :user
  scope :unread, -> { where(read_at: nil) }

  # Fans a message out to users, skipping whoever caused it.
  def self.notify(users, body, link = nil)
    org_id = Current.org&.id
    Array(users).compact.uniq.each do |u|
      next if u.id == Current.user&.id
      oid = org_id || u.memberships.first&.org_id
      create!(org_id: oid, user: u, body: body.truncate(250), link:) if oid
    end
  end
end

class Message < ApplicationRecord
  belongs_to :org
  belongs_to :client
  belongs_to :user, optional: true
  validates :body, presence: true
  validates :direction, inclusion: { in: %w[outbound inbound] }
  scope :delivered, -> { where(status: "sent") }
  def held? = status == "held"
end

module Binders
  ENTITIES = { "clients" => Client, "requests" => Request, "agents" => Agent }.freeze
  def self.entity(name) = ENTITIES.fetch(name.to_s.pluralize.downcase) { raise ArgumentError, "unknown entity #{name}" }
end
