"""Recently-opened and pinned cards: two per-user tables + two dashboard widgets.

Adds `cardvisit` (one row per user/card, bumped on every open) and `cardpin`
(a card the user pinned to their own dashboard). Both are private to the user
and cascade away with the user or the card.

`create_model` goes through peewee's `create_table(safe=True)`, so re-applying
on a database that already has the tables is a no-op.

Existing Dashboard rows carry a frozen widgets_json, so the new default layout
alone wouldn't reach them — the two new widget kinds are appended here to every
stored layout that lacks them (order matters: the dashboard renders widgets in
layout order after floating status_summary to the top). The fixup is queued via
`migrator.run` rather than called inline, so it runs after the tables exist and
is dropped entirely when peewee-migrate replays this migration in "fake" mode.
"""

import json

from models import CardPin, CardVisit, Dashboard


NEW_KINDS = ("recent", "pinned")


def _add_widgets() -> None:
    for d in Dashboard.select():
        try:
            layout = json.loads(d.widgets_json or "{}")
        except json.JSONDecodeError:
            continue
        widgets = layout.get("widgets")
        if not isinstance(widgets, list):
            continue
        have = {(w or {}).get("kind") for w in widgets}
        missing = [{"kind": k} for k in NEW_KINDS if k not in have]
        if not missing:
            continue
        layout["widgets"] = widgets + missing
        d.widgets_json = json.dumps(layout)
        d.save()


def _drop_widgets() -> None:
    for d in Dashboard.select():
        try:
            layout = json.loads(d.widgets_json or "{}")
        except json.JSONDecodeError:
            continue
        widgets = layout.get("widgets")
        if not isinstance(widgets, list):
            continue
        kept = [w for w in widgets if (w or {}).get("kind") not in NEW_KINDS]
        if len(kept) != len(widgets):
            layout["widgets"] = kept
            d.widgets_json = json.dumps(layout)
            d.save()


def migrate(migrator, database, **kwargs):
    migrator.create_model(CardVisit)
    migrator.create_model(CardPin)
    migrator.run(_add_widgets)


def rollback(migrator, database, **kwargs):
    migrator.run(_drop_widgets)
    migrator.remove_model(CardPin)
    migrator.remove_model(CardVisit)
