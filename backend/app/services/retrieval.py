from __future__ import annotations

import logging
import re
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import SrdChunk
from app.services.llm import EmbeddingProvider

logger = logging.getLogger(__name__)

CHECK_RULES_QUERIES: dict[str, str] = {
    "Investigation": (
        "Investigation skill, searching for hidden objects, clues, secret doors "
        "and traps, ability checks"
    ),
    "Perception": (
        "Perception skill, noticing hidden creatures or objects, passive "
        "Perception, ability checks"
    ),
    "Intimidation": (
        "Social Interaction, Influence action, Intimidation skill, Hostile "
        "attitude, Charisma check"
    ),
    "Persuasion": (
        "Social Interaction, Influence action, Persuasion skill, Charisma check"
    ),
    "Deception": (
        "Social Interaction, Influence action, Deception skill, Charisma check"
    ),
}


def check_rules_query(roll: dict[str, Any] | None) -> str | None:
    if roll is None:
        return None
    kind = roll.get("kind")
    skill = roll.get("skill")
    ability = roll.get("ability") or "ability"
    tool = roll.get("tool")
    dc_source = str(roll.get("dc_source") or "")
    if (
        roll.get("contest") is not None
        or dc_source.startswith("contest:")
        or dc_source == "rule:hide"
    ) and skill in {"Stealth", "Perception"}:
        if skill == "Stealth":
            return (
                "Hide action, Dexterity (Stealth) check, Invisible condition, "
                "Wisdom (Perception) check, passive Perception"
            )
        return (
            "Wisdom (Perception) check, searching for hidden creature, "
            "Hide action, passive Perception, difficulty class"
        )
    if kind == "saving_throw":
        return (
            f"{str(ability).title()} saving throw, ability checks, "
            "saving throws, difficulty class, d20 roll"
        )
    if kind == "tool" or tool:
        name = str(tool or skill or "Tool")
        if not name.isascii():
            name = "Tool"
        return (
            f"{name} tool check, tool proficiency, ability check, "
            "difficulty class"
        )
    if kind == "ability" or (skill is None and ability):
        return (
            f"Ability checks, {str(ability).title()} ability check, "
            "difficulty class, d20 roll"
        )
    if skill:
        return CHECK_RULES_QUERIES.get(
            skill, f"{skill} skill, ability checks, difficulty class"
        )
    return "Ability checks, d20 roll, difficulty class, skill checks"


SPELL_QUERY_SUFFIX = (
    "ranged spell attack, necrotic damage, casting time, bonus action"
)
GENERIC_RULES_QUERY = (
    "Ability checks, saving throws, difficulty class, d20 roll, "
    "Actions in Combat, Bonus Action"
)
_RULES_TERM_STOPWORDS = {"srd", "dnd", "npc", "gm", "dc", "ac", "hp"}

ABILITY_RULES_QUERIES: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(r"\bярост\w*"),
        (
            "Rage barbarian feature, Strength checks and saving throws, "
            "bonus damage, resistance to bludgeoning piercing slashing"
        ),
    ),
    (
        re.compile(r"\bвтор\w*\s+дыхани\w*"),
        "Second Wind fighter feature, bonus action, regain hit points",
    ),
    (
        re.compile(
            r"\b(?:накладыва\w*|налаг\w*|налож\w*)\s+рук\w*"
            r"|\bналожени\w*\s+рук\w*"
        ),
        "Lay on Hands paladin feature, healing pool of hit points",
    ),
    (
        re.compile(
            r"\b(?:божественн\w*\s+искр\w*|божественн\w*\s+канал\w*"
            r"|изгнани\w*\s+нежити|изгоня\w*\s+нежит\w*)"
        ),
        (
            "Channel Divinity cleric feature, Divine Spark, Turn Undead, "
            "Undead, Wisdom saving throw, Frightened condition, "
            "Incapacitated condition"
        ),
    ),
    (
        re.compile(
            r"\b(?:шквал\w*\s+удар\w*|вихр\w*\s+удар\w*|оглуша\w*"
            r"|оглуши\w*|оглушающ\w*|шаг\w*\s+ветр\w*"
            r"|терпелив\w*\s+защит\w*|уклон\w*|очк\w*\s+фокус\w*)"
        ),
        (
            "Focus Points monk feature, Flurry of Blows, Patient Defense, "
            "Step of the Wind, Stunning Strike, Constitution saving throw, "
            "Stunned condition"
        ),
    ),
    (
        re.compile(
            r"\b(?:бардовск\w*\s+вдохновени\w*|вдохновля\w*)"
        ),
        "Bardic Inspiration bard feature, Bardic Die, bonus action",
    ),
    (
        re.compile(r"\bмагическ\w*\s+хитрост\w*"),
        "Magical Cunning warlock feature, Pact Magic spell slots",
    ),
    (
        re.compile(
            r"\b(?:скрыт\w*\s+атак\w*|внезапн\w*\s+атак\w*"
            r"|(?:снейк|сник)\w*\s+атак\w*|sneak\s+attack\w*)"
        ),
        (
            "Sneak Attack rogue feature, Advantage, Finesse weapon, "
            "Ranged weapon, extra damage"
        ),
    ),
    (
        re.compile(r"\bячейк\w*\b.*\bочк\w*\b|\bочк\w*\b.*\bячейк\w*\b"),
        (
            "Sorcery Points sorcerer feature, Creating Spell Slots, "
            "Converting a Spell Slot to Sorcery Points"
        ),
    ),
)


