"""Adversarial: the nightly job under a concurrent second instance.

Two containers (or a retried batch job) can reach 01:00 together. Between them every instalment
must turn overdue exactly once and leave exactly one status-log row.
"""

from __future__ import annotations

import threading
from datetime import UTC, datetime

from app.db import SessionLocal
from app.finance.overdue_job import OverdueRunResult, run_daily_overdue
from tests.conftest import ITEM_A, ITEM_B, log_rows

NOW = datetime(2026, 3, 14, 1, 0, tzinfo=UTC)


def test_rows_locked_by_another_transaction_are_skipped(session) -> None:
    first = SessionLocal()
    second = SessionLocal()
    try:
        first_result = run_daily_overdue(first, NOW)  # flushes and holds the row locks
        second_result = run_daily_overdue(second, NOW)  # SKIP LOCKED -> nothing to do
        assert second_result.newly_overdue_count == 0
        assert second_result.scanned_count == 0
        second.commit()
        first.commit()
    finally:
        second.close()
        first.close()

    assert first_result.newly_overdue_count == 2
    assert log_rows(session, ITEM_A) == 1
    assert log_rows(session, ITEM_B) == 1


def test_two_workers_at_the_same_instant_count_each_item_once(session) -> None:
    results: dict[int, OverdueRunResult] = {}
    errors: list[BaseException] = []
    barrier = threading.Barrier(2, timeout=20)

    def worker(index: int) -> None:
        worker_session = SessionLocal()
        try:
            barrier.wait()
            results[index] = run_daily_overdue(worker_session, NOW)
            worker_session.commit()
        except BaseException as exc:  # pragma: no cover - only on a real race failure
            errors.append(exc)
        finally:
            worker_session.close()

    threads = [threading.Thread(target=worker, args=(index,)) for index in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)

    assert not errors, errors
    assert len(results) == 2
    total = sum(result.newly_overdue_count for result in results.values())
    assert total == 2
    assert log_rows(session, ITEM_A) == 1
    assert log_rows(session, ITEM_B) == 1


def test_a_third_worker_after_the_race_finds_nothing_to_do(session) -> None:
    first = SessionLocal()
    try:
        run_daily_overdue(first, NOW)
        first.commit()
    finally:
        first.close()
    third = SessionLocal()
    try:
        result = run_daily_overdue(third, NOW)
        third.commit()
    finally:
        third.close()
    assert result.newly_overdue_count == 0
    assert result.idempotent_skipped == 2
