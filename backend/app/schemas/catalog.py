import uuid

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


class CatalogItemPublic(BaseModel):
    id: uuid.UUID
    category: CatalogCategory
    name: str
    name_ru: str | None = None
    level: int | None = None
    school: str | None = None
    properties: CatalogItemProperties
    license: str

    model_config = ConfigDict(from_attributes=True)


class CatalogList(BaseModel):
    items: list[CatalogItemPublic] = Field(default_factory=list)
