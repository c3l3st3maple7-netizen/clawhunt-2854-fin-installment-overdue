"""The 01:00 runner: one decision per site, at 01:00 in that site's own clock."""

from __future__ import annotations

from datetime import UTC, date, datetime

from app.finance.scheduler import due_sites, next_run_at, run_forever, tick
from tests.conftest import SITE_A, SITE_B


def test_next_run_is_one_am_at_the_site() -> None:
    # 15:30 UTC is 23:30 in Shanghai, so today's 01:00 is already past and the next one is 17:00.
    now = datetime(2026, 3, 13, 15, 30, tzinfo=UTC)
    assert next_run_at("Asia/Shanghai", now) == datetime(2026, 3, 13, 17, 0, tzinfo=UTC)


def test_next_run_rolls_to_tomorrow_once_one_am_has_passed() -> None:
    now = datetime(2026, 3, 13, 17, 30, tzinfo=UTC)  # 01:30 on 03-14 in Shanghai
    assert next_run_at("Asia/Shanghai", now) == datetime(2026, 3, 14, 17, 0, tzinfo=UTC)


def test_next_run_is_immediate_when_the_clock_is_exactly_one_am() -> None:
    now = datetime(2026, 3, 13, 17, 0, tzinfo=UTC)  # exactly 01:00 in Shanghai
    assert next_run_at("Asia/Shanghai", now) == datetime(2026, 3, 14, 17, 0, tzinfo=UTC)


def test_next_run_keeps_one_am_local_across_a_dst_change() -> None:
    # Berlin: 01:30 CET on 03-29 is 00:30 UTC; the next 01:00 local is CEST on 03-30 = 23:00 UTC.
    now = datetime(2026, 3, 29, 0, 30, tzinfo=UTC)
    assert next_run_at("Europe/Berlin", now) == datetime(2026, 3, 29, 23, 0, tzinfo=UTC)


def test_due_sites_waits_for_each_site_clock() -> None:
    zones = {SITE_A: "Asia/Shanghai", SITE_B: "Pacific/Kiritimati"}
    # Shanghai is 00:30 on 03-14 (before 01:00); Kiritimati is 06:30 on 03-14 (after).
    now = datetime(2026, 3, 13, 16, 30, tzinfo=UTC)
    assert due_sites(zones, now, {}) == [SITE_B]


def test_due_sites_does_not_repeat_the_same_local_day() -> None:
    zones = {SITE_A: "Asia/Shanghai"}
    now = datetime(2026, 3, 13, 17, 0, tzinfo=UTC)  # 01:00 on 03-14 in Shanghai
    assert due_sites(zones, now, {str(SITE_A): date(2026, 3, 14)}) == []
    assert due_sites(zones, now, {str(SITE_A): date(2026, 3, 13)}) == [SITE_A]


def test_tick_runs_each_site_once_and_records_the_day(session) -> None:
    now = datetime(2026, 3, 14, 1, 0, tzinfo=UTC)
    already: dict[str, date] = {}
    results = tick(session, now, already)
    assert {str(site_id) for site_id, _ in results} == {str(SITE_A), str(SITE_B)}
    assert already == {str(SITE_A): date(2026, 3, 14), str(SITE_B): date(2026, 3, 14)}
    assert tick(session, now, already) == []


def test_run_forever_stops_after_max_ticks(session, capsys) -> None:
    slept: list[float] = []
    code = run_forever(
        clock=lambda: datetime(2026, 3, 14, 1, 0, tzinfo=UTC),
        sleeper=slept.append,
        max_ticks=2,
        tick_seconds=7,
    )
    assert code == 0
    assert slept == [7]
    out = capsys.readouterr().out
    assert out.count("newly_overdue=1") == 2
