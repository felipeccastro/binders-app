"""Add Attachment.storage_backend, so B2-backed uploads can be told apart
from locally-stored ones (see services/storage.py).

Existing rows all predate B2 support, so the column default of "local" is
exactly right for them without a data fixup — `add_fields` is IF-NOT-EXISTS
-safe, so applying this on a database that predates the column simply adds
it with that default.
"""

from peewee import CharField

from models import Attachment, _column_exists


def migrate(migrator, database, **kwargs):
    # peewee-migrate replays applied migrations in "fake" mode with
    # Database.execute_sql mocked out, to rebuild the migrator's ORM state.
    # A real _column_exists probe returns a Mock there, so skip it under fake
    # and just register the field.
    fake = bool(kwargs.get("fake"))
    if fake or not _column_exists("attachment", "storage_backend"):
        migrator.add_fields(
            Attachment,
            storage_backend=CharField(default="local"),
        )


def rollback(migrator, database, **kwargs):
    migrator.remove_fields(Attachment, "storage_backend")
