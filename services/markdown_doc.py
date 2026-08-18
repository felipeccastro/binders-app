"""The Markdown view: serialize a binder to one Markdown document, and apply an
edited document back to the cards.

Document grammar
----------------
    # Tag Name            → groups the cards that follow (created if new).
    ## Card Title         → a card.
    <body markdown…>      → the card's description (verbatim markdown: headings,
                            bold, lists — whatever renders nicely).
    key = value           → a field on the card.

``status`` is a system field, managed on the board and in the card detail, so it
is not written into the document — a `status = …` line you type yourself is
still applied.

`key = value` reserved keys map to built-ins: ``status`` and ``assignee``
(name/email/"me"). Any other ``key`` is matched to a custom field by name; a
line whose key resolves to no field or built-in is treated as ordinary
description text, so prose containing "=" is safe. A binder's date fields
(e.g. "Due date") round-trip as ordinary custom fields.

Descriptions are authored in a rich-text field, so they're stored as HTML. This
document is plain text: they're converted to Markdown on the way out
(services.markdown.html_to_markdown) and land back as Markdown on the way in. An
inline pasted image would be tens of KB of base64, so it appears as a short
`![alt](inline-image-1)` token and is restored on apply — delete the line and
the image goes with it, leave it alone and it survives.

Sync semantics: cards are matched to rows by title (case-insensitive). A titled
block with no match is created; a matched card is updated (its tag, description,
order, and any field/status/assignee/due lines present). A card whose ``##``
block is REMOVED from the document is archived. Because matching is by title,
moving a card under a different ``# heading`` (its title still present) just
re-tags it — it is NOT archived. The set of ``# headings`` is the binder's tag
set (rename in place, add, remove, reorder); editing a header never removes a
card's title, so retagging never archives. Individual field lines are applied
when present and left untouched when omitted.
"""

from __future__ import annotations

import datetime
import re

from models import Card, FieldDef, Tag, db
from services.activity import record as record_activity
from services.fields import (
    display_value,
    get_values_for_card,
    list_fields,
    option_lookup,
)
from services import search
from services.markdown import html_to_markdown, restore_inline_images

# Field types a person can type in the document. relation/formula/rollup are
# computed or link-managed and can't be set from text.
_SETTABLE = {"text", "textarea", "number", "date", "select", "multi_select", "checkbox"}
_RESERVED = {"status", "assignee"}
_NO_TAG_LABELS = {"", "(no tag)", "no tag", "(none)", "untagged"}

_HEADING_RE = re.compile(r"^(#{1,6})[ \t]+(.*\S)\s*$")


# ---------------------------------------------------------------------------
# Serialize: binder → markdown
# ---------------------------------------------------------------------------


def _field_line(field: FieldDef, fv) -> str | None:
    val = display_value(field, fv)
    if field.type == "checkbox":
        return f"{field.name} = yes" if val else None
    if val in (None, "", []):
        return None
    if field.type == "select":
        opt = option_lookup(field).get(val)
        return f"{field.name} = {opt['label'] if opt else val}"
    if field.type == "multi_select":
        look = option_lookup(field)
        labels = [(look.get(v) or {}).get("label", v) for v in val]
        labels = [str(x) for x in labels if x not in (None, "")]
        return f"{field.name} = {', '.join(labels)}" if labels else None
    if field.type == "date":
        return f"{field.name} = {val.isoformat() if hasattr(val, 'isoformat') else val}"
    if field.type == "number":
        if isinstance(val, float) and val.is_integer():
            val = int(val)
        return f"{field.name} = {val}"
    return f"{field.name} = {val}"


def _card_block(card: Card, fields: list[FieldDef], values: dict[int, object]) -> str:
    lines = [f"## {card.title}"]
    # Descriptions are written in a rich-text field, so they're usually HTML.
    # This document is plain text — convert, never show the markup.
    desc = html_to_markdown(card.description_md or "")
    if desc:
        lines.append("")
        lines.append(desc)
    meta: list[str] = []
    # Status is a system field, owned by the board and the card detail — it's
    # never written into the document (a typed `status =` line still applies).
    if card.assignee_id and card.assignee:
        meta.append(f"assignee = {card.assignee.name}")
    for f in fields:
        if f.type not in _SETTABLE:
            continue
        line = _field_line(f, values.get(f.id))
        if line:
            meta.append(line)
    if meta:
        lines.append("")
        lines.extend(meta)
    return "\n".join(lines)


