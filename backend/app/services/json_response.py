from __future__ import annotations

import json
import re
from typing import Any

_FENCE_RE = re.compile(
    r"^```[A-Za-z0-9_-]*\s*\n?(.*?)\n?```\s*$",
    re.DOTALL,
)


def extract_json_object(raw: str) -> dict[str, Any]:
    text = raw.strip()
    fence = _FENCE_RE.match(text)
    if fence is not None:
        text = fence.group(1).strip()
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end == -1 or end < start:
        raise ValueError("В ответе нет JSON")
    parsed = json.loads(text[start : end + 1])
    if not isinstance(parsed, dict):
        raise TypeError("JSON не является объектом")
    return parsed
