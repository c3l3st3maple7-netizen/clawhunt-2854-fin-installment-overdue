"""fin_payment_receipt: one row per receipt, so received_cents can be re-derived

Revision ID: 0005_payment_receipt
Revises: 0004_payment_item_status_logs
Create Date: 2026-12-20
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0005_payment_receipt"
down_revision = "0004_payment_item_status_logs"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "fin_payment_receipt",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("org_id", sa.UUID(), nullable=False),
        sa.Column("site_id", sa.UUID(), nullable=False),
        sa.Column("item_id", sa.UUID(), nullable=False),
        sa.Column("amount_cents", sa.Integer(), nullable=False),
        sa.Column("settle_date", sa.Date(), nullable=False),
        sa.Column("trigger_source", sa.String(length=40), nullable=False),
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
        sa.CheckConstraint("amount_cents > 0", name="ck_payment_receipt_amount_positive"),
        sa.ForeignKeyConstraint(["item_id"], ["fin_payment_item.id"]),
    )
    op.create_index(
        "ix_fin_payment_receipt_item_id", "fin_payment_receipt", ["item_id"], unique=False
    )
    op.create_index(
        "ix_fin_payment_receipt_org_id", "fin_payment_receipt", ["org_id"], unique=False
    )
    op.create_index(
        "ix_fin_payment_receipt_site_id", "fin_payment_receipt", ["site_id"], unique=False
    )


def downgrade() -> None:
    op.drop_index("ix_fin_payment_receipt_site_id", table_name="fin_payment_receipt")
    op.drop_index("ix_fin_payment_receipt_org_id", table_name="fin_payment_receipt")
    op.drop_index("ix_fin_payment_receipt_item_id", table_name="fin_payment_receipt")
    op.drop_table("fin_payment_receipt")
