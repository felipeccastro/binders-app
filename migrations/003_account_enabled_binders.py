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

from models import Binder, Card, Invite, WorkspaceMember


def migrate(migrator, database, **kwargs):
    migrator.add_fields(
        WorkspaceMember,
        card=ForeignKeyField(
            Card, backref="account_memberships", null=True, on_delete="SET NULL"
        ),
    )
    migrator.add_fields(
        Binder,
        accounts_enabled=CharField(default="off"),
    )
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
