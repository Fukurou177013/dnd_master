from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.models.catalog import CatalogItem


class Character(Base):
    __tablename__ = "characters"
    __table_args__ = (
        CheckConstraint("level BETWEEN 1 AND 20", name="ck_characters_level_range"),
        CheckConstraint(
            "strength BETWEEN 1 AND 30 AND "
            "dexterity BETWEEN 1 AND 30 AND "
            "constitution BETWEEN 1 AND 30 AND "
            "intelligence BETWEEN 1 AND 30 AND "
            "wisdom BETWEEN 1 AND 30 AND "
            "charisma BETWEEN 1 AND 30",
            name="ck_characters_ability_range",
        ),
        CheckConstraint("max_hp >= 0", name="ck_characters_max_hp_non_negative"),
        CheckConstraint("current_hp >= 0", name="ck_characters_current_hp_non_negative"),
        CheckConstraint("temp_hp >= 0", name="ck_characters_temp_hp_non_negative"),
        CheckConstraint("armor_class >= 0", name="ck_characters_armor_class_non_negative"),
        CheckConstraint("speed >= 0", name="ck_characters_speed_non_negative"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
    )
    name: Mapped[str] = mapped_column(String(100))
    level: Mapped[int] = mapped_column(SmallInteger)
    species: Mapped[str] = mapped_column(String(50))
    character_class: Mapped[str] = mapped_column(String(50))
    background: Mapped[str] = mapped_column(String(50))
    strength: Mapped[int] = mapped_column(SmallInteger)
    dexterity: Mapped[int] = mapped_column(SmallInteger)
    constitution: Mapped[int] = mapped_column(SmallInteger)
    intelligence: Mapped[int] = mapped_column(SmallInteger)
    wisdom: Mapped[int] = mapped_column(SmallInteger)
    charisma: Mapped[int] = mapped_column(SmallInteger)
    max_hp: Mapped[int] = mapped_column(Integer)
    current_hp: Mapped[int] = mapped_column(Integer)
    temp_hp: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    armor_class: Mapped[int] = mapped_column(Integer)
    speed: Mapped[int] = mapped_column(Integer)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    data: Mapped[dict[str, Any]] = mapped_column(
        JSONB, server_default=text("'{}'::jsonb")
    )
    inspiration: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    items: Mapped[list[CharacterItem]] = relationship(
        back_populates="character",
        cascade="all, delete-orphan",
        order_by="CharacterItem.position",
        lazy="selectin",
    )
    spells: Mapped[list[CharacterSpell]] = relationship(
        back_populates="character",
        cascade="all, delete-orphan",
        order_by="CharacterSpell.position",
        lazy="selectin",
    )
    attacks: Mapped[list[CharacterAttack]] = relationship(
        back_populates="character",
        cascade="all, delete-orphan",
        order_by="CharacterAttack.position",
        lazy="selectin",
    )
    conditions: Mapped[list[CharacterCondition]] = relationship(
        back_populates="character",
        cascade="all, delete-orphan",
        order_by="CharacterCondition.applied_sequence",
        lazy="selectin",
    )

    @property
    def inventory(self) -> list[CharacterItem]:
        return self.items


class CharacterItem(Base):
    __tablename__ = "character_items"
    __table_args__ = (
        CheckConstraint(
            "quantity BETWEEN 0 AND 9999",
            name="ck_character_items_quantity_range",
        ),
        CheckConstraint(
            "source IN ('granted', 'manual')",
            name="ck_character_items_source",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    character_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("characters.id", ondelete="CASCADE"),
        index=True,
    )
    position: Mapped[int] = mapped_column(Integer)
    name: Mapped[str] = mapped_column(String(120))
    quantity: Mapped[int] = mapped_column(Integer)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    catalog_item_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("catalog_items.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    source: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default=text("'manual'")
    )

    character: Mapped[Character] = relationship(back_populates="items")
    catalog_item: Mapped[CatalogItem | None] = relationship(lazy="raise")


class CharacterSpell(Base):
    __tablename__ = "character_spells"
    __table_args__ = (
        CheckConstraint(
            "level BETWEEN 0 AND 9",
            name="ck_character_spells_level_range",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    character_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("characters.id", ondelete="CASCADE"),
        index=True,
    )
    position: Mapped[int] = mapped_column(Integer)
    name: Mapped[str] = mapped_column(String(120))
    level: Mapped[int] = mapped_column(SmallInteger)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    catalog_item_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("catalog_items.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    character: Mapped[Character] = relationship(back_populates="spells")
    catalog_item: Mapped[CatalogItem | None] = relationship(lazy="raise")


class CharacterAttack(Base):
    __tablename__ = "character_attacks"
    __table_args__ = (
        CheckConstraint(
            "attack_bonus BETWEEN -10 AND 30",
            name="ck_character_attacks_bonus_range",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    character_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("characters.id", ondelete="CASCADE"),
        index=True,
    )
    position: Mapped[int] = mapped_column(Integer)
    name: Mapped[str] = mapped_column(String(120))
    attack_bonus: Mapped[int] = mapped_column(SmallInteger)
    damage: Mapped[str] = mapped_column(String(100))
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    character: Mapped[Character] = relationship(back_populates="attacks")


class CharacterCondition(Base):
    __tablename__ = "character_conditions"
    __table_args__ = (
        CheckConstraint(
            "level IS NULL OR level BETWEEN 1 AND 6",
            name="ck_character_conditions_level_range",
        ),
        UniqueConstraint(
            "character_id",
            "condition_key",
            name="uq_character_conditions_character_key",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    character_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("characters.id", ondelete="CASCADE"),
        index=True,
    )
    condition_key: Mapped[str] = mapped_column(String(120))
    source: Mapped[str] = mapped_column(String(200))
    level: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    duration: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB, nullable=True, server_default=text("null")
    )
    applied_sequence: Mapped[int | None] = mapped_column(
        Integer, nullable=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    character: Mapped[Character] = relationship(back_populates="conditions")
