"""Data layer: site config / payment plan / instalment item / receipt / status log.

Every business table carries the platform's common columns (id UUID, org_id, site_id,
created_at, created_by, updated_at, deleted_at soft delete) and money is an integer number
of cents. The CHECK constraints below are the database's own copy of the domain rules, so a
bypassed code path still cannot store a negative receipt or an unknown status.
"""

from __future__ import annotations

import os
import uuid
from datetime import date, datetime

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
    create_engine,
    text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker

STATUS_VALUES: tuple[str, ...] = (
    "pending",
    "partially_received",
    "received",
    "overdue",
    "waived",
    "cancelled",
)
STATUS_CHECK = "status IN (" + ", ".join(f"'{value}'" for value in STATUS_VALUES) + ")"


class Base(DeclarativeBase):
    pass


class SiteConfig(Base):
    """Per-site configuration: the grace window and the timezone the daily job uses."""

    __tablename__ = "fin_site_config"
    __table_args__ = (
        CheckConstraint("grace_days >= 0 AND grace_days <= 60", name="ck_site_config_grace_days"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    org_id: Mapped[uuid.UUID] = mapped_column(index=True)
    site_id: Mapped[uuid.UUID] = mapped_column(unique=True)
    timezone: Mapped[str] = mapped_column(
        String(64), default="Asia/Shanghai", server_default=text("'Asia/Shanghai'")
    )
    grace_days: Mapped[int] = mapped_column(Integer, default=3, server_default=text("3"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()")
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()")
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class PaymentPlan(Base):
    __tablename__ = "fin_payment_plan"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    org_id: Mapped[uuid.UUID] = mapped_column(index=True)
    site_id: Mapped[uuid.UUID] = mapped_column(index=True)
    contract_id: Mapped[uuid.UUID] = mapped_column(index=True)
    total_cents: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(
        String(24), default="active", server_default=text("'active'")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()")
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()")
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class PaymentItem(Base):
    """One instalment of a plan: the row the state machine moves."""

    __tablename__ = "fin_payment_item"
    __table_args__ = (
        UniqueConstraint("plan_id", "seq", name="uq_payment_item_plan_seq"),
        CheckConstraint(STATUS_CHECK, name="ck_payment_item_status"),
        CheckConstraint("amount_cents > 0", name="ck_payment_item_amount_positive"),
        CheckConstraint("received_cents >= 0", name="ck_payment_item_received_non_negative"),
        CheckConstraint("waived_cents >= 0", name="ck_payment_item_waived_non_negative"),
        CheckConstraint(
            "received_cents + waived_cents <= amount_cents",
            name="ck_payment_item_within_amount",
        ),
        CheckConstraint(
            "overdue_days IS NULL OR overdue_days >= 0", name="ck_payment_item_overdue_days"
        ),
        Index("ix_payment_item_site_due", "site_id", "due_date"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    org_id: Mapped[uuid.UUID] = mapped_column(index=True)
    site_id: Mapped[uuid.UUID] = mapped_column(index=True)
    plan_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("fin_payment_plan.id"), index=True)
    seq: Mapped[int] = mapped_column(Integer)
    due_date: Mapped[date] = mapped_column(Date)
    amount_cents: Mapped[int] = mapped_column(Integer)
    received_cents: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    waived_cents: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    status: Mapped[str] = mapped_column(
        String(24), default="pending", server_default=text("'pending'"), index=True
    )
    overdue_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    settled_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    waive_approval_no: Mapped[str | None] = mapped_column(String(60), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()")
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()")
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class PaymentReceipt(Base):
    """Every receipt in its own row, so received_cents can always be re-derived and audited."""

    __tablename__ = "fin_payment_receipt"
    __table_args__ = (
        CheckConstraint("amount_cents > 0", name="ck_payment_receipt_amount_positive"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    org_id: Mapped[uuid.UUID] = mapped_column(index=True)
    site_id: Mapped[uuid.UUID] = mapped_column(index=True)
    item_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("fin_payment_item.id"), index=True)
    amount_cents: Mapped[int] = mapped_column(Integer)
    settle_date: Mapped[date] = mapped_column(Date)
    trigger_source: Mapped[str] = mapped_column(String(40))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()")
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()")
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class PaymentItemStatusLog(Base):
    """One row per real status change: from, to, trigger source, operator or task name, time.

    The table name `payment_item_status_logs` is the one the order's scope names.
    """

    __tablename__ = "payment_item_status_logs"
    __table_args__ = (
        CheckConstraint(STATUS_CHECK.replace("status", "from_status"), name="ck_status_log_from"),
        CheckConstraint(STATUS_CHECK.replace("status", "to_status"), name="ck_status_log_to"),
        CheckConstraint("from_status <> to_status", name="ck_status_log_actual_change"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    item_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("fin_payment_item.id"), index=True)
    org_id: Mapped[uuid.UUID]
    site_id: Mapped[uuid.UUID]
    from_status: Mapped[str] = mapped_column(String(24))
    to_status: Mapped[str] = mapped_column(String(24))
    trigger_source: Mapped[str] = mapped_column(String(40))
    operator_id: Mapped[uuid.UUID | None] = mapped_column(nullable=True)
    task_name: Mapped[str | None] = mapped_column(String(60), nullable=True)
    detail: Mapped[str | None] = mapped_column(String(200), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()")
    )


DATABASE_URL = os.environ.get(
    "DATABASE_URL",
    "postgresql+psycopg://postgres:poc_local_pw@127.0.0.1:55718/qa_2854",
)

engine = create_engine(DATABASE_URL, pool_pre_ping=True, future=True)
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False, future=True)


def create_all() -> None:
    Base.metadata.create_all(engine)


def get_session() -> Session:
    return SessionLocal()
