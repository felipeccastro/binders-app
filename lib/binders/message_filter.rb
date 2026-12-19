# frozen_string_literal: true

module Binders
  # A guest writing back to the team, triaged on the way in.
  #
  # Nothing is ever sent from a record to its contact — the only mail the app
  # sends is a notification to the people who already follow the record — so
  # this is one direction only: a message arrives, and an urgent one says so,
  # loudly enough that the team sees it in the subject line. The verdict is
  # stored on the comment for audit.
  module MessageFilter
    Verdict = Data.define(:level, :note) # level: pass | warn

    URGENT = /\b(urgent|asap|emergency|down|broken|immediately|lawyer|cancel)\b/i

    module_function

    def check(body)
      body.match?(URGENT) ? Verdict.new("warn", "marked urgent") : Verdict.new("pass", nil)
    end

    def receive(m, record, body)
      verdict = check(body)
      msg = record.comments.create!(org_id: record.org_id, user: m.user, kind: "email_in", body:, status: "sent",
                                    filter_verdict: verdict.level, filter_note: verdict.note)
      prefix = verdict.level == "warn" ? "Urgent message" : "Message"
      Mailer.notify(record.listeners(except: m.user), subject: "#{prefix} about #{record.title}", body:, link: "#{record.link}#comments")
      msg
    end
  end
end
