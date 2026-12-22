import uuid
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.rules.catalog import CatalogCategory


class CatalogItemProperties(BaseModel):
    weapon_category: str | None = None
    armor_category: str | None = None
    damage: str | None = None
    traits: list[str] = Field(default_factory=list)
    mastery: str | None = None
    weight: str | None = None
    cost: str | None = None
    finesse: bool = False
    ranged: bool = False
    requires_attunement: bool = False
    armor_class: str | None = None
    strength: str | None = None
    stealth_disadvantage: bool = False
    classes: list[str] = Field(default_factory=list)
    concentration: bool = False
    ritual: bool = False
    material: bool = False
    casting_time: str | None = None
    range: str | None = None
    components: str | None = None
    duration: str | None = None
    description: str | None = None
    requires_attack_roll: bool = False
    attack_type: Literal["melee", "ranged"] | None = None
    saving_throw: str | None = None
    save_effect: str | None = None
    damage_structured: dict[str, Any] | None = None
    healing_structured: dict[str, Any] | None = None
    conditions_on_fail: list[str] | None = None
    conditions_on_save: list[str] | None = None


class CatalogItemSummaryProperties(CatalogItemProperties):
    description: str | None = Field(default=None, exclude=True)


class CatalogItemSummary(BaseModel):
    id: uuid.UUID
    category: CatalogCategory
    name: str
    name_ru: str | None = None
    level: int | None = None
    school: str | None = None
    properties: CatalogItemSummaryProperties
    license: str

    model_config = ConfigDict(from_attributes=True)


class CatalogItemPublic(CatalogItemSummary):
    properties: CatalogItemProperties


class CatalogList(BaseModel):
    items: list[CatalogItemSummary] = Field(default_factory=list)
