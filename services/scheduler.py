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

from models import Binder, Card, db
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
    sched.start()
    _scheduler = sched
    return sched
