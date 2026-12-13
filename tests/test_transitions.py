"""AC1 at the rule level: the transition table, its guards, and the wording of every rule."""

from __future__ import annotations

from datetime import date

import pytest

from app.finance.state_machine import (
    CANCELLED,
    OVERDUE,
    PARTIAL,
    PENDING,
    RECEIVED,
    STATES,
    TRANSITIONS,
    WAIVED,
    DomainError,
    cancel,
    is_legal,
    mark_overdue,
    outstanding_cents,
    receive,
    waive,
)
from tests.conftest import item_a, log_rows, receipt_rows

# The eight edges of the order's state table, written out once so the code has a witness.
EXPECTED_LEGAL = {
    ("receive_partial", PENDING),
    ("receive_partial", PARTIAL),
    ("receive_full", PENDING),
    ("receive_full", PARTIAL),
    ("receive_full", OVERDUE),
    ("mark_overdue", PENDING),
    ("mark_overdue", PARTIAL),
    ("waive", PENDING),
    ("waive", PARTIAL),
    ("waive", OVERDUE),
    ("cancel", PENDING),
    ("cancel", PARTIAL),
    ("cancel", OVERDUE),
}


def test_every_state_and_action_pair_is_answered() -> None:
    # 6 states x 5 actions = 30 pairs, and the table answers each one (no silent KeyError path).
    covered = {(action, state) for action in TRANSITIONS for state in STATES}
    assert len(covered) == len(STATES) * len(TRANSITIONS)


def test_legal_edges_are_exactly_the_specified_ones() -> None:
    legal = {
        (action, state) for action in TRANSITIONS for state in STATES if is_legal(action, state)
    }
    assert legal == EXPECTED_LEGAL


def test_nothing_leaves_a_terminal_state() -> None:
    for terminal in (RECEIVED, WAIVED, CANCELLED):
        assert not [action for action in TRANSITIONS if is_legal(action, terminal)], terminal


def test_overdue_never_falls_back_to_partially_received() -> None:
    # A part-payment on a late item is money, not a cure: the status must stay overdue, otherwise
    # tomorrow's run would count the same instalment as newly overdue again.
    assert not is_legal("receive_partial", OVERDUE)


def test_partial_receipt_moves_pending_to_partially_received(session) -> None:
    item = item_a(session)
    receive(session, item, 30_000, item.due_date, None)
    session.commit()
    assert (item.status, item.received_cents) == (PARTIAL, 30_000)
    assert receipt_rows(session, item.id) == 1
    assert log_rows(session, item.id) == 1


def test_second_partial_receipt_keeps_the_status_and_adds_no_log(session) -> None:
    item = item_a(session)
    receive(session, item, 30_000, item.due_date, None)
    receive(session, item, 20_000, item.due_date, None)
    session.commit()
    assert (item.status, item.received_cents) == (PARTIAL, 50_000)
    assert receipt_rows(session, item.id) == 2
    assert log_rows(session, item.id) == 1  # the status changed exactly once


def test_partial_receipt_on_an_overdue_item_keeps_it_overdue(session) -> None:
    item = item_a(session)
    mark_overdue(session, item, date(2026, 3, 14))
    receive(session, item, 40_000, date(2026, 3, 16), None)
    session.commit()
    assert item.status == OVERDUE
    assert item.received_cents == 40_000
    assert item.overdue_days == 4
    assert receipt_rows(session, item.id) == 1
    assert log_rows(session, item.id) == 1  # only pending -> overdue


def test_overdue_item_closes_as_received_with_days_late(session) -> None:
    item = item_a(session)
    mark_overdue(session, item, date(2026, 3, 14))
    session.commit()
    receive(session, item, 100_000, date(2026, 3, 20), None)
    session.commit()
    assert item.status == RECEIVED
    assert item.overdue_days == 10
    assert item.settled_on == date(2026, 3, 20)
    assert outstanding_cents(item) == 0


