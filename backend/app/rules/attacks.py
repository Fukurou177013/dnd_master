from __future__ import annotations

from typing import Any, Literal

from app.rules.character_options import ability_modifier, proficiency_bonus

AbilityName = Literal["strength", "dexterity"]


def _ability_modifier(character: Any, ability: AbilityName) -> int:
    data = character.data if isinstance(character.data, dict) else {}
    stored = data.get("ability_modifiers")
    if isinstance(stored, dict):
        value = stored.get(ability)
        if type(value) is int:
            return value
    return ability_modifier(getattr(character, ability))


def _proficiency_bonus(character: Any) -> int:
    data = character.data if isinstance(character.data, dict) else {}
    stored = data.get("proficiency_bonus")
    if type(stored) is int:
        return stored
    return proficiency_bonus(character.level)


def derive_attacks(character: Any) -> list[dict[str, Any]]:
    proficiency = _proficiency_bonus(character)
    attacks: list[dict[str, Any]] = []
    for item in getattr(character, "items", None) or []:
        if getattr(item, "quantity", 0) <= 0:
            continue
        catalog = getattr(item, "catalog_item", None)
        if catalog is None or catalog.category != "weapon":
            continue
        properties = catalog.properties if isinstance(catalog.properties, dict) else {}
        damage = properties.get("damage")
        if not isinstance(damage, str) or not damage.strip():
            continue
        if properties.get("ranged"):
            ability: AbilityName = "dexterity"
        elif properties.get("finesse"):
            strength = _ability_modifier(character, "strength")
            dexterity = _ability_modifier(character, "dexterity")
            ability = "dexterity" if dexterity >= strength else "strength"
        else:
            ability = "strength"
        attacks.append(
            {
                "name": item.name,
                "attack_bonus": proficiency + _ability_modifier(character, ability),
                "damage": damage,
                "ability": ability,
                "catalog_item_id": catalog.id,
            }
        )
    return attacks
