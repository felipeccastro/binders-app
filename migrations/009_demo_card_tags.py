"""Fill in the missing card tags for the demo account's Clients, Product,
and Operations binders.

`migrations/008_demo_user.py` creates the demo workspace by calling
`seed_acme_saas()` directly, but that seeder never calls
`assign_random_tags()` (see `scripts/seed_sample.py`) — that pass only runs
from `scripts/seed_sample.py::main()` and `scripts/reset_test_db.py`, neither
of which touches production. So every card seeded into the demo workspace
came out with `tag_id = NULL`, which is why Clients/Product/Operations (and
every other seeded binder) show up with all cards in "Untagged".

Rather than assign random tags like `assign_random_tags()` does, this picks
a tag that actually matches each card's content: the client's plan, the
product item's nature, or the ops task's category (already recorded on the
card as a custom field, or implied by its title).

Data-only migration, no schema change — wrapped in migrator.run() so
peewee-migrate skips it during its "fake" replay of already-applied
migrations (see migrations/005_card_visits_and_pins.py). Idempotent: only
ever touches cards that don't already have a tag.
"""

from models import Binder, Card, FieldDef, FieldValue, Tag, Workspace


DEMO_WORKSPACE_SLUG = "acme-saas"

# Clients: keyed off the "Plan" custom field.
CLIENT_TAG_BY_PLAN = {
    "enterprise": "Enterprise",
    "pro": "Mid-Market",
    "basic": "SMB",
    "free": "Free",
}

# Product: keyed off the card title — no custom field captures this well.
PRODUCT_TAG_BY_TITLE = {
    "Bulk-edit cards": "Feature",
    "Saved filters per board": "Feature",
    "Public roadmap page": "Feature",
    "Webhooks v2 with retries": "Improvement",
    "Dark mode polish pass": "Improvement",
    "CSV import for cards": "Feature",
    "Per-card comments (mentions)": "Feature",
    "Templates marketplace": "Research",
    "SOC 2 Type II audit": "Research",
    "Mobile app (read-only beta)": "Feature",
    "API: bulk webhook replay": "Feature",
    "Multi-workspace SSO": "Feature",
    "Email digests (weekly)": "Feature",
}

# Operations: keyed off the "Category" custom field, mapped onto the coarser
# Infra/Security/Process/Hiring tag set.
OPS_TAG_BY_CATEGORY = {
    "Admin": "Process",
    "Security": "Security",
    "Reliability": "Infra",
    "Finance": "Process",
    "Hiring": "Hiring",
    "Infra": "Infra",
}

# Binder slug -> (tag lookup table, custom field to key off of; None means
# key off the card title instead).
BINDER_RULES = {
    "clients": (CLIENT_TAG_BY_PLAN, "Plan"),
    "product": (PRODUCT_TAG_BY_TITLE, None),
    "operations": (OPS_TAG_BY_CATEGORY, "Category"),
}


def _field_text(card: Card, field_name: str) -> str | None:
    fd = FieldDef.get_or_none(
        (FieldDef.binder == card.binder) & (FieldDef.name == field_name)
    )
    if fd is None:
        return None
    fv = FieldValue.get_or_none((FieldValue.card == card) & (FieldValue.field == fd))
    return fv.value_text if fv is not None else None


def _fill_demo_card_tags() -> None:
    workspace = Workspace.get_or_none(Workspace.slug == DEMO_WORKSPACE_SLUG)
    if workspace is None:
        return

    for binder_slug, (tag_by_key, field_name) in BINDER_RULES.items():
        binder = Binder.get_or_none(
            (Binder.workspace == workspace) & (Binder.slug == binder_slug)
        )
        if binder is None:
            continue

        tags_by_name = {
            t.name: t for t in Tag.select().where(Tag.binder == binder)
        }

        for card in Card.select().where(
            (Card.binder == binder) & (Card.tag.is_null(True))
        ):
            key = card.title if field_name is None else _field_text(card, field_name)
            if key is None:
                continue
            tag = tags_by_name.get(tag_by_key.get(key))
            if tag is None:
                continue
            card.tag = tag
            card.save()


def _clear_demo_card_tags() -> None:
    workspace = Workspace.get_or_none(Workspace.slug == DEMO_WORKSPACE_SLUG)
    if workspace is None:
        return

    for binder_slug in BINDER_RULES:
        binder = Binder.get_or_none(
            (Binder.workspace == workspace) & (Binder.slug == binder_slug)
        )
        if binder is None:
            continue
        Card.update(tag=None).where(Card.binder == binder).execute()


def migrate(migrator, database, **kwargs):
    migrator.run(_fill_demo_card_tags)


def rollback(migrator, database, **kwargs):
    migrator.run(_clear_demo_card_tags)
