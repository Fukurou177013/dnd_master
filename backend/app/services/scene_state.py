from __future__ import annotations

import copy
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import CampaignSceneState
from app.rules.checks import (
    CheckDecision,
    clamp_hidden_total,
    normalize_scene_state,
)

DEFAULT_SCENE_STATE: dict[str, Any] = {
    "dc_overrides": {},
    "opposition": None,
    "hidden_total": None,
    "creatures": {},
    "combat": None,
}


def default_scene_state() -> dict[str, Any]:
    return copy.deepcopy(DEFAULT_SCENE_STATE)


async def get_or_create_scene_state(
    db: AsyncSession,
    campaign_id: uuid.UUID,
) -> CampaignSceneState:
    state = await db.scalar(
        select(CampaignSceneState).where(
            CampaignSceneState.campaign_id == campaign_id
        )
    )
    if state is None:
        state = CampaignSceneState(
            campaign_id=campaign_id,
            state=default_scene_state(),
        )
        db.add(state)
        await db.flush()
    return state


def read_scene_state(state: Any) -> dict[str, Any]:
    raw = getattr(state, "state", None)
    return normalize_scene_state(raw)


def apply_turn_scene_effects(
    scene_state: dict[str, Any] | None,
    *,
    decision: CheckDecision | None,
    roll: dict[str, Any] | None,
) -> dict[str, Any]:
    normalized = normalize_scene_state(scene_state)
    if decision is None or roll is None:
        return normalized
    if decision.contest == "hide":
        normalized["hidden_total"] = (
            clamp_hidden_total(roll["total"]) if roll.get("success") else None
        )
    elif (
        decision.contest == "perceive"
        and decision.dc_source in {"contest:passive", "contest:active"}
        and roll.get("success")
    ):
        normalized["hidden_total"] = None
    return normalized
