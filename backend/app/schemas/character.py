import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

AbilityScoreMethod = Literal["manual", "standard_array", "point_buy", "roll_4d6"]
MAX_SHEET_ROWS = 100

REQUIRED_UPDATE_FIELDS = {
    "name",
    "level",
    "species",
    "character_class",
    "background",
    "strength",
    "dexterity",
    "constitution",
    "intelligence",
    "wisdom",
    "charisma",
    "max_hp",
    "current_hp",
    "armor_class",
    "speed",
    "data",
    "ability_score_method",
    "background_ability_bonus",
}


class CharacterBase(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    level: int = Field(ge=1, le=20)
    species: str = Field(min_length=1, max_length=50)
    character_class: str = Field(min_length=1, max_length=50)
    background: str = Field(min_length=1, max_length=50)
    strength: int = Field(ge=1, le=30)
    dexterity: int = Field(ge=1, le=30)
    constitution: int = Field(ge=1, le=30)
    intelligence: int = Field(ge=1, le=30)
    wisdom: int = Field(ge=1, le=30)
    charisma: int = Field(ge=1, le=30)
    max_hp: int = Field(ge=0)
    current_hp: int = Field(ge=0)
    armor_class: int = Field(ge=0)
    speed: int = Field(ge=0)
    notes: str | None = Field(default=None, max_length=10000)
    data: dict[str, Any] = Field(default_factory=dict)


class CharacterCreate(CharacterBase):
    ability_score_method: AbilityScoreMethod
    background_ability_bonus: dict[str, int]
    max_hp: int | None = Field(default=None, ge=0)
    current_hp: int | None = Field(default=None, ge=0)
    armor_class: int | None = Field(default=None, ge=0)
    speed: int | None = Field(default=None, ge=0)


class CharacterUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    level: int | None = Field(default=None, ge=1, le=20)
    species: str | None = Field(default=None, min_length=1, max_length=50)
    character_class: str | None = Field(default=None, min_length=1, max_length=50)
    background: str | None = Field(default=None, min_length=1, max_length=50)
    ability_score_method: AbilityScoreMethod | None = None
    background_ability_bonus: dict[str, int] | None = None
    strength: int | None = Field(default=None, ge=1, le=30)
    dexterity: int | None = Field(default=None, ge=1, le=30)
    constitution: int | None = Field(default=None, ge=1, le=30)
    intelligence: int | None = Field(default=None, ge=1, le=30)
    wisdom: int | None = Field(default=None, ge=1, le=30)
    charisma: int | None = Field(default=None, ge=1, le=30)
    max_hp: int | None = Field(default=None, ge=0)
    current_hp: int | None = Field(default=None, ge=0)
    armor_class: int | None = Field(default=None, ge=0)
    speed: int | None = Field(default=None, ge=0)
    notes: str | None = Field(default=None, max_length=10000)
    data: dict[str, Any] | None = None

    @model_validator(mode="after")
    def reject_null_required_fields(self) -> CharacterUpdate:
        for field in self.model_fields_set & REQUIRED_UPDATE_FIELDS:
            if getattr(self, field) is None:
                raise ValueError(f"Поле {field} не может быть null")
        return self


class CharacterSheetEntryIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    notes: str | None = Field(default=None, max_length=1000)

    @field_validator("name")
    @classmethod
    def strip_name(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("Название не может быть пустым")
        return stripped


class CharacterItemIn(CharacterSheetEntryIn):
    quantity: int = Field(ge=0, le=9999)
    catalog_item_id: uuid.UUID | None = None


class CharacterSpellIn(CharacterSheetEntryIn):
    level: int = Field(ge=0, le=9)


class CharacterAttackIn(CharacterSheetEntryIn):
    attack_bonus: int = Field(ge=-10, le=30)
    damage: str = Field(min_length=1, max_length=100)


class CharacterItemPublic(CharacterItemIn):
    id: uuid.UUID

    model_config = ConfigDict(from_attributes=True)


class CharacterSpellPublic(CharacterSpellIn):
    id: uuid.UUID

    model_config = ConfigDict(from_attributes=True)


class CharacterAttackPublic(CharacterAttackIn):
    id: uuid.UUID

    model_config = ConfigDict(from_attributes=True)


class DerivedAttack(BaseModel):
    name: str
    attack_bonus: int
    damage: str
    ability: Literal["strength", "dexterity"]
    catalog_item_id: uuid.UUID | None = None


class CharacterSheetUpdate(BaseModel):
    inspiration: bool | None = None
    inventory: list[CharacterItemIn] | None = Field(
        default=None, max_length=MAX_SHEET_ROWS
    )
    spells: list[CharacterSpellIn] | None = Field(
        default=None, max_length=MAX_SHEET_ROWS
    )
    attacks: list[CharacterAttackIn] | None = Field(
        default=None, max_length=MAX_SHEET_ROWS
    )


class CharacterPublic(CharacterBase):
    id: uuid.UUID
    inspiration: bool = False
    inventory: list[CharacterItemPublic] = Field(default_factory=list)
    spells: list[CharacterSpellPublic] = Field(default_factory=list)
    attacks: list[CharacterAttackPublic] = Field(default_factory=list)
    derived_attacks: list[DerivedAttack] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


class CharacterSummary(CharacterBase):
    id: uuid.UUID
    inspiration: bool = False
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


class AbilityScoreRoll(BaseModel):
    method: AbilityScoreMethod
    scores: dict[str, int]
