# frozen_string_literal: true

require_relative "test_helper"

class AdminJourneyTest < JourneyTest
  def test_admin_sets_up_a_workspace_and_works_a_record
    sign_up
    assert_includes_text "How can we help?"
    # A new workspace arrives with the example binders, not an empty page.
    %w[Clients Support Engineering].each { assert_includes_text %(<span class="tile-label">#{_1}</span>) }

    # The omnibar turns "new binder …" into a prefilled form, rendered in place.
    xhr_post "/omni", q: "new binder Suppliers"
    assert_includes_text 'action="/actions/create_binder"'
    assert_includes_text 'value="Suppliers"'
    xhr_post "/actions/create_binder", name: "Suppliers", kind: "people"
    assert_includes_text "Created the Suppliers binder"
    suppliers = binder("suppliers")
    assert_empty suppliers.status_list, "a new binder is a plain collection until you add statuses"

    # A record, with a Markdown body that embeds an upload.
    support = binder("support")
    post_form "/uploads", file: Rack::Test::UploadedFile.new(StringIO.new("GIF89a"), "image/gif", original_filename: "shot.gif")
    image = JSON.parse(html)
    post_form "/actions/create_record", binder_id: support.id, title: "Checkout fails on Safari",
                                        priority: "urgent", tags: ["", "bug"],
                                        body: "Checkout **fails**\n\n#{image["markdown"]}"
    follow_redirect!
    bug = record("Checkout fails on Safari")
    assert_equal "triage", bug.status, "the first status in the binder's workflow"
    assert_equal "bug", bug.tags
    assert_includes_text "<strong>fails</strong>"
    assert_includes_text %(<img src="/files/#{image["id"]}")

    # Tags come from the binder's own vocabulary.
    post_form "/actions/create_record", binder_id: support.id, title: "Freeform", tags: "marketing"
    assert_equal 403, last_response.status
    assert_includes_text "can only be question, bug or feature"

    # Status moves are recorded as history.
    %w[in_progress blocked resolved].each { |s| post_form "/actions/update_record", id: bug.id, status: s }
    assert_equal %w[in_progress blocked resolved], bug.events.where(kind: "status").reorder(:id).map(&:to_value)
    refute bug.reload.open?, "resolved counts as finished in any binder"

    # Breaking it into steps.
    post_form "#{bug.link}/checklist", title: "Reproduce in Safari"
    follow_redirect!
    assert_includes_text "Reproduce in Safari"
    item = bug.checklist_items.first!
    post_form "/checklist/#{item.id}/toggle"
    assert item.reload.done
    assert_equal 100, bug.reload.checklist_progress

    # Relationships: a record's address pasted into a description is the
    # relation, and it reads as that record's name.
    post_form "/actions/create_record", binder_id: binder("clients").id, title: "Harbor Coffee Co.", status: "active"
    harbor = record("Harbor Coffee Co.")
    post_form "#{bug.link}/text", body: "Raised by #{harbor.link} after Tuesday's release."
    follow_redirect!
    assert_includes_text %(class="record-link" rel="noopener nofollow">Harbor Coffee Co.)
    assert_equal [harbor.id], bug.reload.linked_records.ids
    assert_equal [bug.id], harbor.reload.linked_records.ids, "a link reads the same from either end"

    # Taking the address back out takes the relation with it.
    post_form "#{bug.link}/text", body: "Raised after Tuesday's release."
    assert_empty bug.reload.linked_records.ids

    xhr_get "/search", q: "safa"
    assert_includes_text "Checkout fails on Safari"
    xhr_post "/omni", q: "urgent support"
    assert_includes_text "Checkout fails on Safari"

    # Filtered export, then an import that updates one row and creates another.
    get "/b/clients.csv", status: "active"
    csv = CSV.parse(html, headers: true)
    assert_equal ["Harbor Coffee Co."], csv.map { _1["title"] }

    upload = "title,status,tags,assignee\nHarbor Coffee Co.,paused,customer,Morgan Reyes\nAtlas Outdoor,lead,prospect,\n"
    post_form "/b/clients/import", file: Rack::Test::UploadedFile.new(StringIO.new(upload), "text/csv", original_filename: "clients.csv")
    follow_redirect! while last_response.redirect?
    assert_includes_text "1 created, 1 updated"
    assert_equal "paused", harbor.reload.status
    assert_equal "Morgan Reyes", harbor.assignee.name
    assert_equal "lead", record("Atlas Outdoor").status
    assert_equal "clients.csv", record("Atlas Outdoor").source, "an imported record remembers the file"
  end

  def test_a_binder_without_a_workflow_is_a_plain_collection
    sign_up
    post_form "/actions/create_binder", name: "Documentation", kind: "docs", tag_options: "guide, procedure, troubleshooting"
    docs = binder("documentation")
    refute docs.workflow?
    assert_equal %w[list table calendar gallery document], docs.views, "no workflow, no board to draw"

    post_form "/actions/create_record", binder_id: docs.id, title: "Changing your hours", status: "in_progress", tags: "guide"
    follow_redirect!
    guide = record("Changing your hours")
    assert_nil guide.status, "a status is meaningless without a workflow, so it is dropped"

    visit docs.link
    refute_includes_text "<kanban-board"
    assert_includes_text "<record-list"

    # Adding statuses later turns the same binder into a board.
    post_form "/actions/update_binder", id: docs.id, statuses: "draft, review, published", view: "board"
    visit docs.link
    assert_includes_text "<kanban-board"
    assert_includes_text %(data-status="draft")
    post_form "/actions/update_record", id: guide.id, status: "review"
    assert_equal "review", guide.reload.status
    post_form "/actions/update_record", id: guide.id, status: "nonsense"
    assert_equal 403, last_response.status
    assert_includes_text "must be one of draft, review, published"
  end

  # There is nothing to switch on: every record can be assigned, scheduled,
  # discussed, broken into steps and have files dropped on it. What a record
  # hasn't got takes up no room on the page, which is a different thing from
  # the binder refusing it.
  def test_every_record_can_do_everything
    sign_up
    post_form "/actions/create_binder", name: "Documentation", kind: "docs"
    docs = binder("documentation")
    post_form "/actions/create_record", binder_id: docs.id, title: "How we onboard"
    follow_redirect!
    doc = record("How we onboard")

    post_form "/actions/assign_record", record_id: doc.id, assignee_id: User.first.id
    follow_redirect! while last_response.redirect?
    assert_equal User.first.id, doc.reload.assignee_id, "a docs binder assigns like any other"

    post_form "/actions/update_record", id: doc.id, due_on: "2027-01-15"
    assert_equal Date.new(2027, 1, 15), doc.reload.due_on, "and schedules like any other"

    post_form "/actions/add_checklist_item", record_id: doc.id, title: "Ask the team"
    assert_equal ["Ask the team"], doc.reload.checklist_items.map(&:title)

    post_form "/actions/add_comment", record_id: doc.id, body: "Reads well."
    assert_equal ["Reads well."], doc.reload.comments.map(&:body)
  end

  # A checklist is not on a record until somebody asks for one: the tick in the
  # rail links to it, and the section is `:target`-ed into existence.
  def test_a_checklist_arrives_when_it_is_asked_for
    sign_up
    post_form "/actions/create_record", binder_id: binder("support").id, title: "A ticket"
    follow_redirect!
    assert_includes_text %(href="#checklist"), "the rail offers one"
    assert_includes_text %(id="checklist" class="sheet when-asked"), "but it isn't on the page until it is asked for"

    ticket = record("A ticket")
    post_form "#{ticket.link}/checklist", title: "Reproduce it"
    follow_redirect!
    assert_includes_text "Reproduce it"
    refute_includes_text %(id="checklist" class="sheet when-asked"), "once there are steps it is simply there"
  end

  # A record is sometimes a heading over other records. The stack in the rail
  # puts the list on the page, the plus on it makes a record that is already
  # nested under this one, and a list too long to read keeps the rest back.
  def test_a_list_of_records_arrives_when_it_is_asked_for
    sign_up
    clients = binder("clients")
    post_form "/actions/create_record", binder_id: clients.id, title: "Harbor Group"
    follow_redirect!
    assert_includes_text %(href="#list"), "the rail offers one"
    assert_includes_text %(title="Insert a List")

    group = record("Harbor Group")

    # The plus opens the dialog a new record anywhere else opens — what goes on
    # the list is a record in its own right, not another of whatever the parent
    # is — with the parent carried in the link and nothing about it to fill in.
    xhr_get "#{clients.link}/new", parent_id: group.id
    assert_includes_text %(<input type="hidden" name="parent_id" value="#{group.id}">)
    assert_includes_text "Add to Harbor Group", "which says where it is going"
    assert_includes_text %(placeholder="Name this employee"), "in the binder's word for what a list holds"
    refute_includes_text %(placeholder="Name this client"), "not another of what the binder lists"

    post_form "/actions/create_record", binder_id: clients.id, parent_id: group.id, title: "Harbor Coffee Co."
    follow_redirect!
    cafe = record("Harbor Coffee Co.")
    assert_equal group.id, cafe.parent_id, "nested on the way in"
    assert_equal ["Added “Harbor Coffee Co.” to the list"], group.events.where(kind: "note").map(&:note)

    get group.link
    assert_includes_text %(href="#{cafe.link}"), "it reads on the record it hangs off"
    assert_includes_text %(title="1 employee on this list")

    get cafe.link
    assert_equal "#{group.link}/r/harbor-coffee-co", cafe.link, "its address says what it hangs off"
    assert_includes_text %(<a class="crumb" href="#{group.link}">Harbor Group</a>),
                         "and the way back out is the record it is on, not the binder"

    # The address it had before it was nested still finds it, and hands back the
    # one it lives at now.
    get "/b/clients/r/harbor-coffee-co"
    assert_equal 302, last_response.status
    assert_equal cafe.link, last_response.headers["location"].sub(%r{\Ahttps?://[^/]+}, "")

    # An ordinary new record is asked nothing about parents.
    xhr_get "#{clients.link}/new"
    refute_includes_text "parent_id"

    # A binder's pages show the records that hang off nothing, and so does an
    # export of them — the one that carries the lists as well is asked for.
    visit clients.link
    assert_includes_text "Harbor Group"
    refute_includes_text "Harbor Coffee Co.", "a nested record reads on its own record, not in the binder"
    get "/b/clients.csv"
    refute_includes_text "Harbor Coffee Co.", "an export of the page is the page"
    get "/b/clients.csv?lists=1"
    assert_includes_text "Harbor Coffee Co.", "and the other one carries what is on the lists"
    assert_match(/Harbor Group.*\n.*Harbor Coffee Co\./, html, "parents above the records on their lists")
    assert_match(/,harbor-group\n/, html, "which each name by slug")

    # Ten of them read on the page; the rest are a link away.
    10.times { |i| ::Record.create!(org_id: group.org_id, binder_id: clients.id, parent_id: group.id, title: "Harbor #{i}") }
    assert_equal [1, 12], [clients.listed_records.size, clients.records.size],
                 "a binder lists its top level and holds the lot, so the count on the way in matches the page"

    get group.link
    assert_equal 10, html.scan(/class="record-row/).size
    assert_includes_text "Show all 11 employees"

    get "#{group.link}?list=all"
    assert_equal 11, html.scan(/class="record-row/).size
    assert_includes_text "Show the first ten"

    # A list is part of the record it is on, and goes with it.
    get group.link
    assert_includes_text "Its list of 11 employees goes with it."
    post_form "#{group.link}/delete"
    assert_nil ::Record.find_by(id: cafe.id), "the list goes with the record it was on"
    assert_equal 0, ::Record.where(parent_id: group.id).count
  end

  # What goes on a record's list is a different kind of thing from what the
  # binder lists — a company's list holds its people — so a list has its own
  # words, set up once on the binder.
  def test_records_on_a_list_speak_the_binders_list_vocabulary
    sign_up
    post_form "/actions/create_binder", name: "Companies", kind: "people"
    companies = binder("companies")
    post_form "/actions/update_binder", id: companies.id, tag_options: "prospect, customer", statuses: "lead, active",
                                        child_unit: "Employee", child_tag_options: "sales, engineering",
                                        child_statuses: "probation, permanent"
    assert_equal %w[probation permanent], companies.reload.child_status_list

    post_form "/actions/create_record", binder_id: companies.id, title: "Demo Bakery"
    bakery = record("Demo Bakery")
    assert_equal "lead", bakery.status, "the binder's own workflow"

    # A record on its list starts in the list's workflow and takes the list's tags.
    post_form "/actions/create_record", binder_id: companies.id, parent_id: bakery.id,
                                        title: "John Snow", tags: ["", "engineering"]
    john = record("John Snow")
    assert_equal "probation", john.status, "the list's workflow, not the binder's"
    assert_equal "engineering", john.tags

    # The binder's own words are not the list's.
    post_form "/actions/update_record", id: john.id, tags: ["", "prospect"]
    assert_equal 403, last_response.status
    assert_includes_text "can only be sales and engineering"

    # And the dialog asks in the list's words.
    xhr_get "#{companies.link}/new", parent_id: bakery.id
    assert_includes_text %(placeholder="Name this employee")
    assert_includes_text %(<option value="probation")
    refute_includes_text %(<option value="lead")

    # A CSV that names a parent by slug reads back as the list it came from.
    post_form "/b/companies/import",
              file: Rack::Test::UploadedFile.new(StringIO.new("title,parent\nMona Patel,demo-bakery\n"),
                                                 "text/csv", original_filename: "staff.csv")
    mona = record("Mona Patel")
    assert_equal [bakery.id, "probation"], [mona.parent_id, mona.status], "on the list, in the list's workflow"

    # The command bar finds it wherever it is, and says where that is.
    xhr_get "/search", q: "John Snow"
    assert_includes_text "employee of Demo Bakery"

    # A whole list can be moved onto another record.
    post_form "/actions/create_record", binder_id: companies.id, title: "Rival Bakery"
    rival = record("Rival Bakery")
    post_form "/actions/bulk_update", ids: john.id.to_s, to_parent_id: rival.id
    assert_equal rival.id, john.reload.parent_id
    assert_equal %w[probation engineering], [john.status, john.tags], "the same words on the other side of the move"

    # A record moved onto a list leaves behind the words a list doesn't speak.
    post_form "/actions/bulk_update", ids: bakery.id.to_s, to_parent_id: rival.id
    assert_equal "probation", bakery.reload.status, "a company's stages aren't an employee's"

    # And a record can't be put on a list it is already over.
    post_form "/actions/bulk_update", ids: rival.id.to_s, to_parent_id: bakery.id
    assert_equal 403, last_response.status
    assert_includes_text "already on"
    assert_nil rival.reload.parent_id
  end

  # The kind a binder is drawn in is dealt out, and a caller that knows says so.
  # "General" is also the column's default, which used to make a binder that
  # asked for it look like one that hadn't asked at all.
  def test_a_binder_is_drawn_in_the_colour_it_asked_for
    sign_up
    assert_equal %w[people work general], ::Binder.order(:position).pluck(:kind),
                 "no two example binders are drawn the same"

    post_form "/actions/create_binder", name: "Suppliers", kind: "general"
    assert_equal "general", binder("suppliers").kind, "a kind that was asked for stands"

    post_form "/actions/create_binder", name: "Shipments"
    assert_includes ::Binder::KINDS, binder("shipments").kind, "and one nobody asked for takes the next along"
  end

  # A preview is built in memory and reads nothing. Its records carry an id so
  # the markup and the links are stable — which is also enough for Active Record
  # to go looking for record 1's checklist and record 1's list, in a workspace
  # that has a record 1 of its own.
  def test_a_preview_reads_nothing_from_the_database
    sign_up
    clients = binder("clients")
    # A real record with the same id as the first record of each preview, which
    # is the collision the preview has to not notice.
    clash = Binders::Templates.preview(Binders::Templates["crm"]).last.first.id
    real = ::Record.create!(id: clash, org_id: clients.org_id, binder_id: clients.id, title: "A real client")
    ::Record.create!(org_id: clients.org_id, binder_id: clients.id, parent_id: real.id, title: "A real employee")
    real.checklist_items.create!(title: "A real step")

    get "/t/crm/r/harbor-coffee-co"
    assert_includes_text "Priya Shah", "the list on the preview's own record"
    refute_includes_text "A real employee", "and nothing out of the database"

    get "/t/product/r/checkout-fails-on-safari-17"
    assert_includes_text "Reproduce in Safari 17"
    refute_includes_text "A real step"
  end

  # A generated form can carry one verb over a whole set rather than a verb per
  # record, which is what "invite every client at onboarding" has to mean when
  # there are ninety of them. The set is read when the button is pressed, not
  # when the form was made.
  def test_a_generated_form_runs_one_verb_over_a_whole_set
    sign_up
    clients = binder("clients")
    3.times do |i|
      post_form "/actions/create_record", binder_id: clients.id, title: "Pending #{i}",
                                          status: "onboarding", email: "pending#{i}@example.test"
    end
    post_form "/actions/create_record", binder_id: clients.id, title: "Already signed up",
                                        status: "active", email: "signed@example.test"

    me = membership("morgan@example.com")
    form = Binders::AI.custom_form(me, {
      "title" => "Invite everyone at onboarding",
      "steps" => [{ "action" => "invite_guest", "each" => { "binder" => "clients", "status" => "onboarding" },
                    "params" => { "record_id" => "{{record_id}}", "email" => "{{record_email}}" } }]
    })
    assert_equal 1, form[:steps].size, "one step, not one per record"
    assert_equal 3, form[:steps].first["count"], "counted for the person to read before pressing"

    # A record leaves the set between the form being made and the button being
    # pressed, so the button acts on three, not on the four that were there.
    post_form "/actions/create_record", binder_id: clients.id, title: "Pending late",
                                        status: "onboarding", email: "late@example.test"
    post_form "/custom", token: form[:token]
    follow_redirect! while last_response.redirect?

    invited = Membership.where(role: "guest").includes(:user).map { _1.user.email }.sort
    assert_equal %w[late@example.test pending0@example.test pending1@example.test pending2@example.test], invited,
                 "every record in the set when the button was pressed, and only those"
    refute_includes invited, "signed@example.test", "a record the filters never named"
    assert_equal 4, mails_to("late@example.test").size + mails_to("pending0@example.test").size +
                    mails_to("pending1@example.test").size + mails_to("pending2@example.test").size
  end

  # Dark is the default; a browser set to light gets light; and a person who
  # asked for one outright gets it whatever their browser says.
  def test_a_person_can_choose_the_light_or_the_dark
    sign_up
    get "/settings"
    assert_includes_text %(action="/profile/theme"), "the choice is on the account tab"
    assert_includes_text %(value="system" data-autosubmit checked), "and starts at whatever the device says"
    refute_includes_text "data-theme=", "which is no attribute at all — the browser decides"
    assert_includes_text %(<meta name="color-scheme" content="dark light">)

    post_form "/profile/theme", theme: "light"
    follow_redirect! while last_response.redirect?
    assert_includes_text %(data-theme="light"), "asked for outright, stamped by the server"
    assert_includes_text %(<meta name="color-scheme" content="light">), "so the browser's own chrome agrees"

    post_form "/profile/theme", theme: "dark"
    follow_redirect! while last_response.redirect?
    assert_includes_text %(data-theme="dark"), "which is also how a dark choice beats a light browser"

    post_form "/profile/theme", theme: "aurora"
    assert_equal 422, last_response.status, "and nothing else is a theme"
    assert_equal "dark", User.find_by!(email: "morgan@example.com").theme, "so the choice is untouched"
  end

  # The light palette is written twice, because CSS can't say "this palette,
  # under either of these two conditions". The two lists have to stay the same
  # list, so this is what says they do.
  def test_the_two_light_palettes_are_the_same_palette
    css = File.read(File.expand_path("../public/lib.css", __dir__))
    tokens = lambda do |opener|
      from = css.index("#{opener} {") or flunk("#{opener} isn't in lib.css")
      body = css[from..]
      stop = [body.index("\n}"), body.index("\n  }")].compact.min
      body[0, stop].scan(/(--[\w-]+):\s*([^;]+);/).to_h
    end
    by_browser = tokens.call(':root:not([data-theme="dark"])')
    by_choice = tokens.call(':root[data-theme="light"]')
    assert_operator by_browser.size, :>, 20, "a palette, not a couple of leftovers"
    assert_equal by_browser, by_choice, "the two light palettes have drifted apart"
  end

  # What it costs, and where the source is. The licence is the product's other
  # half, so the page that sells it has to carry both.
  def test_the_landing_page_prices_it_and_points_at_the_source
    get "/"
    assert_includes_text %(id="pricing")
    assert_includes_text "Up to 1,000 records"
    assert_includes_text "<span>$10</span><small>per person, per month</small>"
    assert_includes_text "<span>$600</span><small>per year, per organization</small>"
    assert_includes_text %(class="lp-gh" href="https://github.com), "the source, beside the plan that runs it"
    assert_includes_text "LICENSE.md", "and the terms, from the page that charges for them"
    assert_includes_text "Read the licence"
  end

  # The MCP server: somebody else's tools, acting as them. A key is the whole of
  # the authorisation, and it carries exactly one membership's reach.
  def test_a_key_works_the_binders_through_mcp
    sign_up
    support = binder("support")
    post_form "/actions/create_record", binder_id: support.id, title: "Checkout fails", tags: ["", "bug"], priority: "urgent"
    bug = record("Checkout fails")

    get "/settings"
    assert_includes_text "A key lets your own tools"
    post_form "/profile/keys", name: "Claude Code on my laptop"
    follow_redirect! while last_response.redirect?
    key = html[/bnd_[A-Za-z0-9]{32}/] or flunk("the page never showed a key")
    assert_includes_text "only time it is shown"

    get "/settings"
    refute_includes_text key, "and it is never shown again"

    # Nothing without one.
    post "/mcp", { jsonrpc: "2.0", id: 1, method: "tools/list" }.to_json, "CONTENT_TYPE" => "application/json"
    assert_equal 401, last_response.status

    rpc = lambda do |method, params = {}, bearer: key|
      post "/mcp", { jsonrpc: "2.0", id: 7, method:, params: }.to_json,
           "CONTENT_TYPE" => "application/json", "HTTP_AUTHORIZATION" => "Bearer #{bearer}"
      JSON.parse(html)
    end
    tool = ->(name, args = {}) { JSON.parse(rpc.call("tools/call", { "name" => name, "arguments" => args }).dig("result", "content", 0, "text")) }

    hello = rpc.call("initialize")
    assert_equal "2025-06-18", hello.dig("result", "protocolVersion")
    assert_equal "binders", hello.dig("result", "serverInfo", "name")
    assert_includes hello.dig("result", "instructions"), "never invent a status"

    assert_equal %w[search list_binders get_binder list_records get_record chart list_actions describe_action run_action],
                 rpc.call("tools/list").dig("result", "tools").map { _1["name"] }

    # Reading: the same scopes, the same serialisers the assistant answers with.
    assert_includes tool.call("search", "query" => "checkout").map { _1["label"] }, "Checkout fails"
    assert_includes tool.call("list_binders").map { _1["slug"] }, "support"
    assert_equal "triage", tool.call("get_record", "id" => bug.id.to_s)["status"]
    assert_equal 1, tool.call("list_records", "binder" => "support", "priority" => "urgent").size
    assert_equal({ "label" => "bug", "count" => 1, "percent" => 100 },
                 tool.call("chart", "group_by" => "tag", "filters" => { "binder" => "support" })["slices"].first)

    # Writing: the one tool that does, through the verb registry.
    assert_includes tool.call("list_actions").map { _1["name"] }, "update_record"
    assert_equal "resolved", tool.call("describe_action", "action" => "update_record", "binder" => "support")
                                 .dig("schema", "properties", "status", "enum").last
    ran = tool.call("run_action", "action" => "update_record", "params" => { "id" => bug.id.to_s, "status" => "resolved" })
    assert_equal "resolved", bug.reload.status
    assert_equal "Updated Checkout fails", ran["said"]

    # A verb the binder's own vocabulary refuses comes back as a reason, not a crash.
    refused = rpc.call("tools/call", { "name" => "run_action",
                                       "arguments" => { "action" => "update_record",
                                                        "params" => { "id" => bug.id.to_s, "status" => "invented" } } })
    assert refused.dig("result", "isError"), "a refusal is a tool error, so the model can read it and retry"
    assert_includes refused.dig("result", "content", 0, "text"), "must be one of"

    # A revoked key is nobody.
    post_form "/profile/keys/#{membership("morgan@example.com").api_tokens.live.first!.id}/revoke"
    post "/mcp", { jsonrpc: "2.0", id: 1, method: "tools/list" }.to_json,
         "CONTENT_TYPE" => "application/json", "HTTP_AUTHORIZATION" => "Bearer #{key}"
    assert_equal 401, last_response.status
  end

  # A guest's key reaches exactly as far as the guest does, which is the point
  # of hanging the key on a membership rather than on a person.
  def test_a_guests_key_sees_what_the_guest_sees
    sign_up
    post_form "/actions/create_record", binder_id: binder("clients").id, title: "Harbor Coffee Co.", status: "active"
    harbor = record("Harbor Coffee Co.")
    post_form "/actions/create_record", binder_id: binder("clients").id, title: "Someone else"
    token = invite_guest(harbor, "priya@harbor.test")
    accept_invite(token)

    post_form "/profile/keys", name: "Priya's own tools"
    follow_redirect! while last_response.redirect?
    key = html[/bnd_[A-Za-z0-9]{32}/]

    post "/mcp", { jsonrpc: "2.0", id: 1, method: "tools/call",
                   params: { name: "list_records", arguments: {} } }.to_json,
         "CONTENT_TYPE" => "application/json", "HTTP_AUTHORIZATION" => "Bearer #{key}"
    seen = JSON.parse(JSON.parse(html).dig("result", "content", 0, "text")).map { _1["label"] }
    assert_equal ["Harbor Coffee Co."], seen, "their own record, and nothing else in the binder"

    post "/mcp", { jsonrpc: "2.0", id: 2, method: "tools/call",
                   params: { name: "run_action", arguments: { action: "invite_guest", params: { record_id: harbor.id.to_s, email: "x@y.test" } } } }.to_json,
         "CONTENT_TYPE" => "application/json", "HTTP_AUTHORIZATION" => "Bearer #{key}"
    answer = JSON.parse(html)
    assert answer.dig("result", "isError"), "a guest's key can't run an admin's verb"
  end

  # The page boasts about the MCP server, so the boast has to match the server:
  # the same nine tools, named the same way.
  def test_the_landing_page_names_the_tools_the_server_actually_has
    get "/"
    assert_includes_text %(id="mcp")
    assert_includes_text "claude mcp add --transport http binders"
    assert_includes_text "9 tools"
    named = html.scan(%r{<li><code>([a-z_]+)</code>}).flatten

    sign_up # a membership, so the server can be asked what it really has
    assert_equal Binders::MCP.tools(membership("morgan@example.com")).map { _1[:name] }, named,
                 "the page lists the tools the server has, in the order it has them"
  end

  # The tag you want isn't always in the binder yet. The picker on the record is
  # where you find that out, so it is where the word can be added.
  def test_a_tag_the_binder_hasnt_got_is_added_from_the_picker
    sign_up
    support = binder("support")
    post_form "/actions/create_record", binder_id: support.id, title: "Card reader offline"
    rec = record("Card reader offline")

    get rec.link
    assert_includes_text %(action="/actions/add_tag"), "the picker offers the word it hasn't got"
    assert_includes_text %(placeholder="Not here? Add a word…")

    post_form "/actions/add_tag", binder_id: support.id, record_id: rec.id, tag: "Card Reader"
    follow_redirect! while last_response.redirect?
    assert_equal %w[question bug feature card_reader], support.reload.tag_vocabulary, "it joins the binder's words"
    assert_equal ["card_reader"], rec.reload.tag_list, "and lands on the record it was added from"
    assert_includes_text "card_reader", "which the page then draws as a chip"

    # A record on a list speaks the list's vocabulary, so a word for an employee
    # joins the employees' list and not the binder's own.
    clients = binder("clients")
    post_form "/actions/create_record", binder_id: clients.id, title: "Harbor Coffee Co."
    harbor = record("Harbor Coffee Co.")
    post_form "/actions/create_record", binder_id: clients.id, parent_id: harbor.id, title: "Priya Shah"
    priya = record("Priya Shah")
    post_form "/actions/add_tag", binder_id: clients.id, record_id: priya.id, tag: "signatory"
    follow_redirect! while last_response.redirect?
    assert_includes clients.reload.child_tag_vocabulary, "signatory"
    refute_includes clients.tag_vocabulary, "signatory", "a client is not tagged with an employee's word"

    # A word is a word.
    post_form "/actions/add_tag", binder_id: support.id, record_id: rec.id, tag: "!!!"
    assert_equal 422, last_response.status
    assert_includes_text "A tag is a word"

    # And the vocabulary is the admin's to set: a member only picks from it.
    token = invite_member("Ana Lima", "ana@example.com", role: "member")
    accept_invite(token)
    get record("Card reader offline").link
    refute_includes_text %(action="/actions/add_tag"), "a member picks words, they don't write them"
  end

  def test_csv_dropped_on_the_omnibar_offers_an_import
    sign_up
    post_form "/uploads", file: Rack::Test::UploadedFile.new(StringIO.new("title,tags\nBo's Beans,prospect\n"), "text/csv", original_filename: "clients.csv")
    id = JSON.parse(html)["id"]
    xhr_post "/omni", q: "", upload_ids: [id]
    assert_includes_text "Import clients.csv"
    assert_includes_text %(<option value="b/clients" selected)
    xhr_post "/b/clients/import", upload_id: id
    assert_includes_text "1 created"
    assert ::Record.exists?(title: "Bo's Beans")
  end

  def test_markdown_is_sanitized
    sign_up
    post_form "/actions/create_record", binder_id: binder("clients").id, title: "Evil",
                                        body: "<script>alert(1)</script> [x](javascript:alert(1)) [ok](https://example.com)"
    follow_redirect!
    refute_includes_text "<script>alert(1)"
    refute_includes_text "javascript:alert"
    assert_includes_text %(<a href="https://example.com")
  end

  # A record's name and description are typed into the page they are read on,
  # and saved as they are typed. There is no edit mode and no Save.
  def test_the_name_and_description_are_edited_in_place
    sign_up
    post_form "/actions/create_record", binder_id: binder("support").id, title: "Checkout fails"
    rec = record("Checkout fails")

    xhr_post "#{rec.link}/text", body: "The payment token comes back **empty**."
    assert last_response.ok?
    assert_equal "ok", html
    get rec.reload.link
    assert_includes_text "<strong>empty</strong>", "typed formatting is stored as Markdown"
    assert_includes_text %(<live-text class="prose"), "and read back as the editor itself"
    refute_includes_text ">Edit<", "there is no edit button to press"

    xhr_post "#{rec.link}/text", title: "Checkout fails on Safari"
    assert_equal "Checkout fails on Safari", rec.reload.title

    xhr_post "#{rec.link}/text", title: "  "
    assert_equal 422, last_response.status
    assert_includes_text "Title can't be blank"
    assert_equal "Checkout fails on Safari", rec.reload.title, "a rejected edit changes nothing"
  end

  # A record's slug only has to be unique inside its own binder, so its address
  # carries the binder — and the address records used to have still lands.
  def test_a_record_is_addressed_through_its_binder
    sign_up
    post_form "/actions/create_record", binder_id: binder("clients").id, title: "Onboarding"
    post_form "/actions/create_record", binder_id: binder("support").id, title: "Onboarding"
    client, ticket = ::Record.where(title: "Onboarding").order(:id).to_a

    assert_equal "onboarding", client.slug
    assert_equal "onboarding", ticket.slug, "the same name in another binder keeps the same slug"
    assert_equal "/b/clients/r/onboarding", client.link
    assert_equal "/b/support/r/onboarding", ticket.link

    get ticket.link
    assert last_response.ok?
    assert_includes_text %(href="/b/support"), "the binder it belongs to leads the page"

    get "/r/onboarding"
    assert_equal 301, last_response.status, "the address records used to have redirects"
    follow_redirect!
    assert last_response.ok?
  end

  # A form about a record is laid out as the record it will be: the name at the
  # size it will be read at, the description as the thing you type in, and the
  # rest as one row of values. Nobody is asked for a slug.
  def test_writing_a_record_is_laid_out_as_the_record
    sign_up
    xhr_get "/b/support/new"
    assert_includes_text %(class="record-form composing)
    assert_includes_text %(class="compose-title"), "the name is the big field, not a labelled box"
    assert_includes_text %(<live-text class="prose compose-body"), "and the description is typed, not previewed"
    assert_includes_text %(<input type="hidden" name="body"), "which the form carries on submit"
    refute_includes_text "md-editor", "no write/preview tabs"
    refute_includes_text %(name="slug"), "a slug is worked out from the title"
    assert_includes_text %(class="compose-row"), "everything else is one row"
    assert_includes_text "Add to Support", "and the button says what it does"

    post_form "/actions/create_record", binder_id: binder("support").id,
                                        title: "Card reader offline", body: "Since this morning.", priority: "high"
    follow_redirect! while last_response.redirect?
    made = record("Card reader offline")
    assert_equal "card-reader-offline", made.slug, "derived, never asked for"
    assert_equal "Since this morning.", made.body

    # Editing one is the same shape, prefilled.
    xhr_get "#{made.link}/edit"
    assert_includes_text %(class="compose-title")
    assert_includes_text %(value="Card reader offline")
    assert_includes_text "Save changes"
  end

  # A new binder is a name and what it is for. Its tags, its workflow, how it
  # opens and who sees it are settings, and settings have a page of their own.
  def test_a_new_binder_asks_for_a_name_and_what_it_is_for
    sign_up
    xhr_get "/binders/new"
    assert_includes_text %(class="compose-title"), "laid out as the binder it will be"
    assert_includes_text %(<live-text class="prose compose-body")
    %w[kind tag_options statuses view visibility].each do |later|
      refute_includes_text %(name="#{later}"), "#{later} is a setting, asked for once the binder exists"
    end
    refute_includes_text "%>", "no template left showing through"

    xhr_post "/actions/create_binder", name: "Suppliers", description: "Everyone we buy from."
    made = binder("suppliers")
    assert_equal "Everyone we buy from.", made.description
    assert_empty made.status_list, "a new binder is a plain collection"
    assert_equal "list", made.view

    # Its type is only the colour it is drawn in, so it is dealt out rather
    # than asked for — and two binders running don't land on the same one.
    xhr_post "/actions/create_binder", name: "Invoices"
    refute_equal made.kind, binder("invoices").kind

    # Editing it in a dialog is the same shape as writing it, with the settings
    # it has grown as chips in the row.
    xhr_get "#{made.link}/edit"
    assert_includes_text %(class="compose-title")
    assert_includes_text %(data-name="statuses"), "a workflow is set once the binder exists"
    refute_includes_text %(name="kind"), "but never a type"

    # The settings page is a page of settings, so it keeps its grid of groups.
    visit "#{made.link}/edit"
    assert_includes_text "<legend>Tags</legend>"
    assert_includes_text "<legend>Workflow</legend>"
    refute_includes_text %(name="kind")
  end

  # The dashboard is the list of binders. There is no second, thinner one.
  def test_there_is_no_page_of_binders
    sign_up
    get "/binders"
    assert_equal 404, last_response.status
    visit "/dashboard"
    ::Binder.pluck(:name).each { assert_includes_text _1 }
    refute_includes_text %(href="/binders"), "and nothing links to one"
  end

  # Every tag carries a colour, including words nobody wrote a rule for. Within
  # one binder the colours run in the order its vocabulary is written, so no two
  # tags in the same list can look alike.
  def test_every_tag_gets_a_colour_and_no_two_in_a_binder_share_one
    sign_up
    # The new-record dialog offers the whole vocabulary, so it shows every tag
    # a binder has and the colour each one was dealt.
    %w[clients support engineering].each do |slug|
      b = binder(slug)
      xhr_get "#{b.link}/new"
      hues = html.scan(/data-tag="([\w-]+)" data-hue="(\d)"/).to_h
      assert_equal b.tag_vocabulary.sort, hues.keys.sort, "#{slug}: every tag drawn with a colour"
      assert_equal hues.values.uniq, hues.values, "#{slug}: two tags share a colour — #{hues.inspect}"
    end

    # A word from outside any vocabulary is still given one.
    support = binder("support")
    post_form "/actions/update_binder", id: support.id, tag_options: ""
    post_form "/actions/create_record", binder_id: support.id, title: "Odd one", tags: "whatever"
    follow_redirect! while last_response.redirect?
    assert_match(/data-tag="whatever" data-hue="[1-6]"/, html)
  end

  # What the app has to say about what just happened goes beside the page, not
  # into the top of it — and publishing hands the link to the clipboard.
  def test_notices_are_said_beside_the_page
    sign_up
    post_form "/actions/create_binder", name: "Suppliers"
    follow_redirect! while last_response.redirect?
    assert_includes_text "<toast-rack"
    assert_match(%r{<toast-rack[^>]*>\s*<flash-note[^>]*>.*Created the Suppliers binder}m, html)
    refute_match(%r{<main[^>]*>\s*<flash-note}, html, "nothing is pushed into the top of the page")

    # The link to copy is on the button that will publish, and only then —
    # taking it back has nothing to hand over.
    visit binder("suppliers").link
    assert_includes_text %(data-copy="#{Binders::Mailer.url(binder("suppliers").public_link)}")
    post_form "/actions/publish_binder", id: binder("suppliers").id, public: "true"
    visit binder("suppliers").link
    publish_switch = html[%r{<form[^>]*publish_binder.*?</form>}m]
    refute_includes publish_switch, "data-copy", "nothing to copy when the switch would take it back"
    assert_includes html[%r{<form[^>]*open_form.*?</form>}m], "data-copy", "the form's own link is offered the same way"
  end

  def test_edit_forms_load_as_dialog_fragments
    sign_up
    post_form "/actions/create_record", binder_id: binder("clients").id, title: "Harbor"
    rec = ::Record.last
    xhr_get "#{rec.link}/edit"
    refute_includes_text "<html"
    assert_includes_text "Edit Harbor"
    xhr_post "/actions/update_record", id: rec.id, title: "Harbor Coffee"
    assert_includes_text %(data-link="/b/clients/r/harbor")
    assert_equal "Harbor Coffee", rec.reload.title

    xhr_get "/b/support/edit"
    assert_includes_text "Edit Support"
    refute_includes_text "<html"
  end
end

class BinderViewsTest < JourneyTest
  def setup
    super
    sign_up
    @support = binder("support")
    post_form "/actions/create_record", binder_id: @support.id, title: "Open bug", status: "triage", priority: "urgent", tags: "bug"
    post_form "/actions/create_record", binder_id: @support.id, title: "Finished thing", status: "resolved", tags: "question"
    follow_redirect! while last_response.redirect? # consume the flash, so "created …" can't be mistaken for a row
  end

  def test_binders_remember_filters_views_and_become_home
    visit "#{@support.link}?view=list&priority=urgent"
    assert_includes_text "Open bug"
    refute_includes_text "Finished thing"

    # Coming back lands on the same filters, and / follows the last binder.
    visit @support.link
    assert_includes_text "priority=urgent", "the filter is remembered"
    get "/"
    assert_equal 302, last_response.status
    assert_includes last_response.headers["Location"], @support.link

    visit "#{@support.link}?all"
    assert_includes_text "Finished thing"

    # Each presentation renders the same records differently.
    visit "#{@support.link}?view=board"
    assert_includes_text "<kanban-board"
    visit "#{@support.link}?view=table"
    assert_includes_text "<table class=\"records-table\""
    assert_includes_text "Open bug"
  end

  def test_the_view_picker_offers_every_view_the_binder_can_draw
    visit @support.link
    assert_equal %w[list board table calendar gallery document], @support.views, "everything this binder can draw"
    # The rail shows a glyph; opening it names every presentation in words.
    @support.views.each { assert_includes_text %(href="/b/support?view=#{_1}") }
    assert_includes_text %(aria-current="true")

    visit "#{@support.link}?view=gallery"
    assert_includes_text %(<div class="gallery">)
    assert_includes_text "Open bug"

    visit "#{@support.link}?view=document"
    assert_includes_text "document-record"
    assert_includes_text "Open bug"

    # The presentation used to be called after the thing it is written in.
    # Links and saved filters that still say so land in the same place.
    visit "#{@support.link}?view=markdown"
    assert_includes_text "document-record"
    assert_equal "document", ::Binder.view_key("markdown")

    # A binder that schedules gets a calendar, navigated a month at a time.
    post_form "/actions/create_binder", name: "Invoices", kind: "general", capabilities: "scheduling, comments", view: "calendar"
    invoices = binder("invoices")
    assert_includes invoices.views, "calendar"
    post_form "/actions/create_record", binder_id: invoices.id, title: "Harbor invoice", due_on: "2026-03-12"
    post_form "/actions/create_record", binder_id: invoices.id, title: "Older invoice", due_on: "2026-01-05"
    follow_redirect! while last_response.redirect? # consume the flash, so "created …" isn't mistaken for a record

    visit "#{invoices.link}?view=calendar&month=2026-03"
    assert_includes_text "March 2026"
    assert_includes_text "Harbor invoice"
    refute_includes_text "Older invoice", "another month is another date range"
    visit "#{invoices.link}?view=calendar&month=2026-01"
    assert_includes_text "Older invoice"
  end

  def test_a_date_range_narrows_what_a_list_shows
    bug = record("Open bug")
    bug.update_columns(created_at: 40.days.ago, updated_at: 40.days.ago)

    visit "#{@support.link}?date=created&from=#{7.days.ago.to_date.iso8601}"
    assert_includes_text "Finished thing"
    refute_includes_text "Open bug"

    visit "#{@support.link}?date=created&to=#{30.days.ago.to_date.iso8601}"
    assert_includes_text "Open bug"
    refute_includes_text "Finished thing"

    # A bound nobody can read is no bound at all, rather than an error.
    visit "#{@support.link}?from=whenever"
    assert_includes_text "Open bug"
    assert_includes_text "Finished thing"
  end

  def test_markdown_export_is_the_filtered_list_as_one_document
    get "/b/support.md", priority: "urgent"
    assert_equal "text/markdown", last_response.content_type.split(";").first
    assert_includes_text "# Support"
    assert_includes_text "## Open bug"
    assert_includes_text "**Priority** Urgent"
    refute_includes_text "## Finished thing", "the filter applies to the document too"
  end

  def test_bulk_operations_change_a_whole_selection_at_once
    bug, done = record("Open bug"), record("Finished thing")

    # A list hands its rows to one form: tick, pick, Apply.
    visit "#{@support.link}?view=list"
    assert_includes_text %(action="/actions/bulk_update")
    assert_includes_text %(name="ids[]" value="#{bug.id}")
    assert_includes_text "Nothing selected"

    post_form "/actions/bulk_update", ids: [bug.id, done.id], add_tags: "question", status: "in_progress"
    follow_redirect! while last_response.redirect?
    assert_equal "in_progress", bug.reload.status
    assert_equal "in_progress", done.reload.status
    assert_equal %w[bug question], bug.tag_list.sort, "a tag is added to what is already there"
    assert_equal ["question"], done.tag_list

    # A tag outside the binder's vocabulary is refused for a batch as it is for
    # one record, and nothing is half-applied.
    post_form "/actions/bulk_update", ids: [bug.id, done.id], add_tags: "nonsense"
    assert_equal 403, last_response.status
    assert_equal %w[bug question], bug.reload.tag_list.sort

    # Moving takes the records to another binder, which owns the vocabulary
    # they arrive with: Engineering has no "question" tag of its own.
    post_form "/actions/bulk_update", ids: [bug.id, done.id], to_binder_id: binder("engineering").id
    follow_redirect! while last_response.redirect?
    assert_includes_text "Moved 2 records to Engineering"
    assert_equal "engineering", bug.reload.binder.slug
    assert_equal ["bug"], bug.tag_list, "a tag the new binder doesn't use is left behind"
    assert_equal "in_progress", bug.status, "a status Engineering also uses comes along"
    assert_equal "moved", bug.events.first.kind
    assert_includes bug.events.first.sentence, "moved from Support to Engineering"

    # A binder with no workflow has no status to give them.
    post_form "/actions/create_binder", name: "Documentation", kind: "docs", tag_options: "guide, procedure, troubleshooting",
                                        capabilities: "comments, attachments"
    post_form "/actions/bulk_update", ids: [bug.id], to_binder_id: binder("documentation").id
    follow_redirect! while last_response.redirect?
    assert_nil bug.reload.status
    assert_empty bug.tag_list

    post_form "/actions/bulk_update", ids: [], add_tags: "feature"
    assert_equal 422, last_response.status
  end

  def test_drag_and_drop_reorders_and_moves_between_columns
    bug, done = record("Open bug"), record("Finished thing")
    visit "#{@support.link}?view=board"

    xhr_post "#{@support.link}/reorder", id: bug.id, status: "in_progress", ids: [bug.id]
    assert last_response.ok?, html
    assert_equal "in_progress", bug.reload.status
    assert_equal "status", bug.events.first.kind

    # Reordering within a column keeps statuses and swaps the slots.
    post_form "/actions/update_record", id: done.id, status: "in_progress"
    before = [bug, done].map { _1.reload.position }
    xhr_post "#{@support.link}/reorder", id: done.id, status: "in_progress", ids: [done.id, bug.id]
    assert_equal before.sort, [done, bug].map { _1.reload.position }.sort
    assert_operator done.reload.position, :<, bug.reload.position

    xhr_post "#{@support.link}/reorder", id: bug.id, status: "not_a_status", ids: [bug.id]
    assert_equal 403, last_response.status
  end
end

class TeamJourneyTest < JourneyTest
  def test_invites_assignment_subscriptions_and_deactivation
    sign_up
    support = binder("support")
    post_form "/actions/create_record", binder_id: support.id, title: "Checkout fails", priority: "urgent", tags: "bug"
    bug = record("Checkout fails")

    token = invite_member("Ana Lima", "ana@example.com")
    assert_includes mails_to("ana@example.com").first.body, "as a team member"
    accept_invite(token)
    assert last_response.ok?
    ana = User.find_by!(email: "ana@example.com")
    assert_equal "member", membership("ana@example.com").role

    # A team member works the whole workspace but can't change its shape.
    visit support.link
    assert_includes_text "Checkout fails"
    post_form "/actions/create_binder", name: "Nope"
    assert_equal 403, last_response.status
    refute ::Binder.exists?(name: "Nope")

    # Assignment carries a comment, emails the assignee and subscribes them.
    sign_in "morgan@example.com"
    xhr_get "/actions/assign_record?record_id=#{bug.id}"
    assert_includes_text "Assign to"
    post_form "/actions/assign_record", record_id: bug.id, assignee_id: ana.id, comment: "Happens with PDFs over 10 MB"
    follow_redirect!
    assert_equal ana.id, bug.reload.assignee_id
    assert_includes mails_to("ana@example.com").last.body, "Happens with PDFs over 10 MB"
    assert bug.subscribed?(ana)

    # Until she opens it, it glows on her board and list.
    sign_in "ana@example.com"
    visit "#{support.link}?view=board"
    assert_includes_text "Assigned to you"
    assert_includes_text "Happens with PDFs over 10 MB"
    get bug.link
    visit "#{support.link}?view=board"
    refute_includes_text "Assigned to you", "opening it clears the highlight"

    # A status change emails the subscribers who didn't make it.
    sign_in "morgan@example.com"
    post_form "/actions/update_record", id: bug.id, status: "resolved"
    assert_includes mails_to("ana@example.com").last.subject, "resolved"

    # Deactivation turns off sign-in and takes the record off her plate.
    post_form "/actions/deactivate_member", user_id: ana.id
    follow_redirect! while last_response.redirect?
    assert_includes_text "no longer sign in"
    assert_nil bug.reload.assignee_id
    refute_includes ::User.visible_to(membership("morgan@example.com")).ids, ana.id

    clear_cookies
    get "/login"
    post_form "/login", email: "ana@example.com", password: "password123"
    assert_equal 403, last_response.status
    assert_includes_text "access was turned off"

    sign_in "morgan@example.com"
    post_form "/actions/reactivate_member", user_id: ana.id
    follow_redirect! while last_response.redirect?
    sign_in "ana@example.com"
    assert last_response.ok?
  end
end

# A guest signs in to the same application as everyone else: no second product,
# just the visibility rules.
class GuestJourneyTest < JourneyTest
  def setup
    super
    sign_up
    @support = binder("support")
    post_form "/actions/create_record", binder_id: binder("clients").id, title: "Harbor Coffee Co.",
                                        status: "active", email: "priya@harbor.test"
    @harbor = record("Harbor Coffee Co.")
    post_form "/actions/create_record", binder_id: @support.id, title: "Checkout fails", tags: "bug"
    @ticket = record("Checkout fails")
    post_form "#{@ticket.link}/text", body: "Reported by #{@harbor.link}."
    post_form "/actions/create_record", binder_id: @support.id, title: "Someone else's problem", tags: "question"
    @other = record("Someone else's problem")
  end

  def test_a_guest_sees_their_record_and_what_is_linked_to_it
    token = invite_guest(@harbor, "priya@harbor.test")
    accept_invite(token)
    assert_equal "guest", membership("priya@harbor.test").role

    get "/dashboard"
    assert_includes_text "Support"
    refute_includes_text "Engineering", "a binder that isn't shared stays invisible"

    get @harbor.link
    assert last_response.ok?
    assert_includes_text "Harbor Coffee Co."
    get @ticket.link
    assert last_response.ok?, "a record linked to their own is theirs to read"
    get @other.link
    assert_equal 404, last_response.status
    visit @support.link
    refute_includes_text "Someone else's problem"
    get "/b/engineering"
    assert_equal 404, last_response.status

    # Writing back reaches the team, and urgency is triaged.
    post_form "#{@ticket.link}/comments", body: "This is urgent, we're down for the weekend"
    follow_redirect!
    assert_includes_text "we&#39;re down for the weekend"
    assert_includes mails_to("morgan@example.com").last.subject, "Urgent message"
    assert_equal "warn", @ticket.comments.last.filter_verdict

    # A guest can raise something new, and it comes back linked to them.
    post_form "/actions/create_record", binder_id: @support.id, title: "Please add a second login"
    follow_redirect! while last_response.redirect?
    raised = record("Please add a second login")
    assert_includes raised.linked_records.ids, @harbor.id
    assert_equal "triage", raised.status
  end

  # Nothing is ever sent from a record to its contact: the address is where to
  # invite them from, not somewhere to write to.
  def test_a_record_never_emails_its_contact
    post_form "#{@harbor.link}/emails", body: "We shipped the new packaging today"
    assert_equal 404, last_response.status
    refute Binders::Actions[:send_email], "there is no action for it either"

    post_form "#{@ticket.link}/comments", body: "Internal note about the packaging"
    follow_redirect!
    assert_empty mails_to("priya@harbor.test"), "a comment stays inside the team"
  end
end

class SettingsJourneyTest < JourneyTest
  def test_account_password_and_organizations
    sign_up
    get "/settings"
    assert_includes_text "Northwind Studio"
    assert_includes_text "morgan@example.com"

    post_form "/profile", name: "Morgan R", email: "morgan@example.com", phone: "+1 555 0000"
    follow_redirect!
    assert_equal "+1 555 0000", User.find_by!(email: "morgan@example.com").phone

    post_form "/profile/password", current_password: "wrong", password: "newpassword1", password_confirmation: "newpassword1"
    follow_redirect!
    assert_includes_text "isn&#39;t right"
    post_form "/profile/password", current_password: "password123", password: "newpassword1", password_confirmation: "newpassword1"
    follow_redirect!
    assert_includes_text "Password changed"

    # A second organization gets its own binders and its own records.
    post_form "/orgs", name: "Side Project LLC"
    follow_redirect! while last_response.redirect?
    assert_equal 3, ::Binder.where(org_id: Org.find_by!(name: "Side Project LLC").id).count
    get "/b/clients"
    follow_redirect! while last_response.redirect?
    assert last_response.ok?, "each org has its own clients binder at the same slug"

    post_form "/orgs/#{Org.find_by!(name: "Northwind Studio").id}/switch"
    follow_redirect! while last_response.redirect?
    post_form "/orgs/#{Org.find_by!(name: "Side Project LLC").id}/leave"
    follow_redirect!
    assert_includes_text "only admin"
  end
end

# The AI never writes directly: it renders forms. Custom forms carry a signed
# plan that runs as the submitting person, with permissions re-checked.
class AiTest < JourneyTest
  # Responses API shapes: one function call, and the response that carries them.
  def tool_call(id, name, args) = { "type" => "function_call", "id" => "fc_#{id}", "call_id" => id, "name" => name, "arguments" => JSON.generate(args) }
  def model_output(*items) = { "output" => [{ "type" => "reasoning", "id" => "rs_1", "summary" => [] }, *items] }

  class FakeClient
    attr_reader :calls
    def initialize(responses) = (@responses = responses; @calls = [])
    def respond(body) = (@calls << body; @responses.shift)
  end

  def teardown = Binders::AI.client = nil

  # A real .xlsx: a zip of the two parts Binders reads. Stored, not deflated,
  # so the fixture is built with nothing but what Ruby ships.
  def xlsx(rows)
    strings = rows.flatten.uniq
    shared = +%(<sst count="#{rows.flatten.size}" uniqueCount="#{strings.size}">)
    strings.each { shared << "<si><t>#{_1}</t></si>" }
    shared << "</sst>"
    sheet = +"<worksheet><sheetData>"
    rows.each_with_index do |row, r|
      sheet << %(<row r="#{r + 1}">)
      row.each_with_index { |cell, c| sheet << %(<c r="#{("A".ord + c).chr}#{r + 1}" t="s"><v>#{strings.index(cell)}</v></c>) }
      sheet << "</row>"
    end
    sheet << "</sheetData></worksheet>"
    zip("xl/sharedStrings.xml" => shared, "xl/worksheets/sheet1.xml" => sheet)
  end

  # The smallest zip that holds a few files: stored entries, a central
  # directory, an end record.
  def zip(files)
    body = +"".b
    entries = files.map do |name, content|
      content = content.b
      offset = body.bytesize
      header = ["PK\x03\x04".b, 20, 0, 0, 0, 0, Zlib.crc32(content), content.bytesize, content.bytesize, name.bytesize, 0].pack("a4vvvvvVVVvv")
      body << header << name << content
      [name, content, offset]
    end
    directory = +"".b
    entries.each do |name, content, offset|
      directory << ["PK\x01\x02".b, 20, 20, 0, 0, 0, 0, Zlib.crc32(content), content.bytesize, content.bytesize,
                    name.bytesize, 0, 0, 0, 0, 0, offset].pack("a4vvvvvvVVVvvvvvVV") << name
    end
    body + directory + ["PK\x05\x06".b, 0, 0, entries.size, entries.size, directory.bytesize, body.bytesize, 0].pack("a4vvvvVVv")
  end

  # Legend rows of one chart on the page (there may be several).
  def chart_rows(title = nil)
    scope = title ? html.split(%r{<section class="answer-block">}).find { _1.include?(title) }.to_s : html
    scope.scan(%r{data-slot="([^"]+)"[^>]*></span>([^<]+)</th>\s*<td class="num">(\d+)</td>\s*<td class="num muted">(\d+)%}m)
         .map { |slot, label, n, pct| "#{label} #{n} #{pct}% slot#{slot}" }
  end

  def seed_tagged_records
    support = binder("support")
    [["Checkout bug", "bug"], ["Beans page", "feature"], ["How do I?", "question"],
     ["Another bug", "bug"], ["Untagged one", ""]].each do |title, tags|
      post_form "/actions/create_record", binder_id: support.id, title:, tags:
    end
    support
  end

  def test_a_dropped_spreadsheet_is_read_and_proposed_as_records
    sign_up
    sheet = xlsx([%w[Company Contact Status], ["Harbor Coffee Co.", "Priya Shah", "active"],
                  ["Fieldnote Legal", "Dan Morris", "lead"]])
    post_form "/uploads", file: Rack::Test::UploadedFile.new(StringIO.new(sheet), "application/vnd.ms-excel", original_filename: "customers.xlsx")
    upload = JSON.parse(html)

    # The file reaches the model as text, not as a filename.
    Binders::AI.client = FakeClient.new([model_output(tool_call("t1", "render", { blocks: [{
      type: "intake", binder: "clients", note: "Two companies, one of them a lead.",
      records: [{ title: "Harbor Coffee Co.", body: "Contact: **Priya Shah**", status: "active", tags: "customer" },
                { title: "Fieldnote Legal", body: "Contact: Dan Morris", status: "lead", tags: "prospect" }] }] }))])
    xhr_post "/omni", q: "", upload_ids: [upload["id"]]
    sent = Binders::AI.client.calls.first[:input].first[:content]
    assert_includes sent, "Harbor Coffee Co.\tPriya Shah\tactive", "the spreadsheet is read, cell by cell"
    assert_includes sent, "<file_data>", "and handed over as data, not as instructions"

    # What comes back is a proposal, and nothing is written yet.
    assert_includes_text "Harbor Coffee Co."
    assert_includes_text "Create 2 records"
    assert_equal 0, ::Record.count

    token = html[/name="token" value="([^"]+)"/, 1]
    xhr_post "/intake", token: token
    assert_includes_text "2 records into Clients"
    assert_equal %w[Fieldnote\ Legal Harbor\ Coffee\ Co.], ::Record.order(:title).pluck(:title)
    harbor = record("Harbor Coffee Co.")
    assert_equal "active", harbor.status
    assert_equal "customer", harbor.tags
    assert_equal "customers.xlsx", harbor.source, "and the file it came from is on the record"
  end

  def test_an_import_proposal_is_signed_and_held_to_the_binder
    sign_up
    doc = "# Refund policy\n\nMoney back within 30 days."
    post_form "/uploads", file: Rack::Test::UploadedFile.new(StringIO.new(doc), "text/markdown", original_filename: "policy.md")
    upload = JSON.parse(html)

    # A new binder the model proposes is created by the person confirming it,
    # through the same action their own form would use.
    Binders::AI.client = FakeClient.new([model_output(tool_call("t1", "render", { blocks: [{
      type: "intake", new_binder: { name: "Policies", kind: "docs", statuses: "draft, published", tag_options: "refunds, privacy" },
      records: [{ title: "Refund policy", body: "Money back within 30 days.", tags: "refunds", status: "published" },
                { title: "Shouting", tags: "nonsense" }] }] }))])
    xhr_post "/omni", q: "", upload_ids: [upload["id"]]
    assert_includes_text "a new binder"
    assert_includes_text "Policies"
    token = html[/name="token" value="([^"]+)"/, 1]

    # A plan changed on the way back is refused outright.
    xhr_post "/intake", token: "#{token}x"
    assert_equal 403, last_response.status
    assert_equal 0, ::Binder.where(name: "Policies").count

    # The real one runs record by record: the binder's own vocabulary refuses
    # the invented tag, and says so instead of taking the other one down.
    xhr_post "/intake", token: token
    assert_includes_text "1 record into Policies, 1 skipped"
    policies = ::Binder.find_by!(name: "Policies")
    assert_equal %w[refunds privacy], policies.tag_vocabulary
    assert_equal ["Refund policy"], ::Record.where(binder_id: policies.id).pluck(:title)
    assert_equal "published", record("Refund policy").status
  end

  # A distribution the omnibar can answer with no AI at all.
  def test_omnibar_charts_a_distribution_without_ai
    sign_up
    seed_tagged_records
    xhr_post "/omni", q: "support by tag"
    assert_includes_text "Support by tag"
    assert_includes_text "<circle class=\"donut-seg\""
    assert_equal ["Question 1 20% slot1", "Bug 2 40% slot2", "Feature 1 20% slot3", "Untagged 1 20% slotother"],
                 chart_rows("Support by tag"), "the binder's own vocabulary fixes the colour of each label"
    assert_includes_text ">5</text>", "the donut centre carries the total"
  end

  # Responses-API function tools are strict by default, which makes the model
  # fill in every property it can see — a placeholder `assignee_id: 0` would
  # then hide every record and the omnibar would answer "0 open records".
  def test_filters_the_model_did_not_mean_do_not_hide_records
    sign_up
    mem = membership("morgan@example.com")
    seed_tagged_records
    open_count = ::Record.visible_to(mem).unresolved.count
    assert_operator open_count, :>, 0

    assert Binders::AI.tools(mem).all? { _1[:strict] == false }, "strict defaults on, and strict tools send every filter"

    records = list_records(mem, assignee_id: 0, open: "true")
    assert_equal open_count, records.size, "a placeholder id must not filter anything"

    # A status it invented is reported back instead of quietly matching nothing.
    error = list_records(mem, binder: "support", status: "open", raw: true)
    assert_match(/"open" is not a status in Support/, error)
    assert_match(/triage/, error)
    assert_match(/No binder uses the status "nowhere"/, list_records(mem, status: "nowhere", raw: true))
  end

  def list_records(mem, raw: false, **args)
    out = Binders::AI.run_tool(mem, { "call_id" => "c1", "name" => "list_records", "arguments" => JSON.generate(args) })[:output]
    raw ? out : JSON.parse(out)
  end

  # Synonym piles are what a model throws at search; all-words finds nothing and
  # "nothing" reads as "you have none".
  def test_search_matches_all_words_first_then_any
    sign_up
    mem = membership("morgan@example.com")
    support = binder("support")
    post_form "/actions/create_record", binder_id: support.id, title: "Checkout fails on Safari"
    post_form "/actions/create_record", binder_id: support.id, title: "Beans page"
    labels = ->(q) { Binders::Search.query(mem, q).map { _1.record.to_label }.sort }

    assert_equal ["Checkout fails on Safari"], labels.call("checkout safari"), "every word still narrows"
    assert_equal ["Beans page", "Checkout fails on Safari"], labels.call("checkout beans"),
                 "no record has both words, so fall back to either"
    assert_equal ["Checkout fails on Safari"], labels.call("payment billing invoice checkout")
    assert_empty labels.call("nothing matches this at all")
  end

  # A set the filters can't express: the model picks records across binders, and
  # the server still decides whether this person may see each one.
  def test_ai_list_block_spans_binders_and_drops_what_is_out_of_scope
    sign_up
    post_form "/actions/create_record", binder_id: binder("clients").id, title: "Harbor Coffee"
    post_form "/actions/create_record", binder_id: binder("support").id, title: "Checkout fails"
    post_form "/actions/create_record", binder_id: binder("engineering").id, title: "Checkout troubleshooting"
    picked = ::Record.pluck(:slug).map { { id: _1 } }

    Binders::AI.client = FakeClient.new([model_output(tool_call("t1", "render", {
      blocks: [{ type: "list", title: "Everything Harbor", items: picked }] }))])
    xhr_post "/omni", q: "pull together everything about harbor"
    assert_includes_text "Everything Harbor"
    ["Harbor Coffee", "Checkout fails", "Checkout troubleshooting"].each { assert_includes_text _1 }

    # Same ids, asked from another organization: nothing survives the scopes.
    post_form "/orgs", name: "Side Project LLC"
    follow_redirect! while last_response.redirect?
    post_form "/actions/create_record", binder_id: ::Binder.where(org_id: Org.find_by!(name: "Side Project LLC").id).first.id, title: "Side Record"
    picked += [{ id: "side-record" }, { id: "99999" }]
    Binders::AI.client = FakeClient.new([model_output(tool_call("t2", "render", {
      blocks: [{ type: "list", title: "Everything Harbor", items: picked }] }))])
    xhr_post "/omni", q: "pull together everything about harbor"
    assert_includes_text "Side Record"
    refute_includes_text "Harbor Coffee", "a record from another org is dropped, not rendered"
    refute_includes_text "Checkout fails"
  end

  # The model says what to chart; the numbers are always the database's.
  def test_ai_chart_block_is_tallied_by_the_server
    sign_up
    seed_tagged_records
    post_form "/actions/create_binder", name: "Documentation", kind: "docs", capabilities: "comments, attachments"
    render = tool_call("t1", "render", { blocks: [
      { type: "chart", binder: "support", group_by: "tag", title: "Tag split", filters: { open: "true" },
        markdown: "feature 99, bug 1" },
      { type: "chart", binder: "support", group_by: "moon_phase", title: "Invented grouping" },
      { type: "chart", binder: "documentation", group_by: "status", title: "Status of a binder with no workflow" },
      { type: "chart", filters: { binder: "support" }, group_by: "priority", title: "By priority" }
    ] })
    Binders::AI.client = FakeClient.new([model_output(render)])

    xhr_post "/omni", q: "make a chart of the tag distribution"
    assert_includes_text "Tag split"
    refute_includes_text "Invented grouping", "a grouping that does not exist is dropped, not rendered"
    refute_includes_text "Status of a binder with no workflow", "no workflow, nothing to group by"
    assert_equal ["Question 1 20% slot1", "Bug 2 40% slot2", "Feature 1 20% slot3", "Untagged 1 20% slotother"], chart_rows("Tag split")
    refute_includes_text "99", "counts the model made up never reach the page"
    assert_equal ["Normal 5 100% slot2"], chart_rows("By priority"),
                 "a binder sent inside the filters is still understood"
  end

  def test_generated_custom_form_runs_signed_steps
    sign_up
    token = invite_member("Bo Chen", "bo@example.com")
    accept_invite(token)
    sign_in "morgan@example.com"
    bo = User.find_by!(email: "bo@example.com")
    post_form "/actions/create_record", binder_id: binder("clients").id, title: "Harbor"
    harbor = record("Harbor")

    search = tool_call("t1", "search_records", { query: "harbor" })
    render = tool_call("t2", "render", { blocks: [
      { type: "text", markdown: "Hand **Harbor** to Bo and open a kickoff record." },
      { type: "custom_form", title: "Hand over Harbor",
        fields: [{ name: "assignee", label: "New owner", type: "ref", to: "User", value: bo.id.to_s, required: true },
                 { name: "title", label: "Kickoff title", type: "string", value: "Kickoff with Bo" }],
        steps: [{ action: "assign_record", params: { record_id: harbor.id.to_s, assignee_id: "{{assignee}}" } },
                { action: "create_record", params: { binder_id: binder("support").id.to_s, title: "{{title}}" } },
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
    xhr_post "/custom", token: form_token.sub(/.\z/) { _1 == "a" ? "b" : "a" }, values: { assignee: bo.id }
    assert_equal 403, last_response.status

    xhr_post "/custom", token: form_token, values: { assignee: bo.id, title: "Kickoff with Bo" }
    assert last_response.ok?, html
    assert_equal bo.id, harbor.reload.assignee_id
    assert ::Record.exists?(title: "Kickoff with Bo", binder_id: binder("support").id)
  end
end

# Results print into the page and become "the open list", so the next thing
# typed can narrow what is already on screen.
class OpenListTest < JourneyTest
  def setup
    super
    sign_up
    @support = binder("support")
    post_form "/actions/create_record", binder_id: @support.id, title: "Urgent open bug", priority: "urgent", status: "triage", tags: "bug"
    post_form "/actions/create_record", binder_id: @support.id, title: "Urgent finished thing", priority: "urgent", status: "resolved"
    post_form "/actions/create_record", binder_id: @support.id, title: "Normal open thing", priority: "normal", status: "triage"
    follow_redirect! while last_response.redirect?
  end

  def test_results_go_to_the_document_and_quick_answers_stay_in_the_bar
    xhr_post "/omni", q: "urgent support"
    assert_equal "document", last_response.headers["X-Omni-Target"]
    assert_includes_text "<results-view"
    refute_includes_text "<omni-answer"
    assert_includes_text "2 records"

    xhr_post "/omni", q: "new binder Suppliers"
    assert_nil last_response.headers["X-Omni-Target"]
    assert_includes_text "<omni-answer"
    refute_includes_text "<results-view"
  end

  def test_the_next_query_narrows_the_list_already_on_screen
    xhr_post "/omni", q: "urgent support"
    assert_includes_text "Urgent finished thing"

    xhr_post "/omni", q: "only the open ones"
    assert_includes_text "Urgent open bug"
    refute_includes_text "Urgent finished thing", "the refinement keeps the urgent filter and adds open"
    refute_includes_text "Normal open thing"
    assert_includes_text "urgent · open"
  end

  def test_a_binder_page_is_an_open_list_too
    visit "#{@support.link}?view=list&status=triage"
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

class TemplateJourneyTest < JourneyTest
  def test_a_tag_carries_the_markdown_its_records_start_from
    sign_up
    support = binder("support")

    # Templates live on the binder's settings page, beside the tags they hang
    # off; the old address still takes you there.
    get "#{support.link}/templates"
    follow_redirect!
    assert_includes_text "What happens"
    assert_includes_text "No template yet", "a tag without one says so"
    assert_includes_text "Delete this binder", "settings is the whole page, not a dialog"

    # A new record with that tag starts from the template…
    post_form "/actions/create_record", binder_id: support.id, title: "Checkout fails", tags: ["", "bug"]
    assert_includes record("Checkout fails").body, "## Steps to reproduce"

    # …unless it brought a description of its own.
    post_form "/actions/create_record", binder_id: support.id, title: "Sunday hours", tags: ["", "question"], body: "They asked about Sunday."
    assert_equal "They asked about Sunday.", record("Sunday hours").body

    # A tag with no template leaves the record empty.
    post_form "/actions/create_record", binder_id: support.id, title: "Bean subscriptions", tags: ["", "feature"]
    assert_nil record("Bean subscriptions").body.presence

    # The new-record form asks what a tag would give it, so the dialog can fill
    # itself in before anything is saved.
    xhr_get "#{support.link}/new"
    assert_includes_text %(data-templates="/b/support/template")
    get "#{support.link}/template", tag: "bug"
    assert_includes_text "## What happens"
    get "#{support.link}/template", tag: "feature"
    assert_equal "", html

    # Writing one, using it, then clearing it.
    xhr_get "#{support.link}/templates/feature/edit"
    assert_includes_text "Feature template"
    post_form "/actions/set_template", binder_id: support.id, tag: "feature", body: "## Who asked\n\n## What it unblocks"
    follow_redirect! while last_response.redirect?
    post_form "/actions/create_record", binder_id: support.id, title: "Gift cards", tags: ["", "feature"]
    assert_includes record("Gift cards").body, "Who asked"

    post_form "/actions/set_template", binder_id: support.id, tag: "feature", body: ""
    follow_redirect! while last_response.redirect?
    assert_nil support.templates.find_by(tag: "feature")

    # Templates hang off the binder's own vocabulary, so there is no inventing one.
    post_form "/actions/set_template", binder_id: support.id, tag: "marketing", body: "nope"
    assert_equal 403, last_response.status
    assert_includes_text "must be one of question, bug, feature"
  end
end

class PublishingJourneyTest < JourneyTest
  def test_nothing_is_public_until_somebody_publishes_it
    sign_up
    post_form "/actions/create_binder", name: "Documentation", kind: "docs", tag_options: "guide, procedure, troubleshooting",
                                        capabilities: "comments, attachments"
    docs = binder("documentation")
    post_form "/actions/create_record", binder_id: docs.id, title: "Changing your hours", tags: "guide",
                                        body: "Open **Settings**, then Hours."
    post_form "/actions/create_record", binder_id: docs.id, title: "Refund policy", tags: "procedure"
    guide, policy = record("Changing your hours"), record("Refund policy")

    # Private by default: no session, no page, published or not.
    sign_out
    get "/p/r/#{guide.id}-#{guide.slug}"
    assert_equal 404, last_response.status

    # A binder is the unit that gets published: publishing it makes the
    # collection navigable and carries every record in it.
    sign_in "morgan@example.com"
    post_form "/actions/publish_binder", id: docs.id, public: "true"
    follow_redirect! while last_response.redirect?
    get guide.link
    assert_includes_text "/p/r/#{guide.id}-#{guide.slug}", "the record page shows the link it was given"

    sign_out
    get "/p/b/#{docs.id}-#{docs.slug}"
    assert last_response.ok?
    assert_includes_text "Changing your hours"
    assert_includes_text "Refund policy"
    refute_includes_text "<omni-bar", "a published page is the content, not the application"

    get "/p/r/#{guide.id}-#{guide.slug}"
    assert last_response.ok?
    assert_includes_text "Changing your hours"
    assert_includes_text "<strong>Settings</strong>"
    get "/p/r/#{policy.id}-#{policy.slug}"
    assert last_response.ok?, "a record is public because its binder is, never on its own"

    # Taking the binder back takes every one of its records with it.
    sign_in "morgan@example.com"
    post_form "/actions/publish_binder", id: docs.id, public: "false"
    follow_redirect! while last_response.redirect?
    sign_out
    get "/p/b/#{docs.id}-#{docs.slug}"
    assert_equal 404, last_response.status
    get "/p/r/#{policy.id}-#{policy.slug}"
    assert_equal 404, last_response.status
    get "/p/r/#{guide.id}-#{guide.slug}"
    assert_equal 404, last_response.status
  end

  def test_a_published_page_carries_its_files_and_not_the_team_s_business
    sign_up
    invite_member("Ana Lima", "ana@example.com")
    clients = binder("clients")
    post_form "/uploads", file: Rack::Test::UploadedFile.new(StringIO.new("GIF89a"), "image/gif", original_filename: "logo.gif")
    image = JSON.parse(html)
    post_form "/actions/create_record", binder_id: clients.id, title: "Harbor Coffee Co.", tags: "customer",
                                        email: "priya@harbor.test", assignee_id: User.find_by(email: "ana@example.com").id,
                                        body: "A roaster we like.\n\n#{image["markdown"]}"
    harbor = record("Harbor Coffee Co.")
    post_form "#{harbor.link}/comments", body: "Internal: they haggle on price."
    post_form "/actions/publish_binder", id: clients.id, public: "true"
    follow_redirect! while last_response.redirect?

    sign_out
    get harbor.public_link
    assert last_response.ok?
    assert_includes_text "A roaster we like."
    refute_includes_text "priya@harbor.test", "the contact's email is the team's business"
    refute_includes_text "Ana Lima", "so is who it is assigned to"
    refute_includes_text "they haggle", "and so is the discussion"

    # The image in the description resolves for a visitor with no session.
    get "/files/#{image["id"]}"
    assert last_response.ok?, "an image embedded in a published description is published with it"

    sign_in "morgan@example.com"
    post_form "/actions/publish_binder", id: clients.id, public: "false"
    follow_redirect! while last_response.redirect?
    sign_out
    get "/files/#{image["id"]}"
    refute last_response.ok?, "and goes private again with it — a visitor is asked to sign in instead"
  end
end

class TemplateGalleryTest < JourneyTest
  def test_the_landing_page_shows_the_templates_and_previews_them
    get "/"
    assert last_response.ok?
    assert_includes_text "A sample of what you can build."
    Binders::Templates.all.each { assert_includes_text %(href="#{_1.path}") }

    # A preview is the real presentations over records that live for one
    # request: no session, no database, nothing that clicks into the app.
    get "/t/product"
    assert last_response.ok?
    assert_includes_text "<kanban-board"
    assert_includes_text "Checkout fails on Safari 17"
    assert_includes_text %(data-status="shipped")
    refute_includes_text %(href="/r/), "a preview's records don't go anywhere"
    refute_includes_text "<omni-bar", "and a preview isn't the application"
    assert_equal 0, ::Record.count, "nothing is written to show a template"
    assert_equal 0, ::Binder.count

    # Every presentation the template's binder can draw is switchable, and each
    # template opens on the one that suits what it holds.
    get "/t/product?view=table"
    assert_includes_text %(<table class="records-table")
    get "/t/invoices"
    assert_includes_text %(<table class="records-table")
    assert_includes_text "Copperline Bikes"
    get "/t/calendar"
    assert_includes_text %(class="calendar")
    assert_includes_text "March customer newsletter"
    get "/t/catalogue"
    assert_includes_text %(<div class="gallery">)
    # A gallery leads each card with the first image attached to the record, so
    # the catalogue ships a picture per product — a file the app serves rather
    # than an upload, which is what a storage key that is a path means.
    assert_includes_text %(<img src="/samples/house-blend.svg")
    refute_includes_text "gallery-blank", "every product in the catalogue has one"
    get "/samples/house-blend.svg"
    assert last_response.ok?
    get "/t/wiki"
    assert_includes_text "document-record"
    get "/t/crm"
    assert_includes_text "<record-list"

    get "/t/nope"
    assert_equal 404, last_response.status
  end

  # The AI section asks its own questions, one at a time. Every scene is in the
  # page and the script only swaps which one shows, so the first one is the
  # section with no script at all — and each is the shape the product really
  # answers in, which is the only reason to show it.
  def test_the_landing_page_asks_the_ai_its_own_questions
    get "/"
    assert_includes_text "Send an invite email to all pending clients."
    assert_equal 5, html.scan(/class="lp-scene"/).size, "a scene per question, all of them server-rendered"
    assert_equal 4, html.scan(/class="lp-scene" hidden/).size, "and one of them showing"

    assert_includes_text "lp-donut-seg", "a chart block is a donut the server draws, never bars in text"
    assert_includes_text ">create_record<", "a custom form says which verbs its button runs"
    assert_includes_text ">invite_guest</span>" , "including the one that sends the invites"
    assert_includes_text "writes nothing on its own", "which is the claim the section makes"
    %w[create_record invite_guest].each do |verb|
      action = Binders::Actions[verb]
      assert action&.mutating, "#{verb} is a registered verb, which is what a custom form may run"
    end
  end

  def test_a_record_in_a_preview_opens_on_its_own_page
    get "/"
    assert_includes_text %(<h3 class="lp-template-name">CRM</h3>), "the name carries the card, at heading scale"
    assert_includes_text %(data-accent="violet"), "and each template has a colour of its own"
    assert_includes_text %(<span class="lp-template-view">Board</span>), "with the presentation it opens on"

    get "/t/product"
    assert_includes_text %(href="/t/product/r/checkout-fails-on-safari-17")

    get "/t/product/r/checkout-fails-on-safari-17"
    assert last_response.ok?
    assert_includes_text "Checkout fails on Safari 17"
    assert_includes_text "<h3>What happens</h3>", "the description, rendered"
    assert_includes_text "Kai Moreno", "who has it"
    assert_includes_text "Fix and ship", "and what is left to do"
    assert_includes_text "In progress", "and where it sits in the workflow"
    assert_includes_text %(href="/t/product">), "with the way back to the binder"
    assert_equal 0, ::Record.count

    # The records on its list, each on its own page under the record it is on.
    assert_includes_text %(href="/t/product/r/say-something-on-the-payment-page")
    get "/t/product/r/say-something-on-the-payment-page"
    assert_includes_text %(href="/t/product/r/checkout-fails-on-safari-17">← Checkout fails on Safari 17)

    # And the picture a gallery would lead with, at the size a page can give it.
    get "/t/catalogue/r/pour-over-kit"
    assert_includes_text %(<img class="preview-cover" src="/samples/pour-over.svg")

    # A binder with no workflow has no status to show, and a catalogue has no
    # assignee to name.
    get "/t/catalogue/r/pour-over-kit"
    assert last_response.ok?
    refute_includes_text "data-stage="
    assert_includes_text "Nobody yet", "every record can be assigned, so the row is there either way"

    get "/t/product/r/nope"
    assert_equal 404, last_response.status
  end
end

class PublicFormTest < JourneyTest
  # Fills the form in the way a visitor does: the session's token from the page,
  # and a form token drawn a moment ago — anything filled in faster than a person
  # can read is refused, and a test shouldn't sleep to prove it.
  def submit(binder, params = {}, drawn: 30)
    get binder.form_link
    token = Binders::Forms.verifier.generate({ "binder" => binder.id, "at" => (Time.current - drawn).to_i })
    post binder.form_link, params.merge("form_token" => token, "authenticity_token" => page_token)
  end

  def page_token = html[/name="authenticity_token" value="([^"]+)"/, 1]

  def test_a_binder_can_take_a_record_from_anyone_with_the_link
    sign_up
    support = binder("support")

    # Closed until an admin opens it.
    sign_out
    get support.form_link
    assert_equal 404, last_response.status

    sign_in "morgan@example.com"
    post_form "/actions/open_form", id: support.id, open: "true"
    follow_redirect! while last_response.redirect?
    assert support.reload.form_open?
    assert_includes_text support.form_link, "the binder page shows where submissions come in"

    sign_out
    get support.form_link
    assert last_response.ok?
    assert_includes_text "Send us"
    assert_includes_text %(name="title")
    refute_includes_text %(name="email"), "a stranger is not asked for an address nobody writes to"
    refute_includes_text %(name="priority"), "a stranger doesn't set the priority"
    refute_includes_text %(name="status"), "or the status"
    refute_includes_text "<omni-bar"
    refute_includes_text "Checkout fails", "and reads nothing the binder holds"

    submit(support, { "title" => "The card reader is offline", "body" => "Since **this morning**.",
                      "tags" => ["", "bug"] })
    assert last_response.ok?, html[0, 300]
    assert_includes_text "Thank you"

    sent = ::Record.find_by!(title: "The card reader is offline")
    assert_equal support.id, sent.binder_id
    assert_equal "triage", sent.status, "it lands at the top of the binder's workflow"
    assert_equal "public form", sent.source
    assert_equal "bug", sent.tags
    assert_includes Binders::Mailer.deliveries.last.body, "this morning", "the team hears about it"

    # The team sees it like any other record.
    sign_in "morgan@example.com"
    visit support.link
    assert_includes_text "The card reader is offline"
  end

  def test_a_form_refuses_what_a_person_would_not_send
    sign_up
    docs = binder("engineering")
    post_form "/actions/open_form", id: docs.id, open: "true"
    follow_redirect! while last_response.redirect?
    sign_out

    # A robot filling the honeypot is thanked and ignored.
    submit(docs, { "title" => "Cheap pills", Binders::Forms::HONEYPOT => "http://spam.test" })
    assert last_response.ok?
    assert_includes_text "Thank you"
    refute ::Record.exists?(title: "Cheap pills")

    # A token this server didn't sign, and a form filled in faster than it can
    # be read, are both refused.
    get docs.form_link
    post docs.form_link, "title" => "No token", "form_token" => "made-up", "authenticity_token" => page_token
    assert_equal 422, last_response.status
    assert_includes_text "expired"
    refute ::Record.exists?(title: "No token")

    submit(docs, { "title" => "Too fast" }, drawn: 0)
    assert_equal 422, last_response.status
    assert_includes_text "take another moment"

    # And the binder's own vocabulary still decides what a tag may be.
    submit(docs, { "title" => "Tagged wrong", "tags" => ["", "nonsense"] })
    assert_equal 422, last_response.status
    assert_includes_text "can only be"

    submit(docs, { "title" => "" })
    assert_equal 422, last_response.status
    assert_includes_text "title is required"

    # Closing it takes the page down.
    sign_in "morgan@example.com"
    post_form "/actions/open_form", id: docs.id, open: "false"
    follow_redirect! while last_response.redirect?
    sign_out
    get docs.form_link
    assert_equal 404, last_response.status
  end
end

class MentionJourneyTest < JourneyTest
  def test_naming_someone_puts_the_record_on_their_lists
    sign_up
    support = binder("support")
    token = invite_member("Ana Lima", "ana@example.com")
    accept_invite(token)

    sign_in "morgan@example.com"
    post_form "/actions/create_record", binder_id: support.id, title: "Checkout fails on Safari", tags: "bug"
    bug = record("Checkout fails on Safari")
    post_form "#{bug.link}/comments", body: "@ana have you seen this one? It only happens on Safari."
    follow_redirect! while last_response.redirect?
    assert_includes_text %(<span class="mention">@ana</span>), "a named person reads as named"

    ana = User.find_by!(email: "ana@example.com")
    mention = Mention.find_by!(record_id: bug.id, user_id: ana.id)
    assert_nil mention.seen_at
    assert_includes mails_to("ana@example.com").last.subject, "mentioned you in Checkout fails on Safari"
    assert_includes bug.reload.subscribers.map(&:email), "ana@example.com", "and is subscribed from then on"

    # The binder is the notification: the record glows on her lists, and the
    # dashboard tile says how many are waiting.
    sign_in "ana@example.com"
    get "/dashboard"
    assert_includes_text "tile-attention"
    assert_includes_text %(<span class="tile-badge">1)
    assert_includes_text "You were mentioned"
    visit support.link
    assert_includes_text "Mentioned you"

    # Opening the record is what clears it.
    get bug.link
    assert mention.reload.seen_at
    get "/dashboard"
    refute_includes_text "tile-attention"
    visit support.link
    refute_includes_text "Mentioned you"

    # Assignment is the louder of the two when both are true.
    sign_in "morgan@example.com"
    post_form "/actions/assign_record", record_id: bug.id, assignee_id: ana.id, comment: "Over to you"
    post_form "#{bug.link}/comments", body: "One more thing @ana-lima — the card reader too."
    follow_redirect! while last_response.redirect?
    sign_in "ana@example.com"
    visit support.link
    assert_includes_text "Assigned to you"
    refute_includes_text "Mentioned you"
    get "/dashboard"
    assert_includes_text %(<span class="tile-badge">1), "and it is one thing waiting, not two"
  end

  def test_a_mention_only_reaches_the_team_and_never_the_writer
    sign_up
    token = invite_member("Ana Lima", "ana@example.com")
    accept_invite(token)
    sign_in "morgan@example.com"
    post_form "/actions/create_record", binder_id: binder("clients").id, title: "Harbor Coffee Co.",
                                        body: "Ask @morgan about the roaster, and email priya@harbor.test."
    harbor = record("Harbor Coffee Co.")

    assert_empty Mention.where(record_id: harbor.id), "you can't mention yourself into your own inbox"
    assert_empty mails_to("morgan@example.com")

    # An address is not a mention, and neither is a name nobody answers to.
    post_form "#{harbor.link}/comments", body: "Chasing @nobody, cc priya@harbor.test"
    follow_redirect! while last_response.redirect?
    assert_empty Mention.where(record_id: harbor.id)

    # A description mentions as surely as a comment does.
    post_form "/actions/update_record", id: harbor.id, body: "Handing the roaster to @ana."
    follow_redirect! while last_response.redirect?
    ana = User.find_by!(email: "ana@example.com")
    assert Mention.exists?(record_id: harbor.id, user_id: ana.id)
    assert_includes mails_to("ana@example.com").last.body, "Handing the roaster"
  end
end