def serialize_binder(binder) -> str:
    """Render a binder's non-archived cards as one Markdown document, grouped by
    tag (tag order, untagged last), cards in view order within each group."""
    tags = list(
        Tag.select().where(Tag.binder == binder).order_by(Tag.position, Tag.id)
    )
    fields = list_fields(binder)
    cards = list(
        Card.select()
        .where((Card.binder == binder) & (Card.archived_at.is_null(True)))
        .order_by(Card.position, Card.id)
    )
    values_by_card = {c.id: get_values_for_card(c) for c in cards}

    by_tag: dict[int | None, list[Card]] = {t.id: [] for t in tags}
    by_tag[None] = []
    for c in cards:
        by_tag.setdefault(c.tag_id, []).append(c)

    has_tags = bool(tags)
    chunks: list[str] = []

    # Every tag is emitted as a `# heading` — even with no cards — so the
    # document shows the complete tag set. Editing these headings (rename, add,
    # remove, reorder) is how you edit the binder's tags (see apply_document).
    for t in tags:
        chunks.append(f"# {t.name}")
        for c in by_tag.get(t.id, []):
            chunks.append(_card_block(c, fields, values_by_card.get(c.id, {})))

    untagged = by_tag.get(None, [])
    if untagged:
        if has_tags:
            chunks.append("# (no tag)")
        for c in untagged:
            chunks.append(_card_block(c, fields, values_by_card.get(c.id, {})))

    return ("\n\n".join(chunks)).strip() + ("\n" if chunks else "")


# ---------------------------------------------------------------------------
# Parse: markdown → structured cards
# ---------------------------------------------------------------------------


def _parse(text: str, binder) -> tuple[list[dict], list[str]]:
    """Return (cards, tag_headings). tag_headings is the ordered, de-duplicated
    list of `# ` headings — the document's declared tag set."""
    settable = {
        f.name.strip().lower(): f
        for f in list_fields(binder)
        if f.type in _SETTABLE
    }
    cards: list[dict] = []
    tag_headings: list[str] = []
    seen_headings: set[str] = set()
    current_tag: str | None = None
    card: dict | None = None
    desc_lines: list[str] = []

    def flush() -> None:
        nonlocal card, desc_lines
        if card is not None:
            card["description"] = "\n".join(desc_lines).strip()
            cards.append(card)
        card = None
        desc_lines = []

    for raw in text.splitlines():
        m = _HEADING_RE.match(raw)
        level = len(m.group(1)) if m else 0
        if level == 1:
            flush()
            name = m.group(2).strip()
            if name.strip().lower() in _NO_TAG_LABELS:
                current_tag = None
            else:
                current_tag = name
                low = name.strip().lower()
                if low not in seen_headings:
                    seen_headings.add(low)
                    tag_headings.append(name.strip())
            continue
        if level == 2:
            flush()
            card = {
                "tag_name": current_tag,
                "title": m.group(2).strip(),
                "description": "",
                "status_name": None,
                "assignee": None,
                "fields": {},
            }
            continue
        if card is None:
            # Text before the first card (and not a tag heading) is ignored.
            continue
        # Field line? Only when the key resolves to a built-in or real field —
        # otherwise it's just description prose that happens to contain "=".
        if "=" in raw:
            key, _, val = raw.partition("=")
            key = key.strip()
            val = val.strip()
            low = key.lower()
            if low in _RESERVED:
                if low == "status":
                    card["status_name"] = val
                else:  # assignee
                    card["assignee"] = val
                continue
            fdef = settable.get(low)
            if fdef is not None:
                if fdef.type == "multi_select":
                    card["fields"][fdef.name] = [
                        p.strip() for p in val.split(",") if p.strip()
                    ]
                else:
                    card["fields"][fdef.name] = val
                continue
        # Otherwise: description body (kept verbatim so markdown survives).
        desc_lines.append(raw)

    flush()
    return cards, tag_headings


# ---------------------------------------------------------------------------
# Tag resolution
# ---------------------------------------------------------------------------


_TAG_PALETTE = ["blue", "green", "orange", "purple", "pink", "red"]


def _sync_tags(binder, headings: list[str]) -> dict[str, Tag]:
    """Make the binder's tag set match the document's `# headings`: rename in
    place, reorder, and create missing. A heading with no name match is paired
    positionally with an unmatched existing tag and treated as a RENAME (keeping
    that tag's colour and its cards) rather than delete-and-recreate. Any tag
    left unpaired is dropped later (after cards are reassigned). Returns
    {lower_name: Tag}."""
    existing = list(
        Tag.select().where(Tag.binder == binder).order_by(Tag.position, Tag.id)
    )
    by_low: dict[str, Tag] = {(t.name or "").strip().lower(): t for t in existing}
    heading_lows = {h.strip().lower() for h in headings}

    # Rename: pair tags with no surviving heading ↔ headings with no tag, in order.
    orphan_tags = [t for t in existing if (t.name or "").strip().lower() not in heading_lows]
    new_headings = [h for h in headings if h.strip().lower() not in by_low]
    for tag, new_name in zip(orphan_tags, new_headings):
        by_low.pop((tag.name or "").strip().lower(), None)
        tag.name = new_name.strip()
        tag.save()  # persist the rename now (the reorder pass may not re-save it)
        by_low[new_name.strip().lower()] = tag

    out: dict[str, Tag] = {}
    for pos, name in enumerate(headings):
        low = name.strip().lower()
        t = by_low.get(low)
        if t is None:
            color = _TAG_PALETTE[len(by_low) % len(_TAG_PALETTE)]
            t = Tag.create(binder=binder, name=name.strip(), color=color, position=pos)
            by_low[low] = t
        elif t.position != pos or (t.name or "") != name.strip():
            t.position = pos
            t.name = name.strip()
            t.save()
        out[low] = t
    return out


