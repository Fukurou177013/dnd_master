from __future__ import annotations

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.rules.conditions import aggregate_flags
from app.services.rules_catalog import get_rules_index


def active_conditions(character: Any) -> dict[str, dict[str, Any]]:
    """Активные состояния персонажа в форме словаря для pure-слоя."""
    active: dict[str, dict[str, Any]] = {}
    for row in getattr(character, "conditions", None) or []:
        active[row.condition_key] = {
            "source": row.source,
            "level": row.level,
            "duration": row.duration,
            "applied_sequence": row.applied_sequence,
        }
    return active


async def condition_effects(db: AsyncSession) -> dict[str, dict[str, Any]]:
    """Эффекты состояний из rule_options: ключ → properties.effects."""
    index = await get_rules_index(db, categories=("condition",))
    effects: dict[str, dict[str, Any]] = {}
    for row in index.list("condition"):
        properties = row.properties if isinstance(row.properties, dict) else {}
        effects[row.key] = properties.get("effects") or {}
    return effects


async def character_condition_flags(
    db: AsyncSession,
    character: Any,
) -> dict[str, Any]:
    """Сводные флаги эффектов активных состояний персонажа."""
    return aggregate_flags(
        active_conditions(character),
        await condition_effects(db),
    )
