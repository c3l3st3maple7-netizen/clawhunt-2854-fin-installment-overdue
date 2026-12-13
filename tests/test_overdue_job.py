"""AC2 and AC3: the grace window boundary, the site timezone, and a re-runnable daily job."""

from __future__ import annotations

from datetime import UTC, date, datetime

from freezegun import freeze_time
from sqlalchemy import select

from app.db import PaymentItem, PaymentItemStatusLog, SiteConfig
from app.finance.overdue_job import is_overdue, local_today, run_daily_overdue
from app.finance.state_machine import cancel, receive, waive
from tests.conftest import DUE, ITEM_A, ITEM_B, ORG, SITE_A, SITE_B, item_a, log_rows


def utc(y: int, m: int, d: int, hh: int = 0, mm: int = 0) -> datetime:
    return datetime(y, m, d, hh, mm, tzinfo=UTC)


def test_the_third_day_after_due_date_is_not_overdue() -> None:
    # DUE 2026-03-10, grace 3 -> 03-13 is still inside the window.
    assert is_overdue(DUE, 3, date(2026, 3, 13)) is False


def test_the_fourth_day_after_due_date_is_overdue() -> None:
    assert is_overdue(DUE, 3, date(2026, 3, 14)) is True


def test_the_due_date_itself_and_zero_grace() -> None:
    assert is_overdue(DUE, 0, DUE) is False
    assert is_overdue(DUE, 0, date(2026, 3, 11)) is True


def test_job_leaves_the_item_alone_on_the_third_day(session) -> None:
    result = run_daily_overdue(session, utc(2026, 3, 13, 1))
    session.commit()
    assert result.newly_overdue_count == 0
    assert item_a(session).status == "pending"


def test_job_marks_the_item_overdue_on_the_fourth_day(session) -> None:
    result = run_daily_overdue(session, utc(2026, 3, 14, 1))
    session.commit()
    item = item_a(session)
    assert item.status == "overdue"
    # both fixtures fall due on 03-10, so both sites are decided in this run
    assert result.newly_overdue_count == 2
    assert result.newly_overdue_amount_cents == 300_000
    assert item.overdue_days == 4


@freeze_time("2026-03-14 01:00:00+00:00")
def test_job_uses_the_real_clock_when_no_time_is_passed(session) -> None:
    run_daily_overdue(session)
    session.commit()
    assert item_a(session).status == "overdue"


@freeze_time("2026-03-13 01:00:00+00:00")
def test_job_uses_the_real_clock_on_the_boundary_day(session) -> None:
    run_daily_overdue(session)
    session.commit()
    assert item_a(session).status == "pending"


def test_running_the_job_twice_changes_neither_count_nor_log_rows(session) -> None:
    first = run_daily_overdue(session, utc(2026, 3, 14, 1))
    session.commit()
    logs_after_first = log_rows(session, ITEM_A)
    total_logs_first = session.query(PaymentItemStatusLog).count()
    second = run_daily_overdue(session, utc(2026, 3, 14, 1))
    session.commit()
    logs_after_second = log_rows(session, ITEM_A)
    total_logs_second = session.query(PaymentItemStatusLog).count()
    assert (first.newly_overdue_count, first.newly_overdue_amount_cents) == (2, 300_000)
    assert (second.newly_overdue_count, second.newly_overdue_amount_cents) == (0, 0)
    assert second.idempotent_skipped == 2
    assert logs_after_first == logs_after_second == 1
    assert total_logs_first == total_logs_second == 2


def test_a_later_run_reports_nothing_new_and_keeps_the_same_rows(session) -> None:
    run_daily_overdue(session, utc(2026, 3, 14, 1))
    session.commit()
    later = run_daily_overdue(session, utc(2026, 3, 25, 1))
    session.commit()
    assert later.newly_overdue_count == 0
    assert later.newly_overdue_amount_cents == 0
    assert later.idempotent_skipped == 2
    assert session.query(PaymentItemStatusLog).count() == 2
    assert item_a(session).overdue_days == 4  # days late is fixed when the item turns overdue


def test_the_site_timezone_decides_the_run_date() -> None:
    # 2026-03-13 15:30 UTC = 23:30 on 03-13 in Shanghai, but 05:30 on 03-14 in Kiritimati (UTC+14)
    assert local_today("Asia/Shanghai", utc(2026, 3, 13, 15, 30)) == date(2026, 3, 13)
    assert local_today("Pacific/Kiritimati", utc(2026, 3, 13, 15, 30)) == date(2026, 3, 14)
    # 16:30 UTC is already 00:30 on 03-14 in Shanghai
    assert local_today("Asia/Shanghai", utc(2026, 3, 13, 16, 30)) == date(2026, 3, 14)


