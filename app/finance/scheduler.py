"""The 01:00 runner: one daily decision per site, each at 01:00 in that site's own timezone.

A single global cron entry cannot do this, because the sites do not share a midnight. The loop
below wakes once a minute, and for every site configured in `fin_site_config` whose local clock
has passed 01:00 today and which has not been decided today, runs the overdue job for that site.
The job itself is idempotent, so a restart (or a duplicated container) costs nothing.

    python -m app.finance.scheduler --dry-run      # show the next 01:00 per site
    python -m app.finance.scheduler --once         # one pass, then exit
    python -m app.finance.scheduler                # loop (container / systemd entry point)
"""

from __future__ import annotations

import argparse
import sys
import time
import uuid
from collections.abc import Callable, Mapping
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import SessionLocal, SiteConfig
from app.finance.overdue_job import OverdueRunResult, as_utc, run_daily_overdue, zone

RUN_HOUR = 1
TICK_SECONDS = 60


def next_run_at(tz_name: str, now_utc: datetime, run_hour: int = RUN_HOUR) -> datetime:
    """The next run_hour:00 at that site, returned in UTC."""
    tz = zone(tz_name)
    local = as_utc(now_utc).astimezone(tz)
    candidate = local.replace(hour=run_hour, minute=0, second=0, microsecond=0)
    if candidate <= local:
        # Build tomorrow's 01:00 through the zone itself so a DST shift keeps 01:00 local.
        tomorrow = local.date() + timedelta(days=1)
        candidate = datetime.combine(tomorrow, datetime.min.time(), tz).replace(hour=run_hour)
    return candidate.astimezone(UTC)


def local_date_and_hour(tz_name: str, now_utc: datetime) -> tuple[date, int]:
    local = as_utc(now_utc).astimezone(zone(tz_name))
    return local.date(), local.hour


def due_sites(
    site_zones: Mapping[uuid.UUID, str],
    now_utc: datetime,
    already_run: Mapping[str, date],
    run_hour: int = RUN_HOUR,
) -> list[uuid.UUID]:
    """Sites whose local clock passed run_hour today and that have not been decided today."""
    due: list[uuid.UUID] = []
    for site_id, tz_name in site_zones.items():
        today, hour = local_date_and_hour(tz_name, now_utc)
        if hour >= run_hour and already_run.get(str(site_id)) != today:
            due.append(site_id)
    return due


def site_zones(session: Session, org_id: uuid.UUID | None = None) -> dict[uuid.UUID, str]:
    query = select(SiteConfig).where(SiteConfig.deleted_at.is_(None))
    if org_id is not None:
        query = query.where(SiteConfig.org_id == org_id)
    return {row.site_id: row.timezone for row in session.scalars(query).all()}


def tick(
    session: Session,
    now_utc: datetime,
    already_run: dict[str, date],
    org_id: uuid.UUID | None = None,
) -> list[tuple[uuid.UUID, OverdueRunResult]]:
    """One pass: run the job for every site that is due, remembering the local date."""
    zones = site_zones(session, org_id)
    results: list[tuple[uuid.UUID, OverdueRunResult]] = []
    for site_id in due_sites(zones, now_utc, already_run):
        result = run_daily_overdue(session, now_utc, org_id, site_id)
        session.commit()
        already_run[str(site_id)] = local_date_and_hour(zones[site_id], now_utc)[0]
        results.append((site_id, result))
    return results


def run_forever(
    session_factory: Callable[[], Session] = SessionLocal,
    clock: Callable[[], datetime] | None = None,
    sleeper: Callable[[float], None] = time.sleep,
    max_ticks: int | None = None,
    tick_seconds: int = TICK_SECONDS,
) -> int:
    now_fn = clock or (lambda: datetime.now(tz=UTC))
    already_run: dict[str, date] = {}
    ticks = 0
    while max_ticks is None or ticks < max_ticks:
        now = now_fn()
        session = session_factory()
        try:
            for site_id, result in tick(session, now, already_run):
                print(
                    f"[{now.isoformat()}] site {site_id} newly_overdue={result.newly_overdue_count}"
                    f" amount_cents={result.newly_overdue_amount_cents}"
                    f" skipped={result.idempotent_skipped}",
                    flush=True,
                )
        finally:
            session.close()
        ticks += 1
        if max_ticks is None or ticks < max_ticks:
            sleeper(tick_seconds)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="app.finance.scheduler")
    parser.add_argument("--once", action="store_true", help="run one pass and exit")
    parser.add_argument("--dry-run", action="store_true", help="print the next 01:00 per site")
    parser.add_argument("--now", default=None, help="ISO timestamp used instead of the clock")
    args = parser.parse_args(argv)

    now = as_utc(datetime.fromisoformat(args.now)) if args.now else datetime.now(tz=UTC)
    session = SessionLocal()
    try:
        zones = site_zones(session)
        if args.dry_run:
            for site_id, tz_name in sorted(zones.items(), key=lambda row: str(row[0])):
                print(f"{site_id} {tz_name} next_run={next_run_at(tz_name, now).isoformat()}")
            return 0
        if args.once:
            results = tick(session, now, {})
            for site_id, result in results:
                print(f"{site_id} {result}")
            print(f"sites_run={len(results)}")
            return 0
    finally:
        session.close()

    return run_forever()


if __name__ == "__main__":
    sys.exit(main())
