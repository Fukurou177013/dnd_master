"""add srd catalog items and character item link

Revision ID: d4a7c2e9f610
Revises: c3f8a2b6d1e4
Create Date: 2026-12-08 13:40:00.000000

"""
from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "d4a7c2e9f610"
down_revision: str | Sequence[str] | None = "c3f8a2b6d1e4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "catalog_items",
        sa.Column(
            "id",
            sa.UUID(),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("category", sa.String(length=20), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("name_ru", sa.String(length=120), nullable=True),
        sa.Column("level", sa.SmallInteger(), nullable=True),
        sa.Column("school", sa.String(length=40), nullable=True),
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
    )
    op.create_index(
        op.f("ix_catalog_items_category"),
        "catalog_items",
        ["category"],
        unique=False,
    )
    op.create_index(
        op.f("ix_catalog_items_name"),
        "catalog_items",
        ["name"],
        unique=False,
    )
    op.create_index(
        op.f("ix_catalog_items_chunk_key"),
        "catalog_items",
        ["chunk_key"],
        unique=True,
    )

    op.add_column(
        "character_items",
        sa.Column("catalog_item_id", sa.UUID(), nullable=True),
    )
    op.create_index(
        op.f("ix_character_items_catalog_item_id"),
        "character_items",
        ["catalog_item_id"],
        unique=False,
    )
    op.create_foreign_key(
        "fk_character_items_catalog_item_id",
        "character_items",
        "catalog_items",
        ["catalog_item_id"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_constraint(
        "fk_character_items_catalog_item_id",
        "character_items",
        type_="foreignkey",
    )
    op.drop_index(
        op.f("ix_character_items_catalog_item_id"),
        table_name="character_items",
    )
    op.drop_column("character_items", "catalog_item_id")

    op.drop_index(
        op.f("ix_catalog_items_chunk_key"),
        table_name="catalog_items",
    )
    op.drop_index(
        op.f("ix_catalog_items_name"),
        table_name="catalog_items",
    )
    op.drop_index(
        op.f("ix_catalog_items_category"),
        table_name="catalog_items",
    )
    op.drop_table("catalog_items")
