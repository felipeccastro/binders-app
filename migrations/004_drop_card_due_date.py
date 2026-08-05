"""Drop the built-in Card.due_date column.

Due date stopped being a basic card attribute: binders that need a deadline
now declare a `date` custom field (the workspace templates ship one named
"Due date"). Everything that hung off the built-in went away with it — the
`due_date_reached` trigger, the `set_due_offset` action, the Overdue /
Due soon dashboard widgets, the nightly overdue + due_soon notification
scan, and the `due` view filter.

This migration also rewrites the rows those features left behind, since a
stale `due_date_reached` automation would never fire again and a stale
widget kind would silently disappear from the dashboard:

  - delete automations triggered by `due_date_reached`
  - strip `set_due_offset` out of actions_json (deleting any automation
    left with no actions at all)
  - delete `overdue` / `due_soon` notifications
  - strip `overdue` / `upcoming_due` widgets from Dashboard.widgets_json
  - strip `due` filters and `due_date` sorts from View.config_json

The column drop is raw SQL rather than ``migrator.remove_fields``: that
helper resolves the column off the live model, and Card no longer declares
the field. SQLite refuses to drop an indexed column, so the index goes
first. Everything is guarded, so re-applying on a DB that migration 001
built from the current model is a no-op.
"""

import json

from models import Automation, Dashboard, Notification, View, _column_exists, is_postgres


def _clean_automations() -> None:
    doomed: list[int] = []
    for a in Automation.select():
        if a.trigger_type == "due_date_reached":
            doomed.append(a.id)
            continue
        try:
            actions = json.loads(a.actions_json or "[]")
        except json.JSONDecodeError:
            continue
        if not isinstance(actions, list):
            continue
        kept = [x for x in actions if (x or {}).get("type") != "set_due_offset"]
        if len(kept) == len(actions):
            continue
        if not kept:
            # Its only job was setting a due date.
            doomed.append(a.id)
            continue
        a.actions_json = json.dumps(kept)
        a.save()
    if doomed:
        Automation.delete().where(Automation.id.in_(doomed)).execute()


def _clean_dashboards() -> None:
    for d in Dashboard.select():
        try:
            layout = json.loads(d.widgets_json or "{}")
        except json.JSONDecodeError:
            continue
        widgets = layout.get("widgets")
        if not isinstance(widgets, list):
            continue
        kept = [
            w for w in widgets
            if (w or {}).get("kind") not in ("overdue", "upcoming_due")
        ]
        if len(kept) != len(widgets):
            layout["widgets"] = kept
            d.widgets_json = json.dumps(layout)
            d.save()


def _clean_views() -> None:
    for v in View.select():
        try:
            cfg = json.loads(v.config_json or "{}")
        except json.JSONDecodeError:
            continue
        dirty = False
        filters = cfg.get("filters")
        if isinstance(filters, dict) and "due" in filters:
            filters.pop("due")
            dirty = True
        sort = cfg.get("sort")
        if isinstance(sort, dict) and sort.get("by") == "due_date":
            sort["by"] = "position"
            dirty = True
        if dirty:
            v.config_json = json.dumps(cfg)
            v.save()


def migrate(migrator, database, **kwargs):
    # peewee-migrate replays applied migrations in "fake" mode with the DB
    # mocked out, purely to rebuild migrator ORM state. This migration only
    # touches raw SQL and data, so there is no state to rebuild — bail out.
    if kwargs.get("fake"):
        return

    _clean_automations()
    Notification.delete().where(
        Notification.kind.in_(["overdue", "due_soon"])
    ).execute()
    _clean_dashboards()
    _clean_views()

    if _column_exists("card", "due_date"):
        if not is_postgres():
            # Postgres drops dependent indexes with the column; SQLite errors.
            database.execute_sql('DROP INDEX IF EXISTS "card_due_date"')
        database.execute_sql('ALTER TABLE "card" DROP COLUMN "due_date"')


def rollback(migrator, database, **kwargs):
    # The column comes back empty; the dates themselves are gone.
    if not _column_exists("card", "due_date"):
        database.execute_sql('ALTER TABLE "card" ADD COLUMN "due_date" DATE')
        database.execute_sql('CREATE INDEX "card_due_date" ON "card" ("due_date")')
