"""fin_site_config: per-site grace window and timezone

Revision ID: 0001_site_config
Revises:
Create Date: 2026-12-20

Money is an integer number of cents; every business table carries the platform's common
columns (id UUID, org_id, site_id, timestamps, soft delete). This revision is the first
of the five-table S4-FIN-004 schema (site config -> plan -> item -> status logs -> receipt).
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0001_site_config"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "fin_site_config",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("org_id", sa.UUID(), nullable=False),
        sa.Column("site_id", sa.UUID(), nullable=False),
        sa.Column(
            "timezone",
            sa.String(length=64),
            server_default=sa.text("'Asia/Shanghai'"),
            nullable=False,
        ),
        sa.Column(
            "grace_days", sa.Integer(), server_default=sa.text("3"), nullable=False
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
        sa.UniqueConstraint("site_id"),
        sa.CheckConstraint(
            "grace_days >= 0 AND grace_days <= 60", name="ck_site_config_grace_days"
        ),
    )
    op.create_index(
        "ix_fin_site_config_org_id", "fin_site_config", ["org_id"], unique=False
    )


def downgrade() -> None:
    op.drop_index("ix_fin_site_config_org_id", table_name="fin_site_config")
    op.drop_table("fin_site_config")
