"""Add the per-binder Tag model and a Card.tag foreign key.

Tags mirror Status: a per-binder, ordered, colored label used as a second
grouping dimension. A card carries at most one tag (nullable FK, SET NULL on
delete). `create_model` / `add_fields` are IF-NOT-EXISTS-safe, so applying this
on a database that predates tags simply adds the table and column.
"""

from peewee import ForeignKeyField

from models import Card, Tag


def migrate(migrator, database, **kwargs):
    migrator.create_model(Tag)
    migrator.add_fields(
        Card,
        tag=ForeignKeyField(
            Tag, backref="cards", null=True, on_delete="SET NULL"
        ),
    )


def rollback(migrator, database, **kwargs):
    migrator.remove_fields(Card, "tag")
    migrator.remove_model(Tag)
