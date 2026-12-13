"""Daily 01:00 overdue decision job: per site timezone, idempotent, re-runnable.

Each run decides the calendar day at each site (not at the server) and moves every
pending/partially_received instalment whose due date plus the site's grace window is already
past to overdue, through the same guarded edge the rest of the domain uses. Output is the
count and the amount in cents of the items this run turned overdue.

Re-running is safe: an item already overdue is counted in `idempotent_skipped`, no status-log
row is appended, and nothing is added to the totals. Rows are locked with
`SELECT ... FOR UPDATE SKIP LOCKED`, so two instances running at the same minute cannot both
count the same instalment.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import PaymentItem, SiteConfig
from app.finance.state_machine import (
    OVERDUE,
    PARTIAL,
    PENDING,
    mark_overdue,
    outstanding_cents,
)

TASK_NAME = "daily_overdue_job"
DEFAULT_GRACE_DAYS = 3
DEFAULT_TZ = "Asia/Shanghai"
RUN_HOUR = 1


@dataclass(frozen=True)
class OverdueRunResult:
    # site id -> the site-local date this run decided with
    run_date_by_site: dict[str, date] = field(default_factory=dict)
    newly_overdue_count: int = 0
    newly_overdue_amount_cents: int = 0
    scanned_count: int = 0
    idempotent_skipped: int = 0


def zone(tz_name: str | None) -> ZoneInfo:
    """A missing or misspelt site timezone must not crash the nightly run."""
    if not tz_name:
        return ZoneInfo(DEFAULT_TZ)
    try:
        return ZoneInfo(tz_name)
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo(DEFAULT_TZ)


def as_utc(moment: datetime) -> datetime:
    """A timestamp without an offset is UTC, never the server's local zone."""
    if moment.tzinfo is None:
        return moment.replace(tzinfo=UTC)
    return moment.astimezone(UTC)


def local_today(tz_name: str, now_utc: datetime) -> date:
    """The calendar day at the site: 2026-01-01 00:30 +08:00 is already a new day there."""
    return as_utc(now_utc).astimezone(zone(tz_name)).date()


def is_overdue(due_date: date, grace_days: int, today: date) -> bool:
    """Due day plus the grace window is still in time; the day after the window is late."""
    return today > due_date + timedelta(days=grace_days)


def run_daily_overdue(
    session: Session,
    now_utc: datetime | None = None,
    org_id: uuid.UUID | None = None,
    site_id: uuid.UUID | None = None,
) -> OverdueRunResult:
    """Flip pending/partially_received items that passed due_date + grace_days to overdue."""
    now = as_utc(now_utc) if now_utc is not None else datetime.now(tz=UTC)
    configs = {c.site_id: c for c in session.scalars(select(SiteConfig)).all()}

    stmt = select(PaymentItem).where(
        PaymentItem.status.in_((PENDING, PARTIAL, OVERDUE)),
        PaymentItem.deleted_at.is_(None),
    )
    if org_id is not None:
        stmt = stmt.where(PaymentItem.org_id == org_id)
    if site_id is not None:
        stmt = stmt.where(PaymentItem.site_id == site_id)
    items = session.scalars(stmt.with_for_update(skip_locked=True)).all()

    run_dates: dict[str, date] = {}
    new_count = 0
    new_amount = 0
    skipped = 0
    for item in items:
        cfg = configs.get(item.site_id)
        site_key = str(item.site_id)
        tz_name = cfg.timezone if cfg else DEFAULT_TZ
        grace = cfg.grace_days if cfg else DEFAULT_GRACE_DAYS
        today = run_dates.setdefault(site_key, local_today(tz_name, now))
        if not is_overdue(item.due_date, grace, today):
            continue
        if item.status == OVERDUE:
            skipped += 1
            continue
        mark_overdue(session, item, today, trigger_source="daily_job", task_name=TASK_NAME)
        new_count += 1
        new_amount += outstanding_cents(item)

    session.flush()
    return OverdueRunResult(
        run_date_by_site=run_dates,
        newly_overdue_count=new_count,
        newly_overdue_amount_cents=new_amount,
        scanned_count=len(items),
        idempotent_skipped=skipped,
    )
