"""Plan change: the only flow allowed to put an instalment into `cancelled`.

A plan revision (scope shrink, contract amendment) cancels the instalments it drops. The flow
cancels only open items; instalments already received, waived or cancelled are left as they are,
so a repeated plan change is harmless.
"""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import PaymentItem
from app.finance.state_machine import CANCELLED, RECEIVED, WAIVED, DomainError, cancel

CLOSED_STATES = (RECEIVED, WAIVED, CANCELLED)


def cancel_open_items(
    session: Session,
    plan_id: uuid.UUID,
    org_id: uuid.UUID,
    site_id: uuid.UUID,
    operator_id: uuid.UUID | None,
    reason: str = "plan change",
) -> list[PaymentItem]:
    """Cancel every not-yet-closed instalment of the plan that belongs to this org and site."""
    rows = session.scalars(
        select(PaymentItem)
        .where(
            PaymentItem.plan_id == plan_id,
            PaymentItem.org_id == org_id,
            PaymentItem.site_id == site_id,
            PaymentItem.deleted_at.is_(None),
        )
        .with_for_update()
    ).all()
    if not rows:
        raise DomainError("not_found", "plan has no instalments in this scope", 404)
    cancelled: list[PaymentItem] = []
    for item in rows:
        if item.status in CLOSED_STATES:
            continue
        cancel(session, item, operator_id, trigger_source="plan_change", detail=reason)
        cancelled.append(item)
    return cancelled
