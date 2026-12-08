# frozen_string_literal: true

require_relative "test_helper"

class AdminJourneyTest < JourneyTest
  def test_admin_sets_up_the_business_and_works_a_client
    sign_up
    assert_includes_text "How can we help?"
    assert_includes_text "Notifications"
    %w[Clients Requests Team].each { assert_includes_text %(<span class="tile-label">#{_1}</span>) }

    # The omnibar turns "create agent …" into a prefilled form, rendered in place.
    xhr_post "/omni", q: "create agent Ana Lima"
    assert_includes_text 'action="/actions/create_agent"'
    assert_includes_text 'value="Ana Lima"'
    xhr_post "/actions/create_agent", name: "Ana Lima", roles: "Strategy, Design", status: "active", email: "ana@example.com"
    assert_includes_text "Added Ana Lima to the team"
    ana = Agent.find_by!(name: "Ana Lima")
    assert_equal %w[strategy design], ana.role_list

    # A client, assigned to Ana, with a Markdown description that embeds an upload.
    post_form "/uploads", file: Rack::Test::UploadedFile.new(StringIO.new("GIF89a"), "image/gif", original_filename: "logo.gif")
    image = JSON.parse(html)
    assert_equal true, image["image"]
    post_form "/actions/create_client", name: "Harbor Coffee Co.", agent_id: ana.id, status: "lead",
                                         description: "Roaster **refresh**\n\n#{image["markdown"]}"
    follow_redirect!
    client = Client.find_by!(name: "Harbor Coffee Co.")
    assert_includes_text "<strong>refresh</strong>"
    assert_includes_text %(<img src="/files/#{image["id"]}")
    assert_equal 5, client.onboarding_steps.count, "default onboarding steps are created"

    # Move it down the pipeline; each move is recorded as history.
    %w[qualified proposal onboarding].each { |s| post_form "/actions/update_client", id: client.id, status: s }
    get "/clients/#{client.id}"
    assert_includes_text "Pipeline history"
    assert_equal %w[qualified proposal onboarding], client.pipeline_history.where(kind: "status").map(&:to_value)
    step = client.onboarding_steps.first
    post_form "/steps/#{step.id}/toggle"
    assert step.reload.done

    # Requests get a slug, tags, tasks; the client's agent is assigned by default.
    post_form "/actions/create_request", title: "Seasonal packaging", client_id: client.id, priority: "urgent", tags: "Print, Brand"
    follow_redirect!
    request = Request.find_by!(slug: "seasonal-packaging")
    assert_equal ana.id, request.agent_id
    assert_equal "print, brand", request.tags
    post_form "/requests/seasonal-packaging/tasks", title: "First draft"
    follow_redirect!
    assert_includes_text "First draft"

    # Full-text search across entities, as-you-type.
    xhr_get "/search", q: "harb"
    assert_includes_text "Harbor Coffee Co."
    xhr_get "/search", q: "packag"
    assert_includes_text "Seasonal packaging"

    # Plain-language listing, no AI needed.
    xhr_post "/omni", q: "urgent requests"
    assert_includes_text "Seasonal packaging"
    xhr_post "/omni", q: "last 10 clients"
    assert_includes_text "Harbor Coffee Co."

    # Filtered export, then an import that updates one row and creates another.
    post_form "/actions/create_client", name: "Atlas Outdoor", status: "lead", email: "rosa@atlas.test"
    get "/clients.csv", status: "onboarding"
    csv = CSV.parse(html, headers: true)
    assert_equal ["Harbor Coffee Co."], csv.map { _1["name"] }
    assert_equal "Ana Lima", csv.first["agent"]

    upload = "name,email,status,agent\nAtlas Outdoor,rosa@atlas.test,qualified,Ana Lima\nJuniper Clinics,lee@juniper.test,proposal,\n"
    post_form "/clients/import", file: Rack::Test::UploadedFile.new(StringIO.new(upload), "text/csv", original_filename: "clients.csv")
    follow_redirect!
    assert_includes_text "1 created, 1 updated"
    assert_equal "qualified", Client.find_by!(name: "Atlas Outdoor").status
    assert_equal ana.id, Client.find_by!(name: "Atlas Outdoor").agent_id
    assert Client.exists?(name: "Juniper Clinics")
  end

  def test_csv_dropped_on_the_omnibar_offers_an_import
    sign_up
    post_form "/uploads", file: Rack::Test::UploadedFile.new(StringIO.new("name,roles,bio\nBo Chen,Designer,Hi\n"), "text/csv", original_filename: "team.csv")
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
    assert_includes_text "&lt;script&gt;"
    refute_includes_text "javascript:alert"
    assert_includes_text %(<a href="https://example.com")
  end
end

class TeamRenameTest < JourneyTest
  def test_team_replaces_agents_in_the_ui
    sign_up
    post_form "/actions/create_agent", name: "Ana Lima"
    ana = Agent.find_by!(name: "Ana Lima")
    get "/agents/#{ana.id}"
    assert_equal 301, last_response.status
    assert_equal "http://example.org/team/#{ana.id}", last_response.location
    get "/team"
    assert_includes_text "New team member"
    xhr_post "/omni", q: "add team member Bo Chen"
    assert_includes_text 'action="/actions/create_agent"'
    assert_includes_text 'value="Bo Chen"'
  end
end

class AgentJourneyTest < JourneyTest
  def test_agents_see_only_their_book
    sign_up
    post_form "/actions/create_agent", name: "Ana Lima", email: "ana@example.com"
    post_form "/actions/create_agent", name: "Bo Chen", email: "bo@example.com"
    ana, bo = Agent.find_by!(name: "Ana Lima"), Agent.find_by!(name: "Bo Chen")
    post_form "/actions/create_client", name: "Ana's Client", agent_id: ana.id
    post_form "/actions/create_client", name: "Bo's Client", agent_id: bo.id
    bos_client = Client.find_by!(name: "Bo's Client")
    post_form "/team/#{bo.id}/documents", files: [Rack::Test::UploadedFile.new(StringIO.new("salary"), "text/plain", original_filename: "contract.txt")]
    contract = bo.documents.first

    password = invite("/team/#{ana.id}", "ana@example.com")
    sign_in "ana@example.com", password

    get "/"
    assert_includes_text "your book"
    get "/clients"
    assert_includes_text "Ana&#39;s Client"
    refute_includes_text "Bo&#39;s Client"
    get "/clients/#{bos_client.id}"
    assert_equal 404, last_response.status
    xhr_get "/search", q: "client"
    refute_includes_text "Bo&#39;s"
    get "/clients.csv"
    refute_includes_text "Bo's Client"

    # Private agent documents stay private; admin-only actions are refused.
    get "/files/#{contract.id}"
    assert_equal 404, last_response.status
    post_form "/actions/create_agent", name: "Sneaky"
    assert_equal 403, last_response.status
    refute Agent.exists?(name: "Sneaky")

    # Agents can create clients, which land in their own book…
    post_form "/actions/create_client", name: "New Lead"
    assert_equal ana.id, Client.find_by!(name: "New Lead").agent_id
    # …but can't point records at agents outside their team.
    post_form "/actions/create_client", name: "Misfiled", agent_id: bo.id
    assert_equal 403, last_response.status
    refute Client.exists?(name: "Misfiled")
  end
end

class ClientJourneyTest < JourneyTest
  def test_client_portal_requests_and_filtered_messaging
    sign_up
    post_form "/actions/create_agent", name: "Ana Lima", email: "ana@example.com"
    ana = Agent.find_by!(name: "Ana Lima")
    ana_password = invite("/team/#{ana.id}", "ana@example.com")
    post_form "/actions/create_client", name: "Harbor Coffee Co.", agent_id: ana.id, contact: "Priya Shah", email: "priya@harbor.test"
    client = Client.find_by!(name: "Harbor Coffee Co.")

    # The communications filter holds a message that leaks a card number…
    post_form "/clients/#{client.id}/messages", body: "Your card 4242 4242 4242 4242 is on file"
    follow_redirect!
    assert_includes_text "Held for review"
    assert_equal "held", client.messages.last.status
    # …and sends ordinary ones.
    post_form "/clients/#{client.id}/messages", body: "Welcome aboard, Priya!"
    assert_equal "sent", client.messages.last.status

    password = invite("/clients/#{client.id}", "priya@harbor.test")
    sign_in "priya@harbor.test", password

    get "/"
    ["Your profile", "Requests", "My team"].each { assert_includes_text %(<span class="tile-label">#{_1}</span>) }
    get "/portal/team"
    assert_includes_text "Ana Lima"
    assert_includes_text "Welcome aboard"
    refute_includes_text "4242", "held messages never reach the client"
    get "/portal/profile"
    assert_includes_text "Onboarding"

    # Clients open requests for themselves only; agent comes from their account.
    other = Client.create!(org_id: client.org_id, name: "Someone Else")
    post_form "/actions/create_request", title: "Filed elsewhere", client_id: other.id
    assert_equal 403, last_response.status, "clients can't file requests for other clients"
    post_form "/actions/create_request", title: "Need new menu boards", description: "For **spring**", agent_id: nil
    request = Request.find_by!(title: "Need new menu boards")
    assert_equal client.id, request.client_id
    assert_equal ana.id, request.agent_id

    post_form "/portal/messages", body: "This is urgent, the site is down"
    post_form "/portal/profile", phone: "+1 555 0199", status: "churned"
    assert_equal "+1 555 0199", client.reload.phone
    assert_equal "lead", client.status, "clients can't change their own pipeline status"

    get "/clients"
    assert_equal 403, last_response.status
    get "/requests"
    assert_includes_text "Need new menu boards"
    refute_includes_text "Filed elsewhere"
    get "/requests/#{request.slug}"
    assert last_response.ok?

    # The agent hears about it.
    sign_in "ana@example.com", ana_password
    get "/"
    assert_includes_text "Urgent message from Harbor Coffee Co."
    assert_includes_text "New request: Need new menu boards"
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
    follow_redirect!
    assert_includes_text "Side Project LLC"
    post_form "/actions/create_client", name: "Side Client"
    first_org = Org.find_by!(name: "Northwind Studio")
    post_form "/orgs/#{first_org.id}/switch"
    get "/clients"
    assert_includes_text %(<small class="count">0</small>), "records never cross organizations"

    side = Org.find_by!(name: "Side Project LLC")
    post_form "/orgs/#{side.id}/leave"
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
        fields: [{ name: "agent", label: "New agent", type: "ref", to: "Agent", value: bo.id.to_s, required: true },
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
    refute_includes_text "delete_everything", "unknown actions are dropped from the plan"
    assert_equal 2, fake.calls.size
    assert_equal "tool_result", fake.calls.last[:messages].last[:content].first[:type]

    form_token = html[/name="token" value="([^"]+)"/, 1]
    xhr_post "/custom", token: form_token.sub(/.\z/) { _1 == "a" ? "b" : "a" }, values: { agent: bo.id }
    assert_equal 403, last_response.status, "tampered plans are rejected"

    xhr_post "/custom", token: form_token, values: { agent: bo.id, title: "Kickoff with Bo" }
    assert last_response.ok?, html
    assert_equal bo.id, Client.last.agent_id
    assert Request.exists?(title: "Kickoff with Bo", client_id: Client.last.id)
  end
end
