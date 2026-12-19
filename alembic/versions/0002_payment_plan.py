"""fin_payment_plan: one instalment plan per contract

Revision ID: 0002_payment_plan
Revises: 0001_site_config
Create Date: 2026-12-20
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0002_payment_plan"
down_revision = "0001_site_config"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "fin_payment_plan",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("org_id", sa.UUID(), nullable=False),
        sa.Column("site_id", sa.UUID(), nullable=False),
        sa.Column("contract_id", sa.UUID(), nullable=False),
        sa.Column("total_cents", sa.Integer(), nullable=False),
        sa.Column(
            "status",
            sa.String(length=24),
            server_default=sa.text("'active'"),
            nullable=False,
        ),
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
    )
    op.create_index(
        "ix_fin_payment_plan_contract_id",
        "fin_payment_plan",
        ["contract_id"],
        unique=False,
    )
    op.create_index(
        "ix_fin_payment_plan_org_id", "fin_payment_plan", ["org_id"], unique=False
    )
    op.create_index(
        "ix_fin_payment_plan_site_id", "fin_payment_plan", ["site_id"], unique=False
    )


def downgrade() -> None:
    op.drop_index("ix_fin_payment_plan_site_id", table_name="fin_payment_plan")
    op.drop_index("ix_fin_payment_plan_org_id", table_name="fin_payment_plan")
    op.drop_index("ix_fin_payment_plan_contract_id", table_name="fin_payment_plan")
    op.drop_table("fin_payment_plan")
