# frozen_string_literal: true

module Binders
  # Public intake forms. A binder with its form open takes one record from
  # anyone with the link — a customer reporting something, a prospect asking to
  # be called, an employee filing a request — without an account and without
  # reading anything the binder holds.
  #
  # Submissions don't go through Actions: there is no membership to check a role
  # against. They go through here instead, which whitelists the fields, holds
  # them to the binder's own vocabulary, and refuses anything that didn't come
  # from a form this server issued.
  module Forms
    class Rejected < StandardError; end

    # A form carries a signed token naming its binder and the moment it was
    # drawn. Anything older than a day is stale, and anything filled in faster
    # than a person can read it wasn't filled in by one.
    MAX_AGE = 24 * 3600
    MIN_FILL = 2
    LIMITS = { title: 200, body: 5_000, email: 200 }.freeze
    HONEYPOT = "website"

    module_function

    def verifier = @verifier ||= ActiveSupport::MessageVerifier.new(Binders.secret, digest: "SHA256", serializer: JSON)

    def token(binder) = verifier.generate({ "binder" => binder.id, "at" => Time.current.to_i })

    def binder_for(token)
      data = verifier.verified(token.to_s) or raise Rejected, "This form has expired — reload the page and try again."
      age = Time.current.to_i - data["at"].to_i
      raise Rejected, "This form has expired — reload the page and try again." if age > MAX_AGE
      raise Rejected, "That was quick — take another moment and send it again." if age < MIN_FILL
      ::Binder.form_open.find_by(id: data["binder"]) or raise Rejected, "This form is closed."
    end

    # What the form asks for: the title always, and then only what the binder
    # has switched on. A stranger doesn't set priority, status or an assignee.
    def fields(binder)
      fields = [::Record.field_named(:title), ::Record.field_named(:body).with(label: "Details", hint: nil)]
      fields << ::Record.field_named(:tags).with(options: binder.tag_vocabulary) if binder.tag_vocabulary.any?
      fields << ::Record.field_named(:email).with(label: "Your email", hint: "so we can get back to you") if binder.has?("email")
      fields
    end

    # One record, from a stranger. Returns nil when the honeypot was filled —
    # the submitter is told the same thing either way.
    def submit(binder, params)
      params = params.to_h.stringify_keys
      return nil if params[HONEYPOT].present?
      allowed = fields(binder).map { _1.name.to_s }
      attrs = params.slice(*allowed).transform_values { _1.is_a?(Array) ? _1.join(", ") : _1.to_s.strip }
      LIMITS.each { |name, max| attrs[name.to_s] = attrs[name.to_s].first(max) if attrs[name.to_s] }
      raise Rejected, "A title is required." if attrs["title"].blank?

      record = ::Record.new(attrs.merge(org_id: binder.org_id, binder_id: binder.id, source: "public form"))
      record.save!
      record.log_event("note", note: "Submitted through the public form")
      Mailer.notify(record.team_users, subject: "New #{binder.unit} from the form: #{record.title}",
                                       body: record.body.to_s.truncate(500), link: record.link)
      record
    end
  end
end
