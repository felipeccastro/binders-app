# frozen_string_literal: true

module Binders
  # Naming someone in a description or a comment. A mention does three things:
  # it emails them, it subscribes them to the record, and it leaves a row that
  # makes the record glow on their lists until they have looked at it — the
  # binders themselves are the notification tray, so there isn't a second one.
  #
  # Handles are written the way people are already addressed: `@ana`,
  # `@ana-lima` or `@ana.lima` all reach Ana Lima. Only the staff of the
  # organization can be mentioned.
  module Mentions
    # A handle starts and ends on something alphanumeric, so the full stop that
    # ends a sentence isn't part of the name. Binders::Markdown carries the same
    # pattern for the typography; keep the two in step.
    HANDLE = /(?<![\w@])@([a-z0-9](?:[\w.-]{0,38}[a-z0-9])?)/i

    module_function

    def handles(text) = text.to_s.scan(HANDLE).flatten.map(&:downcase).uniq

    # The names one person answers to: their first name, their full name as a
    # slug, and the local part of their email address.
    def identities(user)
      [user.name.to_s.split.first, user.name.to_s.parameterize, user.email.to_s.split("@").first]
        .compact_blank.map(&:downcase).uniq
    end

    def users(org_id, text)
      found = handles(text)
      return [] if found.empty?
      ::User.assignable_in(org_id).limit(500).select { (identities(_1) & found).any? }
    end

    # Records the mentions in a piece of text, skipping whoever wrote it. Called
    # where text is written rather than where it is read, so a mention in a
    # description, a comment or an AI-filled form all land the same way.
    def record!(record, text, by: nil, comment: nil)
      users(record.org_id, text).each do |user|
        next if user.id == by&.id
        mention = ::Mention.find_or_initialize_by(record_id: record.id, user_id: user.id)
        mention.assign_attributes(org_id: record.org_id, comment_id: comment&.id, seen_at: nil)
        mention.created_at = Time.current if mention.persisted?
        mention.save!
        record.subscribe(user)
        Mailer.notify([user], subject: "#{by&.name || "Someone"} mentioned you in #{record.title}",
                              body: Markdown.plain(text).truncate(500), link: record.link)
      end
    end
  end
end
