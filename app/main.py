"""HTTP layer: instalment receipts, waive, plan-change cancel, overdue job, read models.

Auth is an S2-IAM stub: X-User-Id / X-Role / X-Org-Id / X-Site-Id stand in for the real token.
`identity()` is the single integration point named in the README; swapping it for the real IAM
module leaves the finance package untouched. Scope is enforced per request: an item of another
org or site answers 403 and never leaks its contents.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime
from typing import Annotated

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db import PaymentItem, PaymentItemStatusLog, PaymentReceipt, SiteConfig
from app.db import SessionLocal as SessionFactory
from app.finance import overdue_job, state_machine
from app.finance.plan_change import cancel_open_items
from app.finance.state_machine import DomainError

ROLES = ("member", "site_manager", "finance_admin")
SYSTEM_ROLES = ("site_manager", "finance_admin")
DEFAULT_TZ = overdue_job.DEFAULT_TZ


class Identity(BaseModel):
    user_id: uuid.UUID
    role: str
    org_id: uuid.UUID
    site_id: uuid.UUID


class ReceiptIn(BaseModel):
    amount_cents: int = Field(gt=0, le=10**12)
    settle_date: date | None = None


class WaiveIn(BaseModel):
    approval_no: str = Field(min_length=3, max_length=60)
    reason: str | None = Field(default=None, max_length=200)


class CancelIn(BaseModel):
    reason: str | None = Field(default=None, max_length=200)


class JobIn(BaseModel):
    now_utc: str | None = None


def get_session() -> Iterator[Session]:
    session = SessionFactory()
    try:
        yield session
    finally:
        session.close()


def identity(
    x_user_id: Annotated[str, Header()],
    x_role: Annotated[str, Header()],
    x_org_id: Annotated[str, Header()],
    x_site_id: Annotated[str, Header()],
) -> Identity:
    """Replace this function with the S2-IAM token parser when that module lands."""
    if x_role not in ROLES:
        raise HTTPException(status_code=403, detail={"code": "unknown_role"})
    try:
        return Identity(
            user_id=uuid.UUID(x_user_id),
            role=x_role,
            org_id=uuid.UUID(x_org_id),
            site_id=uuid.UUID(x_site_id),
        )
    except (ValueError, AttributeError, TypeError) as exc:
        raise HTTPException(status_code=401, detail={"code": "invalid_identity"}) from exc


def _item(session: Session, item_id: uuid.UUID, who: Identity) -> PaymentItem:
    item = session.get(PaymentItem, item_id)
    if item is None or item.deleted_at is not None:
        raise HTTPException(status_code=404, detail={"code": "not_found"})
    if item.org_id != who.org_id or item.site_id != who.site_id:
        raise HTTPException(status_code=403, detail={"code": "out_of_scope"})
    return item


def _domain_error(exc: DomainError) -> HTTPException:
    return HTTPException(
        status_code=exc.status_code,
        detail={"code": exc.code, "message": exc.message},
    )


def site_local_date(session: Session, site_id: uuid.UUID, now: datetime | None = None) -> date:
    """A receipt's default settle date is the site's calendar day, not the server's."""
    config = session.scalar(select(SiteConfig).where(SiteConfig.site_id == site_id))
    tz_name = config.timezone if config else DEFAULT_TZ
    return overdue_job.local_today(tz_name, now or datetime.now(tz=UTC))


def parse_instant(raw: str | None) -> datetime:
    if not raw:
        return datetime.now(tz=UTC)
    try:
        return overdue_job.as_utc(datetime.fromisoformat(raw.replace("Z", "+00:00")))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail={"code": "invalid_now_utc"}) from exc


