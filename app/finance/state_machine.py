"""Instalment state machine: the legal transitions, their guards, and the status log.

States and edges (S4-FIN-004):
    pending -> partially_received -> received
    pending | partially_received --(due_date + grace_days passed)--> overdue
    overdue --(full settlement)--> received, recording overdue_days = settle date - due date
    pending | partially_received | overdue --> waived   (site manager + approval number)
    pending | partially_received | overdue --> cancelled (plan change only)

Everything else raises DomainError and the API maps it to 409, so an illegal jump never reaches
the database. Two rules deserve naming because they are easy to get wrong:

* A part-payment on an overdue item does not cure it. The status stays overdue (the money is in
  the receipt ledger) instead of silently returning to partially_received, which would let the
  next daily run count the same item as newly overdue a second time.
* The daily job calls mark_overdue(), the same guarded edge every other caller uses; it does not
  write item.status directly, so received/waived/cancelled can never be pulled back to overdue.
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from typing import Final

from sqlalchemy.orm import Session

from app.db import PaymentItem, PaymentItemStatusLog, PaymentReceipt

PENDING: Final = "pending"
PARTIAL: Final = "partially_received"
RECEIVED: Final = "received"
OVERDUE: Final = "overdue"
WAIVED: Final = "waived"
CANCELLED: Final = "cancelled"

STATES: Final = (PENDING, PARTIAL, RECEIVED, OVERDUE, WAIVED, CANCELLED)
TERMINAL_STATES: Final = (RECEIVED, WAIVED, CANCELLED)

# action -> (allowed source states, target state). Every state x action pair is answered here.
TRANSITIONS: Final[dict[str, tuple[tuple[str, ...], str]]] = {
    "receive_partial": ((PENDING, PARTIAL), PARTIAL),
    "receive_full": ((PENDING, PARTIAL, OVERDUE), RECEIVED),
    "mark_overdue": ((PENDING, PARTIAL), OVERDUE),
    "waive": ((PENDING, PARTIAL, OVERDUE), WAIVED),
    "cancel": ((PENDING, PARTIAL, OVERDUE), CANCELLED),
}

MANAGER_ROLE: Final = "site_manager"
MIN_APPROVAL_NO_LEN: Final = 3


class DomainError(Exception):
    """Domain rule violation; the API returns it as 409 with a machine-readable code."""

    def __init__(self, code: str, message: str, status_code: int = 409) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


def is_legal(action: str, from_state: str) -> bool:
    rule = TRANSITIONS.get(action)
    if rule is None:
        return False
    return from_state in rule[0]


def target_state(action: str) -> str:
    return TRANSITIONS[action][1]


def now_utc() -> datetime:
    return datetime.now(tz=UTC)


def log_transition(
    session: Session,
    item: PaymentItem,
    from_status: str,
    to_status: str,
    trigger_source: str,
    operator_id: uuid.UUID | None = None,
    detail: str | None = None,
    task_name: str | None = None,
) -> PaymentItemStatusLog:
    """Append one status-log row. Only real changes are logged; the DB check enforces it."""
    if from_status == to_status:
        raise DomainError(
            "no_status_change", f"{from_status} -> {to_status} is not a change", 500
        )
    row = PaymentItemStatusLog(
        item_id=item.id,
        org_id=item.org_id,
        site_id=item.site_id,
        from_status=from_status,
        to_status=to_status,
        trigger_source=trigger_source,
        operator_id=operator_id,
        task_name=task_name,
        detail=detail[:200] if detail else None,
    )
    session.add(row)
    return row


def _apply(
    session: Session,
    item: PaymentItem,
    action: str,
    trigger_source: str,
    operator_id: uuid.UUID | None,
    detail: str | None = None,
    task_name: str | None = None,
) -> str:
    """Guard, flip the status, write the log. Returns the previous status."""
    from_status = item.status
    if not is_legal(action, from_status):
        raise DomainError(
            "illegal_transition",
            f"{from_status} cannot {action}",
            409,
        )
    to_status = target_state(action)
    item.status = to_status
    item.updated_at = now_utc()
    log_transition(
        session, item, from_status, to_status, trigger_source, operator_id, detail, task_name
    )
    return from_status


def outstanding_cents(item: PaymentItem) -> int:
    return item.amount_cents - item.received_cents - item.waived_cents


def record_receipt(
    session: Session,
    item: PaymentItem,
    amount_cents: int,
    settle_date: date,
    trigger_source: str,
    operator_id: uuid.UUID | None,
) -> PaymentReceipt:
    receipt = PaymentReceipt(
        item_id=item.id,
        org_id=item.org_id,
        site_id=item.site_id,
        amount_cents=amount_cents,
        settle_date=settle_date,
        trigger_source=trigger_source,
        created_by=operator_id,
    )
    session.add(receipt)
    return receipt


def receive(
    session: Session,
    item: PaymentItem,
    amount_cents: int,
    settle_date: date,
    operator_id: uuid.UUID | None,
    trigger_source: str = "api",
) -> PaymentItem:
    """Record a receipt.

    Anything that settles the balance closes the item as received; a late part-payment keeps it
    overdue. Every attempt is validated before the item is mutated, so a rejected call leaves the
    row untouched even if the caller swallows the error and commits.
    """
    if amount_cents <= 0:
        raise DomainError("invalid_amount", "amount_cents must be positive", 422)
    if item.status in TERMINAL_STATES:
        raise DomainError("illegal_transition", f"{item.status} cannot receive", 409)

    outstanding = outstanding_cents(item)
    if amount_cents > outstanding:
        raise DomainError(
            "amount_exceeds_outstanding",
            f"receipt {amount_cents} exceeds outstanding {outstanding}",
            422,
        )
    from_status = item.status
    settles = amount_cents == outstanding
    if settles:
        if not is_legal("receive_full", from_status):
            raise DomainError("illegal_transition", f"{from_status} cannot receive", 409)
    elif not is_legal("receive_partial", from_status) and from_status != OVERDUE:
        # A part-payment on an overdue item is legal money movement with no status change, so it
        # is recorded in the receipt ledger and the item stays overdue.
        raise DomainError("illegal_transition", f"{from_status} cannot receive", 409)

    item.received_cents += amount_cents
    item.updated_at = now_utc()
    record_receipt(session, item, amount_cents, settle_date, trigger_source, operator_id)

    if settles:
        target = RECEIVED
        item.settled_on = settle_date
        if from_status == OVERDUE:
            item.overdue_days = max((settle_date - item.due_date).days, 0)
        log_transition(
            session,
            item,
            from_status,
            target,
            trigger_source,
            operator_id,
            f"settled {amount_cents} on {settle_date.isoformat()}",
        )
        item.status = target
    elif from_status in (PARTIAL, OVERDUE):
        # Second part-payment, or a late one: the status does not change, so no log row.
        item.status = from_status
    else:
        item.status = PARTIAL
        log_transition(
            session,
            item,
            from_status,
            PARTIAL,
            trigger_source,
            operator_id,
            f"received {amount_cents} of {item.amount_cents}",
        )
    return item


def mark_overdue(
    session: Session,
    item: PaymentItem,
    as_of: date,
    trigger_source: str = "daily_job",
    task_name: str | None = None,
    operator_id: uuid.UUID | None = None,
) -> PaymentItem:
    """The only way into overdue: the daily job and an explicit manual flag both come here."""
    _apply(
        session,
        item,
        "mark_overdue",
        trigger_source,
        operator_id,
        f"due {item.due_date.isoformat()} as of {as_of.isoformat()}",
        task_name,
    )
    item.overdue_days = max((as_of - item.due_date).days, 0)
    item.updated_at = now_utc()
    return item


def waive(
    session: Session,
    item: PaymentItem,
    approval_no: str,
    operator_id: uuid.UUID | None,
    operator_role: str,
    trigger_source: str = "api",
) -> PaymentItem:
    """Write off the remaining balance: site manager only, approval number required."""
    if operator_role != MANAGER_ROLE:
        raise DomainError("forbidden", "only the site manager may waive", 403)
    approval = (approval_no or "").strip()
    if len(approval) < MIN_APPROVAL_NO_LEN:
        raise DomainError("approval_required", "waive needs an approval number", 422)
    if item.status in TERMINAL_STATES:
        raise DomainError("illegal_transition", f"{item.status} cannot waive", 409)
    written_off = outstanding_cents(item)
    _apply(
        session,
        item,
        "waive",
        trigger_source,
        operator_id,
        f"write-off {written_off} approval {approval}",
    )
    item.waived_cents = item.amount_cents - item.received_cents
    item.waive_approval_no = approval
    item.updated_at = now_utc()
    return item


def cancel(
    session: Session,
    item: PaymentItem,
    operator_id: uuid.UUID | None,
    trigger_source: str = "plan_change",
    detail: str | None = None,
) -> PaymentItem:
    """Cancelling is only reachable from a plan change, never from a manual status edit."""
    if trigger_source != "plan_change":
        raise DomainError("cancel_requires_plan_change", "cancel only by plan change", 409)
    _apply(session, item, "cancel", trigger_source, operator_id, detail)
    return item
