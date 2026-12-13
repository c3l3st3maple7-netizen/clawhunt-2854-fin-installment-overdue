"""AC1, exhaustively: every one of the 30 (state, action) pairs is driven for real.

The table in `state_machine.TRANSITIONS` says which edges are legal; this file calls the actual
functions for each pair, so a table that disagrees with the code fails here. It then repeats the
terminal half over HTTP, because AC1 asks specifically for 409 on an illegal jump.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import date

import pytest
from sqlalchemy.orm import Session

from app.db import PaymentItem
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
    receive,
    waive,
)
from tests.conftest import manager_headers

SETTLE = date(2026, 3, 15)
MANAGER_ID = uuid.UUID("44444444-4444-4444-4444-444444444444")
ItemFactory = Callable[..., PaymentItem]

# The one legal money movement the transition table does not list as an edge: a late part-payment
# is recorded in the receipt ledger and deliberately leaves the item overdue (see README).
NO_STATUS_CHANGE = {("receive_partial", OVERDUE)}


def build(make_item: ItemFactory, state: str) -> PaymentItem:
    if state == PENDING:
        return make_item()
    if state == PARTIAL:
        return make_item(status=PARTIAL, received_cents=40_000)
    if state == OVERDUE:
        return make_item(status=OVERDUE, overdue_days=4)
    if state == RECEIVED:
        return make_item(status=RECEIVED, received_cents=100_000, settled_on=SETTLE)
    if state == WAIVED:
        return make_item(status=WAIVED, waived_cents=100_000, waive_approval_no="AP-0001")
    if state == CANCELLED:
        return make_item(status=CANCELLED)
    raise AssertionError(state)


def call(session: Session, item: PaymentItem, action: str) -> PaymentItem:
    outstanding = item.amount_cents - item.received_cents - item.waived_cents
    if action == "receive_partial":
        return receive(session, item, 1_000, SETTLE, MANAGER_ID, "api")
    if action == "receive_full":
        # A closed row has nothing outstanding; a positive amount still exercises the guard.
        return receive(session, item, outstanding if outstanding > 0 else 1_000, SETTLE,
                       MANAGER_ID, "api")
    if action == "mark_overdue":
        return mark_overdue(session, item, date(2026, 3, 14))
    if action == "waive":
        return waive(session, item, "AP-2026-9", MANAGER_ID, "site_manager")
    if action == "cancel":
        return cancel(session, item, MANAGER_ID, trigger_source="plan_change")
    raise AssertionError(action)


@pytest.mark.parametrize("state", STATES)
@pytest.mark.parametrize("action", list(TRANSITIONS))
def test_every_pair_behaves_as_the_table_says(
    session: Session, make_item: ItemFactory, action: str, state: str
) -> None:
    item = build(make_item, state)
    before = (item.status, item.received_cents, item.waived_cents)
    legal = is_legal(action, state)
    no_change = (action, state) in NO_STATUS_CHANGE

    if legal or no_change:
        call(session, item, action)
        session.commit()
    else:
        with pytest.raises(DomainError) as exc:
            call(session, item, action)
        assert exc.value.status_code == 409, (action, state, exc.value.code)
        allowed = {"illegal_transition", "cancel_requires_plan_change"}
        assert exc.value.code in allowed, exc.value.code
        session.rollback()

    reloaded = session.get(PaymentItem, item.id)
    assert reloaded is not None
    if not legal and not no_change:
        assert (reloaded.status, reloaded.received_cents, reloaded.waived_cents) == before
    elif no_change:
        assert reloaded.status == OVERDUE
        assert reloaded.received_cents == before[1] + 1_000
    else:
        assert reloaded.status == TRANSITIONS[action][1]


def test_the_only_edge_outside_the_table_is_the_late_part_payment() -> None:
    # Everything that is not in the table must be refused, except the documented exception.
    assert NO_STATUS_CHANGE == {("receive_partial", OVERDUE)}


@pytest.mark.parametrize("terminal", [RECEIVED, WAIVED, CANCELLED])
def test_terminal_states_refuse_every_http_mutation(
    client, make_item: ItemFactory, terminal: str
) -> None:
    item = build(make_item, terminal)
    headers = manager_headers()
    for path, payload in (
        ("receipts", {"amount_cents": 1_000}),
        ("waive", {"approval_no": "AP-2026-10"}),
        ("cancel", {"reason": "manual"}),
    ):
        response = client.post(
            f"/api/finance/payment-items/{item.id}/{path}", json=payload, headers=headers
        )
        assert response.status_code == 409, (path, terminal, response.text)
        assert response.json()["detail"]["code"] in {
            "illegal_transition",
            "cancel_requires_plan_change",
        }
