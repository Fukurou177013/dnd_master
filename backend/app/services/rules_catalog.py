from __future__ import annotations

from collections.abc import Iterable

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import RuleOption
from app.rules.character_options import CharacterRulesError


class RulesIndex:
    def __init__(self, rows: Iterable[RuleOption]) -> None:
        self._by_category: dict[str, dict[str, RuleOption]] = {}
        self._folded: dict[str, dict[str, str]] = {}
        for row in rows:
            bucket = self._by_category.setdefault(row.category, {})
            bucket[row.key] = row
            self._folded.setdefault(row.category, {})[
                row.key.casefold()
            ] = row.key

    def list(self, category: str) -> list[RuleOption]:
        return [
            self._by_category[category][key]
            for key in sorted(self._by_category.get(category, {}))
        ]

    def get(self, category: str, key: str) -> RuleOption | None:
        return self._by_category.get(category, {}).get(key)

    def canonical(self, category: str, value: str) -> str:
        normalized = value.strip().casefold()
        key = self._folded.get(category, {}).get(normalized)
        if key is None:
            raise CharacterRulesError(f"Недопустимое значение: {value}")
        return key

    def require(
        self,
        category: str,
        key: str,
        *,
        label: str | None = None,
    ) -> RuleOption:
        option = self.get(category, key)
        if option is None:
            name = label or category
            raise CharacterRulesError(f"Неизвестное значение {name}: {key}")
        return option


async def get_rules_index(
    db: AsyncSession,
    *,
    categories: Iterable[str] | None = None,
) -> RulesIndex:
    statement = select(RuleOption)
    if categories is not None:
        statement = statement.where(RuleOption.category.in_(tuple(categories)))
    rows = await db.scalars(statement)
    return RulesIndex(list(rows))
