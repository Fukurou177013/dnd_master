from __future__ import annotations

import re
from typing import Any, Literal

from app.rules.character_options import ability_modifier, proficiency_bonus

_VERSATILE_TRAIT_RE = re.compile(
    r"^versatile\s*\(([^)]+)\)\s*$", re.IGNORECASE
)

AbilityName = Literal[
    "strength",
    "dexterity",
    "intelligence",
    "wisdom",
    "charisma",
]

_SPELL_ABILITY_BY_CLASS = {
    "artificer": "intelligence",
    "bard": "charisma",
    "cleric": "wisdom",
    "druid": "wisdom",
    "paladin": "charisma",
    "ranger": "wisdom",
    "sorcerer": "charisma",
    "warlock": "charisma",
    "wizard": "intelligence",
}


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


def _spell_ability(character: Any) -> AbilityName:
    spell_class = getattr(character, "character_class", "")
    if isinstance(spell_class, str):
        stored = _SPELL_ABILITY_BY_CLASS.get(spell_class.casefold())
        if stored is not None:
            return stored
    candidates: tuple[AbilityName, ...] = (
        "intelligence",
        "wisdom",
        "charisma",
    )
    return max(candidates, key=lambda ability: _ability_modifier(character, ability))


def _feat_effects(character: Any) -> dict[str, Any]:
    data = character.data if isinstance(character.data, dict) else {}
    passive = data.get("passive_effects")
    if not isinstance(passive, dict):
        return {}
    effects = passive.get("feat_effects")
    return effects if isinstance(effects, dict) else {}


def _weapon_traits(properties: dict[str, Any]) -> list[str]:
    raw = properties.get("traits")
    if not isinstance(raw, list):
        return []
    return [str(item).strip() for item in raw if isinstance(item, str) and item.strip()]


def _versatile_damage(traits: list[str]) -> str | None:
    for trait in traits:
        match = _VERSATILE_TRAIT_RE.match(trait)
        if match is not None:
            value = match.group(1).strip()
            if value:
                return value
    return None


def derive_attacks(
    character: Any,
    *,
    items: list[Any] | None = None,
    spells: list[Any] | None = None,
) -> list[dict[str, Any]]:
    proficiency = _proficiency_bonus(character)
    feat_effects = _feat_effects(character)
    ranged_bonus = feat_effects.get("ranged_weapon_attack_bonus")
    if (
        not isinstance(ranged_bonus, int)
        or isinstance(ranged_bonus, bool)
        or ranged_bonus <= 0
    ):
        ranged_bonus = 0
    attacks: list[dict[str, Any]] = []
    item_rows = (
        items
        if items is not None
        else (getattr(character, "items", None) or [])
    )
    for item in item_rows:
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
            ranged = True
        elif properties.get("finesse"):
            strength = _ability_modifier(character, "strength")
            dexterity = _ability_modifier(character, "dexterity")
            ability = "dexterity" if dexterity >= strength else "strength"
            ranged = False
        else:
            ability = "strength"
            ranged = False
        traits = _weapon_traits(properties)
        applied_feats: list[str] = []
        attack_bonus = proficiency + _ability_modifier(character, ability)
        if ranged and ranged_bonus:
            attack_bonus += ranged_bonus
            applied_feats.append("Archery")
        attacks.append(
            {
                "name": item.name,
                "attack_bonus": attack_bonus,
                "damage": damage,
                "ability": ability,
                "kind": "weapon",
                "ranged": ranged,
                "catalog_item_id": catalog.id,
                "is_weapon": True,
                "weapon_traits": traits,
                "versatile_damage": _versatile_damage(traits),
                "applied_feats": applied_feats,
            }
        )
    spell_ability = _spell_ability(character)
    spell_rows = (
        spells
        if spells is not None
        else (getattr(character, "spells", None) or [])
    )
    for spell in spell_rows:
        catalog = getattr(spell, "catalog_item", None)
        if catalog is None or catalog.category != "spell":
            continue
        properties = catalog.properties if isinstance(catalog.properties, dict) else {}
        if not properties.get("requires_attack_roll"):
            continue
        damage = properties.get("damage")
        attacks.append(
            {
                "name": spell.name,
                "attack_bonus": proficiency
                + _ability_modifier(character, spell_ability),
                "damage": (
                    damage
                    if isinstance(damage, str) and damage.strip()
                    else "см. описание"
                ),
                "ability": spell_ability,
                "kind": "spell",
                "ranged": bool(properties.get("attack_type") == "ranged"),
                "catalog_item_id": catalog.id,
                "is_weapon": False,
                "weapon_traits": [],
                "versatile_damage": None,
                "applied_feats": [],
            }
        )
    return attacks
