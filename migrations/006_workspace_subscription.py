"""Billing: one `subscription` row per workspace, mirroring Stripe.

Adds the table only — no data fixup. Workspaces without a row are on Free by
definition, and services/billing.py::for_workspace creates the row lazily the
first time someone opens Billing or starts a checkout. That keeps this
migration safe to apply against a database whose workspaces have never seen
Stripe (all of them, today).

`create_model` goes through peewee's `create_table(safe=True)`, so re-applying
on a database that already has the table is a no-op.
"""

from models import Subscription


def migrate(migrator, database, **kwargs):
    migrator.create_model(Subscription)


def rollback(migrator, database, **kwargs):
    migrator.remove_model(Subscription)
