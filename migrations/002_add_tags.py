"""Add the per-binder Tag model and a Card.tag foreign key.

Tags mirror Status: a per-binder, ordered, colored label used as a second
grouping dimension. A card carries at most one tag (nullable FK, SET NULL on
delete). `create_model` / `add_fields` are IF-NOT-EXISTS-safe, so applying this
on a database that predates tags simply adds the table and column.
"""

from peewee import ForeignKeyField

from models import Card, Tag, _column_exists


def migrate(migrator, database, **kwargs):
    # peewee-migrate replays applied migrations in "fake" mode with
    # Database.execute_sql mocked out, to rebuild the migrator's ORM state.
    # A real _column_exists probe returns a Mock there, so skip it under fake
    # and just register the field.
    fake = bool(kwargs.get("fake"))

    # create_model is IF-NOT-EXISTS-safe. The Card.tag column, however, is
    # already present on a freshly built DB (migration 001 creates every table
    # from the live models, which now include Card.tag), so guard the ALTER —
    # SQLite raises "duplicate column name" otherwise.
    migrator.create_model(Tag)
    if fake or not _column_exists("card", "tag_id"):
        migrator.add_fields(
            Card,
            tag=ForeignKeyField(
                Tag, backref="cards", null=True, on_delete="SET NULL"
            ),
        )


def rollback(migrator, database, **kwargs):
    migrator.remove_fields(Card, "tag")
    migrator.remove_model(Tag)
