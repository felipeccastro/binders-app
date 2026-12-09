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
  Block = Struct.new(:type, :id, :name, :input, keyword_init: true) do
    def to_h = { type: type.to_s, id:, name:, input: }
  end
  Response = Struct.new(:stop_reason, :content)

  class FakeClient
    attr_reader :calls
    def initialize(responses) = (@responses = responses; @calls = [])
    def beta = self
    def messages = self
    def create(**params) = (@calls << params; @responses.shift)
  end

  def teardown = Binders::AI.client = nil

  def test_generated_custom_form_runs_signed_steps
    sign_up
    post_form "/actions/create_agent", name: "Ana Lima"
    post_form "/actions/create_agent", name: "Bo Chen"
    ana, bo = Agent.find_by!(name: "Ana Lima"), Agent.find_by!(name: "Bo Chen")
    post_form "/actions/create_client", name: "Harbor", agent_id: ana.id

    search = Block.new(type: :tool_use, id: "t1", name: "search_records", input: { query: "harbor" })
    render = Block.new(type: :tool_use, id: "t2", name: "render", input: { blocks: [
      { type: "text", markdown: "Hand **Harbor** to Bo and open a kickoff request." },
      { type: "custom_form", title: "Hand over Harbor",
        fields: [{ name: "agent", label: "New owner", type: "ref", to: "Agent", value: bo.id.to_s, required: true },
                 { name: "title", label: "Kickoff title", type: "string", value: "Kickoff with Bo" }],
        steps: [{ action: "update_client", params: { id: Client.last.id.to_s, agent_id: "{{agent}}" } },
                { action: "create_request", params: { title: "{{title}}", client_id: Client.last.id.to_s } },
                { action: "delete_everything", params: {} }] }
    ] })
    fake = FakeClient.new([Response.new(:tool_use, [search]), Response.new(:tool_use, [render])])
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
