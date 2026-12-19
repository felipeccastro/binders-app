# frozen_string_literal: true

module Binders
  # The numbers behind the omnibar's `chart` blocks.
  #
  # The model picks the grouping and the filters; the counts are always tallied
  # here, through the same visibility scopes a records block uses. So a chart
  # can't show figures the person isn't allowed to see — or figures the model
  # invented.
  #
  # Colour follows identity, not rank: when a vocabulary fits the palette (a
  # binder's "feature, bug, help") a label keeps its colour whether or not the
  # others are on screen, so filtering never repaints the slices that survive.
  # Longer vocabularies and free-form labels (assignees, binders) take slots in
  # list order instead.
  module Charts
    SLOTS = 5                 # categorical colour slots (validated palette)
    MAX_SEGMENTS = 6          # a donut stops being readable past six
    NEUTRAL = ["other", "untagged", "unassigned", "none"].freeze
    GROUPINGS = %w[status tag priority assignee binder].freeze

    SIZE, R, STROKE, GAP = 200.0, 54.0, 20.0, 2.0 # viewBox, ring radius, width, segment gap
    LABEL_R = R + STROKE / 2 + 12

    Chart = Data.define(:group_by, :title, :filters, :binder, :slices, :total, :records, :unit, :note) do
      def entity = "records"
      def link = binder&.link || "/dashboard"
    end

    Slice = Data.define(:label, :value, :share, :slot, :dash, :offset, :x, :y, :anchor) do
      def percent = (share * 100).round
      # Vocabulary labels ("in_progress") read better humanized; a person's or
      # binder's name is already written the way they write it.
      def display = label.match?(/\A[a-z0-9_]+\z/) ? label.humanize : label
      def title = "#{display}: #{value} (#{percent}%)"
      def neutral? = slot.nil?
    end

    module_function

    def circumference = 2 * Math::PI * R

    # Which groupings make sense here. Without a workflow there are no statuses
    # to slice by; inside one binder, grouping by binder says nothing.
    def groupings(binder = nil)
      return GROUPINGS unless binder
      GROUPINGS - [("status" unless binder.workflow?), "binder"].compact
    end

    def build(m, group_by, filters = {}, title: nil)
      filters = filters.to_h.stringify_keys
      binder = Actions.binder_from(m, filters["binder"])
      allowed = groupings(binder)
      unless allowed.include?(group_by)
        raise ArgumentError, "#{binder&.name || "Records"} can't be grouped by #{group_by.inspect}. Group them by #{allowed.join(", ")}."
      end
      records = Actions.query(m, "records", filters.except("limit", "order")).limit(2000).to_a
      counts = tally(records, group_by)
      entries = segments(counts, vocabulary(binder, group_by))
      total = entries.sum { _1[1] }
      multi = group_by == "tag" && total != records.size
      unit = unit_for(binder, records.size)
      Chart.new(group_by:, title: title.presence || default_title(binder, group_by), filters:, binder:,
                slices: geometry(entries, total), total:, records: records.size,
                unit: multi ? "tags" : unit,
                note: multi ? "#{records.size} #{unit} · a record can carry more than one tag" : nil)
    end

    def default_title(binder, group_by) = "#{binder&.name || "Records"} by #{group_by}"
    def unit_for(binder, n) = binder ? binder.units(n) : "record".pluralize(n)

    def tally(records, group_by)
      records.each_with_object(Hash.new(0)) do |r, counts|
        case group_by
        when "tag"
          r.tag_list.empty? ? counts["untagged"] += 1 : r.tag_list.each { counts[_1] += 1 }
        when "assignee" then counts[r.assignee&.name || "unassigned"] += 1
        when "binder" then counts[r.binder&.name || "none"] += 1
        else counts[r.public_send(group_by).to_s.presence || "none"] += 1
        end
      end
    end

    # A binder's own vocabulary, in the order it wrote it, so colours and
    # legend rows keep their place as filters change.
    def vocabulary(binder, group_by)
      case group_by
      when "status" then binder&.status_list
      when "tag" then binder&.tag_vocabulary.presence
      when "priority" then ::Record::PRIORITIES
      end
    end

    # [label, value, slot] in drawing order: coloured slices first (vocabulary
    # order, else biggest first), then "other", then the neutral buckets.
    #
    # With more groups than colours the *biggest* keep their own slice and the
    # tail becomes "other" — picked by size, but still drawn and coloured in
    # vocabulary order so a label keeps its place.
    def segments(counts, vocab)
      neutral, named = counts.keys.partition { NEUTRAL.include?(_1) }
      ranked = named.sort_by { [-counts[_1], _1] }
      order = vocab.presence ? named.sort_by { [vocab.index(_1) || vocab.size, _1] } : ranked
      room = [SLOTS, MAX_SEGMENTS - neutral.size].min.clamp(1, SLOTS)
      biggest = named.size > room ? ranked.first(room - 1) : named
      kept = order.select { biggest.include?(_1) }
      slots = slot_map(kept, vocab.presence)
      entries = kept.map { [_1, counts[_1], slots[_1]] }
      entries << ["other", (named - kept).sum { counts[_1] }, nil] if (named - kept).any?
      entries + neutral.map { [_1, counts[_1], nil] }
    end

    def slot_map(labels, vocab)
      stable = vocab && vocab.size <= SLOTS && labels.all? { vocab.include?(_1) }
      return labels.to_h { [_1, vocab.index(_1) + 1] } if stable
      labels.each_with_index.to_h { |l, i| [l, i + 1] }
    end

    # Ring geometry for the stroke-dash donut, plus where each direct label goes.
    def geometry(entries, total)
      c, offset = circumference, 0.0
      gap = entries.size > 1 ? GAP : 0.0
      entries.map do |label, value, slot|
        share = total.zero? ? 0.0 : value.to_f / total
        length = share * c
        angle = ((offset + length / 2) / c) * 2 * Math::PI - Math::PI / 2
        x, y = SIZE / 2 + LABEL_R * Math.cos(angle), SIZE / 2 + LABEL_R * Math.sin(angle)
        slice = Slice.new(label:, value:, share:, slot:,
                          dash: [length - gap, 0.6].max.round(2), offset: offset.round(2),
                          x: x.round(1), y: (y + 3.5).round(1), # +3.5 centres 10px text on the ray
                          anchor: Math.cos(angle) > 0.25 ? "start" : (Math.cos(angle) < -0.25 ? "end" : "middle"))
        offset += length
        slice
      end
    end

    # Direct labels on the ring: always for a handful of slices, only the big
    # ones once it gets crowded. The legend carries every number regardless.
    def direct_label?(slices, slice) = slice.share >= (slices.size <= 4 ? 0.04 : 0.12)
  end
end
