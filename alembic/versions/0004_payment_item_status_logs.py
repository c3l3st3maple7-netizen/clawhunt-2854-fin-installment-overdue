"""payment_item_status_logs: append-only audit trail of every real status change

Revision ID: 0004_payment_item_status_logs
Revises: 0003_payment_item
Create Date: 2026-12-20

The table name is the one the order's scope names: `payment_item_status_logs`
(from_status, to_status, trigger_source, operator_id / task_name, created_at).
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0004_payment_item_status_logs"
down_revision = "0003_payment_item"
branch_labels = None
depends_on = None

FROM_STATUS_CHECK = (
    "from_status IN "
    "('pending', 'partially_received', 'received', 'overdue', 'waived', 'cancelled')"
)
TO_STATUS_CHECK = (
    "to_status IN "
    "('pending', 'partially_received', 'received', 'overdue', 'waived', 'cancelled')"
)


def upgrade() -> None:
    op.create_table(
        "payment_item_status_logs",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("item_id", sa.UUID(), nullable=False),
        sa.Column("org_id", sa.UUID(), nullable=False),
        sa.Column("site_id", sa.UUID(), nullable=False),
        sa.Column("from_status", sa.String(length=24), nullable=False),
        sa.Column("to_status", sa.String(length=24), nullable=False),
        sa.Column("trigger_source", sa.String(length=40), nullable=False),
        sa.Column("operator_id", sa.UUID(), nullable=True),
        sa.Column("task_name", sa.String(length=60), nullable=True),
        sa.Column("detail", sa.String(length=200), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint(FROM_STATUS_CHECK, name="ck_status_log_from"),
        sa.CheckConstraint(TO_STATUS_CHECK, name="ck_status_log_to"),
        sa.CheckConstraint("from_status <> to_status", name="ck_status_log_actual_change"),
        sa.ForeignKeyConstraint(["item_id"], ["fin_payment_item.id"]),
    )
    op.create_index(
        "ix_payment_item_status_logs_item_id",
        "payment_item_status_logs",
        ["item_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        "ix_payment_item_status_logs_item_id", table_name="payment_item_status_logs"
    )
    op.drop_table("payment_item_status_logs")
