"""add monster statblocks, character conditions and temp hp

Revision ID: b2f7d8a3c6e1
Revises: a9c4e7d2b3f5
Create Date: 2026-12-21 17:30:00.000000

"""
from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "b2f7d8a3c6e1"
down_revision: str | Sequence[str] | None = "a9c4e7d2b3f5"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "monster_statblocks",
        sa.Column(
            "id",
            sa.UUID(),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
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
        sa.UniqueConstraint("key", name="uq_monster_statblocks_key"),
    )
    op.create_index(
        op.f("ix_monster_statblocks_chunk_key"),
        "monster_statblocks",
        ["chunk_key"],
        unique=True,
    )

    op.create_table(
        "character_conditions",
        sa.Column(
            "id",
            sa.UUID(),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column(
            "character_id",
            sa.UUID(),
            nullable=False,
        ),
        sa.Column("condition_key", sa.String(length=120), nullable=False),
        sa.Column("source", sa.String(length=200), nullable=False),
        sa.Column("level", sa.SmallInteger(), nullable=True),
        sa.Column(
            "duration",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("null"),
            nullable=True,
        ),
        sa.Column("applied_sequence", sa.Integer(), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(
            ["character_id"],
            ["characters.id"],
            name="fk_character_conditions_character_id",
            ondelete="CASCADE",
        ),
        sa.CheckConstraint(
            "level IS NULL OR level BETWEEN 1 AND 6",
            name="ck_character_conditions_level_range",
        ),
        sa.UniqueConstraint(
            "character_id",
            "condition_key",
            name="uq_character_conditions_character_key",
        ),
    )
    op.create_index(
        op.f("ix_character_conditions_character_id"),
        "character_conditions",
        ["character_id"],
        unique=False,
    )

    op.add_column(
        "characters",
        sa.Column(
            "temp_hp",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
    )
    op.create_check_constraint(
        "ck_characters_temp_hp_non_negative",
        "characters",
        "temp_hp >= 0",
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_constraint(
        "ck_characters_temp_hp_non_negative",
        "characters",
        type_="check",
    )
    op.drop_column("characters", "temp_hp")

    op.drop_index(
        op.f("ix_character_conditions_character_id"),
        table_name="character_conditions",
    )
    op.drop_table("character_conditions")

    op.drop_index(
        op.f("ix_monster_statblocks_chunk_key"),
        table_name="monster_statblocks",
    )
    op.drop_table("monster_statblocks")
