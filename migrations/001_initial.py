"""Initial schema: all application tables plus the full-text search index.

Authored for peewee-migrate. `create_model` uses peewee's `create_table`
(safe=True / IF NOT EXISTS), so applying this on a pre-existing SQLite database
is a no-op for the tables and simply records the migration — the existing
`app.db` is adopted without data loss.

The search index is backend-specific: SQLite uses an FTS5 virtual table; Postgres
uses a regular table with a `tsvector` column and a GIN index. services/search.py
maintains and queries whichever one is live.
"""

from peewee import PostgresqlDatabase

from models import (
    Activity,
    Attachment,
    Automation,
    Binder,
    Card,
    CardLink,
    ChatMessage,
    ChatThread,
    Comment,
    Dashboard,
    FieldDef,
    FieldValue,
    Form,
    Invite,
    Notification,
    PasswordReset,
    Status,
    Tag,
    User,
    View,
    Workspace,
    WorkspaceMember,
)

# Dependency order: a table is created after everything its foreign keys point
# at, so Postgres can add the constraints inline.
MODELS = [
    User,
    Workspace,
    WorkspaceMember,
    Binder,
    Status,
    # Tag postdates this migration (it arrives in 002), but Card is built from
    # the live model and so carries an inline REFERENCES "tag" — Postgres
    # rejects that unless the table already exists. Create it here; 002's
    # create_model(Tag) is then an IF-NOT-EXISTS no-op.
    Tag,
    Card,
    FieldDef,
    FieldValue,
    CardLink,
    Activity,
    Comment,
    Attachment,
    Notification,
    Dashboard,
    View,
    Form,
    Invite,
    PasswordReset,
    ChatThread,
    ChatMessage,
    Automation,
]

_SQLITE_SEARCH = """
CREATE VIRTUAL TABLE IF NOT EXISTS search_index USING fts5(
    title,
    description,
    comments,
    workspace_id UNINDEXED,
    binder_id    UNINDEXED,
    card_id      UNINDEXED,
    tokenize='porter unicode61'
)
"""

_PG_SEARCH_TABLE = """
CREATE TABLE IF NOT EXISTS search_index (
    card_id      integer PRIMARY KEY,
    binder_id    integer NOT NULL,
    workspace_id integer NOT NULL,
    title        text NOT NULL DEFAULT '',
    description  text NOT NULL DEFAULT '',
    comments     text NOT NULL DEFAULT '',
    doc          tsvector
)
"""
_PG_SEARCH_GIN = "CREATE INDEX IF NOT EXISTS search_index_doc_gin ON search_index USING gin(doc)"
_PG_SEARCH_WS = "CREATE INDEX IF NOT EXISTS search_index_ws ON search_index (workspace_id)"


def migrate(migrator, database, **kwargs):
    for model in MODELS:
        migrator.create_model(model)

    if isinstance(database, PostgresqlDatabase):
        migrator.sql(_PG_SEARCH_TABLE)
        migrator.sql(_PG_SEARCH_GIN)
        migrator.sql(_PG_SEARCH_WS)
    else:
        migrator.sql(_SQLITE_SEARCH)


def rollback(migrator, database, **kwargs):
    migrator.sql("DROP TABLE IF EXISTS search_index")
    for model in reversed(MODELS):
        migrator.remove_model(model)