def test_full_receipt_on_an_overdue_item_after_a_part_payment_closes_it(session) -> None:
    item = item_a(session)
    mark_overdue(session, item, date(2026, 3, 14))
    receive(session, item, 40_000, date(2026, 3, 15), None)
    receive(session, item, 60_000, date(2026, 3, 18), None)
    session.commit()
    assert (item.status, item.overdue_days, item.settled_on) == (RECEIVED, 8, date(2026, 3, 18))


def test_illegal_transition_raises_domain_error(session) -> None:
    item = item_a(session)
    item.status = RECEIVED
    session.commit()
    with pytest.raises(DomainError) as exc:
        receive(session, item, 1000, item.due_date, None)
    assert (exc.value.code, exc.value.status_code) == ("illegal_transition", 409)


def test_receipt_above_outstanding_is_rejected(session) -> None:
    item = item_a(session)
    with pytest.raises(DomainError) as exc:
        receive(session, item, 100_001, item.due_date, None)
    assert (exc.value.code, exc.value.status_code) == ("amount_exceeds_outstanding", 422)


@pytest.mark.parametrize("amount", [0, -1])
def test_non_positive_receipt_is_rejected(session, amount: int) -> None:
    item = item_a(session)
    with pytest.raises(DomainError) as exc:
        receive(session, item, amount, item.due_date, None)
    assert (exc.value.code, exc.value.status_code) == ("invalid_amount", 422)


def test_rejected_receipt_leaves_the_item_untouched(session) -> None:
    item = item_a(session)
    with pytest.raises(DomainError):
        receive(session, item, 500_000, item.due_date, None)
    session.commit()
    reloaded = session.get(type(item), item.id)
    assert reloaded is not None
    assert (reloaded.status, reloaded.received_cents) == (PENDING, 0)
    assert receipt_rows(session, item.id) == 0
    assert log_rows(session, item.id) == 0


def test_waive_by_member_is_forbidden(session) -> None:
    item = item_a(session)
    with pytest.raises(DomainError) as exc:
        waive(session, item, "AP-2026-001", None, operator_role="member")
    assert (exc.value.code, exc.value.status_code) == ("forbidden", 403)


@pytest.mark.parametrize("role", ["member", "finance_admin", "owner", ""])
def test_only_the_site_manager_may_waive(session, role: str) -> None:
    item = item_a(session)
    with pytest.raises(DomainError) as exc:
        waive(session, item, "AP-2026-002", None, operator_role=role)
    assert (exc.value.code, exc.value.status_code) == ("forbidden", 403)


@pytest.mark.parametrize("approval", ["", " ", "AB"])
def test_waive_requires_an_approval_number(session, approval: str) -> None:
    item = item_a(session)
    with pytest.raises(DomainError) as exc:
        waive(session, item, approval, None, operator_role="site_manager")
    assert (exc.value.code, exc.value.status_code) == ("approval_required", 422)


def test_waive_by_manager_writes_off_the_balance(session) -> None:
    item = item_a(session)
    receive(session, item, 40_000, item.due_date, None)
    waive(session, item, " AP-2026-002 ", None, operator_role="site_manager")
    session.commit()
    assert item.status == WAIVED
    assert item.waived_cents == 60_000
    assert item.waive_approval_no == "AP-2026-002"  # stripped
    assert outstanding_cents(item) == 0
    assert log_rows(session, item.id) == 2


def test_cancel_without_plan_change_is_refused(session) -> None:
    item = item_a(session)
    with pytest.raises(DomainError) as exc:
        cancel(session, item, None, trigger_source="manual_edit")
    assert (exc.value.code, exc.value.status_code) == ("cancel_requires_plan_change", 409)


def test_cancel_by_plan_change_is_allowed(session) -> None:
    item = item_a(session)
    cancel(session, item, None, trigger_source="plan_change", detail="scope shrink")
    session.commit()
    assert item.status == CANCELLED
    assert log_rows(session, item.id) == 1


def test_mark_overdue_records_days_late_and_writes_one_log(session) -> None:
    item = item_a(session)
    mark_overdue(session, item, date(2026, 3, 14))
    session.commit()
    assert (item.status, item.overdue_days) == (OVERDUE, 4)
    assert log_rows(session, item.id) == 1
