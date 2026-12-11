# frozen_string_literal: true

module Binders
  # The numbers behind the omnibar's `chart` blocks.
  #
  # The model picks the entity, the grouping and the filters; the counts are
  # always tallied here, through the same visibility scopes a records block
  # uses. So a chart can't show figures the person isn't allowed to see — or
  # figures the model invented.
  #
  # Colour follows identity, not rank: when a vocabulary fits the palette
  # ("feature", "bug", "help") a label keeps its colour whether or not the
  # others are on screen, so filtering never repaints the slices that survive.
  # Longer vocabularies (statuses) and free-form labels (team members, clients)
  # take slots in list order instead.
  module Charts
    SLOTS = 5                 # categorical colour slots (validated palette)
    MAX_SEGMENTS = 6          # a donut stops being readable past six
    NEUTRAL = ["other", "untagged", "unassigned", "no client"].freeze

    SIZE, R, STROKE, GAP = 200.0, 54.0, 20.0, 2.0 # viewBox, ring radius, width, segment gap
    LABEL_R = R + STROKE / 2 + 12

    Chart = Data.define(:entity, :group_by, :title, :filters, :slices, :total, :records, :unit, :note)

    Slice = Data.define(:label, :value, :share, :slot, :dash, :offset, :x, :y, :anchor) do
      def percent = (share * 100).round
      # Vocabulary labels ("in_progress") read better humanized; a person's or
      # client's name is already written the way they write it.
      def display = label.match?(/\A[a-z0-9_]+\z/) ? label.humanize : label
      def title = "#{display}: #{value} (#{percent}%)"
      def neutral? = slot.nil?
    end

    module_function

    def circumference = 2 * Math::PI * R

    # Which groupings make sense for an entity (the enum the model is given).
    def groupings(entity)
      model = Binders.entity(entity)
      %w[status tag priority agent client].select do |g|
        case g
        when "tag" then model.method_defined?(:tag_list)
        when "priority" then model.const_defined?(:PRIORITIES)
        when "agent", "client" then model.column_names.include?("#{g}_id")
        else model.const_defined?(:STATUSES)
        end
      end
    end

    def build(m, entity, group_by, filters = {}, title: nil)
      allowed = groupings(entity)
      unless allowed.include?(group_by)
        raise ArgumentError, "#{entity} can't be grouped by #{group_by.inspect}. Group them by #{allowed.join(", ")}."
      end
      model = Binders.entity(entity)
      records = Actions.query(m, entity, filters.except("limit", "order")).limit(2000).to_a
      counts = tally(records, group_by)
      entries = segments(counts, vocabulary(model, group_by))
      total = entries.sum { _1[1] }
      multi = group_by == "tag" && total != records.size
      Chart.new(entity:, group_by:, title: title.presence || default_title(entity, group_by), filters:,
                slices: geometry(entries, total), total:, records: records.size,
                unit: multi ? "tags" : entity_unit(entity, records.size),
                note: multi ? "#{records.size} #{"request".pluralize(records.size)} · a request can carry more than one tag" : nil)
    end

    def default_title(entity, group_by) = "#{entity_label(entity)} by #{group_by == "agent" ? "team member" : group_by}"
    def entity_label(entity) = entity == "agents" ? "Team" : entity.humanize
    def entity_unit(entity, n) = (entity == "agents" ? "team member" : entity.singularize).pluralize(n)

    def tally(records, group_by)
      records.each_with_object(Hash.new(0)) do |r, counts|
        case group_by
        when "tag"
          r.tag_list.empty? ? counts["untagged"] += 1 : r.tag_list.each { counts[_1] += 1 }
        when "agent", "client"
          counts[r.public_send(group_by)&.name || (group_by == "agent" ? "unassigned" : "no client")] += 1
        else
          counts[r.public_send(group_by).to_s.presence || "none"] += 1
        end
      end
    end

    def vocabulary(model, group_by)
      case group_by
      when "status" then model::STATUSES
      when "priority" then model::PRIORITIES
      when "tag" then model.const_defined?(:TAGS) ? model::TAGS : nil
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
      order = vocab ? named.sort_by { [vocab.index(_1) || vocab.size, _1] } : ranked
      room = [SLOTS, MAX_SEGMENTS - neutral.size].min.clamp(1, SLOTS)
      biggest = named.size > room ? ranked.first(room - 1) : named
      kept = order.select { biggest.include?(_1) }
      slots = slot_map(kept, vocab)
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
