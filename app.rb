# frozen_string_literal: true

require "sinatra/base"
require "erubi"
require "rack/protection"
require_relative "lib/binders"

# HTTP layer. Routes stay thin: they find records through `visible_to`, call an
# action from Binders::Actions, and render a template. Fragment responses
# (omnibar, inline forms) are plain HTML partials swapped in by lib.js.
class App < Sinatra::Base
  ENTITY_RE = "(clients|requests|agents)"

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
      @current_membership ||= current_user.memberships.includes(:org).find_by(org_id: session[:org_id]) ||
                              current_user.memberships.includes(:org).first&.tap { session[:org_id] = _1.org_id }
    end

    def m = Current.membership
    def fragment? = request.xhr? || request.env["HTTP_X_FRAGMENT"] == "1"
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

    def status_tape(value, kind = nil)
      return "" if value.blank?
      %(<status-tape data-value="#{Rack::Utils.escape_html(value)}"#{%( data-kind="#{kind}") if kind}>#{Rack::Utils.escape_html(value.to_s.humanize.downcase)}</status-tape>)
    end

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

    def ref_options(field) = field.ref_class.visible_to(m).order(field.ref_class == ::Request ? :title : :name).limit(500)
    def nav_active?(path) = request.path_info == path || request.path_info.start_with?("#{path}/")
    def entity_label(entity) = { "clients" => "Clients", "requests" => "Requests", "agents" => "Agents" }[entity]
    def query_string(overrides = {}) = Rack::Utils.build_query(params.slice("status", "tag", "q", "priority", "agent_id", "client_id", "open", "order").merge(overrides).compact_blank)
    def unread_count = @unread_count ||= current_user ? current_user.notifications.unread.where(org_id: m&.org_id).count : 0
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
    if user&.authenticate(params[:password].to_s)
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
    notice! "Welcome to Binders. Start by adding an agent or a client."
    redirect "/"
  rescue ActiveRecord::RecordInvalid => e
    @error = e.record.errors.full_messages.to_sentence
    status 422
    erb :"auth/signup", layout: :layout_bare
  end

  post("/logout") { session.clear; redirect "/login" }

  # ── Home ────────────────────────────────────────────────────────────────────

  get "/" do
    require_login!
    @notifications = current_user.notifications.where(org_id: m.org_id).order(created_at: :desc).limit(8)
    if m.client?
      @client = m.client or halt 403, erb(:denied)
      @requests = ::Request.visible_to(m).order(updated_at: :desc)
      @messages = @client.messages.delivered.last(30)
      @home = true
      return erb :"portal/home"
    end
    @counts = Binders::ENTITIES.to_h { |k, model| [k, model.visible_to(m).count] }
    @recent = Binders::ENTITIES.to_h { |k, _| [k, Binders::Actions.query(m, k, "limit" => 5).to_a] }
    @open_requests = ::Request.visible_to(m).unresolved.count
    @urgent = ::Request.visible_to(m).unresolved.where(priority: %w[urgent high]).order(updated_at: :desc).limit(5)
    @pipeline = ::Client.visible_to(m).group(:status).count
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
    @blocks = Binders::Commands.answer(m, @q, uploads:)
    fragment? ? erb(:"shared/_blocks", layout: false) : erb(:omni_page)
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
    fragment? ? partial(:action_form, action: @action, prefill: @prefill) : erb(:action_page)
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
    fragment? ? partial(:action_form, action: @action, prefill: @prefill, error: @error) : erb(:action_page)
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
    require_staff!
    model = Binders.entity(entity)
    records = Binders::Actions.query(m, entity, params.slice("status", "tag", "q", "priority", "agent_id", "client_id", "open", "order"))
    attachment "#{entity}-#{Date.current.iso8601}.#{format}"
    if format == "csv"
      content_type "text/csv"
      Binders::CsvIO.export_csv(records.includes(*model.fields.select(&:ref?).map { _1.name.to_s.delete_suffix("_id").to_sym }), model)
    else
      content_type :json
      Binders::CsvIO.export_json(records, model)
    end
  end

  post %r{/#{ENTITY_RE}/import} do |entity|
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
    @message = "Imported #{entity}: #{@report.created} created, #{@report.updated} updated#{", #{@report.errors.size} skipped" if @report.errors.any?}"
    @link = "/#{entity}"
    fragment? ? erb(:"shared/_done", layout: false) : (notice!([@message, *@report.errors.first(5)].join(" — ")); redirect("/#{entity}"))
  end

  get %r{/#{ENTITY_RE}} do |entity|
    require_staff!
    @entity = entity
    @model = Binders.entity(entity)
    @filters = params.slice("status", "tag", "q", "priority", "agent_id", "client_id", "open", "order").compact_blank
    @records = Binders::Actions.query(m, entity, @filters).limit(200).includes(*list_includes(entity))
    erb :"#{entity}/index"
  end

  get %r{/#{ENTITY_RE}/new} do |entity|
    require_login!
    @model = Binders.entity(entity)
    @action = Binders::Actions[:"create_#{@model.model_name.singular}"]
    raise Binders::Actions::Denied, "You can't #{@action.title.downcase}" unless @action.allowed?(m)
    @prefill = params.except("captures")
    erb :action_page
  end

  get %r{/#{ENTITY_RE}/([\w-]+)/edit} do |entity, id|
    require_staff!
    @record = Binders::Actions.find!(m, entity, id)
    @action = Binders::Actions[:"update_#{@record.model_name.singular}"]
    raise Binders::Actions::Denied, "You can't #{@action.title.downcase}" unless @action.allowed?(m)
    @prefill = @record.attributes.slice(*@record.class.field_names.map(&:to_s)).merge("id" => @record.id)
    erb :action_page
  end

  get %r{/#{ENTITY_RE}/([\w-]+)} do |entity, id|
    require_login!
    @record = Binders::Actions.find!(m, entity, id)
    erb :"#{entity}/show"
  end

  post %r{/#{ENTITY_RE}/(\d+)/delete} do |entity, id|
    require_admin!
    rec = Binders.entity(entity).visible_to(m).find(id)
    rec.destroy!
    notice! "Deleted #{rec.to_label}"
    redirect "/#{entity}"
  end

  # ── Record sub-resources ────────────────────────────────────────────────────

  post %r{/(clients|agents|requests)/([\w-]+)/notes} do |entity, id|
    require_staff!
    Binders::Actions.run(:add_note, m, "entity" => entity, "id" => id, "note" => params[:note])
    redirect "#{Binders::Actions.find!(m, entity, id).link}#history"
  end

  post %r{/(clients|agents|requests)/([\w-]+)/documents} do |entity, id|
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
    redirect "/#messages"
  end

  post "/portal/profile" do
    require_login!
    halt 403 unless m.client?
    allowed = ::Client.fields.select(&:client_editable).map { _1.name.to_s }
    m.client.update!(::Client.permit(params.slice(*allowed)))
    notice! "Profile updated"
    redirect "/#profile"
  end

  # Gives an agent or client a login. The temporary password is shown once.
  post %r{/(clients|agents)/(\d+)/invite} do |entity, id|
    require_admin!
    rec = Binders.entity(entity).visible_to(m).find(id)
    email = params[:email].presence || rec.email
    halt 422, "Add an email first" if email.blank?
    password = SecureRandom.alphanumeric(12)
    user = User.find_by(email: email.downcase) || User.create!(name: rec.try(:contact).presence || rec.name, email:, phone: rec.phone, password:)
    mem = Membership.find_or_initialize_by(user:, org_id: m.org_id)
    mem.update!(role: entity.singularize, agent_id: (rec.id if rec.is_a?(::Agent)), client_id: (rec.id if rec.is_a?(::Client)))
    notice!(user.previously_new_record? ? "Portal access for #{email} — temporary password: #{password}" : "#{email} already had an account; they now have access to this org.")
    redirect rec.link
  end

  # ── Profile, orgs, notifications ────────────────────────────────────────────

  get "/profile" do
    require_login!
    @memberships = current_user.memberships.includes(:org)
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
    mem = current_user.memberships.find_by!(org_id: params[:id])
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

  post "/notifications/:id/read" do
    require_login!
    n = current_user.notifications.find(params[:id])
    n.update!(read_at: Time.current)
    redirect n.link.presence || "/"
  end

  post "/notifications/read_all" do
    require_login!
    current_user.notifications.unread.update_all(read_at: Time.current)
    redirect "/"
  end

  private

  def list_includes(entity)
    { "clients" => [:agent], "requests" => %i[agent client], "agents" => [:report_to] }[entity]
  end
end
