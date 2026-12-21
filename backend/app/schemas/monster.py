from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class MonsterSummary(BaseModel):
    key: str
    name: str
    size: str
    type: str
    challenge: dict[str, Any]
    ac: int
    hp: dict[str, Any]
    initiative: int
    aliases_ru: list[str] = Field(default_factory=list)


class MonsterPublic(BaseModel):
    key: str
    name: str
    name_ru: str | None = None
    properties: dict[str, Any]
    license: str

    model_config = ConfigDict(from_attributes=True)


class MonsterList(BaseModel):
    items: list[MonsterSummary] = Field(default_factory=list)


def monster_summary(record: Any) -> MonsterSummary:
    properties = record.properties if isinstance(record.properties, dict) else {}
    return MonsterSummary(
        key=record.key,
        name=record.name,
        size=properties.get("size", ""),
        type=properties.get("type", ""),
        challenge=properties.get("challenge", {}),
        ac=properties.get("ac", 0),
        hp=properties.get("hp", {}),
        initiative=properties.get("initiative", 0),
        aliases_ru=list(properties.get("aliases_ru", [])),
    )
