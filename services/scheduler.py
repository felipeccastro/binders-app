"""APScheduler background jobs.

Phase 8: nightly scan that emits overdue + due_soon notifications. One
job, scheduled daily at 00:05 local time. Each scan walks every open
card across every workspace and notifies the assignee (if any) when
the card has just crossed into overdue or due-soon territory. Dedup
relies on Notification.payload_json.dedup_key keyed by the calendar
date — re-running the scan inside the same day produces no extra
notifications.
"""

from __future__ import annotations

import datetime
import logging
from typing import Any

from apscheduler.schedulers.background import BackgroundScheduler

from models import Automation, Binder, Card, db
from services import automations
from services.notifications import notify


_log = logging.getLogger("binders.scheduler")
_scheduler: BackgroundScheduler | None = None


def scan_overdue_and_due_soon(window_days: int = 2) -> dict[str, int]:
    """Walk every open assigned card; emit notifications. Returns counts."""
    today = datetime.date.today()
    soon_cutoff = today + datetime.timedelta(days=window_days)
    overdue = 0
    due_soon = 0

    db.connect(reuse_if_open=True)
    try:
        rows = (
            Card.select(Card, Binder)
            .join(Binder)
            .where(
                Card.due_date.is_null(False)
                & Card.assignee.is_null(False)
                & Card.archived_at.is_null(True)
                & Binder.archived_at.is_null(True)
            )
        )
        for c in rows:
            if c.due_date < today:
                if notify(
                    c.assignee, "overdue", c, actor=None,
                    payload={"due_date": c.due_date.isoformat()},
                    dedup_key=f"overdue:{today.isoformat()}",
                ):
                    overdue += 1
            elif today <= c.due_date <= soon_cutoff:
                days_left = (c.due_date - today).days
                if notify(
                    c.assignee, "due_soon", c, actor=None,
                    payload={
                        "due_date": c.due_date.isoformat(),
                        "in_days": days_left,
                    },
                    dedup_key=f"due_soon:{c.due_date.isoformat()}",
                ):
                    due_soon += 1
    finally:
        if not db.is_closed():
            db.close()

    _log.info("nightly scan: overdue=%d due_soon=%d", overdue, due_soon)
    return {"overdue": overdue, "due_soon": due_soon}


def fire_due_date_automations() -> dict[str, int]:
    """Fire `due_date_reached` automations once per day.

    For every binder that has an active due-date automation, walk its open
    cards that have a due date and hand each to the automations engine with
    the whole-day distance to its due date; the engine decides which
    automations match (via their configured `days_before`).
    """
    today = datetime.date.today()
    binders_scanned = 0
    cards_scanned = 0

    db.connect(reuse_if_open=True)
    try:
        binder_ids = [
            a.binder_id
            for a in Automation.select(Automation.binder)
            .where(
                (Automation.active == True)  # noqa: E712
                & (Automation.trigger_type == "due_date_reached")
            )
            .distinct()
        ]
        if not binder_ids:
            return {"binders": 0, "cards": 0}
        binders_scanned = len(binder_ids)
        rows = (
            Card.select()
            .where(
                Card.due_date.is_null(False)
                & Card.archived_at.is_null(True)
                & Card.binder.in_(binder_ids)
            )
        )
        for c in rows:
            days_until_due = (c.due_date - today).days
            automations.fire_due_date_reached(c, None, days_until_due)
            cards_scanned += 1
    finally:
        if not db.is_closed():
            db.close()

    _log.info(
        "due-date automations: binders=%d cards=%d", binders_scanned, cards_scanned
    )
    return {"binders": binders_scanned, "cards": cards_scanned}


def start_scheduler() -> BackgroundScheduler:
    global _scheduler
    if _scheduler is not None:
        return _scheduler
    sched = BackgroundScheduler(daemon=True)
    sched.add_job(
        scan_overdue_and_due_soon,
        "cron", hour=0, minute=5,
        id="overdue_due_soon", replace_existing=True,
    )
    sched.add_job(
        fire_due_date_automations,
        "cron", hour=0, minute=10,
        id="due_date_automations", replace_existing=True,
    )
    sched.start()
    _scheduler = sched
    return sched