# ---------------------------------------------------------------------------
# Apply: markdown → cards (full sync)
# ---------------------------------------------------------------------------


def apply_document(binder, text: str, actor, role: str) -> dict:
    """Reconcile the binder's cards to the edited document. See module docstring
    for the sync rules. Returns {created, updated, archived, warnings}."""
    from services import ai_actions  # create_card/update_card reuse

    workspace = binder.workspace
    parsed, tag_headings = _parse(text or "", binder)

    result = {"created": 0, "updated": 0, "archived": 0, "warnings": []}

    existing = list(
        Card.select().where(
            (Card.binder == binder) & (Card.archived_at.is_null(True))
        )
    )
    by_title: dict[str, list[Card]] = {}
    for c in existing:
        by_title.setdefault((c.title or "").strip().lower(), []).append(c)

    used: set[int] = set()
    ordered_ids: list[int] = []

    with db.atomic():
        # The document's headings ARE the binder's tag set: create/reorder to
        # match, then (after cards are reassigned) drop any tag no longer listed.
        tag_by_name = _sync_tags(binder, tag_headings)

        for pc in parsed:
            if not pc["title"]:
                continue
            tn = (pc["tag_name"] or "").strip().lower()
            tag = tag_by_name.get(tn) if tn else None
            match = next(
                (c for c in by_title.get(pc["title"].strip().lower(), []) if c.id not in used),
                None,
            )
            if match is not None:
                used.add(match.id)
                # An inline image left in place round-trips back to its real
                # data: URI; one whose line the author deleted stays deleted.
                description = restore_inline_images(
                    pc["description"], match.description_md or ""
                )
                kwargs = {"card_id": match.id, "description": description}
                if pc["status_name"]:
                    kwargs["status_name"] = pc["status_name"]
                if pc["assignee"] is not None:
                    kwargs["assignee"] = pc["assignee"]
                if pc["fields"]:
                    kwargs["fields"] = pc["fields"]
                r = ai_actions.update_card(workspace, actor, role, **kwargs)
                if r.get("error"):
                    result["warnings"].append(r["error"])
                    continue
                Card.update(tag=tag).where(Card.id == match.id).execute()
                result["warnings"].extend(r.get("field_warnings", []))
                result["updated"] += 1
                ordered_ids.append(match.id)
            else:
                r = ai_actions.create_card(
                    workspace, actor, role,
                    binder_name=binder.name,
                    title=pc["title"],
                    description=pc["description"],
                    status_name=pc["status_name"],
                    assignee=pc["assignee"] or None,
                    fields=pc["fields"] or None,
                )
                if r.get("error"):
                    result["warnings"].append(r["error"])
                    continue
                cid = r["card_id"]
                Card.update(tag=tag).where(Card.id == cid).execute()
                result["warnings"].extend(r.get("field_warnings", []))
                result["created"] += 1
                ordered_ids.append(cid)

        # A card whose ## block is REMOVED from the document is archived. This
        # is keyed on the card title, so moving a card under a different # tag
        # heading (its title still present) just re-tags it — it is not archived.
        # Editing a # heading likewise never removes a card's title, so retagging
        # never archives.
        now = datetime.datetime.now()
        for c in existing:
            if c.id in used:
                continue
            Card.update(archived_at=now).where(Card.id == c.id).execute()
            record_activity(c, actor, "archived", {"via": "markdown"})
            search.delete_card(c.id)
            result["archived"] += 1

        # Order follows the document.
        for pos, cid in enumerate(ordered_ids):
            Card.update(position=pos).where(Card.id == cid).execute()

        # Full sync of the tag set: drop any tag whose heading was removed.
        # Cards were already reassigned above; the FK is SET NULL regardless.
        keep = {h.strip().lower() for h in tag_headings}
        removed = 0
        for t in list(Tag.select().where(Tag.binder == binder)):
            if (t.name or "").strip().lower() not in keep:
                t.delete_instance()
                removed += 1
        if removed:
            result["tags_removed"] = removed

    return result