def create_app() -> FastAPI:
    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        # The schema is applied by scripts/migrate.sh, never by the web process: a production
        # deploy must not create tables behind the migration history's back.
        yield

    app = FastAPI(title="S4-FIN-004 instalment state machine", version="1.0.0", lifespan=lifespan)

    @app.exception_handler(DomainError)
    def _on_domain_error(_: Request, exc: DomainError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={"detail": {"code": exc.code, "message": exc.message}},
        )

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/api/finance/payment-items/{item_id}/receipts")
    def add_receipt(
        item_id: uuid.UUID,
        body: ReceiptIn,
        who: Annotated[Identity, Depends(identity)],
        session: Annotated[Session, Depends(get_session)],
    ) -> dict[str, object]:
        item = _item(session, item_id, who)
        settle = body.settle_date or site_local_date(session, item.site_id)
        before = item.status
        try:
            state_machine.receive(session, item, body.amount_cents, settle, who.user_id)
        except DomainError as exc:
            session.rollback()
            raise _domain_error(exc) from exc
        session.commit()
        return {
            "id": str(item.id),
            "status": item.status,
            "changed": before != item.status,
            "received_cents": item.received_cents,
            "outstanding_cents": state_machine.outstanding_cents(item),
            "settled_on": item.settled_on.isoformat() if item.settled_on else None,
            "overdue_days": item.overdue_days,
        }

    @app.post("/api/finance/payment-items/{item_id}/waive")
    def waive_item(
        item_id: uuid.UUID,
        body: WaiveIn,
        who: Annotated[Identity, Depends(identity)],
        session: Annotated[Session, Depends(get_session)],
    ) -> dict[str, object]:
        item = _item(session, item_id, who)
        try:
            state_machine.waive(
                session, item, body.approval_no, who.user_id, who.role, trigger_source="api"
            )
        except DomainError as exc:
            session.rollback()
            raise _domain_error(exc) from exc
        session.commit()
        return {
            "id": str(item.id),
            "status": item.status,
            "waived_cents": item.waived_cents,
            "waive_approval_no": item.waive_approval_no,
        }

    @app.post("/api/finance/payment-items/{item_id}/cancel")
    def cancel_item(
        item_id: uuid.UUID,
        body: CancelIn,
        who: Annotated[Identity, Depends(identity)],
        session: Annotated[Session, Depends(get_session)],
    ) -> dict[str, object]:
        """A manual status edit can never cancel: only the plan-change path below can."""
        item = _item(session, item_id, who)
        try:
            state_machine.cancel(session, item, who.user_id, trigger_source="manual_edit")
        except DomainError as exc:
            session.rollback()
            raise _domain_error(exc) from exc
        session.commit()
        return {"id": str(item.id), "status": item.status}

    @app.post("/api/finance/plans/{plan_id}/plan-change-cancel")
    def plan_change_cancel(
        plan_id: uuid.UUID,
        body: CancelIn,
        who: Annotated[Identity, Depends(identity)],
        session: Annotated[Session, Depends(get_session)],
    ) -> dict[str, object]:
        """The plan-change flow: the only route that may put an instalment into cancelled."""
        if who.role not in SYSTEM_ROLES:
            raise HTTPException(status_code=403, detail={"code": "forbidden"})
        try:
            cancelled = cancel_open_items(
                session,
                plan_id,
                who.org_id,
                who.site_id,
                who.user_id,
                reason=body.reason or "plan change",
            )
        except DomainError as exc:
            session.rollback()
            raise _domain_error(exc) from exc
        session.commit()
        return {"plan_id": str(plan_id), "cancelled_count": len(cancelled),
                "cancelled_item_ids": [str(i) for i in cancelled]}

    @app.post("/api/finance/overdue-runs")
    def run_overdue(
        who: Annotated[Identity, Depends(identity)],
        session: Annotated[Session, Depends(get_session)],
        body: JobIn | None = None,
    ) -> dict[str, object]:
        if who.role not in SYSTEM_ROLES:
            raise HTTPException(status_code=403, detail={"code": "forbidden"})
        now = parse_instant(body.now_utc if body else None)
        result = overdue_job.run_daily_overdue(session, now, who.org_id)
        session.commit()
        return {
            "newly_overdue_count": result.newly_overdue_count,
            "newly_overdue_amount_cents": result.newly_overdue_amount_cents,
            "scanned_count": result.scanned_count,
            "idempotent_skipped": result.idempotent_skipped,
            "run_date_by_site": {k: v.isoformat() for k, v in result.run_date_by_site.items()},
        }

    @app.get("/api/finance/payment-items/{item_id}")
    def get_item(
        item_id: uuid.UUID,
        who: Annotated[Identity, Depends(identity)],
        session: Annotated[Session, Depends(get_session)],
    ) -> dict[str, object]:
        item = _item(session, item_id, who)
        return {
            "id": str(item.id),
            "status": item.status,
            "due_date": item.due_date.isoformat(),
            "amount_cents": item.amount_cents,
            "received_cents": item.received_cents,
            "waived_cents": item.waived_cents,
            "outstanding_cents": state_machine.outstanding_cents(item),
            "overdue_days": item.overdue_days,
            "settled_on": item.settled_on.isoformat() if item.settled_on else None,
            "waive_approval_no": item.waive_approval_no,
        }

    @app.get("/api/finance/payment-items/{item_id}/receipts")
    def list_receipts(
        item_id: uuid.UUID,
        who: Annotated[Identity, Depends(identity)],
        session: Annotated[Session, Depends(get_session)],
    ) -> dict[str, object]:
        item = _item(session, item_id, who)
        rows = session.scalars(
            select(PaymentReceipt)
            .where(PaymentReceipt.item_id == item.id, PaymentReceipt.deleted_at.is_(None))
            .order_by(PaymentReceipt.created_at)
        ).all()
        return {
            "item_id": str(item.id),
            "received_cents": item.received_cents,
            "receipts": [
                {
                    "id": str(row.id),
                    "amount_cents": row.amount_cents,
                    "settle_date": row.settle_date.isoformat(),
                    "trigger_source": row.trigger_source,
                }
                for row in rows
            ],
        }

    @app.get("/api/finance/payment-items/{item_id}/status-logs")
    def list_status_logs(
        item_id: uuid.UUID,
        who: Annotated[Identity, Depends(identity)],
        session: Annotated[Session, Depends(get_session)],
        limit: Annotated[int, Query(ge=1, le=500)] = 100,
    ) -> dict[str, object]:
        item = _item(session, item_id, who)
        rows = session.scalars(
            select(PaymentItemStatusLog)
            .where(PaymentItemStatusLog.item_id == item.id)
            .order_by(PaymentItemStatusLog.created_at)
            .limit(limit)
        ).all()
        total = session.scalar(
            select(func.count())
            .select_from(PaymentItemStatusLog)
            .where(PaymentItemStatusLog.item_id == item.id)
        )
        return {
            "item_id": str(item.id),
            "total": total,
            "logs": [
                {
                    "from_status": row.from_status,
                    "to_status": row.to_status,
                    "trigger_source": row.trigger_source,
                    "operator_id": str(row.operator_id) if row.operator_id else None,
                    "task_name": row.task_name,
                    "detail": row.detail,
                }
                for row in rows
            ],
        }

    return app


app = create_app()
