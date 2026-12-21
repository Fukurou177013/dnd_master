from __future__ import annotations

from pathlib import Path

RULE_CATEGORIES: tuple[str, ...] = (
    "species",
    "subspecies",
    "background",
    "class",
    "subclass",
    "feat",
    "condition",
    "equipment_pack",
    "resource_table",
    "spell_slot_table",
)

CATEGORY_ORDER = {
    category: index for index, category in enumerate(RULE_CATEGORIES)
}

CHARACTER_RUNTIME_CATEGORIES: tuple[str, ...] = (
    "species",
    "subspecies",
    "background",
    "class",
    "subclass",
    "feat",
    "condition",
    "resource_table",
    "spell_slot_table",
)

RULES_DIR = Path(__file__).resolve().parents[2] / "data" / "rules"
RULES_FILE = RULES_DIR / "character_rules.jsonl"

STANDARD_LANGUAGES: tuple[str, ...] = (
    "Common",
    "Common Sign Language",
    "Draconic",
    "Dwarvish",
    "Elvish",
    "Giant",
    "Gnomish",
    "Goblin",
    "Halfling",
    "Orc",
)

RARE_LANGUAGES: tuple[str, ...] = (
    "Abyssal",
    "Celestial",
    "Deep Speech",
    "Druidic",
    "Infernal",
    "Primordial",
    "Sylvan",
    "Thieves' Cant",
    "Undercommon",
)

LANGUAGES: tuple[str, ...] = STANDARD_LANGUAGES + RARE_LANGUAGES

LANGUAGE_KEYS = {language.casefold(): language for language in LANGUAGES}
STANDARD_LANGUAGE_KEYS = {
    language.casefold(): language
    for language in STANDARD_LANGUAGES
    if language != "Common"
}
RARE_LANGUAGE_KEYS = {
    language.casefold(): language for language in RARE_LANGUAGES
}
