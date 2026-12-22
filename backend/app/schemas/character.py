import json
import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.schemas.catalog import CatalogItemPublic

AbilityScoreMethod = Literal["manual", "standard_array", "point_buy", "roll_4d6"]
MAX_SHEET_ROWS = 100
MAX_DATA_CHARS = 20_000
MAX_DATA_DEPTH = 8


def _check_data_payload(value: dict[str, Any] | None) -> dict[str, Any] | None:
    if value is None:
        return None
    stack: list[tuple[Any, int]] = [(value, 1)]
    while stack:
        node, depth = stack.pop()
        if depth > MAX_DATA_DEPTH:
            raise ValueError("Поле data слишком вложенное")
        if isinstance(node, dict):
            stack.extend((item, depth + 1) for item in node.values())
        elif isinstance(node, list):
            stack.extend((item, depth + 1) for item in node)
    try:
        dumped = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    except (TypeError, ValueError) as exc:
        raise ValueError("Поле data должно быть JSON-объектом") from exc
    if len(dumped) > MAX_DATA_CHARS:
        raise ValueError(
            f"Поле data слишком большое (максимум {MAX_DATA_CHARS} символов)"
        )
    return value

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


def _strip_name(value: str) -> str:
    stripped = value.strip()
    if not stripped:
        raise ValueError("Имя не может быть пустым")
    return stripped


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

    @field_validator("name")
    @classmethod
    def strip_character_name(cls, value: str) -> str:
        return _strip_name(value)

    @field_validator("data")
    @classmethod
    def validate_data(cls, value: dict[str, Any]) -> dict[str, Any]:
        checked = _check_data_payload(value)
        assert checked is not None
        return checked


class CharacterCreate(CharacterBase):
    ability_score_method: AbilityScoreMethod
    background_ability_bonus: dict[str, int]
    max_hp: int | None = Field(default=None, ge=0)
    current_hp: int | None = Field(default=None, ge=0)
    armor_class: int | None = Field(default=None, ge=0)
    speed: int | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def reject_client_current_hp(self) -> CharacterCreate:
        if self.current_hp is not None:
            raise ValueError(
                "Текущие хиты рассчитывает сервер: поле недоступно клиенту"
            )
        return self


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

    @field_validator("name")
    @classmethod
    def strip_character_name(cls, value: str | None) -> str | None:
        if value is None:
            return value
        return _strip_name(value)

    @field_validator("data")
    @classmethod
    def validate_data(cls, value: dict[str, Any] | None) -> dict[str, Any] | None:
        return _check_data_payload(value)

    @model_validator(mode="after")
    def reject_null_required_fields(self) -> CharacterUpdate:
        for field in self.model_fields_set & REQUIRED_UPDATE_FIELDS:
            if getattr(self, field) is None:
                raise ValueError(f"Поле {field} не может быть null")
        return self

    @model_validator(mode="after")
    def reject_client_current_hp(self) -> CharacterUpdate:
        if self.current_hp is not None:
            raise ValueError(
                "Текущие хиты рассчитывает сервер: поле недоступно клиенту"
            )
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
    catalog_item_id: uuid.UUID | None = None


class CharacterAttackIn(CharacterSheetEntryIn):
    attack_bonus: int = Field(ge=-10, le=30)
    damage: str = Field(min_length=1, max_length=100)


class CharacterItemPublic(CharacterItemIn):
    id: uuid.UUID
    source: Literal["granted", "manual"] = "manual"

    model_config = ConfigDict(from_attributes=True)


class CharacterSpellPublic(CharacterSpellIn):
    id: uuid.UUID
    catalog: CatalogItemPublic | None = None

    model_config = ConfigDict(from_attributes=True)


class CharacterAttackPublic(CharacterAttackIn):
    id: uuid.UUID

    model_config = ConfigDict(from_attributes=True)


class DerivedAttack(BaseModel):
    name: str
    attack_bonus: int
    damage: str
    ability: Literal[
        "strength",
        "dexterity",
        "intelligence",
        "wisdom",
        "charisma",
    ]
    kind: Literal["weapon", "spell"] = "weapon"
    ranged: bool = False
    catalog_item_id: uuid.UUID | None = None
    applied_feats: list[str] = Field(default_factory=list)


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
    temp_hp: int = 0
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
    temp_hp: int = 0
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


class AbilityScoreRoll(BaseModel):
    method: AbilityScoreMethod
    scores: dict[str, int]
