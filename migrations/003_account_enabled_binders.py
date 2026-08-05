"""Account-enabled binders: let a card become an identity source.

Adds three nullable, additive columns (all IF-NOT-EXISTS-safe via
`add_fields`, so re-applying on a DB that already has them is a no-op):

  - WorkspaceMember.card    — the card representing an account-holder
  - Binder.accounts_enabled — off | agent | client
  - Invite.card             — links a card "Send Invite" to its card

No data backfill: existing memberships/binders/invites default correctly
(card = NULL, accounts_enabled = "off").
"""

from peewee import CharField, ForeignKeyField

from models import Binder, Card, Invite, WorkspaceMember, _column_exists


def migrate(migrator, database, **kwargs):
    # peewee-migrate replays every already-applied migration in "fake" mode to
    # rebuild the migrator's ORM state, with Database.execute_sql mocked out.
    # A real _column_exists probe returns a Mock there and blows up, so under
    # fake we skip the probe and just register the fields.
    fake = bool(kwargs.get("fake"))

    def missing(table: str, column: str) -> bool:
        return True if fake else not _column_exists(table, column)

    # Guard each ALTER: on a freshly built DB migration 001 creates every table
    # from the live models, so these columns already exist and SQLite would
    # raise "duplicate column name". On an older DB that predates them, the
    # columns are missing and get added here.
    if missing("workspacemember", "card_id"):
        migrator.add_fields(
            WorkspaceMember,
            card=ForeignKeyField(
                Card, backref="account_memberships", null=True, on_delete="SET NULL"
            ),
        )
    if missing("binder", "accounts_enabled"):
        migrator.add_fields(
            Binder,
            accounts_enabled=CharField(default="off"),
        )
    if missing("invite", "card_id"):
        migrator.add_fields(
            Invite,
            card=ForeignKeyField(
                Card, backref="invites", null=True, on_delete="CASCADE"
            ),
        )


def rollback(migrator, database, **kwargs):
    migrator.remove_fields(WorkspaceMember, "card")
    migrator.remove_fields(Binder, "accounts_enabled")
    migrator.remove_fields(Invite, "card")
