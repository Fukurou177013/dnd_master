"""add character spell catalog link

Revision ID: f6c9d3a4b5e7
Revises: e5b8c1d2a3f4
Create Date: 2026-12-14 13:30:00.000000

"""
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "f6c9d3a4b5e7"
down_revision: str | Sequence[str] | None = "e5b8c1d2a3f4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column(
        "character_spells",
        sa.Column("catalog_item_id", sa.UUID(), nullable=True),
    )
    op.create_index(
        op.f("ix_character_spells_catalog_item_id"),
        "character_spells",
        ["catalog_item_id"],
        unique=False,
    )
    op.create_foreign_key(
        "fk_character_spells_catalog_item_id",
        "character_spells",
        "catalog_items",
        ["catalog_item_id"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_constraint(
        "fk_character_spells_catalog_item_id",
        "character_spells",
        type_="foreignkey",
    )
    op.drop_index(
        op.f("ix_character_spells_catalog_item_id"),
        table_name="character_spells",
    )
    op.drop_column("character_spells", "catalog_item_id")