def ability_rules_query(text: str) -> str | None:
    """Структурированный английский запрос по тексту активации способности."""
    normalized = text.casefold().replace("ё", "е")
    for pattern, query in ABILITY_RULES_QUERIES:
        if pattern.search(normalized):
            return query
    return None


_MECHANIC_HINT = re.compile(
    r"(?:"
    r"\b(?:касту|каста|касти|накладыва|заклинани|спелл)\w*"
    r"|\b(?:бонусн\w*|основн\w*)\s+действи\w*"
    r"|\bреакци\w*"
    r"|\bатак\w*"
    r"|\bбросок\s+атаки"
    r"|\bспасброс\w*"
    r"|\bсложност\w*"
    r"|\b(?:скрытн\w*|пряч\w*(?:ся|сь)|спрят\w*(?:ся|сь)|"
    r"крад\w*ся|подкрад\w*ся)"
    r"|\b(?:отмычк\w*|инструмент\w*|воровск\w*\s+инструмент\w*)"
    r"|\b(?:брос\w*\s+проверк\w*|проверк\w*\s+(?:сил\w*|ловкост\w*|"
    r"телосложени\w*|интеллект\w*|мудрост\w*|харизм\w*|навык\w*))"
    r"|\b(?:урон|урона|урону|уроном|уроне)\b"
    r"|\b(?:как\s+работает|по\s+правилам|что\s+говорит\s+srd)\b"
    r"|\bярост\w*"
    r"|\bвтор\w*\s+дыхани\w*"
    r"|\bбожественн\w*"
    r"|\b(?:изгнани\w*\s+нежити|изгоня\w*\s+нежит\w*)"
    r"|\bочк\w*\s+фокус\w*"
    r"|\b(?:шквал\w*|вихр\w*)\s+удар\w*"
    r"|\bшаг\w*\s+ветр\w*"
    r"|\b(?:бардовск\w*\s+вдохновени\w*|вдохновля\w*)"
    r"|\bмагическ\w*\s+хитрост\w*"
    r"|\bsneak\s+attack\w*\b"
    r"|\b(?:скрыт\w*\s+атак\w*|внезапн\w*\s+атак\w*)"
    r"|\b(?:оглуша\w*|оглуши\w*|оглушающ\w*)"
    r"|\bтерпелив\w*\s+защит\w*"
    r"|\bуклон\w*"
    r"|\b(?:наложени\w*\s+рук\w*|накладыва\w*\s+рук\w*)"
    r"|\b(?:созда\w*|конверт\w*|превращ\w*|обмен\w*|трачу|потрач\w*)"
    r"\s+ячейк\w*"
    r")"
)

_LATIN_TERMS = re.compile(
    r"[A-Za-z][A-Za-z0-9'’\-]*(?:\s+[A-Za-z][A-Za-z0-9'’\-]*)*"
)


def turn_rules_query(text: str, roll: dict[str, Any] | None) -> str | None:
    if roll is not None:
        return check_rules_query(roll)
    normalized = text.casefold().replace("ё", "е")
    if _MECHANIC_HINT.search(normalized) is None:
        return None
    ability_query = ability_rules_query(text)
    if ability_query is not None:
        return ability_query
    terms: list[str] = []
    seen: set[str] = set()
    for match in _LATIN_TERMS.findall(text):
        term = match.strip()
        key = term.casefold()
        if (
            len(term) < 3
            or any(char.isdigit() for char in term)
            or key in _RULES_TERM_STOPWORDS
            or key in seen
        ):
            continue
        seen.add(key)
        terms.append(term.title())
    if not terms:
        return GENERIC_RULES_QUERY
    return (
        ", ".join(term + " spell description" for term in terms[:5])
        + ", "
        + SPELL_QUERY_SUFFIX
    )


async def retrieve_srd_chunks(
    db: AsyncSession,
    embeddings: EmbeddingProvider,
    query: str,
    *,
    limit: int,
    max_distance: float,
    relative_margin: float,
) -> list[SrdChunk]:
    query = query.strip()
    if not query:
        return []

    vectors = await embeddings.embed([query])
    if not vectors:
        return []

    distance = SrdChunk.embedding.cosine_distance(vectors[0])
    result = await db.execute(
        select(SrdChunk, distance.label("distance"))
        .order_by(distance, SrdChunk.id)
        .limit(limit)
    )
    candidates = [(row[0], float(row[1])) for row in result.all()]
    if not candidates:
        return []

    best = min(candidate_distance for _, candidate_distance in candidates)
    kept: list[SrdChunk] = []
    for chunk, candidate_distance in candidates:
        is_kept = (
            candidate_distance <= max_distance
            and candidate_distance <= best + relative_margin
        )
        logger.info(
            "SRD retrieval candidate id=%s section=%s title=%s "
            "distance=%.4f kept=%s",
            chunk.id,
            chunk.section,
            chunk.title,
            candidate_distance,
            is_kept,
        )
        if is_kept:
            kept.append(chunk)

    logger.info(
        "SRD retrieval summary best=%.4f limit=%d candidates=%d kept=%d dropped=%d",
        best,
        limit,
        len(candidates),
        len(kept),
        len(candidates) - len(kept),
    )
    return kept


def source_payload(chunk: SrdChunk) -> dict[str, str]:
    excerpt = chunk.content.strip()
    if len(excerpt) > 400:
        excerpt = excerpt[:397].rstrip() + "..."
    return {
        "id": str(chunk.id),
        "source": chunk.source,
        "section": chunk.section,
        "title": chunk.title,
        "license": chunk.license,
        "excerpt": excerpt,
    }
