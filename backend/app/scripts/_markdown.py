from __future__ import annotations

import json
import re
from collections.abc import Iterable
from typing import Any, Protocol

HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$")


class RowLike(Protocol):
    def to_dict(self) -> dict[str, Any]: ...


def section(markdown: str, heading: str) -> str:
    lines = markdown.splitlines()
    level = len(heading) - len(heading.lstrip("#"))
    start: int | None = None
    for index, line in enumerate(lines):
        if line.strip() == heading:
            start = index + 1
            break
    if start is None:
        raise ValueError(f"Не найден раздел SRD: {heading}")
    end = len(lines)
    for index in range(start, len(lines)):
        match = HEADING_RE.match(lines[index])
        if match and len(match.group(1)) <= level:
            end = index
            break
    return "\n".join(lines[start:end])


def split_row(line: str) -> list[str]:
    stripped = line.strip()
    if not stripped.startswith("|"):
        return []
    cells = [cell.strip() for cell in stripped.strip("|").split("|")]
    return [cell.replace("—", "-") for cell in cells]


def is_separator(cells: list[str]) -> bool:
    return bool(cells) and all(
        re.fullmatch(r":?-{3,}:?", cell.replace(" ", "")) for cell in cells
    )


def strip_emphasis(cell: str) -> str:
    value = cell.strip()
    while len(value) >= 2 and value[0] == "*" and value[-1] == "*":
        value = value[1:-1].strip()
    return value


def find_table(lines: list[str], predicate) -> int:
    for index, line in enumerate(lines):
        cells = split_row(line)
        if cells and predicate(cells):
            return index
    raise ValueError("Не найдена ожидаемая таблица SRD")


def table_rows(lines: list[str], header_index: int) -> list[list[str]]:
    rows: list[list[str]] = []
    for line in lines[header_index + 1 :]:
        cells = split_row(line)
        if not cells:
            break
        if is_separator(cells):
            continue
        rows.append(cells)
    return rows


def dump_rows(rows: Iterable[RowLike]) -> str:
    return "".join(
        json.dumps(row.to_dict(), ensure_ascii=False, sort_keys=True) + "\n"
        for row in rows
    )
