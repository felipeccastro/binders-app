# frozen_string_literal: true

require_relative "test_helper"

class AdminJourneyTest < JourneyTest
  def test_admin_sets_up_the_business_and_works_a_client
    sign_up
    assert_includes_text "How can we help?"
    %w[Clients Requests Team].each { assert_includes_text %(<span class="tile-label">#{_1}</span>) }

    # The omnibar turns "add team member …" into a prefilled form, rendered in place.
    xhr_post "/omni", q: "add team member Ana Lima"
    assert_includes_text 'action="/actions/create_agent"'
    assert_includes_text 'value="Ana Lima"'
    xhr_post "/actions/create_agent", name: "Ana Lima", team_role: "support", status: "active", email: "ana@example.com"
    assert_includes_text "Added Ana Lima to the team"
    ana = Agent.find_by!(name: "Ana Lima")
    assert_equal "support", ana.team_role

    # A client, owned by Ana, with a Markdown description that embeds an upload.
    post_form "/uploads", file: Rack::Test::UploadedFile.new(StringIO.new("GIF89a"), "image/gif", original_filename: "logo.gif")
    image = JSON.parse(html)
    post_form "/actions/create_client", name: "Harbor Coffee Co.", agent_id: ana.id, status: "lead",
                                         description: "Roaster **refresh**\n\n#{image["markdown"]}"
    follow_redirect!
    client = Client.find_by!(name: "Harbor Coffee Co.")
    assert_includes_text "<strong>refresh</strong>"
    assert_includes_text %(<img src="/files/#{image["id"]}")
    assert_equal 5, client.onboarding_steps.count

    # Pipeline moves are recorded as history.
    %w[qualified proposal onboarding].each { |s| post_form "/actions/update_client", id: client.id, status: s }
    assert_equal %w[qualified proposal onboarding], client.pipeline_history.where(kind: "status").map(&:to_value)
    step = client.onboarding_steps.first
    post_form "/steps/#{step.id}/toggle"
    assert step.reload.done

    # Requests: slug, tags picked from a fixed set, new ones start in triage.
    post_form "/actions/create_request", title: "Seasonal packaging", client_id: client.id, priority: "urgent", tags: ["", "feature", "help"]
    follow_redirect!
    request = Request.find_by!(slug: "seasonal-packaging")
    assert_equal ana.id, request.agent_id, "the client's owner is assigned by default"
    assert_equal "feature, help", request.tags
    assert_equal "triage", request.status
    post_form "/actions/create_request", title: "Freeform tag", tags: "marketing"
    assert_equal 403, last_response.status
    assert_includes_text "can only be feature, bug or help"

    post_form "/requests/seasonal-packaging/tasks", title: "First draft"
    follow_redirect!
    assert_includes_text "First draft"

    xhr_get "/search", q: "harb"
    assert_includes_text "Harbor Coffee Co."
    xhr_post "/omni", q: "urgent requests"
    assert_includes_text "Seasonal packaging"

    # Filtered export, then an import that updates one row and creates another.
    post_form "/actions/create_client", name: "Atlas Outdoor", status: "lead", email: "rosa@atlas.test"
    get "/clients.csv", status: "onboarding"
    csv = CSV.parse(html, headers: true)
    assert_equal ["Harbor Coffee Co."], csv.map { _1["name"] }
    assert_equal "Ana Lima", csv.first["agent"]

    upload = "name,email,status,agent\nAtlas Outdoor,rosa@atlas.test,qualified,Ana Lima\nJuniper Clinics,lee@juniper.test,proposal,\n"
    post_form "/clients/import", file: Rack::Test::UploadedFile.new(StringIO.new(upload), "text/csv", original_filename: "clients.csv")
    follow_redirect! while last_response.redirect?
    assert_includes_text "1 created, 1 updated"
    assert_equal "qualified", Client.find_by!(name: "Atlas Outdoor").status
    assert Client.exists?(name: "Juniper Clinics")
  end

  def test_csv_dropped_on_the_omnibar_offers_an_import
    sign_up
    post_form "/uploads", file: Rack::Test::UploadedFile.new(StringIO.new("name,bio,email\nBo Chen,Hi,bo@x.test\n"), "text/csv", original_filename: "team.csv")
    id = JSON.parse(html)["id"]
    xhr_post "/omni", q: "", upload_ids: [id]
    assert_includes_text "Import team.csv"
    assert_includes_text %(<option value="team" selected)
    xhr_post "/team/import", upload_id: id
    assert_includes_text "1 created"
    assert Agent.exists?(name: "Bo Chen")
  end

  def test_markdown_is_sanitized
    sign_up
    post_form "/actions/create_client", name: "Evil", description: "<script>alert(1)</script> [x](javascript:alert(1)) [ok](https://example.com)"
    follow_redirect!
    refute_includes_text "<script>alert(1)"
    refute_includes_text "javascript:alert"
    assert_includes_text %(<a href="https://example.com")
  end

  def test_edit_forms_load_as_dialog_fragments
    sign_up
    post_form "/actions/create_client", name: "Harbor"
    client = Client.last
    xhr_get "/clients/#{client.id}/edit"
    refute_includes_text "<html"
    assert_includes_text "Edit Harbor"
    xhr_post "/actions/update_client", id: client.id, name: "Harbor Coffee"
    assert_includes_text %(data-link="/clients/#{client.id}")
    assert_equal "Harbor Coffee", client.reload.name
  end
end

class ListsJourneyTest < JourneyTest
  def test_lists_remember_filters_views_and_become_home
    sign_up
    post_form "/actions/create_client", name: "Live Co", status: "active"
    post_form "/actions/create_client", name: "Maybe Co", status: "lead"
    %w[Alpha Beta Gamma].each { post_form "/actions/create_request", title: _1, tags: ["bug"] }
    post_form "/actions/create_request", title: "Old thing"
    post_form "/actions/update_request", id: Request.find_by!(title: "Old thing").id, status: "archived"

    # Defaults: requests open as a board, clients as the Active list.
    get "/requests"
    assert_equal "http://example.org/requests?view=board", last_response.location
    follow_redirect!
    assert_includes_text "<kanban-board"
    assert_includes_text %(data-status="triage")
    refute_includes_text "<strong>Old thing</strong>", "archived requests stay off the board"
    get "/clients"
    assert_equal "http://example.org/clients?view=active", last_response.location
    follow_redirect!
    assert_includes_text "Live Co"
    refute_includes_text "Maybe Co"

    # Leads switch to a pipeline board; the choice sticks.
    get "/clients", view: "leads"
    assert_includes_text "<kanban-board"
    assert_includes_text "Maybe Co"
    get "/clients"
    assert_equal "http://example.org/clients?view=leads", last_response.location

    # Filters stick too, and "Clear" means show everything.
    get "/requests", view: "list", tag: "bug"
    get "/requests"
    assert_equal "http://example.org/requests?view=list&tag=bug", last_response.location
    visit "/requests?all"
    assert_includes_text "Alpha"
    visit "/requests?view=list&status=archived"
    assert_includes_text "<strong>Old thing"

    # Home is the last list you opened; the tiles are still at /dashboard.
    get "/clients", view: "leads"
    get "/"
    assert_equal "http://example.org/clients?view=leads", last_response.location
    get "/dashboard"
    assert_includes_text %(<span class="tile-label">Requests</span>)
  end

  def test_drag_and_drop_reorders_and_moves_between_columns
    sign_up
    %w[One Two Three].each { post_form "/actions/create_request", title: _1 }
    one, two, three = %w[One Two Three].map { Request.find_by!(title: _1) }
    assert_equal [one, two, three].map(&:id), Request.order(:position).pluck(:id)

    # Three to the top of triage.
    post_form "/requests/reorder", id: three.id, status: "triage", ids: [three.id, one.id, two.id]
    assert last_response.ok?, html
    assert_equal [three, one, two].map(&:id), Request.order(:position).pluck(:id)

    # One dragged into Blocked: status changes and it's recorded.
    post_form "/requests/reorder", id: one.id, status: "blocked", ids: [one.id]
    assert_equal "blocked", one.reload.status
    assert one.events.exists?(kind: "status", to_value: "blocked")

    # Leads move along the pipeline the same way.
    post_form "/actions/create_client", name: "Lead Co", status: "lead"
    lead = Client.find_by!(name: "Lead Co")
    post_form "/clients/reorder", id: lead.id, status: "proposal", ids: [lead.id]
    assert_equal "proposal", lead.reload.status
  end
end

class TeamJourneyTest < JourneyTest
  def test_invites_roles_scopes_assignment_and_subscriptions
    sign_up
    # Invite with a role: the email carries a link to set a password.
    xhr_get "/actions/invite_member"
    assert_includes_text %(<option value="engineering")
    post_form "/actions/invite_member", name: "Kai Moreno", email: "kai@example.com", role: "engineering"
    follow_redirect!
    assert_includes_text "we emailed kai@example.com"
    mail = mails_to("kai@example.com").last
    assert_match "Morgan Reyes invited you to Northwind Studio", mail.subject
    assert_match "as engineering", mail.body
    kai = Agent.find_by!(name: "Kai Moreno")
    assert_equal "engineering", kai.team_role
    post_form "/actions/invite_member", name: "Riley Park", email: "riley@example.com", role: "support"
    kai_token, riley_token = invite_token("kai@example.com"), invite_token("riley@example.com")

    post_form "/actions/create_request", title: "Checkout broken", tags: ["bug"]
    post_form "/actions/create_request", title: "How do I log in?", tags: ["help"]
    bug = Request.find_by!(title: "Checkout broken")

    # Assign with a comment: Kai gets an email with it and is subscribed.
    xhr_get "/actions/assign_request", request_id: bug.id
    assert_includes_text "Kai Moreno"
    xhr_post "/actions/assign_request", request_id: bug.id, agent_id: kai.id, comment: "Customers on Safari can't pay — today please"
    assert_includes_text "Assigned to Kai Moreno"
    assert_match "Customers on Safari can't pay", mails_to("kai@example.com").last.body
    assert bug.reload.subscribed?(User.find_by!(email: "kai@example.com"))
    assert bug.events.exists?(kind: "assigned", note: "Customers on Safari can't pay — today please")

    # Engineering sees bugs, not help requests; the new assignment glows.
    accept_invite(kai_token)
    visit "/requests"
    assert_includes_text "Checkout broken"
    refute_includes_text "How do I log in?"
    assert_includes_text "Assigned to you"
    assert_includes_text "Customers on Safari can&#39;t pay"
    visit "/requests?view=board&mine=1"
    assert_includes_text "Checkout broken"
    get "/requests/#{bug.slug}"
    visit "/requests?view=board"
    refute_includes_text "Assigned to you", "opening the request clears the highlight"

    # Support sees help requests only.
    accept_invite(riley_token)
    visit "/requests"
    assert_includes_text "How do I log in?"
    refute_includes_text "Checkout broken"

    # Riley subscribes; a status change emails subscribers but not whoever made it.
    help = Request.find_by!(title: "How do I log in?")
    post_form "/requests/#{help.slug}/subscription"
    assert help.subscribed?(User.find_by!(email: "riley@example.com"))
    sign_in "morgan@example.com"
    Binders::Mailer.deliveries.clear
    post_form "/actions/update_request", id: help.id, status: "done"
    assert_equal ["riley@example.com"], Binders::Mailer.deliveries.map(&:to), "Morgan made the change, so only Riley hears about it"
    assert_match "How do I log in?: done", Binders::Mailer.deliveries.last.subject
  end

  def test_deactivated_members_lose_access_and_drop_out_of_assignment
    sign_up
    post_form "/actions/invite_member", name: "Bo Chen", email: "bo@example.com", role: "support"
    bo = Agent.find_by!(name: "Bo Chen")
    accept_invite(invite_token("bo@example.com"))
    sign_in "morgan@example.com"

    post_form "/actions/deactivate_member", id: bo.id
    assert_equal "inactive", bo.reload.status
    post_form "/actions/create_request", title: "Anything"
    xhr_get "/actions/assign_request", request_id: Request.last.id
    refute_includes_text "Bo Chen", "deactivated people aren't offered for assignment"
    post_form "/actions/assign_request", request_id: Request.last.id, agent_id: bo.id
    assert_equal 403, last_response.status

    clear_cookies
    get "/login"
    post_form "/login", email: "bo@example.com", password: "password123"
    assert_equal 403, last_response.status
    assert_includes_text "access was turned off"

    sign_in "morgan@example.com"
    post_form "/actions/reactivate_member", id: bo.id
    sign_in "bo@example.com"
  end

  def test_team_replaces_agents_in_the_ui
    sign_up
    post_form "/actions/create_agent", name: "Ana Lima"
    ana = Agent.find_by!(name: "Ana Lima")
    get "/agents/#{ana.id}"
    assert_equal 301, last_response.status
    assert_equal "http://example.org/team/#{ana.id}", last_response.location
    visit "/team"
    assert_includes_text 'href="/actions/invite_member"'
  end
end

class AgentScopeTest < JourneyTest
  def test_team_members_see_their_book
    sign_up
    post_form "/actions/create_agent", name: "Ana Lima", email: "ana@example.com", team_role: "support"
    post_form "/actions/create_agent", name: "Bo Chen", email: "bo@example.com", team_role: "support"
    ana, bo = Agent.find_by!(name: "Ana Lima"), Agent.find_by!(name: "Bo Chen")
    post_form "/actions/create_client", name: "Ana's Client", agent_id: ana.id, status: "active"
    post_form "/actions/create_client", name: "Bo's Client", agent_id: bo.id, status: "active"
    bos_client = Client.find_by!(name: "Bo's Client")
    post_form "/team/#{bo.id}/documents", files: [Rack::Test::UploadedFile.new(StringIO.new("salary"), "text/plain", original_filename: "contract.txt")]
    contract = bo.documents.first

    accept_invite(invite("/team/#{ana.id}", "ana@example.com", role: "support"))

    get "/"
    follow_redirect! while last_response.redirect?
    assert_includes_text "your book"
    visit "/clients"
    assert_includes_text "Ana&#39;s Client"
    refute_includes_text "Bo&#39;s Client"
    get "/clients/#{bos_client.id}"
    assert_equal 404, last_response.status
    get "/clients.csv"
    refute_includes_text "Bo's Client"
    get "/files/#{contract.id}"
    assert_equal 404, last_response.status
    post_form "/actions/invite_member", name: "Sneaky", email: "s@x.test", role: "admin"
    assert_equal 403, last_response.status

    post_form "/actions/create_client", name: "New Lead"
    assert_equal ana.id, Client.find_by!(name: "New Lead").agent_id
    post_form "/actions/create_client", name: "Misfiled", agent_id: bo.id
    assert_equal 403, last_response.status
  end
end

class ClientJourneyTest < JourneyTest
  def test_client_portal_requests_and_filtered_messaging
    sign_up
    post_form "/actions/create_agent", name: "Ana Lima", email: "ana@example.com", team_role: "support"
    ana = Agent.find_by!(name: "Ana Lima")
    ana_token = invite("/team/#{ana.id}", "ana@example.com", role: "support")
    post_form "/actions/create_client", name: "Harbor Coffee Co.", agent_id: ana.id, contact: "Priya Shah", email: "priya@harbor.test"
    client = Client.find_by!(name: "Harbor Coffee Co.")

    post_form "/clients/#{client.id}/messages", body: "Your card 4242 4242 4242 4242 is on file"
    follow_redirect!
    assert_includes_text "Held for review"
    post_form "/clients/#{client.id}/messages", body: "Welcome aboard, Priya!"
    assert_equal "sent", client.messages.last.status

    # Portal access is an emailed invite, too.
    accept_invite(invite("/clients/#{client.id}", "priya@harbor.test"))

    get "/"
    ["Your profile", "Requests", "My team"].each { assert_includes_text %(<span class="tile-label">#{_1}</span>) }
    get "/portal/team"
    assert_includes_text "Ana Lima"
    assert_includes_text "Welcome aboard"
    refute_includes_text "4242", "held messages never reach the client"

    other = Client.create!(org_id: client.org_id, name: "Someone Else")
    post_form "/actions/create_request", title: "Filed elsewhere", client_id: other.id
    assert_equal 403, last_response.status
    post_form "/actions/create_request", title: "Need new menu boards", description: "For **spring**", tags: ["help"]
    request = Request.find_by!(title: "Need new menu boards")
    assert_equal client.id, request.client_id
    assert_equal ana.id, request.agent_id

    post_form "/portal/messages", body: "This is urgent, the site is down"
    assert_match "Urgent message from Harbor Coffee Co.", mails_to("ana@example.com").last.subject
    post_form "/portal/profile", phone: "+1 555 0199", status: "churned"
    assert_equal "+1 555 0199", client.reload.phone
    assert_equal "lead", client.status

    get "/clients"
    assert_equal 403, last_response.status
    visit "/requests"
    assert_includes_text "Need new menu boards"
    refute_includes_text "Filed elsewhere"

    accept_invite(ana_token)
    visit "/requests?view=board"
    assert_includes_text "Need new menu boards"
  end
end

class ProfileJourneyTest < JourneyTest
  def test_profile_password_and_orgs
    sign_up
    get "/profile"
    post_form "/profile", name: "Morgan R.", email: "morgan@example.com", phone: "+1 555 0100"
    assert_equal "Morgan R.", User.find_by!(email: "morgan@example.com").name

    post_form "/profile/password", current_password: "wrong", password: "newpassword1", password_confirmation: "newpassword1"
    follow_redirect!
    assert_includes_text "current password isn"
    post_form "/profile/password", current_password: "password123", password: "newpassword1", password_confirmation: "newpassword1"
    sign_in "morgan@example.com", "newpassword1"

    post_form "/orgs", name: "Side Project LLC"
    post_form "/actions/create_client", name: "Side Client", status: "active"
    post_form "/orgs/#{Org.find_by!(name: "Northwind Studio").id}/switch"
    visit "/clients?view=all"
    assert_includes_text %(<small class="count">0</small>), "records never cross organizations"

    post_form "/orgs/#{Org.find_by!(name: "Side Project LLC").id}/leave"
    follow_redirect!
    assert_includes_text "only admin"
  end
end

# The AI never writes directly: it renders forms. Custom forms carry a signed
# plan that runs as the submitting person, with permissions re-checked.
class AiCustomFormTest < JourneyTest
  # Responses API shapes: one function call, and the response that carries them.
  def tool_call(id, name, args) = { "type" => "function_call", "id" => "fc_#{id}", "call_id" => id, "name" => name, "arguments" => JSON.generate(args) }
  def model_output(*items) = { "output" => [{ "type" => "reasoning", "id" => "rs_1", "summary" => [] }, *items] }

  class FakeClient
    attr_reader :calls
    def initialize(responses) = (@responses = responses; @calls = [])
    def respond(body) = (@calls << body; @responses.shift)
  end

  def teardown = Binders::AI.client = nil

  # Legend rows of one chart on the page (there may be several).
  def chart_rows(title = nil)
    scope = title ? html.split(%r{<section class="answer-block">}).find { _1.include?(title) }.to_s : html
    scope.scan(%r{data-slot="([^"]+)"[^>]*></span>([^<]+)</th>\s*<td class="num">(\d+)</td>\s*<td class="num muted">(\d+)%}m)
        .map { |slot, label, n, pct| "#{label} #{n} #{pct}% slot#{slot}" }
  end

  def seed_tagged_requests
    post_form "/actions/create_client", name: "Harbor"
    cid = Client.last.id
    [["Checkout bug", "bug"], ["Beans page", "feature"], ["How do I?", "help"],
     ["Another bug", "bug"], ["Untagged one", ""]].each { |title, tags| post_form "/actions/create_request", title:, client_id: cid, tags: }
  end

  # A distribution the omnibar can answer with no AI at all.
  def test_omnibar_charts_a_distribution_without_ai
    sign_up
    seed_tagged_requests
    xhr_post "/omni", q: "requests by tag"
    assert_includes_text "Requests by tag"
    assert_includes_text "<circle class=\"donut-seg\""
    assert_equal ["Feature 1 20% slot1", "Bug 2 40% slot2", "Help 1 20% slot3", "Untagged 1 20% slotother"], chart_rows("Requests by tag")
    assert_includes_text ">5</text>", "the donut centre carries the total"
  end


  # Responses-API function tools are strict by default, which makes the model
  # fill in every property it can see — a placeholder `agent_id: 0` then hid
  # every record and the omnibar answered "0 open requests".
  def test_filters_the_model_did_not_mean_do_not_hide_records
    sign_up
    m = User.find_by!(email: "morgan@example.com").memberships.first!
    post_form "/actions/create_client", name: "Harbor"
    2.times { |i| post_form "/actions/create_request", title: "Task #{i}", client_id: Client.last.id, status: "triage" }
    open_count = Request.visible_to(m).unresolved.count
    assert_operator open_count, :>, 0

    assert Binders::AI.tools(m).all? { _1[:strict] == false }, "strict defaults on, and strict tools send every filter"

    records = list_records(m, entity: "requests", agent_id: 0, client_id: 0, open: "true")
    assert_equal open_count, records.size, "a placeholder id must not filter anything"

    # A status it invented is reported back instead of quietly matching nothing.
    error = list_records(m, entity: "requests", status: "open", raw: true)
    assert_match(/"open" is not a requests status/, error)
    assert_match(/backlog, triage/, error)
  end

  def list_records(m, raw: false, **args)
    out = Binders::AI.run_tool(m, { "call_id" => "c1", "name" => "list_records", "arguments" => JSON.generate(args) })[:output]
    raw ? out : JSON.parse(out)
  end

  # Synonym piles are what a model throws at search; all-words finds nothing and
  # "nothing" reads as "you have none".
  def test_search_matches_all_words_first_then_any
    sign_up
    m = User.find_by!(email: "morgan@example.com").memberships.first!
    post_form "/actions/create_client", name: "Harbor"
    cid = Client.last.id
    post_form "/actions/create_request", title: "Checkout fails on Safari", client_id: cid
    post_form "/actions/create_request", title: "Beans page", client_id: cid
    labels = ->(q) { Binders::Search.query(m, q).map { _1.record.to_label }.sort }

    assert_equal ["Checkout fails on Safari"], labels.call("checkout safari"), "every word still narrows"
    assert_equal ["Beans page", "Checkout fails on Safari"], labels.call("checkout beans"),
                 "no record has both words, so fall back to either"
    assert_equal ["Checkout fails on Safari"], labels.call("payment billing invoice checkout")
    assert_empty labels.call("nothing matches this at all")
  end

  # A set the filters can't express: the model picks records, the server still
  # decides whether this person may see each one.
  def test_ai_list_block_mixes_entities_and_drops_what_is_out_of_scope
    sign_up
    post_form "/actions/create_agent", name: "Ana Lima"
    post_form "/actions/create_client", name: "Harbor"
    ana, harbor = Agent.find_by!(name: "Ana Lima"), Client.find_by!(name: "Harbor")
    post_form "/actions/create_request", title: "Checkout fails", client_id: harbor.id
    bug = Request.last

    picked = [{ entity: "requests", id: bug.slug }, { entity: "clients", id: harbor.id.to_s },
              { entity: "agents", id: ana.id.to_s }]
    Binders::AI.client = FakeClient.new([model_output(tool_call("t1", "render", {
      blocks: [{ type: "list", title: "Everything Harbor", items: picked }] }))])
    xhr_post "/omni", q: "pull together everything about harbor"
    assert_includes_text "Everything Harbor"
    %w[Checkout\ fails Harbor Ana\ Lima].each { |name| assert_includes_text name }

    # Same ids, asked from another organization: nothing survives the scopes.
    post_form "/orgs", name: "Side Project LLC"
    post_form "/actions/create_client", name: "Side Client"
    picked << { entity: "clients", id: Client.find_by!(name: "Side Client").id.to_s }
    picked << { entity: "clients", id: "99999" }
    Binders::AI.client = FakeClient.new([model_output(tool_call("t2", "render", {
      blocks: [{ type: "list", title: "Everything Harbor", items: picked }] }))])
    xhr_post "/omni", q: "pull together everything about harbor"
    assert_includes_text "Side Client"
    refute_includes_text "Checkout fails", "a record from another org is dropped, not rendered"
    refute_includes_text "Ana Lima"
  end

  # The model says what to chart; the numbers are always the database's.
  def test_ai_chart_block_is_tallied_by_the_server
    sign_up
    seed_tagged_requests
    render = tool_call("t1", "render", { blocks: [
      { type: "chart", entity: "requests", group_by: "tag", title: "Tag split", filters: { open: "true" },
        markdown: "feature 99, bug 1" },
      { type: "chart", entity: "requests", group_by: "moon_phase", title: "Invented grouping" },
      # entity tucked inside the filters, the shape the list_records schema invites
      { type: "chart", filters: { entity: "requests" }, group_by: "priority", title: "By priority" }
    ] })
    Binders::AI.client = FakeClient.new([model_output(render)])

    xhr_post "/omni", q: "make a chart of the tag distribution"
    assert_includes_text "Tag split"
    refute_includes_text "Invented grouping", "a grouping that does not exist is dropped, not rendered"
    assert_equal ["Feature 1 20% slot1", "Bug 2 40% slot2", "Help 1 20% slot3", "Untagged 1 20% slotother"], chart_rows("Tag split")
    refute_includes_text "99", "counts the model made up never reach the page"
    assert_equal ["Normal 5 100% slot2"], chart_rows("By priority"),
                 "an entity sent inside the filters is still understood"
  end

  def test_generated_custom_form_runs_signed_steps
    sign_up
    post_form "/actions/create_agent", name: "Ana Lima"
    post_form "/actions/create_agent", name: "Bo Chen"
    ana, bo = Agent.find_by!(name: "Ana Lima"), Agent.find_by!(name: "Bo Chen")
    post_form "/actions/create_client", name: "Harbor", agent_id: ana.id

    search = tool_call("t1", "search_records", { query: "harbor" })
    render = tool_call("t2", "render", { blocks: [
      { type: "text", markdown: "Hand **Harbor** to Bo and open a kickoff request." },
      { type: "custom_form", title: "Hand over Harbor",
        fields: [{ name: "agent", label: "New owner", type: "ref", to: "Agent", value: bo.id.to_s, required: true },
                 { name: "title", label: "Kickoff title", type: "string", value: "Kickoff with Bo" }],
        steps: [{ action: "update_client", params: { id: Client.last.id.to_s, agent_id: "{{agent}}" } },
                { action: "create_request", params: { title: "{{title}}", client_id: Client.last.id.to_s } },
                { action: "delete_everything", params: {} }] }
    ] })
    fake = FakeClient.new([model_output(search), model_output(render)])
    Binders::AI.client = fake

    xhr_post "/omni", q: "hand harbor over to bo and kick it off"
    assert_includes_text "<strong>Harbor</strong>"
    assert_includes_text "Hand over Harbor"
    refute_includes_text "delete_everything"
    assert_equal 2, fake.calls.size

    form_token = html[/name="token" value="([^"]+)"/, 1]
    xhr_post "/custom", token: form_token.sub(/.\z/) { _1 == "a" ? "b" : "a" }, values: { agent: bo.id }
    assert_equal 403, last_response.status

    xhr_post "/custom", token: form_token, values: { agent: bo.id, title: "Kickoff with Bo" }
    assert last_response.ok?, html
    assert_equal bo.id, Client.last.agent_id
    assert Request.exists?(title: "Kickoff with Bo", client_id: Client.last.id)
  end
end

# Results print into the page and become "the open list", so the next thing
# typed can narrow what is already on screen.
class OpenListTest < JourneyTest
  def setup
    super
    sign_up
    post_form "/actions/create_client", name: "Harbor"
    cid = Client.find_by!(name: "Harbor").id
    post_form "/actions/create_request", title: "Urgent open bug", client_id: cid, priority: "urgent", status: "triage"
    post_form "/actions/create_request", title: "Urgent finished thing", client_id: cid, priority: "urgent", status: "done"
    post_form "/actions/create_request", title: "Normal open thing", client_id: cid, priority: "normal", status: "triage"
  end

  def test_results_go_to_the_document_and_quick_answers_stay_in_the_bar
    xhr_post "/omni", q: "urgent requests"
    assert_equal "document", last_response.headers["X-Omni-Target"]
    assert_includes_text "<results-view"
    refute_includes_text "<omni-answer"
    assert_includes_text "2 requests"

    xhr_post "/omni", q: "add team member Ana Lima"
    assert_nil last_response.headers["X-Omni-Target"]
    assert_includes_text "<omni-answer"
    refute_includes_text "<results-view"
  end

  def test_the_next_query_narrows_the_list_already_on_screen
    xhr_post "/omni", q: "urgent requests"
    assert_includes_text "Urgent finished thing"

    xhr_post "/omni", q: "only the open ones"
    assert_includes_text "Urgent open bug"
    refute_includes_text "Urgent finished thing", "the refinement keeps the urgent filter and adds open"
    refute_includes_text "Normal open thing"
    assert_includes_text "urgent · open"
  end

  def test_a_list_page_is_an_open_list_too
    get "/requests?status=triage"
    assert last_response.ok?
    xhr_post "/omni", q: "only urgent"
    assert_includes_text "Urgent open bug"
    refute_includes_text "Normal open thing", "status=triage from the page is kept"
    refute_includes_text "Urgent finished thing"
  end

  # Without the open list there is nothing to narrow, so it is not a command.
  def test_a_refinement_with_nothing_on_screen_falls_through
    assert_nil Binders::Commands.interpret(Membership.first!, "only urgent")
  end
end
