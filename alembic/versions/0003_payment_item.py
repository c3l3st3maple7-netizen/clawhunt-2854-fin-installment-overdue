"""fin_payment_item: one instalment row moved by the state machine

Revision ID: 0003_payment_item
Revises: 0002_payment_plan
Create Date: 2026-12-20
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0003_payment_item"
down_revision = "0002_payment_plan"
branch_labels = None
depends_on = None

STATUS_CHECK = (
    "status IN ('pending', 'partially_received', 'received', 'overdue', 'waived', 'cancelled')"
)


def upgrade() -> None:
    op.create_table(
        "fin_payment_item",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("org_id", sa.UUID(), nullable=False),
        sa.Column("site_id", sa.UUID(), nullable=False),
        sa.Column("plan_id", sa.UUID(), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("due_date", sa.Date(), nullable=False),
        sa.Column("amount_cents", sa.Integer(), nullable=False),
        sa.Column(
            "received_cents", sa.Integer(), server_default=sa.text("0"), nullable=False
        ),
        sa.Column(
            "waived_cents", sa.Integer(), server_default=sa.text("0"), nullable=False
        ),
        sa.Column(
            "status",
            sa.String(length=24),
            server_default=sa.text("'pending'"),
            nullable=False,
        ),
        sa.Column("overdue_days", sa.Integer(), nullable=True),
        sa.Column("settled_on", sa.Date(), nullable=True),
        sa.Column("waive_approval_no", sa.String(length=60), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("created_by", sa.UUID(), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("plan_id", "seq", name="uq_payment_item_plan_seq"),
        sa.CheckConstraint(STATUS_CHECK, name="ck_payment_item_status"),
        sa.CheckConstraint("amount_cents > 0", name="ck_payment_item_amount_positive"),
        sa.CheckConstraint(
            "received_cents >= 0", name="ck_payment_item_received_non_negative"
        ),
        sa.CheckConstraint(
            "waived_cents >= 0", name="ck_payment_item_waived_non_negative"
        ),
        sa.CheckConstraint(
            "received_cents + waived_cents <= amount_cents",
            name="ck_payment_item_within_amount",
        ),
        sa.CheckConstraint(
            "overdue_days IS NULL OR overdue_days >= 0",
            name="ck_payment_item_overdue_days",
        ),
        sa.ForeignKeyConstraint(["plan_id"], ["fin_payment_plan.id"]),
    )
    op.create_index(
        "ix_fin_payment_item_org_id", "fin_payment_item", ["org_id"], unique=False
    )
    op.create_index(
        "ix_fin_payment_item_plan_id", "fin_payment_item", ["plan_id"], unique=False
    )
    op.create_index(
        "ix_fin_payment_item_site_id", "fin_payment_item", ["site_id"], unique=False
    )
    op.create_index(
        "ix_fin_payment_item_status", "fin_payment_item", ["status"], unique=False
    )
    op.create_index(
        "ix_payment_item_site_due",
        "fin_payment_item",
        ["site_id", "due_date"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_payment_item_site_due", table_name="fin_payment_item")
    op.drop_index("ix_fin_payment_item_status", table_name="fin_payment_item")
    op.drop_index("ix_fin_payment_item_site_id", table_name="fin_payment_item")
    op.drop_index("ix_fin_payment_item_plan_id", table_name="fin_payment_item")
    op.drop_index("ix_fin_payment_item_org_id", table_name="fin_payment_item")
    op.drop_table("fin_payment_item")