def test_a_naive_timestamp_is_read_as_utc_not_server_time() -> None:
    # The same instant with no offset: 15:30 UTC is still 03-13 in Shanghai, 03-14 in Kiritimati.
    naive = datetime(2026, 3, 13, 15, 30)
    assert local_today("Asia/Shanghai", naive) == date(2026, 3, 13)
    assert local_today("Pacific/Kiritimati", naive) == date(2026, 3, 14)


def test_an_unknown_site_timezone_falls_back_instead_of_crashing() -> None:
    assert local_today("Mars/Olympus_Mons", utc(2026, 3, 13, 15, 30)) == date(2026, 3, 13)


def test_sites_with_different_timezones_get_their_own_verdict(session) -> None:
    # SITE_A is Shanghai (23:30 on 03-13 -> not overdue), SITE_B is UTC+14 (already 03-14).
    result = run_daily_overdue(session, utc(2026, 3, 13, 15, 30))
    session.commit()
    assert item_a(session).status == "pending"
    other = session.get(PaymentItem, ITEM_B)
    assert other is not None and other.status == "overdue"
    assert result.newly_overdue_count == 1
    assert result.run_date_by_site == {
        str(SITE_A): date(2026, 3, 13),
        str(SITE_B): date(2026, 3, 14),
    }


def test_each_site_uses_its_own_grace_days(session) -> None:
    config = session.scalar(select(SiteConfig).where(SiteConfig.site_id == SITE_B))
    assert config is not None
    config.grace_days = 0
    session.commit()
    # SITE_A (grace 3) is still inside its window on 03-13; SITE_B with grace 0 is late.
    result = run_daily_overdue(session, utc(2026, 3, 13, 1))
    session.commit()
    assert item_a(session).status == "pending"
    other = session.get(PaymentItem, ITEM_B)
    assert other is not None and other.status == "overdue"
    assert result.newly_overdue_count == 1


def test_partially_received_item_still_goes_overdue(session) -> None:
    item = item_a(session)
    receive(session, item, 25_000, item.due_date, None)
    run_daily_overdue(session, utc(2026, 3, 20, 1))
    session.commit()
    assert item.status == "overdue"
    assert item.overdue_days == 10


def test_the_amount_counted_is_the_open_balance(session) -> None:
    item = item_a(session)
    receive(session, item, 25_000, item.due_date, None)
    session.commit()
    result = run_daily_overdue(session, utc(2026, 3, 14, 1))
    session.commit()
    # ITEM_A still owes 75_000, ITEM_B owes 200_000
    assert result.newly_overdue_amount_cents == 275_000


def test_fully_received_item_is_never_touched_by_the_job(session) -> None:
    item = item_a(session)
    receive(session, item, 100_000, item.due_date, None)
    result = run_daily_overdue(session, utc(2026, 4, 1, 1))
    session.commit()
    assert item.status == "received"
    assert result.scanned_count == 1
    assert result.newly_overdue_count == 1


def test_waived_and_cancelled_items_are_never_touched(session) -> None:
    waived = session.get(PaymentItem, ITEM_A)
    assert waived is not None
    waive(session, waived, "AP-2026-7", None, "site_manager")
    other = session.get(PaymentItem, ITEM_B)
    assert other is not None
    cancel(session, other, None, trigger_source="plan_change")
    session.commit()
    result = run_daily_overdue(session, utc(2026, 4, 1, 1))
    session.commit()
    assert result.scanned_count == 0
    assert result.newly_overdue_count == 0
    assert waived.status == "waived"
    assert other.status == "cancelled"


def test_soft_deleted_items_are_ignored(session) -> None:
    item = session.get(PaymentItem, ITEM_A)
    assert item is not None
    item.deleted_at = utc(2026, 1, 1)
    session.commit()
    result = run_daily_overdue(session, utc(2026, 3, 14, 1))
    session.commit()
    assert result.newly_overdue_count == 1
    assert item.status == "pending"


def test_the_job_can_be_scoped_to_one_org(session) -> None:
    result = run_daily_overdue(session, utc(2026, 3, 14, 1), ORG)
    session.commit()
    assert result.newly_overdue_count == 2


def test_a_settled_item_never_turns_overdue(session) -> None:
    item = item_a(session)
    receive(session, item, 100_000, date(2026, 3, 13), None)
    result = run_daily_overdue(session, utc(2026, 3, 14, 1))
    session.commit()
    assert item.status == "received"
    assert result.newly_overdue_count == 1  # only ITEM_B is still open
