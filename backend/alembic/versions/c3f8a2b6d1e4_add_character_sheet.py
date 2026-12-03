"""add character sheet inspiration and lists

Revision ID: c3f8a2b6d1e4
Revises: 8c41f0b2d9a7
Create Date: 2026-11-30 12:40:00.000000

"""
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c3f8a2b6d1e4"
down_revision: str | Sequence[str] | None = "8c41f0b2d9a7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column(
        "characters",
        sa.Column(
            "inspiration",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
    )

    op.create_table(
        "character_items",
        sa.Column(
            "id",
            sa.UUID(),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("character_id", sa.UUID(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.CheckConstraint(
            "quantity BETWEEN 0 AND 9999",
            name="ck_character_items_quantity_range",
        ),
        sa.ForeignKeyConstraint(
            ["character_id"],
            ["characters.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_character_items_character_id"),
        "character_items",
        ["character_id"],
        unique=False,
    )

    op.create_table(
        "character_spells",
        sa.Column(
            "id",
            sa.UUID(),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("character_id", sa.UUID(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("level", sa.SmallInteger(), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.CheckConstraint(
            "level BETWEEN 0 AND 9",
            name="ck_character_spells_level_range",
        ),
        sa.ForeignKeyConstraint(
            ["character_id"],
            ["characters.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_character_spells_character_id"),
        "character_spells",
        ["character_id"],
        unique=False,
    )

    op.create_table(
        "character_attacks",
        sa.Column(
            "id",
            sa.UUID(),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("character_id", sa.UUID(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("attack_bonus", sa.SmallInteger(), nullable=False),
        sa.Column("damage", sa.String(length=100), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.CheckConstraint(
            "attack_bonus BETWEEN -10 AND 30",
            name="ck_character_attacks_bonus_range",
        ),
        sa.ForeignKeyConstraint(
            ["character_id"],
            ["characters.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_character_attacks_character_id"),
        "character_attacks",
        ["character_id"],
        unique=False,
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index(
        op.f("ix_character_attacks_character_id"),
        table_name="character_attacks",
    )
    op.drop_table("character_attacks")
    op.drop_index(
        op.f("ix_character_spells_character_id"),
        table_name="character_spells",
    )
    op.drop_table("character_spells")
    op.drop_index(
        op.f("ix_character_items_character_id"),
        table_name="character_items",
    )
    op.drop_table("character_items")
    op.drop_column("characters", "inspiration")
