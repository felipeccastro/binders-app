# frozen_string_literal: true

require "sinatra/base"
require "erubi"
require "rack/protection"
require_relative "lib/binders"

# HTTP layer. Routes stay thin: they find records through `visible_to`, call an
# action from Binders::Actions, and render a template. Fragment responses
# (omnibar, inline forms) are plain HTML partials swapped in by lib.js.
class App < Sinatra::Base
  # URL segment → internal entity key. Agents are called "Team" in the UI.
  SEGMENTS = { "clients" => "clients", "requests" => "requests", "team" => "agents" }.freeze
  ENTITY_RE = "(clients|requests|team)"

  configure do
    set :root, __dir__
    set :views, File.join(__dir__, "views")
    set :public_folder, File.join(__dir__, "public")
    set :erb, escape_html: true
    set :sessions, same_site: :lax, httponly: true, secure: ENV["RACK_ENV"] == "production", expire_after: 30 * 24 * 3600
    set :session_secret, Binders.secret
    set :show_exceptions, false
    set :raise_errors, ENV["RACK_ENV"] == "test"
    use Rack::Protection::AuthenticityToken
    Binders::Database.connect! unless ActiveRecord::Base.connected?
  end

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
      @current_membership ||= current_user.active_memberships.includes(:org, :agent).find_by(org_id: session[:org_id]) ||
                              current_user.active_memberships.includes(:org, :agent).first&.tap { session[:org_id] = _1.org_id }
    end

    def m = Current.membership

    # Versioned asset URLs so browsers never pair new HTML with a stale stylesheet.
    def asset(name) = "/#{name}?v=#{File.mtime(File.join(settings.public_folder, name)).to_i}"
    def fragment? = request.xhr? || request.env["HTTP_X_FRAGMENT"] == "1"

    # ── The open list ──────────────────────────────────────────────────────
    # Whichever list the page is showing — a real list page, or a set the
    # omnibar printed into it — so that a follow-up ("only the urgent ones",
    # "chart these by status") has something to refer to.
    DOCUMENT_BLOCKS = %w[records list hits chart].freeze

    def open_list = session[:open]

    def remember_list!(**attrs) = session[:open] = attrs.transform_keys(&:to_s).compact

    # The set behind the first results-shaped block, if the answer has one.
    def result_list(blocks)
      b = blocks.find { DOCUMENT_BLOCKS.include?(_1[:type].to_s) } or return nil
      case b[:type].to_s
      when "records" then { title: b[:title], entity: b[:entity], filters: b[:filters] || {}, count: b[:records].size }
      when "chart" then { title: b[:chart].title, entity: b[:chart].entity, filters: b[:chart].filters, count: b[:chart].records }
      else
        records = b[:records] || b[:hits].map(&:record)
        { title: b[:title], ids: records.map { "#{_1.class.entity}:#{_1.id}" }, count: records.size }
      end
    end

    def list_summary(list)
      what = list[:entity] ? entity_unit(list[:entity], list[:count]) : "record".pluralize(list[:count])
      [[list[:count], what].join(" "), *list[:filters]&.map { |k, v| "#{k.tr("_", " ")}: #{v}" }].join(" · ")
    end

    def entity_unit(entity, n) = (entity == "agents" ? "team member" : entity.singularize).pluralize(n)

    def list_title(entity, filters)
      [entity_label(entity), *filters.values_at("status", "priority", "tag", "q").compact_blank].join(" · ")
    end
    def csrf_token = Rack::Protection::AuthenticityToken.token(session)
    def csrf_field = %(<input type="hidden" name="authenticity_token" value="#{csrf_token}">)
    def md(text) = Binders::Markdown.render(text)
    def flash = (@flash ||= session.delete(:flash))
    def notice!(msg) = session[:flash] = msg
    def partial(name, **locals) = erb(:"shared/_#{name}", layout: false, locals: locals.merge(locals:))

    def require_login!
      return if m
      halt fragment? ? 401 : redirect("/login?next=#{CGI.escape(request.fullpath)}")
    end

    def require_staff! = (require_login!; m.staff? || halt(403, erb(:denied)))
    def require_admin! = (require_login!; m.admin? || halt(403, erb(:denied)))

    # Linear-style status: a small state icon plus the word. The icon's shape
    # encodes the stage (dashed = not started, half = moving, check = done).
    STATUS_STAGE = {
      "lead" => "backlog", "new" => "backlog",
      "qualified" => "todo", "triaged" => "todo",
      "proposal" => "progress", "onboarding" => "progress", "in_progress" => "progress",
      "waiting" => "paused", "paused" => "paused", "away" => "paused",
      "active" => "done", "done" => "done",
      "churned" => "cancelled", "cancelled" => "cancelled", "inactive" => "cancelled"
    }.freeze
    STATUS_ICONS = {
      "backlog" => '<circle cx="7" cy="7" r="5.5" fill="none" stroke="currentColor" stroke-width="1.5" stroke-dasharray="2.2 2"/>',
      "todo" => '<circle cx="7" cy="7" r="5.5" fill="none" stroke="currentColor" stroke-width="1.5"/>',
      "progress" => '<circle cx="7" cy="7" r="5.5" fill="none" stroke="currentColor" stroke-width="1.5"/><path d="M7 3.5a3.5 3.5 0 0 1 0 7z" fill="currentColor"/>',
      "paused" => '<circle cx="7" cy="7" r="5.5" fill="none" stroke="currentColor" stroke-width="1.5"/><path d="M5.6 4.8v4.4M8.4 4.8v4.4" stroke="currentColor" stroke-width="1.4" stroke-linecap="round"/>',
      "done" => '<circle cx="7" cy="7" r="6.25" fill="currentColor"/><path d="m4.4 7.2 1.8 1.8 3.4-3.6" fill="none" stroke="var(--bg)" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/>',
      "cancelled" => '<circle cx="7" cy="7" r="6.25" fill="currentColor"/><path d="m5 5 4 4m0-4-4 4" stroke="var(--bg)" stroke-width="1.5" stroke-linecap="round"/>'
    }.freeze
    PRIORITY_ICONS = {
      "low" => 1, "normal" => 2, "high" => 3
    }.freeze

    def status_pill(value, kind = nil)
      return "" if value.blank?
      v = Rack::Utils.escape_html(value)
      label = Rack::Utils.escape_html(kind == "role" ? role_label(value) : value.to_s.humanize)
      return %(<status-pill data-kind="#{kind}" data-value="#{v}">#{priority_icon(value)}#{label}</status-pill>) if kind == "priority"
      return %(<status-pill data-kind="badge" data-value="#{v}">#{label}</status-pill>) if kind
      stage = STATUS_STAGE.fetch(value.to_s, "todo")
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

    def role_label(role) = { "admin" => "Admin", "agent" => "Team", "client" => "Client" }.fetch(role.to_s, role.to_s.humanize)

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
      rel = field.ref_class.visible_to(m).order(field.ref_class == ::Request ? :title : :name).limit(500)
      rel = rel.where.not(status: "inactive").or(rel.where(id: current.to_i)) if field.ref_class == ::Agent # deactivated people drop out of pickers
      rel
    end
    def nav_active?(path) = request.path_info == path || request.path_info.start_with?("#{path}/")
    def entity_label(entity) = { "clients" => "Clients", "requests" => "Requests", "agents" => "Team" }[entity]
    def entity_singular(entity) = { "clients" => "client", "requests" => "request", "agents" => "team member" }[entity]
    def entity_path(entity) = "/#{SEGMENTS.key(entity)}"
    def query_string(overrides = {}) = Rack::Utils.build_query(params.slice("status", "tag", "q", "priority", "agent_id", "client_id", "open", "order").merge(overrides).compact_blank)
    def dialog_link(href, label, klass = "btn ghost small") = %(<a class="#{klass}" href="#{Rack::Utils.escape_html(href)}" data-dialog>#{Rack::Utils.escape_html(label)}</a>)
    def fresh?(record) = record.is_a?(::Request) && record.fresh_for?(m)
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

  post "/signup" do
    ActiveRecord::Base.transaction do
      user = User.create!(name: params[:name], email: params[:email], phone: params[:phone], password: params[:password])
      org = Org.create!(name: params[:org].presence || "#{user.name.split.first}'s business")
      Membership.create!(user:, org:, role: "admin")
      session.clear
      session[:user_id], session[:org_id] = user.id, org.id
    end
    notice! "Welcome to Binders. Start by adding a client or a team member."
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

  # Home is the last list you had open (with its filters); the tile
  # dashboard is always one click away at /dashboard.
  get "/" do
    require_login!
    if m.client?
      @home = true
      @client = m.client or halt 403, erb(:denied)
      return erb :"portal/home"
    end
    last = m.pref("home")
    redirect last if last.is_a?(String) && last.match?(%r{\A/(clients|requests|team)\b})
    @home = true
    erb :home
  end

  get "/dashboard" do
    require_login!
    redirect "/" if m.client?
    @home = true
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
      @open_label, @open_back = list_summary(list), m.pref("home").presence || "/"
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
    require_login!
    a = Attachment.find(params[:id])
    halt 404 unless a.accessible_by?(m) && File.exist?(a.path)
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
    entity, id = params[:target].to_s.split(":", 2)
    rec = Binders::Actions.find!(m, entity, id)
    Attachment.where(org_id: m.org_id, user_id: m.user_id, owner_id: nil, id: Array(params[:upload_ids]))
              .update_all(owner_type: rec.class.name, owner_id: rec.id, private: rec.is_a?(::Agent))
    @message, @link = "Attached to #{rec.to_label}", rec.link
    fragment? ? erb(:"shared/_done", layout: false) : redirect(rec.link)
  end

  # ── Actions (forms generated from the registry) ────────────────────────────

  get "/actions/:verb" do
    require_login!
    @action = Binders::Actions[params[:verb]] or halt 404
    raise Binders::Actions::Denied, "You can't #{@action.title.downcase}" unless @action.allowed?(m)
    @prefill = params.except("verb", "captures")
    fragment? ? partial(:action_form, action: @action, prefill: @prefill, inline: true) : erb(:action_page)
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
    status 422
    fragment? ? partial(:action_form, action: @action, prefill: @prefill, error: @error, inline: true) : erb(:action_page)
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

  # ── Lists, export, import ───────────────────────────────────────────────────

  get %r{/#{ENTITY_RE}\.(csv|json)} do |entity, format|
    entity = SEGMENTS.fetch(entity)
    require_staff!
    model = Binders.entity(entity)
    records = Binders::Actions.query(m, entity, params.slice("status", "tag", "q", "priority", "agent_id", "client_id", "open", "order"))
    attachment "#{SEGMENTS.key(entity)}-#{Date.current.iso8601}.#{format}"
    if format == "csv"
      content_type "text/csv"
      Binders::CsvIO.export_csv(records.includes(*model.fields.select(&:ref?).map { _1.name.to_s.delete_suffix("_id").to_sym }), model)
    else
      content_type :json
      Binders::CsvIO.export_json(records, model)
    end
  end

  post %r{/#{ENTITY_RE}/import} do |entity|
    entity = SEGMENTS.fetch(entity)
    require_staff!
    model = Binders.entity(entity)
    io = params.dig(:file, :tempfile)
    if (upload_id = params[:upload_id]).present?
      upload = Attachment.find_by!(id: upload_id, org_id: m.org_id, user_id: m.user_id, owner_id: nil)
      io = File.open(upload.path)
    end
    halt 422, "Choose a CSV file to import" unless io
    @report = Binders::CsvIO.import(m, model, io)
    upload&.destroy
    @entity = entity
    @message = "Imported #{entity_label(entity).downcase}: #{@report.created} created, #{@report.updated} updated#{", #{@report.errors.size} skipped" if @report.errors.any?}"
    @link = entity_path(entity)
    fragment? ? erb(:"shared/_done", layout: false) : (notice!([@message, *@report.errors.first(5)].join(" — ")); redirect(@link))
  end

  get %r{/#{ENTITY_RE}} do |entity|
    entity = SEGMENTS.fetch(entity)
    require_login!
    halt 403, erb(:denied) unless m.staff? || entity == "requests"
    @entity = entity
    @model = Binders.entity(entity)
    path = entity_path(entity)
    @filters = params.slice(*Binders::Actions::FILTER_KEYS).compact_blank

    # Coming back to a list restores the filters you left it with.
    if @filters.empty? && !params.key?("all")
      saved = m.pref("filters", entity).presence || LIST_DEFAULTS[entity]
      redirect "#{path}?#{saved}" if saved.present? && saved != "all"
    end
    @view = @filters["view"].presence || (entity == "requests" ? "board" : (entity == "clients" ? "all" : "list"))
    m.remember!("filters", entity, @filters.any? ? Rack::Utils.build_query(@filters) : "all")
    m.remember!("home", request.fullpath) if m.staff?

    @board = @view == "board" || @view == "leads"
    @records = Binders::Actions.query(m, entity, @filters.except("view").merge(@view == "leads" || @view == "active" ? { "view" => @view } : {}))
                               .limit(@board ? 500 : 200).includes(*list_includes(entity)).to_a
    remember_list!(title: list_title(entity, @filters), entity:, filters: @filters.except("view"),
                   count: @records.size, link: request.fullpath)
    erb :"#{entity}/index"
  end

  get %r{/#{ENTITY_RE}/new} do |entity|
    entity = SEGMENTS.fetch(entity)
    require_login!
    @model = Binders.entity(entity)
    @action = Binders::Actions[:"create_#{@model.model_name.singular}"]
    raise Binders::Actions::Denied, "You can't #{@action.title.downcase}" unless @action.allowed?(m)
    @prefill = params.except("captures")
    fragment? ? partial(:action_form, action: @action, prefill: @prefill, inline: true) : erb(:action_page)
  end

  get %r{/#{ENTITY_RE}/([\w-]+)/edit} do |entity, id|
    entity = SEGMENTS.fetch(entity)
    require_staff!
    @record = Binders::Actions.find!(m, entity, id)
    @action = Binders::Actions[:"update_#{@record.model_name.singular}"]
    raise Binders::Actions::Denied, "You can't #{@action.title.downcase}" unless @action.allowed?(m)
    @prefill = @record.attributes.slice(*@record.class.field_names.map(&:to_s)).merge("id" => @record.id)
    fragment? ? partial(:action_form, action: @action, prefill: @prefill, inline: true, title: "Edit #{@record.to_label}") : erb(:action_page)
  end

  get %r{/#{ENTITY_RE}/([\w-]+)} do |entity, id|
    entity = SEGMENTS.fetch(entity)
    require_login!
    @record = Binders::Actions.find!(m, entity, id)
    @record.seen_by!(m) if @record.is_a?(::Request)
    erb :"#{entity}/show"
  end

  # Drag and drop on boards and lists.
  post %r{/(clients|requests)/reorder} do |entity|
    require_staff!
    record = Binders::Actions.reorder(m, SEGMENTS.fetch(entity), id: params[:id], ids: Array(params[:ids]), status: params[:status])
    content_type :json
    { id: record.id, status: record.status, position: record.position }.to_json
  rescue ActiveRecord::RecordInvalid => e
    halt 422, e.record.errors.full_messages.to_sentence
  end

  post "/requests/:slug/subscription" do
    require_login!
    r = Binders::Actions.find!(m, "requests", params[:slug])
    r.subscribed?(current_user) ? r.unsubscribe(current_user) : r.subscribe(current_user)
    notice!(r.subscribed?(current_user) ? "Subscribed — you'll get an email when the status changes." : "Unsubscribed")
    redirect r.link
  end

  post %r{/#{ENTITY_RE}/(\d+)/delete} do |entity, id|
    entity = SEGMENTS.fetch(entity)
    require_admin!
    rec = Binders.entity(entity).visible_to(m).find(id)
    rec.destroy!
    notice! "Deleted #{rec.to_label}"
    redirect entity_path(entity)
  end

  # ── Record sub-resources ────────────────────────────────────────────────────

  post %r{/(clients|team|requests)/([\w-]+)/notes} do |entity, id|
    entity = SEGMENTS.fetch(entity)
    require_staff!
    Binders::Actions.run(:add_note, m, "entity" => entity, "id" => id, "note" => params[:note])
    redirect "#{Binders::Actions.find!(m, entity, id).link}#history"
  end

  post %r{/(clients|team|requests)/([\w-]+)/documents} do |entity, id|
    entity = SEGMENTS.fetch(entity)
    require_staff!
    rec = Binders::Actions.find!(m, entity, id)
    halt 403, erb(:denied) if rec.is_a?(::Agent) && !(m.admin? || m.agent_id == rec.id)
    Array(params[:files]).each do |f|
      Attachment.store!(io: f[:tempfile], filename: f[:filename], content_type: f[:type], org: m.org, user: m.user, owner: rec, private: rec.is_a?(::Agent))
    end
    redirect "#{rec.link}#documents"
  end

  post "/attachments/:id/delete" do
    require_staff!
    a = Attachment.find(params[:id])
    halt 404 unless a.accessible_by?(m)
    back = a.owner&.link || "/"
    a.destroy!
    redirect "#{back}#documents"
  end

  post "/requests/:id/tasks" do
    require_login!
    r = Binders::Actions.find!(m, "requests", params[:id])
    Binders::Actions.run(:add_task, m, "request_id" => r.id, "title" => params[:title], "due_on" => params[:due_on])
    redirect "#{r.link}#tasks"
  end

  post "/tasks/:id/toggle" do
    require_staff!
    task = Task.find(params[:id])
    ::Request.visible_to(m).find(task.request_id)
    task.update!(done: !task.done)
    task.request.log_event("note", note: "#{task.done ? "Completed" : "Reopened"} task “#{task.title}”")
    fragment? ? "ok" : redirect("#{task.request.link}#tasks")
  end

  post "/clients/:id/steps" do
    require_staff!
    c = ::Client.visible_to(m).find(params[:id])
    c.onboarding_steps.create!(title: params[:title], position: c.onboarding_steps.size)
    redirect "#{c.link}#onboarding"
  end

  post "/steps/:id/toggle" do
    require_staff!
    step = OnboardingStep.find(params[:id])
    client = ::Client.visible_to(m).find(step.client_id)
    step.update!(done: !step.done)
    client.log_event("note", note: "#{step.done ? "Completed" : "Reopened"} onboarding step “#{step.title}”")
    fragment? ? "ok" : redirect("#{client.link}#onboarding")
  end

  # Messaging: staff → client (filtered), client → team (triaged).
  post "/clients/:id/messages" do
    require_staff!
    client = ::Client.visible_to(m).find(params[:id])
    msg = Binders::MessageFilter.deliver(m, client, params[:body].to_s.strip, confirmed: params[:confirm] == "yes")
    notice!(msg.held? ? "Held for review: #{msg.filter_note}. Send it again with “send anyway” if it's intended." : "Message sent")
    redirect "#{client.link}#messages"
  end

  post "/messages/:id/release" do
    require_staff!
    msg = Message.find(params[:id])
    ::Client.visible_to(m).find(msg.client_id)
    msg.update!(status: "sent")
    redirect "#{msg.client.link}#messages"
  end

  post "/portal/messages" do
    require_login!
    halt 403 unless m.client?
    Binders::MessageFilter.receive(m, m.client, params[:body].to_s.strip) if params[:body].present?
    redirect "/portal/team#messages"
  end

  post "/portal/profile" do
    require_login!
    halt 403 unless m.client?
    allowed = ::Client.fields.select(&:client_editable).map { _1.name.to_s }
    m.client.update!(::Client.permit(params.slice(*allowed)))
    notice! "Profile updated"
    redirect "/portal/profile"
  end

  # Emails an existing client contact or team member an invite to sign in.
  post %r{/(clients|team)/(\d+)/invite} do |entity, id|
    entity = SEGMENTS.fetch(entity)
    require_admin!
    rec = Binders.entity(entity).visible_to(m).find(id)
    email = params[:email].presence || rec.email
    if rec.is_a?(::Agent)
      role = params[:role].presence_in(Binders::Actions::INVITE_ROLES) || rec.team_role || "support"
      rec.update!(team_role: role, email: rec.email.presence || email) unless role == "admin"
      Binders::Actions.invite!(m, email:, name: rec.name, role: role == "admin" ? "admin" : "agent", agent: rec)
    else
      Binders::Actions.invite!(m, email:, name: rec.contact.presence || rec.name, role: "client", client: rec)
    end
    notice! "Invite emailed to #{email}"
    redirect rec.link
  rescue ArgumentError => e
    notice! e.message
    redirect rec.link
  end

  # Without SMTP_URL, emails land in data/mail; this lists them (admins, not in production).
  get "/dev/mail" do
    require_admin!
    halt 404 if ENV["RACK_ENV"] == "production"
    @mails = Binders::Mailer.recent
    @title = "Outbox"
    erb :outbox
  end

  # Agents were renamed to Team; keep old links working.
  get(%r{/agents(/.*)?}) { |rest| redirect "/team#{rest}#{"?#{request.query_string}" if request.query_string.present?}", 301 }

  # ── Client portal ───────────────────────────────────────────────────────────

  before %r{/portal/.*} do
    require_login!
    halt 403, erb(:denied) unless m.client? && m.client
    @client = m.client
  end

  get("/portal/profile") { erb :"portal/profile" }

  get "/portal/team" do
    @messages = @client.messages.delivered.includes(:user).last(50)
    erb :"portal/team"
  end

  # ── Profile and orgs ────────────────────────────────────────────

  get "/profile" do
    require_login!
    @memberships = current_user.active_memberships.includes(:org)
    erb :profile
  end

  post "/profile" do
    require_login!
    current_user.update!(name: params[:name], email: params[:email], phone: params[:phone])
    notice! "Contact details saved"
    redirect "/profile"
  rescue ActiveRecord::RecordInvalid => e
    notice! e.record.errors.full_messages.to_sentence
    redirect "/profile"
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
    redirect "/profile#password"
  end

  post "/orgs" do
    require_login!
    org = Org.create!(name: params[:name])
    Membership.create!(user: current_user, org:, role: "admin")
    session[:org_id] = org.id
    notice! "Created #{org.name}"
    redirect "/"
  end

  post "/orgs/:id/switch" do
    require_login!
    mem = current_user.active_memberships.find_by!(org_id: params[:id])
    session[:org_id] = mem.org_id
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
    redirect "/profile#orgs"
  end

  LIST_DEFAULTS = { "clients" => "view=active", "requests" => "view=board" }.freeze

  private

  def list_includes(entity)
    { "clients" => [:agent], "requests" => %i[agent client], "agents" => [:report_to] }[entity]
  end
end
