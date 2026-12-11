from __future__ import annotations

import argparse
from collections.abc import Iterable
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import SessionLocal
from app.models import RuleOption
from app.scripts._upsert import upsert_rows
from app.scripts.parse_rules import (
    DEFAULT_OUTPUT,
    RuleRow,
    load_rules_file,
)


def _build_rule_option(row: RuleRow) -> RuleOption:
    return RuleOption(
        category=row.category,
        key=row.key,
        name=row.name,
        name_ru=row.name_ru,
        properties=row.properties,
        chunk_key=row.chunk_key,
        license=row.license,
    )


def _assign_rule_option(option: RuleOption, row: RuleRow) -> None:
    option.category = row.category
    option.key = row.key
    option.name = row.name
    option.name_ru = row.name_ru
    option.properties = row.properties
    option.license = row.license


async def load_rules(
    db: AsyncSession,
    rows: Iterable[RuleRow],
    *,
    prune: bool = False,
) -> tuple[int, int, int]:
    return await upsert_rows(
        db,
        rows,
        model=RuleOption,
        build=_build_rule_option,
        assign=_assign_rule_option,
        prune=prune,
        empty_prune_message="Нельзя очищать правила пустым набором",
        duplicate_message="Повторяющиеся chunk_key в наборе правил",
    )


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Идемпотентно импортирует закоммиченный JSONL-каталог правил "
            "в таблицу rule_options."
        )
    )
    parser.add_argument(
        "--path",
        type=Path,
        default=DEFAULT_OUTPUT,
        help="Файл character_rules.jsonl или каталог с ним",
    )
    parser.add_argument(
        "--keep-stale",
        action="store_true",
        help="Не удалять правила, которых нет в JSONL",
    )
    return parser


async def _main() -> None:
    args = _build_parser().parse_args()
    rows = load_rules_file(args.path)
    if not rows:
        raise SystemExit(f"Каталог правил пуст: {args.path}")
    async with SessionLocal() as db:
        created, updated, deleted = await load_rules(
            db,
            rows,
            prune=not args.keep_stale,
        )
    print(
        f"Готово. Создано: {created}, обновлено: {updated}, "
        f"удалено устаревших: {deleted}"
    )


if __name__ == "__main__":
    import asyncio
    import sys

    loop_factory = asyncio.SelectorEventLoop if sys.platform == "win32" else None
    asyncio.run(_main(), loop_factory=loop_factory)
