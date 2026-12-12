# frozen_string_literal: true

require "net/smtp"

module Binders
  # Plain-text email with no extra gems.
  #
  #   SMTP_URL=smtp://user:pass@smtp.example.com:587   send for real (STARTTLS when offered)
  #   MAIL_FROM="Binders <hello@example.com>"
  #   APP_URL=https://binders.example.com              used to build links in emails
  #
  # Without SMTP_URL, mail is written to data/mail/ and listed at /dev/mail,
  # so invites work on a laptop. In tests it's kept in `Mailer.deliveries`.
  module Mailer
    Mail = Data.define(:to, :subject, :body, :sent_at)

    module_function

    def deliveries = @deliveries ||= []
    def from = ENV.fetch("MAIL_FROM", "Binders <no-reply@#{URI(app_url).host || "localhost"}>")
    def app_url = ENV.fetch("APP_URL", "http://localhost:4567")
    def outbox = File.join(File.dirname(Binders.uploads_dir), "mail")
    def url(path) = "#{app_url.chomp("/")}#{path}"

    def deliver(to:, subject:, body:)
      mail = Mail.new(to.to_s.strip, subject.to_s.tr("\r\n", "  "), body.to_s, Time.current)
      return mail if mail.to.empty?
      if ENV["RACK_ENV"] == "test" then deliveries << mail
      elsif ENV["SMTP_URL"].present? then smtp(mail)
      else write_outbox(mail)
      end
      mail
    rescue StandardError => e
      warn "[mailer] #{e.class}: #{e.message}"
      mail
    end

    # Tells people about a change, skipping whoever made it.
    def notify(users, subject:, body:, link: nil)
      Array(users).compact.uniq.reject { _1.id == Current.user&.id }.each do |u|
        deliver(to: u.email, subject:, body: [body, link && "Open it: #{url(link)}"].compact.join("\n\n"))
      end
    end

    def smtp(mail)
      uri = URI(ENV["SMTP_URL"])
      message = <<~MSG
        From: #{from}
        To: #{mail.to}
        Subject: #{mail.subject}
        Date: #{mail.sent_at.rfc2822}
        Message-ID: <#{SecureRandom.uuid}@#{uri.host}>
        MIME-Version: 1.0
        Content-Type: text/plain; charset=UTF-8

        #{mail.body}
      MSG
      smtp = Net::SMTP.new(uri.host, uri.port || 587)
      smtp.enable_starttls_auto if smtp.respond_to?(:enable_starttls_auto)
      user, pass = [uri.user, uri.password].map { _1 && URI.decode_www_form_component(_1) }
      smtp.start(uri.host, user, pass, user ? :login : nil) do |s|
        s.send_message(message, from[/<([^>]+)>/, 1] || from, mail.to)
      end
    end

    def write_outbox(mail)
      FileUtils.mkdir_p(outbox)
      name = "#{mail.sent_at.strftime("%Y%m%d-%H%M%S")}-#{SecureRandom.hex(3)}.json"
      File.write(File.join(outbox, name), JSON.pretty_generate(mail.to_h))
      warn "[mailer] wrote “#{mail.subject}” for #{mail.to} to #{outbox}"
    end

    def recent(limit = 30)
      Dir[File.join(outbox, "*.json")].max_by(limit) { File.mtime(_1) }.map do |f|
        data = JSON.parse(File.read(f))
        sent = (Time.parse(data["sent_at"].to_s) rescue nil) || File.mtime(f)
        Mail.new(data["to"], data["subject"], data["body"], sent)
      end
    end
  end
end
