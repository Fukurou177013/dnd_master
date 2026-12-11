"""add rule options catalog and character item source

Revision ID: e5b8c1d2a3f4
Revises: d4a7c2e9f610
Create Date: 2026-12-09 20:40:00.000000

"""
from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "e5b8c1d2a3f4"
down_revision: str | Sequence[str] | None = "d4a7c2e9f610"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "rule_options",
        sa.Column(
            "id",
            sa.UUID(),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("category", sa.String(length=32), nullable=False),
        sa.Column("key", sa.String(length=120), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("name_ru", sa.String(length=120), nullable=True),
        sa.Column(
            "properties",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("chunk_key", sa.String(length=64), nullable=False),
        sa.Column("license", sa.String(length=50), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "category",
            "key",
            name="uq_rule_options_category_key",
        ),
    )
    op.create_index(
        op.f("ix_rule_options_category"),
        "rule_options",
        ["category"],
        unique=False,
    )
    op.create_index(
        op.f("ix_rule_options_chunk_key"),
        "rule_options",
        ["chunk_key"],
        unique=True,
    )

    op.add_column(
        "character_items",
        sa.Column(
            "source",
            sa.String(length=16),
            server_default=sa.text("'manual'"),
            nullable=False,
        ),
    )
    op.create_check_constraint(
        "ck_character_items_source",
        "character_items",
        "source IN ('granted', 'manual')",
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_constraint(
        "ck_character_items_source",
        "character_items",
        type_="check",
    )
    op.drop_column("character_items", "source")

    op.drop_index(
        op.f("ix_rule_options_chunk_key"),
        table_name="rule_options",
    )
    op.drop_index(
        op.f("ix_rule_options_category"),
        table_name="rule_options",
    )
    op.drop_table("rule_options")
