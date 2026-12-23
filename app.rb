# frozen_string_literal: true

require "sinatra/base"
require "erubi"
require "rack/protection"
require_relative "lib/binders"

# HTTP layer. Routes stay thin: they find records through `visible_to`, call an
# action from Binders::Actions, and render a template. Fragment responses
# (omnibar, inline forms) are plain HTML partials swapped in by lib.js.
#
# Two nouns, two URL spaces: /b/:binder is a collection, /r/:record is one
# thing in it. Everything administrative lives under /settings.
class App < Sinatra::Base
  # A CSRF token answers one question: did a browser send this because a page on
  # another site told it to? The MCP endpoint can't be made to — it carries a key
  # in a header, which no browser attaches on anybody's behalf, and it reads no
  # cookie. Rack::Protection has no path filter, so the check is wired around it
  # here rather than switched off anywhere.
  class CsrfExceptKeys
    EXEMPT = "/mcp"

    def initialize(app)
      @plain = app
      @guarded = Rack::Protection::AuthenticityToken.new(app)
    end

    def call(env) = (env["PATH_INFO"] == EXEMPT ? @plain : @guarded).call(env)
  end

  configure do
    set :root, __dir__
    set :views, File.join(__dir__, "views")
    set :public_folder, File.join(__dir__, "public")
    set :erb, escape_html: true
    set :sessions, same_site: :lax, httponly: true, secure: ENV["RACK_ENV"] == "production", expire_after: 30 * 24 * 3600
    set :session_secret, Binders.secret
    set :show_exceptions, false
    set :raise_errors, ENV["RACK_ENV"] == "test"
    use CsrfExceptKeys
    Binders::Database.connect! unless ActiveRecord::Base.connected?
  end

  get("/__reload_probe") { "probe-ok" }

  before do
    Current.reset
    Current.membership = current_membership
  end

  after { ActiveRecord::Base.connection_handler.clear_active_connections! }

  # ── Helpers ─────────────────────────────────────────────────────────────────

  helpers do
    def current_user = @current_user ||= session[:user_id] && User.find_by(id: session[:user_id])

    def current_membership
      return unless current_user
      @current_membership ||= current_user.active_memberships.includes(:org, :record).find_by(org_id: session[:org_id]) ||
                              current_user.active_memberships.includes(:org, :record).first&.tap { session[:org_id] = _1.org_id }
    end

    def m = Current.membership

    # Versioned asset URLs so browsers never pair new HTML with a stale stylesheet.
    def asset(name) = "/#{name}?v=#{File.mtime(File.join(settings.public_folder, name)).to_i}"
    def fragment? = request.xhr? || request.env["HTTP_X_FRAGMENT"] == "1"

    # The binders in the sidebar and the nav: one query per request.
    def binders = @binders ||= ::Binder.visible_to(m).to_a

    # ── The open list ──────────────────────────────────────────────────────
    # Whichever list the page is showing — a real binder page, or a set the
    # omnibar printed into it — so that a follow-up ("only the urgent ones",
    # "chart these by status") has something to refer to.
    DOCUMENT_BLOCKS = %w[records list binders hits chart].freeze

    def open_list = session[:open]

    def remember_list!(**attrs) = session[:open] = attrs.transform_keys(&:to_s).compact

    # The set behind the first results-shaped block, if the answer has one.
    def result_list(blocks)
      b = blocks.find { DOCUMENT_BLOCKS.include?(_1[:type].to_s) } or return nil
      case b[:type].to_s
      when "records" then { title: b[:title], entity: "records", filters: b[:filters] || {}, count: b[:records].size }
      when "chart" then { title: b[:chart].title, entity: "records", filters: b[:chart].filters, count: b[:chart].records }
      when "binders" then { title: b[:title], ids: b[:binders].map { "binders:#{_1.id}" }, count: b[:binders].size }
      else
        records = b[:records] || b[:hits].map(&:record)
        { title: b[:title], ids: records.map { "#{_1.class.entity}:#{_1.id}" }, count: records.size }
      end
    end

    def list_summary(list)
      binder = list[:filters] && Binders::Actions.binder_from(m, list[:filters]["binder"])
      what = binder ? binder.units(list[:count]) : "record".pluralize(list[:count])
      [[list[:count], what].join(" "), *list[:filters]&.except("binder")&.map { |k, v| "#{k.tr("_", " ")}: #{v}" }].join(" · ")
    end

    def list_title(binder, filters)
      [binder&.name || "Records", *filters.values_at("status", "priority", "tag", "q").compact_blank].join(" · ")
    end

    def csrf_token = Rack::Protection::AuthenticityToken.token(session)
    def csrf_field = %(<input type="hidden" name="authenticity_token" value="#{csrf_token}">)
    def md(text) = Binders::Markdown.render(text)

    # A description can name another record mid-sentence: paste its address in
    # and the link reads as the record's own name. The relation itself is kept
    # by Record; this is only how it is set on the page. A link already written
    # out in Markdown keeps whatever label its author gave it.
    def record_names(text)
      refs = Binders::Markdown.record_refs(text)
      return text.to_s if refs.empty? || m.nil?
      found = ::Record.resolve_refs(m.org_id, refs).select { ::Record.visible_to(m).exists?(_1.id) }
      text.to_s.gsub(%r{(?<![(\[])#{Binders::Markdown::RECORD_LINK.source}}i) do
        whole, binder_slug, slug = Regexp.last_match(0), Regexp.last_match(1)&.downcase, Regexp.last_match(2).downcase
        rec = found.find { _1.slug == slug && (binder_slug.nil? || _1.binder&.slug == binder_slug) }
        rec ? "[#{rec.to_label.tr("[]", "()")}](#{rec.link})" : whole
      end
    end
    def flash = (@flash ||= session.delete(:flash))
    def notice!(msg) = session[:flash] = msg
    def partial(name, **locals) = erb(:"shared/_#{name}", layout: false, locals: locals.merge(locals:))

    def require_login!
      return if m
      halt fragment? ? 401 : redirect("/login?next=#{CGI.escape(request.fullpath)}")
    end

    # The record a `/b/:binder/r/:slug` route is about. The binder is part of the
    # address because a record's slug is only unique inside it, so the lookup is
    # scoped the same way — an id still works in either position.
    def find_record!
      binder = Binders::Actions.find!(m, "binders", params[:binder])
      slug = params[:path].to_s.split("/r/").last.to_s
      rec = ::Record.visible_to(m).in_binder(binder)
      found = slug.match?(/\A\d+\z/) ? rec.find_by(id: slug) : rec.find_by(slug:)
      found or raise ActiveRecord::RecordNotFound, "No record #{slug} in #{binder.name}"
    end

    def require_staff! = (require_login!; m.staff? || halt(403, erb(:denied)))
    def require_admin! = (require_login!; m.admin? || halt(403, erb(:denied)))

    # Linear-style status: a small state icon plus the word. The icon's shape
    # encodes the stage (dashed = not started, half = moving, check = done).
    #
    # Statuses are a binder's own words, so the stage is read from the word when
    # we recognise it and from its place in the workflow when we don't.
    STATUS_STAGE = {
      "backlog" => "backlog", "lead" => "backlog", "new" => "backlog", "inbox" => "backlog", "idea" => "backlog", "draft" => "backlog",
      "todo" => "todo", "triage" => "todo", "qualified" => "todo", "ready" => "todo", "next" => "todo", "planned" => "todo",
      "in_progress" => "progress", "progress" => "progress", "doing" => "progress", "proposal" => "progress",
      "onboarding" => "progress", "review" => "progress", "in_review" => "progress", "writing" => "progress",
      "blocked" => "paused", "paused" => "paused", "waiting" => "paused", "on_hold" => "paused", "away" => "paused",
      "done" => "done", "closed" => "done", "resolved" => "done", "complete" => "done", "completed" => "done",
      "shipped" => "done", "delivered" => "done", "published" => "done", "won" => "done", "active" => "done", "live" => "done",
      "cancelled" => "cancelled", "archived" => "cancelled", "churned" => "cancelled", "lost" => "cancelled",
      "rejected" => "cancelled", "duplicate" => "cancelled", "inactive" => "cancelled"
    }.freeze
    STATUS_ICONS = {
      "backlog" => '<circle cx="7" cy="7" r="5.5" fill="none" stroke="currentColor" stroke-width="1.5" stroke-dasharray="2.2 2"/>',
      "todo" => '<circle cx="7" cy="7" r="5.5" fill="none" stroke="currentColor" stroke-width="1.5"/>',
      "progress" => '<circle cx="7" cy="7" r="5.5" fill="none" stroke="currentColor" stroke-width="1.5"/><path d="M7 3.5a3.5 3.5 0 0 1 0 7z" fill="currentColor"/>',
      "paused" => '<circle cx="7" cy="7" r="5.5" fill="none" stroke="currentColor" stroke-width="1.5"/><path d="M5.6 4.8v4.4M8.4 4.8v4.4" stroke="currentColor" stroke-width="1.4" stroke-linecap="round"/>',
      "done" => '<circle cx="7" cy="7" r="6.25" fill="currentColor"/><path d="m4.4 7.2 1.8 1.8 3.4-3.6" fill="none" stroke="var(--bg)" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/>',
      "cancelled" => '<circle cx="7" cy="7" r="6.25" fill="currentColor"/><path d="m5 5 4 4m0-4-4 4" stroke="var(--bg)" stroke-width="1.5" stroke-linecap="round"/>'
    }.freeze
    PRIORITY_ICONS = { "low" => 1, "normal" => 2, "high" => 3 }.freeze

    def status_stage(value, binder = nil)
      return STATUS_STAGE[value.to_s] if STATUS_STAGE.key?(value.to_s)
      order = binder&.status_list || []
      i = order.index(value.to_s)
      return "todo" if i.nil?
      return "backlog" if i.zero?
      i == order.size - 1 ? "done" : "progress"
    end

    # A tag's colour. Tags are each binder's own vocabulary, so the words can't
    # be known in advance and a table of them would always be missing whatever
    # somebody just invented.
    #
    # Within a binder the colours simply run in the order the vocabulary is
    # written, which is the only way to promise that no two tags in the same
    # list look alike — six colours and four tags collide more often than not
    # if you deal them by hashing the word. A tag from outside a vocabulary (a
    # binder that lets any word through) falls back to a hue worked out from
    # the word, so it is at least the same colour wherever it appears.
    #
    # A few words that mean the same thing in any company — bug, feature, help
    # — keep their own colour in the stylesheet, which overrides both.
    TAG_HUES = 6
    def tag_hue(tag, binder = nil)
      i = (binder.tag_vocabulary.index(tag.to_s) if binder.respond_to?(:tag_vocabulary))
      return (i % TAG_HUES) + 1 if i
      (tag.to_s.downcase.each_byte.reduce(7) { |h, b| (h * 31 + b) % 1_000_003 } % TAG_HUES) + 1
    end

    def tag_chip(tag, binder = nil)
      %(<tag-chip data-tag="#{Rack::Utils.escape_html(tag)}" data-hue="#{tag_hue(tag, binder)}">) +
        %(#{Rack::Utils.escape_html(tag.to_s.humanize)}</tag-chip>)
    end

    def status_pill(value, kind = nil, binder: nil)
      return "" if value.blank?
      v = Rack::Utils.escape_html(value)
      label = Rack::Utils.escape_html(kind == "role" ? role_label(value) : value.to_s.humanize)
      return %(<status-pill data-kind="#{kind}" data-value="#{v}">#{priority_icon(value)}#{label}</status-pill>) if kind == "priority"
      return %(<status-pill data-kind="badge" data-value="#{v}">#{label}</status-pill>) if kind
      stage = status_stage(value, binder)
      %(<status-pill data-stage="#{stage}" data-value="#{v}"><svg viewBox="0 0 14 14" width="14" height="14" aria-hidden="true">#{STATUS_ICONS[stage]}</svg>#{label}</status-pill>)
    end

    def priority_icon(value)
      if value.to_s == "urgent"
        return '<svg viewBox="0 0 14 14" width="14" height="14" aria-hidden="true"><rect x="1" y="1" width="12" height="12" rx="3" fill="currentColor"/><path d="M7 3.8v3.6" stroke="var(--bg)" stroke-width="1.6" stroke-linecap="round"/><circle cx="7" cy="9.9" r=".95" fill="var(--bg)"/></svg>'
      end
      on = PRIORITY_ICONS.fetch(value.to_s, 0)
      bars = 3.times.map { |i| %(<rect x="#{1.5 + i * 4}" y="#{9 - i * 3}" width="3" height="#{4 + i * 3}" rx="1" fill="currentColor" opacity="#{i < on ? 1 : 0.25}"/>) }.join
      %(<svg viewBox="0 0 14 14" width="14" height="14" aria-hidden="true">#{bars}</svg>)
    end

    def role_label(role) = { "admin" => "Admin", "member" => "Team", "guest" => "Guest" }.fetch(role.to_s, role.to_s.humanize)

    def ago(t)
      return "" unless t
      s = (Time.current - t).to_i
      txt = if s < 60 then "just now"
            elsif s < 3600 then "#{s / 60}m ago"
            elsif s < 86_400 then "#{s / 3600}h ago"
            elsif s < 7 * 86_400 then "#{s / 86_400}d ago"
            else t.to_date.strftime("%b %-d, %Y")
            end
      %(<time datetime="#{t.iso8601}" title="#{t.strftime("%b %-d %Y, %H:%M")}">#{txt}</time>)
    end

    def ref_options(field, current = nil)
      case field.to.to_s
      when "User" then ::User.visible_to(m).order(:name).limit(500)
      when "Binder" then ::Binder.visible_to(m)
      when "Record" then ::Record.visible_to(m).order(updated_at: :desc).limit(500)
      else field.ref_class.visible_to(m).limit(500)
      end
    end

    def query_string(overrides = {}) = Rack::Utils.build_query(params.slice(*Binders::Actions::FILTER_KEYS).merge(overrides).compact_blank)
    # A link back to the list you are already looking at, with one thing
    # changed. Ticking rows isn't a filter, but it should survive the trip.
    def list_link(binder, **overrides)
      q = query_string(overrides.transform_keys(&:to_s)).presence
      q = [q, "select=1"].compact.join("&") if @select && !overrides.key?(:select)
      "#{binder.link}?#{q.presence || "all"}"
    end
    def dialog_link(href, label, klass = "btn ghost small") = %(<a class="#{klass}" href="#{Rack::Utils.escape_html(href)}" data-dialog>#{Rack::Utils.escape_html(label)}</a>)

    # ── Icons ──────────────────────────────────────────────────────────────
    # One grammar for every glyph: a 16×16 box, a 1.4 hairline, round ends.
    # The view icons are literal — a list is lines, a board is columns, a
    # calendar is a month — so the rail can be read without opening anything.
    ICONS = {
      list: %(<path d="M3 4.5h10M3 8h10M3 11.5h6"/>),
      board: %(<path d="M3.4 3.25v9.5M8 3.25v6.25M12.6 3.25v8" stroke-width="2.2"/>),
      table: %(<rect x="2.5" y="3.5" width="11" height="9" rx="1.5"/><path d="M2.5 7h11M7 7v5.5"/>),
      calendar: %(<rect x="2.5" y="3.5" width="11" height="10" rx="1.5"/><path d="M2.5 6.75h11M5.5 2.25v2.5M10.5 2.25v2.5"/>),
      gallery: %(<rect x="2.5" y="2.5" width="5" height="5" rx="1.2"/><rect x="8.5" y="2.5" width="5" height="5" rx="1.2"/>) +
               %(<rect x="2.5" y="8.5" width="5" height="5" rx="1.2"/><rect x="8.5" y="8.5" width="5" height="5" rx="1.2"/>),
      document: %(<path d="M4.5 2.25h4.25L12 5.5v8.25H4.5Z"/><path d="M8.5 2.4V5.75H11.9M6.6 9h3.4M6.6 11.25h2.2"/>),
      filter: %(<path d="M2.75 3.5h10.5L9.1 8.3v4.2l-2.2-1.3V8.3Z"/>),
      select: %(<rect x="2.75" y="2.75" width="10.5" height="10.5" rx="2"/><path d="m5.6 8 1.8 1.8 3-3.6"/>),
      plus: %(<path d="M8 3.25v9.5M3.25 8h9.5"/>),
      publish: %(<circle cx="8" cy="8" r="5.25"/><path d="M2.9 8h10.2M8 2.75c1.35 1.5 2.05 3.3 2.05 5.25S9.35 11.75 8 13.25C6.65 11.75 5.95 9.95 5.95 8S6.65 4.25 8 2.75Z"/>),
      transfer: %(<path d="M4.75 13.1V3.4m0 0L2.6 5.7m2.15-2.3L6.9 5.7M11.25 2.9v9.7m0 0 2.15-2.3m-2.15 2.3L9.1 10.3"/>),
      settings: %(<path d="M2.75 4.75h1.35M7.9 4.75h5.35M2.75 11.25h5.35M12.1 11.25h1.15"/>) +
                %(<circle cx="6" cy="4.75" r="1.85"/><circle cx="10.25" cy="11.25" r="1.85"/>),
      close: %(<path d="m4.5 4.5 7 7m0-7-7 7"/>),
      chevron: %(<path d="m4 6 4 4 4-4"/>),
      trash: %(<path d="M3.5 4.5h9M6.4 4.5V3.1h3.2v1.4M4.9 4.5l.6 8.4h5l.6-8.4"/>),
      # A record's own glyphs: what it is attached to, who hears about it, who
      # holds it, when it is due, how to write to it, when it started.
      clip: %(<path d="M12.3 7.45 7.4 12.3a2.9 2.9 0 0 1-4.1-4.1l5.6-5.55a1.95 1.95 0 0 1 2.75 2.75l-5.5 5.5a1 1 0 0 1-1.4-1.4l4.85-4.85"/>),
      check: %(<path d="m2.75 8.6 3.1 3.15 7.4-7.5"/>),
      nest: %(<path d="M3.25 3.4h9.5M5.6 3.4v8.7M5.6 7.75h7.15M5.6 12.1h7.15"/>),
      tag: %(<path d="M2.75 7.3V3.4a.65.65 0 0 1 .65-.65h3.9L13.1 8.4a.9.9 0 0 1 0 1.3l-3.4 3.4a.9.9 0 0 1-1.3 0Z"/><circle cx="5.6" cy="5.6" r="1"/>),
      bell: %(<path d="M8 2.2a3.6 3.6 0 0 0-3.6 3.6v2.3L3.2 10.4h9.6L11.6 8.1V5.8A3.6 3.6 0 0 0 8 2.2Z"/><path d="M6.35 12.1a1.7 1.7 0 0 0 3.3 0"/>),
      person: %(<circle cx="8" cy="5.5" r="2.6"/><path d="M3.4 13.3a4.6 4.6 0 0 1 9.2 0"/>),
      edit: %(<path d="M11.3 2.85 13.15 4.7 5.6 12.25 3 13l.75-2.6Z"/><path d="m10.1 4.05 1.85 1.85"/>),
      clock: %(<circle cx="8" cy="8" r="5.6"/><path d="M8 4.9V8.1l2.15 1.45"/>),
      mail: %(<rect x="2.4" y="3.85" width="11.2" height="8.3" rx="1.6"/><path d="m2.9 5.1 5.1 3.55L13.1 5.1"/>)
    }.freeze

    def icon(name, size: 16)
      %(<svg class="icon" viewBox="0 0 16 16" width="#{size}" height="#{size}" aria-hidden="true" fill="none" ) +
        %(stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round">#{ICONS.fetch(name.to_sym)}</svg>)
    end
    # "a task", but "an employee" — a word the binder was given rather than one
    # the app chose has to be read out loud correctly.
    def an(word) = "#{%w[a e i o u].include?(word.to_s[0].to_s.downcase) ? "an" : "a"} #{word}"

    # Where a record sits, said the way it would be read out: "employee of Demo
    # Bakery" for one on a list, "client in Clients" for one the binder lists.
    # The command bar is where a record is met away from its own page, and a
    # name on its own doesn't say which Ada Lovelace this is.
    def record_where(record)
      return "" unless record.is_a?(::Record)
      up = (::Record.visible_to(m).find_by(id: record.parent_id) if record.nested?)
      up ? "#{record.unit} of #{up.to_label}" : "#{record.unit} in #{record.binder&.name}"
    end

    # A record with a list under it says so wherever it is listed, in the same
    # breath in every presentation. The counts for a whole page are read in one
    # query before it is drawn; a page that never asks — a template preview,
    # where the records were never saved — draws no notes and runs none.
    def nested_counts!(records)
      # A preview's records were never saved, so their lists are already in hand
      # and there is nothing to ask the database for.
      return @nested_counts = records.to_h { [_1.id, _1.child_records.size] } if records.any?(&:new_record?)
      ids = records.map(&:id)
      @nested_counts = ids.empty? ? {} : ::Record.visible_to(m).where(parent_id: ids).group(:parent_id).count
    end

    def nested_note(record)
      n = (@nested_counts || {})[record.id].to_i
      return "" unless n.positive?
      %(<span class="nested-note" title="#{n} #{record.binder&.child_units(n) || "records"} on this list">#{icon(:nest, size: 12)}#{n}</span>)
    end

    # What a list says about a record on your behalf — "Assigned to you" or
    # "Mentioned you" — and nothing else. The glow and the tag both come from
    # here, so the binders are the notification tray.
    def attention(record) = record.is_a?(::Record) ? record.attention_for(m) : nil
    def fresh?(record) = attention(record).present?
    def assigned_to_me?(record) = record.is_a?(::Record) && record.fresh_for?(m)

    # How many records in each binder are waiting on you. A record that is both
    # freshly assigned and a mention counts once.
    def attention_counts
      return {} unless m&.user_id
      rel = ::Record.visible_to(m)
      assigned = rel.where(assignee_id: m.user_id).where(assigned_at: ::Record::FRESH_FOR.ago..)
                    .where("assignee_seen_at IS NULL OR assignee_seen_at < assigned_at").pluck(:id, :binder_id)
      named = rel.joins(:mentions).merge(::Mention.unseen.where(user_id: m.user_id)).pluck(:id, :binder_id)
      (assigned | named).group_by(&:last).transform_values(&:size)
    end

    # `?month=2026-01` for the calendar; anything else means this month.
    def month_from(value)
      Date.iso8601("#{value}-01").beginning_of_month
    rescue Date::Error, TypeError
      Date.current.beginning_of_month
    end
  end

  # ── Errors ──────────────────────────────────────────────────────────────────

  error(ActiveRecord::RecordNotFound) { status 404; fragment? ? "Not found" : erb(:not_found) }
  error(Binders::Actions::Denied) do
    status 403
    @message = env["sinatra.error"].message
    fragment? ? erb(:"shared/_error", layout: false) : erb(:denied)
  end
  not_found { fragment? ? "Not found" : erb(:not_found) }
  error(Rack::Protection::AuthenticityToken) { status 403; "Your session expired — reload the page." }

  # ── Auth ────────────────────────────────────────────────────────────────────

  get("/login") { erb :"auth/login", layout: :layout_bare }

  post "/login" do
    user = User.find_by(email: params[:email].to_s.strip.downcase)
    if user&.authenticate(params[:password].to_s) && user.memberships.any? && user.active_memberships.none?
      @error = "Your access was turned off. Ask an admin to reactivate you."
      status 403
      erb :"auth/login", layout: :layout_bare
    elsif user&.authenticate(params[:password].to_s)
      session.clear
      session[:user_id] = user.id
      nxt = params[:next].to_s
      redirect nxt.start_with?("/") && !nxt.start_with?("//") ? nxt : "/"
    else
      @error = "That email and password don't match."
      status 422
      erb :"auth/login", layout: :layout_bare
    end
  end

  get("/signup") { erb :"auth/signup", layout: :layout_bare }

  # A new workspace starts with the example binders, so there is something to
  # look at before anyone has typed anything.
  post "/signup" do
    ActiveRecord::Base.transaction do
      user = User.create!(name: params[:name], email: params[:email], phone: params[:phone], password: params[:password])
      org = Org.create!(name: params[:org].presence || "#{user.name.split.first}'s business")
      Membership.create!(user:, org:, role: "admin")
      session.clear
      session[:user_id], session[:org_id] = user.id, org.id
      Binders::Demo.example_binders(org) if params[:examples] != "no"
    end
    notice! "Welcome to Binders. Add a record, or start a binder of your own."
    redirect "/"
  rescue ActiveRecord::RecordInvalid => e
    @error = e.record.errors.full_messages.to_sentence
    status 422
    erb :"auth/signup", layout: :layout_bare
  end

  post("/logout") { session.clear; redirect "/login" }

  # Accepting an emailed invite: pick a password, then you're in.
  get "/invite/:token" do
    @invitee = User.find_by(invite_token: params[:token].to_s) or halt 404, erb(:not_found, layout: :layout_bare)
    erb :"auth/invite", layout: :layout_bare
  end

  post "/invite/:token" do
    @invitee = User.find_by(invite_token: params[:token].to_s) or halt 404, erb(:not_found, layout: :layout_bare)
    if params[:password].to_s.length < 8
      @error = "Choose a password of at least 8 characters."
      status 422
      return erb :"auth/invite", layout: :layout_bare
    end
    @invitee.update!(name: params[:name].presence || @invitee.name, password: params[:password], invite_token: nil)
    session.clear
    session[:user_id] = @invitee.id
    notice! "Welcome to #{@invitee.active_memberships.first&.org&.name || "Binders"}"
    redirect "/"
  end

  # ── Home ────────────────────────────────────────────────────────────────────

  # Signed out, / is the landing page. Signed in, it's the last binder you had
  # open (with its filters); the tile dashboard is always at /dashboard.
  get "/" do
    return erb(:landing, layout: :layout_landing) unless m
    last = m.pref("home")
    redirect last if last.is_a?(String) && last.match?(%r{\A/b/[\w-]+})
    redirect "/dashboard"
  end

  get "/dashboard" do
    require_login!
    @home = true
    @attention = attention_counts
    if m.staff?
      @mine = ::Record.visible_to(m).where(assignee_id: m.user_id).unresolved.order(updated_at: :desc).limit(6).to_a
      @mentioned = ::Record.visible_to(m).joins(:mentions).merge(::Mention.unseen.where(user_id: m.user_id))
                           .order(updated_at: :desc).limit(6).to_a
    end
    erb :home
  end

  # ── Omnibar ─────────────────────────────────────────────────────────────────

  get "/search" do
    require_login!
    @q = params[:q].to_s
    @hits = Binders::Search.query(m, @q, limit: 8)
    @actions = Binders::Actions.search(m, @q).select(&:mutating)
    erb :"shared/_suggest", layout: false
  end

  post "/omni" do
    require_login!
    uploads = Attachment.where(org_id: m.org_id, user_id: m.user_id, owner_id: nil, id: Array(params[:upload_ids])).to_a
    @q = params[:q].to_s
    @blocks = Binders::Commands.answer(m, @q, uploads:, open: open_list)
    if (list = result_list(@blocks))
      remember_list!(**list)
      @open_label, @open_back = list_summary(list), m.pref("home").presence || "/dashboard"
      headers["X-Omni-Target"] = "document"
      return fragment? ? erb(:"shared/_results", layout: false) : erb(:omni_page)
    end
    # An import proposal is a page's worth of records to read before saying yes,
    # so it prints into the page like a list rather than crowding the bar.
    if (intake = @blocks.find { _1[:type].to_s == "intake" })
      @open_label = "#{intake[:records].size} #{"record".pluralize(intake[:records].size)} to confirm"
      @open_back = m.pref("home").presence || "/dashboard"
      headers["X-Omni-Target"] = "document"
      return fragment? ? erb(:"shared/_results", layout: false) : erb(:omni_page)
    end
    fragment? ? erb(:"shared/_answer", layout: false) : erb(:omni_page)
  end

  post "/uploads" do
    require_login!
    file = params[:file] or halt 422, "No file"
    halt 413, "Files are limited to 25 MB" if file[:tempfile].size > 25 * 1024 * 1024
    a = Attachment.store!(io: file[:tempfile], filename: file[:filename], content_type: file[:type], org: m.org, user: m.user)
    content_type :json
    { id: a.id, url: a.url, filename: a.filename, image: a.image?, csv: a.csv?,
      markdown: a.image? ? "![#{a.filename}](#{a.url})" : "[#{a.filename}](#{a.url})" }.to_json
  end

  get "/files/:id" do
    a = Attachment.find_by(id: params[:id]) or halt 404
    # A file hanging off something published needs no session; everything else
    # goes through the same visibility rules as its owner.
    unless a.publicly_visible?
      require_login!
      halt 404 unless a.accessible_by?(m)
    end
    halt 404 unless File.exist?(a.path)
    content_type a.content_type.presence || "application/octet-stream"
    headers "Content-Disposition" => "#{a.image? ? "inline" : "attachment"}; filename=\"#{a.filename.gsub(/["\\\r\n]/, "")}\"",
            "X-Content-Type-Options" => "nosniff", "Content-Security-Policy" => "default-src 'none'; style-src 'unsafe-inline'"
    send_file a.path
  end

  post "/markdown" do
    require_login!
    md(params[:text])
  end

  # Attach omnibar uploads to a record.
  post "/attach" do
    require_staff!
    rec = Binders::Actions.find!(m, "records", params[:target].to_s.split(":").last)
    Attachment.where(org_id: m.org_id, user_id: m.user_id, owner_id: nil, id: Array(params[:upload_ids]))
              .update_all(owner_type: "Record", owner_id: rec.id)
    @message, @link = "Attached to #{rec.to_label}", rec.link
    fragment? ? erb(:"shared/_done", layout: false) : redirect(@link)
  end

  # ── Actions (forms generated from the registry) ────────────────────────────

  get "/actions/:verb" do
    require_login!
    @action = Binders::Actions[params[:verb]] or halt 404
    raise Binders::Actions::Denied, "You can't #{@action.title.downcase}" unless @action.allowed?(m)
    @prefill = params.except("verb", "captures")
    @binder = Binders::Actions.context_for(m, @prefill)
    fragment? ? partial(:action_form, action: @action, prefill: @prefill, binder: @binder, inline: true) : erb(:action_page)
  end

  post "/actions/:verb" do
    require_login!
    @action = Binders::Actions[params[:verb]] or halt 404
    result = Binders::Actions.run(@action.name, m, params.except("verb", "captures", "authenticity_token"))
    @message, @link, @records = result.message, result.link, result.records
    if fragment? then erb(:"shared/_done", layout: false)
    else notice!(@message); redirect(@link || "/")
    end
  rescue ActiveRecord::RecordInvalid, ArgumentError => e
    @error = e.respond_to?(:record) ? e.record.errors.full_messages.to_sentence : e.message
    @prefill = params.except("verb", "captures", "authenticity_token")
    @binder = Binders::Actions.context_for(m, @prefill)
    status 422
    fragment? ? partial(:action_form, action: @action, prefill: @prefill, binder: @binder, error: @error, inline: true) : erb(:action_page)
  end

  # A confirmed import proposal: the binder if there is one to make, then the
  # records, each through the same action a person's form would use.
  post "/intake" do
    require_login!
    binder, created, errors = Binders::AI.run_intake(m, params[:token].to_s)
    @message = "#{created} #{"record".pluralize(created)} into #{binder.name}#{", #{errors.size} skipped" if errors.any?}"
    @link = binder.link
    fragment? ? erb(:"shared/_done", layout: false) : (notice!([@message, *errors.first(5)].join(" — ")); redirect(@link))
  rescue ActiveRecord::RecordInvalid, ArgumentError => e
    @message = e.respond_to?(:record) ? e.record.errors.full_messages.to_sentence : e.message
    status 422
    erb(:"shared/_error", layout: false)
  end

  post "/custom" do
    require_login!
    results = Binders::AI.run_custom(m, params[:token].to_s, params[:values] || {})
    @message = results.map(&:message).join(" · ")
    @link = results.last&.link
    fragment? ? erb(:"shared/_done", layout: false) : (notice!(@message); redirect(@link || "/"))
  rescue ActiveRecord::RecordInvalid, ArgumentError => e
    @message = e.message
    status 422
    erb(:"shared/_error", layout: false)
  end

  # ── MCP ─────────────────────────────────────────────────────────────────────
  # Somebody else's tools, acting as them. One POST of JSON-RPC per call, a key
  # in the Authorization header, and no state kept between calls — so there is
  # nothing to keep in sync and nothing to expire but the key.
  #
  # The key names a membership, which is the whole of the authorisation: every
  # tool behind here reads through that person's own scopes and runs verbs their
  # role allows. `Current.membership` is set from it the same way the session
  # sets it for a browser, so events, subscriptions and mentions are written as
  # them and not as nobody.
  post "/mcp" do
    content_type "application/json"
    key = request.env["HTTP_AUTHORIZATION"].to_s[/\ABearer\s+(.+)\z/i, 1]
    mem = key && ApiToken.membership_for(key)
    halt(401, { jsonrpc: "2.0", id: nil,
                error: { code: -32001, message: "This needs a Binders key: Authorization: Bearer bnd_…" } }.to_json) unless mem
    Current.reset
    Current.membership = mem

    begin
      message = JSON.parse(request.body.read.to_s)
    rescue JSON::ParserError => e
      halt 400, { jsonrpc: "2.0", id: nil, error: { code: -32700, message: e.message } }.to_json
    end

    # The spec allows a batch, which is an array of the same thing.
    replies = Array(message.is_a?(Array) ? message : [message]).filter_map { Binders::MCP.handle(mem, _1) }
    return (status 202; "") if replies.empty? # notifications only: nothing to answer
    (message.is_a?(Array) ? replies : replies.first).to_json
  end

  # The other half of Streamable HTTP is a server-opened stream, which this
  # server has no use for: every answer fits in the reply to the call.
  get("/mcp") { halt 405, { jsonrpc: "2.0", id: nil, error: { code: -32000, message: "POST only" } }.to_json }

  # ── Keys ────────────────────────────────────────────────────────────────────
  # A key is shown once, on the page that made it, and never again: what is kept
  # is a digest. Revoking is the only other thing you can do to one.
  post "/profile/keys" do
    require_login!
    token, @key = ApiToken.issue!(m, params[:name])
    notice! "Key made. Copy it now — it isn't shown again."
    session[:fresh_key] = @key
    session[:fresh_key_id] = token.id
    redirect "/settings#keys"
  end

  post "/profile/keys/:id/revoke" do
    require_login!
    token = m.api_tokens.find(params[:id])
    token.revoke!
    notice! "Revoked #{token.name}. Anything using it stops now."
    redirect "/settings#keys"
  end

  # ── Binders ─────────────────────────────────────────────────────────────────
  # There is no index of binders. The dashboard is one: a tile per binder, with
  # what is waiting on you in each. A second list saying the same thing in a
  # thinner way was a page nobody needed.

  get "/binders/new" do
    require_admin!
    @action = Binders::Actions[:create_binder]
    @prefill = params.except("captures")
    fragment? ? partial(:action_form, action: @action, prefill: @prefill, inline: true) : erb(:action_page)
  end

  # Export and import come before the list route so the extension isn't eaten
  # by the slug.
  get %r{/b/([\w-]+)\.(csv|json|md)} do |slug, format|
    require_staff!
    binder = ::Binder.visible_to(m).find_by!(slug:)
    # Two exports, because a binder now reads at two levels: what it lists, which
    # is the page you asked from, or that and everything on its records' lists.
    # The page's own links say which; said nothing, it is the page.
    lists = Binders::Actions.truthy?(params[:lists])
    filters = params.slice(*Binders::Actions::FILTER_KEYS).merge("binder" => binder.slug)
    filters["parent"] = "none" unless lists
    records = Binders::Actions.query(m, "records", filters).includes(:assignee, :parent)
    records = Binders::CsvIO.parents_first(records.to_a) if lists
    # The type is set before `attachment`, which otherwise guesses it from the
    # extension — and Rack has no media type for .md.
    text, type = case format
                 when "csv" then [Binders::CsvIO.export_csv(records, binder), "text/csv"]
                 when "md" then [Binders::CsvIO.export_markdown(records, binder), "text/markdown"]
                 else [Binders::CsvIO.export_json(records, binder), "application/json"]
                 end
    content_type type
    attachment "#{binder.slug}-#{Date.current.iso8601}.#{format}"
    text
  end

  post "/b/:slug/import" do
    require_staff!
    binder = ::Binder.visible_to(m).find_by!(slug: params[:slug])
    io = params.dig(:file, :tempfile)
    if (upload_id = params[:upload_id]).present?
      upload = Attachment.find_by!(id: upload_id, org_id: m.org_id, user_id: m.user_id, owner_id: nil)
      io = File.open(upload.path)
    end
    halt 422, "Choose a CSV file to import" unless io
    name = upload&.filename || params.dig(:file, :filename)
    @report = Binders::CsvIO.import(m, binder, io, source: name)
    upload&.destroy
    @message = "Imported into #{binder.name}: #{@report.created} created, #{@report.updated} updated#{", #{@report.errors.size} skipped" if @report.errors.any?}"
    @link = binder.link
    fragment? ? erb(:"shared/_done", layout: false) : (notice!([@message, *@report.errors.first(5)].join(" — ")); redirect(@link))
  end

  get "/b/:slug/new" do
    require_login!
    @binder = ::Binder.visible_to(m).find_by!(slug: params[:slug])
    @action = Binders::Actions[:create_record]
    raise Binders::Actions::Denied, "You can't add records to #{@binder.name}" unless @action.allowed?(m)
    @prefill = params.except("captures", "slug").merge("binder_id" => @binder.id)
    # What goes on a record's list is a record in its own right — a company's
    # list holds its people — so a nested one isn't named after the binder.
    heading = "New #{@prefill["parent_id"].present? ? @binder.child_unit_name : @binder.unit}"
    fragment? ? partial(:action_form, action: @action, prefill: @prefill, binder: @binder, inline: true, title: heading) : erb(:action_page)
  end

  # Everything about a binder that isn't its records: the vocabulary and
  # workflow it runs on, the Markdown its tags start from, and the way out.
  # A page rather than a dialog, because configuring one is its own sitting.
  get "/b/:slug/edit" do
    require_admin!
    @binder = ::Binder.visible_to(m).find_by!(slug: params[:slug])
    @action = Binders::Actions[:update_binder]
    @prefill = @binder.attributes.slice(*::Binder.field_names.map(&:to_s)).merge("id" => @binder.id)
    return partial(:action_form, action: @action, prefill: @prefill, inline: true, title: "Edit #{@binder.name}") if fragment?
    @templates = @binder.templates.index_by(&:tag)
    @title = "#{@binder.name} settings"
    erb :"binders/settings"
  end

  post "/b/:slug/delete" do
    require_admin!
    binder = ::Binder.visible_to(m).find_by!(slug: params[:slug])
    binder.destroy!
    notice! "Deleted the #{binder.name} binder and its records"
    redirect "/dashboard"
  end

  # ── Tag templates ───────────────────────────────────────────────────────────
  # A tag can carry the Markdown a new record with that tag starts from. They
  # live on the settings page, alongside the vocabulary they hang off.

  get "/b/:slug/templates" do
    require_admin!
    binder = ::Binder.visible_to(m).find_by!(slug: params[:slug])
    redirect "#{binder.link}/edit#templates"
  end

  get "/b/:slug/templates/:tag/edit" do
    require_admin!
    @binder = ::Binder.visible_to(m).find_by!(slug: params[:slug])
    @action = Binders::Actions[:set_template]
    tag = params[:tag].to_s
    @prefill = { "binder_id" => @binder.id, "tag" => tag, "body" => @binder.templates.find_by(tag:)&.body }
    title = "#{tag.humanize} template"
    fragment? ? partial(:action_form, action: @action, prefill: @prefill, binder: @binder, inline: true, title:) : erb(:action_page)
  end

  # What a record carrying these tags would start from — the new-record form
  # asks for it as soon as a tag is picked, so the template is visible before
  # the record is saved. The server applies it again on create either way.
  get "/b/:slug/template" do
    require_login!
    binder = ::Binder.visible_to(m).find_by!(slug: params[:slug])
    content_type "text/plain; charset=utf-8"
    ::Template.body_for(binder, Listed.split(Listed.normalize(params[:tag]))).to_s
  end

  # Drag and drop on boards and lists.
  post "/b/:slug/reorder" do
    require_staff!
    record = Binders::Actions.reorder(m, id: params[:id], ids: Array(params[:ids]), status: params[:status])
    content_type :json
    { id: record.id, status: record.status, position: record.position }.to_json
  rescue ActiveRecord::RecordInvalid => e
    halt 422, e.record.errors.full_messages.to_sentence
  end

  # The binder itself: a list, a board, a table, a calendar, a gallery or one
  # long read-only Markdown document of its records.
  get "/b/:slug" do
    require_login!
    @binder = ::Binder.visible_to(m).find_by!(slug: params[:slug])
    @filters = params.slice(*Binders::Actions::FILTER_KEYS).except("binder").compact_blank
    # Naming a date without a range is not a filter, and a URL shouldn't look
    # filtered because a select had to pick something.
    @filters.delete("date") if @filters.values_at("from", "to").none?(&:present?)

    # Coming back to a binder restores the filters you left it with.
    if @filters.empty? && !params.key?("all")
      saved = m.pref("filters", @binder.slug).presence
      redirect "#{@binder.link}?#{saved}" if saved.present? && saved != "all"
    end
    @filters["view"] = ::Binder.view_key(@filters["view"]) if @filters["view"].present?
    @view = @filters["view"].presence
    @view = nil unless @binder.views.include?(@view)
    @view ||= @binder.presentation
    m.remember!("filters", @binder.slug, @filters.any? ? Rack::Utils.build_query(@filters) : "all")
    m.remember!("home", request.fullpath)

    # A calendar is a month of due dates: the month it is showing *is* a date
    # range, so it goes through the same filter as a typed one.
    filters = @filters.except("view", "month")
    if @view == "calendar"
      @month = month_from(params[:month])
      filters = filters.merge("date" => "due", "from" => @month.iso8601, "to" => @month.end_of_month.iso8601)
    end

    # A record nested under another one is read on that record, so the binder's
    # own pages show the records that hang off nothing. What the binder *holds*
    # is unchanged: search, exports, charts and the AI still see every record in
    # it, nested or not.
    filters = filters.merge("parent" => "none")

    rel = Binders::Actions.query(m, "records", filters.merge("binder" => @binder.slug))
                          .limit(%w[board calendar].include?(@view) ? 500 : 200).includes(:assignee, :binder)
    rel = rel.includes(:attachments) if @view == "gallery" # covers
    @records = rel.to_a
    nested_counts!(@records)
    # What the second export would carry: the same filters, every level of them.
    @with_lists = Binders::Actions.query(m, "records", filters.except("parent").merge("binder" => @binder.slug)).count
    # Bulk operations ride on the presentations that are already one row per
    # record; the rest are for reading. The rows are always built with their
    # checkbox, and `select` is what reveals it — so turning picking on and off
    # is a class, not a round trip, and the URL still says which it was.
    @bulk = m.staff? && @records.any? && %w[list table].include?(@view)
    @select = @bulk && params.key?("select")
    remember_list!(title: list_title(@binder, @filters), entity: "records",
                   filters: filters.merge("binder" => @binder.slug),
                   count: @records.size, link: request.fullpath)
    erb :"binders/show"
  end

  # ── Public forms ────────────────────────────────────────────────────────────
  # A binder with its form open takes one record from anyone with the link. The
  # form reads nothing the binder holds, and a submission goes through
  # Binders::Forms rather than an action, because there is no membership to
  # check a role against.

  get %r{/f/(\d+)(?:-[\w-]*)?} do |id|
    @binder = ::Binder.form_open.find_by(id:) or halt 404, erb(:not_found, layout: :layout_public)
    @title = @binder.name
    erb :"public/form", layout: :layout_public
  end

  post %r{/f/(\d+)(?:-[\w-]*)?} do |id|
    @binder = ::Binder.form_open.find_by(id:) or halt 404, erb(:not_found, layout: :layout_public)
    Binders::Forms.binder_for(params[:form_token]) == @binder or raise Binders::Forms::Rejected, "This form is closed."
    # A filled honeypot gets the same thank-you as a person, and no record.
    Binders::Forms.submit(@binder, params)
    @title = @binder.name
    erb :"public/form_done", layout: :layout_public
  rescue Binders::Forms::Rejected, ActiveRecord::RecordInvalid => e
    status 422
    @error = e.respond_to?(:record) ? e.record.errors.full_messages.to_sentence : e.message
    @title = @binder.name
    erb :"public/form", layout: :layout_public
  end

  # ── Template previews ───────────────────────────────────────────────────────
  # The gallery on the landing page, previewed as the product rather than as a
  # picture of it: the template's binder and records are built in memory and
  # rendered through the real presentations. Nothing is written, nothing is
  # read, and no session is involved.

  # One record of a preview, on its own page — a preview you can't click into is
  # a screenshot.
  get "/t/:key/r/:slug" do
    @template = Binders::Templates[params[:key]] or halt 404, erb(:not_found, layout: :layout_public)
    @binder, @record = Binders::Templates.preview_record(@template, params[:slug])
    halt 404, erb(:not_found, layout: :layout_public) unless @record
    @title = "#{@record.title} — #{@template.name}"
    erb :"public/preview_record", layout: :layout_public
  end

  get "/t/:key" do
    @template = Binders::Templates[params[:key]] or halt 404, erb(:not_found, layout: :layout_public)
    @binder, @records = Binders::Templates.preview(@template)
    nested_counts!(@records)
    @filters = {}
    @view = @binder.views.include?(params[:view]) ? params[:view] : @binder.presentation
    @month = month_from(params[:month])
    @title = "#{@template.name} — a Binders template"
    erb :"public/preview", layout: :layout_public
  end

  # ── Published pages ─────────────────────────────────────────────────────────
  # Everything is private until an admin publishes it: one record on its own, or
  # a binder and the records in it. These are the only routes that serve a
  # visitor with no session, and they read through `publicly_visible` rather
  # than anyone's membership. The id leads the path because slugs are unique
  # per organization, not globally.

  get %r{/p/b/(\d+)(?:-[\w-]*)?} do |id|
    @binder = ::Binder.published.find_by(id:) or halt 404, erb(:not_found, layout: :layout_public)
    @records = ::Record.publicly_visible.in_binder(@binder).reorder(:position, :id).limit(500).to_a
    @title = @binder.name
    erb :"public/binder", layout: :layout_public
  end

  get %r{/p/r/(\d+)(?:-[\w-]*)?} do |id|
    @record = ::Record.publicly_visible.find_by(id:) or halt 404, erb(:not_found, layout: :layout_public)
    @binder = @record.binder
    @links = @record.linked_records.publicly_visible.includes(:binder).to_a
    @files = @record.attachments.reject(&:private?)
    @title = @record.title
    erb :"public/record", layout: :layout_public
  end

  # ── Records ─────────────────────────────────────────────────────────────────
  # A record lives in a binder and is addressed through it — `/b/clients/r/acme`
  # — because a record's slug is only unique inside its own binder. A record
  # nested under another is addressed under it as well, however deep the nesting
  # runs: `/b/clients/r/harbor-group/r/ada-lovelace`. The last slug is the
  # record — the binder already makes it unique — and the ones before it say
  # where it is read, so an address that names the wrong ancestry still finds
  # the record and the page hands back the one it lives at.
  RECORD_PATH = %r{/b/(?<binder>[\w-]+)/r/(?<path>[\w-]+(?:/r/[\w-]+)*)}

  get %r{#{RECORD_PATH}/edit} do
    require_login!
    @record = find_record!
    @action = Binders::Actions[:update_record]
    raise Binders::Actions::Denied, "You can't #{@action.title.downcase}" unless @action.allowed?(m)
    @binder = @record.binder
    @prefill = @record.attributes.slice(*::Record.field_names.map(&:to_s)).merge("id" => @record.id)
    if fragment?
      partial(:action_form, action: @action, prefill: @prefill, binder: @binder, nested: @record.nested?,
                            inline: true, title: "Edit #{@record.to_label}")
    else
      erb(:action_page)
    end
  end

  get RECORD_PATH do
    require_login!
    @record = find_record!
    # Asked for by any address but its own — the flat one it had before it was
    # nested, or an ancestry it has since left — a record hands back the one it
    # lives at rather than reading the same page from two places.
    unless request.path == @record.link
      redirect request.query_string.empty? ? @record.link : "#{@record.link}?#{request.query_string}"
    end
    @binder = @record.binder
    @record.seen_by!(m)
    erb :"records/show"
  end

  post %r{#{RECORD_PATH}/delete} do
    require_admin!
    rec = find_record!
    back = rec.parent&.link || rec.binder.link
    rec.destroy!
    notice! "Deleted #{rec.to_label}"
    redirect back
  end

  post %r{#{RECORD_PATH}/comments} do
    require_login!
    rec = find_record!
    if m.guest?
      Binders::MessageFilter.receive(m, rec, params[:body].to_s.strip) if params[:body].present?
    else
      Binders::Actions.run(:add_comment, m, "record_id" => rec.id, "body" => params[:body])
    end
    redirect "#{rec.link}#comments"
  end

  # The name and the description are edited where they are read, so this is the
  # only place they are saved from: the page posts what was typed, as Markdown,
  # and gets back nothing but a yes. There is no edit mode to leave.
  post %r{#{RECORD_PATH}/text} do
    require_login!
    rec = find_record!
    changed = params.slice("title", "body").transform_values { _1.to_s.gsub("\r\n", "\n") }
    Binders::Actions.run(:update_record, m, changed.merge("id" => rec.id)) if changed.any?
    fragment? ? "ok" : redirect(rec.reload.link)
  rescue ActiveRecord::RecordInvalid, ArgumentError => e
    message = e.respond_to?(:record) ? e.record.errors.full_messages.to_sentence : e.message
    halt(422, message) if fragment?
    notice! message
    redirect rec.link
  end

  post %r{#{RECORD_PATH}/documents} do
    require_login!
    rec = find_record!
    Array(params[:files]).each do |f|
      Attachment.store!(io: f[:tempfile], filename: f[:filename], content_type: f[:type], org: m.org, user: m.user, owner: rec)
    end
    redirect rec.link
  end

  post "/attachments/:id/delete" do
    require_staff!
    a = Attachment.find(params[:id])
    halt 404 unless a.accessible_by?(m)
    back = a.owner&.link || "/"
    a.destroy!
    redirect back
  end

  post %r{#{RECORD_PATH}/checklist} do
    require_login!
    rec = find_record!
    Binders::Actions.run(:add_checklist_item, m, "record_id" => rec.id, "title" => params[:title])
    redirect "#{rec.link}#checklist"
  end

  post "/checklist/:id/toggle" do
    require_staff!
    item = ChecklistItem.find(params[:id])
    rec = ::Record.visible_to(m).find(item.record_id)
    item.update!(done: !item.done)
    rec.log_event("note", note: "#{item.done ? "Completed" : "Reopened"} “#{item.title}”")
    fragment? ? "ok" : redirect("#{rec.link}#checklist")
  end

  post %r{#{RECORD_PATH}/subscription} do
    require_login!
    rec = find_record!
    rec.subscribed?(current_user) ? rec.unsubscribe(current_user) : rec.subscribe(current_user)
    notice!(rec.subscribed?(current_user) ? "Subscribed — you'll get an email when this changes." : "Unsubscribed")
    redirect rec.link
  end

  # Inviting a guest has no button on a record: it is rare, deliberate, and
  # asked for through the command bar like any other verb (`invite_guest`).

  # Records used to be addressed as `/r/:slug` alone. Links written then — in a
  # description, an email, someone's bookmarks — still land.
  get "/r/:slug" do
    require_login!
    rec = ::Record.visible_to(m).includes(:binder).find_by(slug: params[:slug]) ||
          ::Record.visible_to(m).includes(:binder).find_by(id: params[:slug])
    raise ActiveRecord::RecordNotFound, "No record #{params[:slug]}" unless rec
    redirect rec.link, 301
  end

  # ── Settings ────────────────────────────────────────────────────────────────

  get "/settings" do
    require_login!
    @title = "Settings"
    @memberships = m.staff? ? Membership.where(org_id: m.org_id).includes(:user, :record).order(:role, :id).to_a : []
    @orgs = current_user.active_memberships.includes(:org)
    erb :settings
  end

  get("/profile") { redirect "/settings#account" }

  post "/profile" do
    require_login!
    current_user.update!(name: params[:name], email: params[:email], phone: params[:phone])
    notice! "Contact details saved"
    redirect "/settings#account"
  rescue ActiveRecord::RecordInvalid => e
    notice! e.record.errors.full_messages.to_sentence
    redirect "/settings#account"
  end

  # Dark, light, or the browser's own setting. A person's own, so it follows
  # them into every organization they belong to.
  post "/profile/theme" do
    require_login!
    theme = params[:theme].to_s
    halt 422, "Unknown theme" unless ::User::THEMES.include?(theme)
    current_user.update!(theme:)
    notice! "Appearance saved"
    redirect "/settings#account"
  end

  post "/profile/password" do
    require_login!
    if !current_user.authenticate(params[:current_password].to_s)
      notice! "Your current password isn't right."
    elsif params[:password] != params[:password_confirmation]
      notice! "The new passwords don't match."
    elsif current_user.update(password: params[:password])
      notice! "Password changed"
    else
      notice! current_user.errors.full_messages.to_sentence
    end
    redirect "/settings#account"
  end

  post "/orgs" do
    require_login!
    org = Org.create!(name: params[:name])
    Membership.create!(user: current_user, org:, role: "admin")
    Binders::Demo.example_binders(org) if params[:examples] != "no"
    session[:org_id] = org.id
    session.delete(:open)
    notice! "Created #{org.name}"
    redirect "/"
  end

  post "/orgs/:id/switch" do
    require_login!
    mem = current_user.active_memberships.find_by!(org_id: params[:id])
    session[:org_id] = mem.org_id
    session.delete(:open)
    redirect "/"
  end

  post "/orgs/:id/leave" do
    require_login!
    mem = current_user.memberships.find_by!(org_id: params[:id])
    if mem.admin? && mem.org.memberships.where(role: "admin").count == 1
      notice! "You're the only admin of #{mem.org.name}; add another admin before leaving."
    else
      mem.destroy!
      session.delete(:org_id)
      notice! "You left #{mem.org.name}"
    end
    redirect "/settings#organizations"
  end

  # Without SMTP_URL, emails land in data/mail; this lists them (admins, not in production).
  get "/dev/mail" do
    require_admin!
    halt 404 if ENV["RACK_ENV"] == "production"
    @mails = Binders::Mailer.recent
    @title = "Outbox"
    erb :outbox
  end

  # Clients, requests, the team and the client portal were fixed sections
  # before the pivot; everything is a binder now.
  get(%r{/(clients|requests|agents|team)(/.*)?}) { redirect "/dashboard", 301 }
  get(%r{/portal(/.*)?}) { redirect "/dashboard", 301 }
end
