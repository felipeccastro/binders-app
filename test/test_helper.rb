# frozen_string_literal: true

ENV["RACK_ENV"] = "test"
ENV["DATABASE_URL"] ||= "sqlite://data/test.db"
ENV["UPLOADS_DIR"] ||= File.expand_path("../data/test-uploads", __dir__)
require "minitest/autorun"
require "rack/test"
require_relative "../app"

ENV.delete("OPENAI_API_KEY") # tests never call the real API (app.rb may load .env)

Binders::Database.reset!

# Journey tests drive the app like a browser: sign in, follow redirects, read
# the HTML. `post_form` adds the CSRF token the same way a real form would.
class JourneyTest < Minitest::Test
  include Rack::Test::Methods

  def app = App

  def setup
    Binders::Database.truncate!
    Binders::Mailer.deliveries.clear
    Current.reset
    clear_cookies
  end

  def html = last_response.body

  def token
    get "/login" unless last_response&.body.to_s.include?("authenticity_token")
    html[/name="authenticity_token" value="([^"]+)"/, 1] || html[/name="csrf-token" content="([^"]+)"/, 1]
  end

  def post_form(path, params = {}, headers = {})
    t = token
    post path, params.merge("authenticity_token" => t), headers
  end

  def xhr_post(path, params = {}) = post_form(path, params, "HTTP_X_REQUESTED_WITH" => "XMLHttpRequest")
  def xhr_get(path, params = {}) = get(path, params, "HTTP_X_REQUESTED_WITH" => "XMLHttpRequest")

  def sign_up(name: "Morgan Reyes", email: "morgan@example.com", org: "Northwind Studio")
    get "/signup"
    post_form "/signup", name:, email:, org:, password: "password123"
    follow_redirect! while last_response.redirect?
    assert last_response.ok?, "sign up failed: #{html[0, 400]}"
  end

  def sign_in(email, password = "password123")
    clear_cookies
    get "/login"
    post_form("/login", email:, password:)
    assert_equal 302, last_response.status, "sign in failed for #{email}: #{html[0, 300]}"
    follow_redirect! while last_response.redirect?
    assert last_response.ok?, "sign in failed for #{email}"
  end

  def sign_out = (get("/"); post_form("/logout"); clear_cookies)

  def flash_text = html[%r{<flash-note[^>]*>(.*?)</flash-note>}m, 1].to_s

  # Invites a team member and returns the token from the email they got.
  def invite_member(name, email, role: "member")
    post_form("/actions/invite_member", name: name, email: email, role: role)
    follow_redirect! while last_response.redirect?
    invite_token(email)
  end

  # Invites a guest the way an admin does it: there is no button on a record,
  # so the verb is asked for through the command bar like any other.
  def invite_guest(record, email)
    get record.link
    post_form("/actions/invite_guest", record_id: record.id, email: email)
    follow_redirect! while last_response.redirect?
    invite_token(email)
  end

  def binder(slug) = ::Binder.find_by!(slug: slug)
  def record(title) = ::Record.find_by!(title: title)

  def invite_token(email)
    mail = Binders::Mailer.deliveries.reverse.find { _1.to == email } || flunk("no email to #{email}")
    mail.body[%r{/invite/([\w-]+)}, 1] || flunk("no invite link in: #{mail.body}")
  end

  # Follows the emailed link and picks a password (signs in as the invitee).
  def accept_invite(token, password = "password123")
    clear_cookies
    get "/invite/#{token}"
    assert last_response.ok?, "invite link failed"
    post_form("/invite/#{token}", password:)
    follow_redirect! while last_response.redirect?
  end

  def mails_to(email) = Binders::Mailer.deliveries.select { _1.to == email }

  # Binder pages redirect to remembered filters; land on the real page.
  def visit(path)
    get path
    follow_redirect! while last_response.redirect?
  end

  def membership(email) = User.find_by!(email:).memberships.first
  def assert_includes_text(text, msg = nil) = assert_includes(html, text, msg)
  def refute_includes_text(text, msg = nil) = refute_includes(html, text, msg)
end
