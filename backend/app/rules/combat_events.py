from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

COMBAT_EVENT_VERSION = 1


@dataclass(frozen=True)
class DamageRoll:
    dice: str
    amount: int
    damage_type: str | None
    critical: bool = False
    applied_feats: list[str] = field(default_factory=list)
    alternate_amount: int | None = None
    feature: str | None = None

    def to_payload(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "dice": self.dice,
            "amount": self.amount,
            "type": self.damage_type,
            "critical": self.critical,
        }
        if self.applied_feats:
            payload["applied_feats"] = list(self.applied_feats)
        if self.alternate_amount is not None:
            payload["alternate_amount"] = self.alternate_amount
        if self.feature is not None:
            payload["feature"] = self.feature
        return payload


@dataclass(frozen=True)
class AttackEvent:
    attacker: str
    target: str | None
    attack_bonus: int
    d20: int
    dice: tuple[int, ...]
    mode: str
    target_ac: int | None
    hit: bool
    critical: bool
    attack_total: int
    damage: tuple[DamageRoll, ...] = ()
    attack_name: str | None = None
    slot_level: int | None = None
    exhaustion_penalty: int | None = None

    @property
    def type(self) -> str:
        return "monster_attack" if self.attack_name else "attack"

    def to_payload(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "type": self.type,
            "attacker": self.attacker,
            "target": self.target,
            "attack_bonus": self.attack_bonus,
            "d20": self.d20,
            "dice": list(self.dice),
            "mode": self.mode,
            "target_ac": self.target_ac,
            "hit": self.hit,
            "critical": self.critical,
            "attack_total": self.attack_total,
            "damage": [roll.to_payload() for roll in self.damage],
        }
        if self.attack_name is not None:
            payload["action"] = self.attack_name
        if self.slot_level is not None:
            payload["slot_level"] = self.slot_level
        if self.exhaustion_penalty is not None:
            payload["exhaustion_penalty"] = self.exhaustion_penalty
        return payload


@dataclass(frozen=True)
class SaveEvent:
    actor: str
    ability: str
    dc: int
    d20: int
    modifier: int
    success: bool
    save_total: int
    damage: tuple[DamageRoll, ...] = ()
    save_effect: str | None = None
    slot_level: int | None = None
    action: str | None = None

    @property
    def type(self) -> str:
        return "save"

    def to_payload(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "type": self.type,
            "actor": self.actor,
            "ability": self.ability,
            "dc": self.dc,
            "d20": self.d20,
            "modifier": self.modifier,
            "success": self.success,
            "total": self.save_total,
            "damage": [roll.to_payload() for roll in self.damage],
            "save_effect": self.save_effect,
        }
        if self.slot_level is not None:
            payload["slot_level"] = self.slot_level
        if self.action is not None:
            payload["action"] = self.action
        return payload


@dataclass(frozen=True)
class ResourceEvent:
    actor: str
    resource: str
    spent: int = 0
    restored: int = 0
    remaining: int = 0
    total: int = 0

    @property
    def type(self) -> str:
        return "resource"

    def to_payload(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "type": self.type,
            "actor": self.actor,
            "resource": self.resource,
            "remaining": self.remaining,
            "total": self.total,
        }
        if self.spent:
            payload["spent"] = self.spent
        if self.restored:
            payload["restored"] = self.restored
        return payload


@dataclass(frozen=True)
class AbilityEvent:
    actor: str
    ability: str
    target: str | None = None
    detail: str | None = None

    @property
    def type(self) -> str:
        return "ability"

    def to_payload(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "type": self.type,
            "actor": self.actor,
            "ability": self.ability,
        }
        if self.target is not None:
            payload["target"] = self.target
        if self.detail is not None:
            payload["detail"] = self.detail
        return payload


@dataclass(frozen=True)
class RageEvent:
    actor: str
    state: str
    rounds_left: int = 0
    damage_bonus: int = 0
    reason: str | None = None

    @property
    def type(self) -> str:
        return "rage"

    def to_payload(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "type": self.type,
            "actor": self.actor,
            "state": self.state,
            "rounds_left": self.rounds_left,
            "damage_bonus": self.damage_bonus,
        }
        if self.reason is not None:
            payload["reason"] = self.reason
        return payload


@dataclass(frozen=True)
class DamageEvent:
    target: str
    hp_before: int
    hp_after: int
    temp_hp_before: int
    temp_hp_after: int
    damage_amount: int
    damage_type: str | None
    knocked_out: bool
    dead: bool

    @property
    def type(self) -> str:
        return "damage"

    def to_payload(self) -> dict[str, Any]:
        return {
            "type": self.type,
            "target": self.target,
            "hp_before": self.hp_before,
            "hp_after": self.hp_after,
            "temp_hp_before": self.temp_hp_before,
            "temp_hp_after": self.temp_hp_after,
            "amount": self.damage_amount,
            "damage_type": self.damage_type,
            "knocked_out": self.knocked_out,
            "dead": self.dead,
        }


@dataclass(frozen=True)
class HealEvent:
    target: str
    amount: int
    hp_before: int
    hp_after: int

    @property
    def type(self) -> str:
        return "heal"

    def to_payload(self) -> dict[str, Any]:
        return {
            "type": self.type,
            "target": self.target,
            "amount": self.amount,
            "hp_before": self.hp_before,
            "hp_after": self.hp_after,
        }


@dataclass(frozen=True)
class TempHpEvent:
    target: str
    amount: int
    temp_hp_before: int
    temp_hp_after: int

    @property
    def type(self) -> str:
        return "temp_hp"

    def to_payload(self) -> dict[str, Any]:
        return {
            "type": self.type,
            "target": self.target,
            "amount": self.amount,
            "temp_hp_before": self.temp_hp_before,
            "temp_hp_after": self.temp_hp_after,
        }


@dataclass(frozen=True)
class DeathSaveEvent:
    actor: str
    d20: int
    outcome: str
    successes: int
    failures: int
    stable: bool
    dead: bool
    hp_regained: int

    @property
    def type(self) -> str:
        return "death_save"

    def to_payload(self) -> dict[str, Any]:
        return {
            "type": self.type,
            "actor": self.actor,
            "d20": self.d20,
            "outcome": self.outcome,
            "successes": self.successes,
            "failures": self.failures,
            "stable": self.stable,
            "dead": self.dead,
            "hp_regained": self.hp_regained,
        }


@dataclass(frozen=True)
class DeathSaveFailureEvent:
    actor: str
    source: str
    failures_added: int
    successes: int
    failures: int
    dead: bool

    @property
    def type(self) -> str:
        return "death_save_failure"

    def to_payload(self) -> dict[str, Any]:
        return {
            "type": self.type,
            "actor": self.actor,
            "source": self.source,
            "failures_added": self.failures_added,
            "successes": self.successes,
            "failures": self.failures,
            "dead": self.dead,
        }


@dataclass(frozen=True)
class ConditionEvent:
    target: str
    condition: str
    source: str
    level: int | None = None
    reason: str = "applied"

    @property
    def type(self) -> str:
        return "condition"

    def to_payload(self) -> dict[str, Any]:
        payload = {
            "type": self.type,
            "target": self.target,
            "condition": self.condition,
            "source": self.source,
            "reason": self.reason,
        }
        if self.level is not None:
            payload["level"] = self.level
        return payload


@dataclass(frozen=True)
class ConcentrationSaveEvent:
    actor: str
    ability: str
    dc: int
    d20: int
    modifier: int
    success: bool
    save_total: int
    damage_amount: int

    @property
    def type(self) -> str:
        return "concentration_save"

    def to_payload(self) -> dict[str, Any]:
        return {
            "type": self.type,
            "actor": self.actor,
            "ability": self.ability,
            "dc": self.dc,
            "d20": self.d20,
            "modifier": self.modifier,
            "success": self.success,
            "total": self.save_total,
            "amount": self.damage_amount,
        }


@dataclass(frozen=True)
class ConcentrationBreakEvent:
    actor: str
    spell: str

    @property
    def type(self) -> str:
        return "concentration_break"

    def to_payload(self) -> dict[str, Any]:
        return {
            "type": self.type,
            "actor": self.actor,
            "spell": self.spell,
        }


@dataclass(frozen=True)
class InitiativeEntry:
    combatant: str
    bonus: int
    d20: int
    total: int

    def to_payload(self) -> dict[str, Any]:
        return {
            "combatant": self.combatant,
            "bonus": self.bonus,
            "d20": self.d20,
            "total": self.total,
        }


@dataclass(frozen=True)
class ShortRestEvent:
    actor: str
    hp_before: int
    hp_after: int
    hit_dice_spent: int
    hit_dice_remaining: int
    slots_restored: dict[str, int] | None = None
    resources_restored: dict[str, int] | None = None

    @property
    def type(self) -> str:
        return "short_rest"

    def to_payload(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "type": self.type,
            "actor": self.actor,
            "hp_before": self.hp_before,
            "hp_after": self.hp_after,
            "hit_dice_spent": self.hit_dice_spent,
            "hit_dice_remaining": self.hit_dice_remaining,
        }
        if self.slots_restored is not None:
            payload["slots_restored"] = dict(self.slots_restored)
        if self.resources_restored is not None:
            payload["resources_restored"] = dict(self.resources_restored)
        return payload


@dataclass(frozen=True)
class LongRestEvent:
    actor: str
    hp_before: int
    hp_after: int
    hit_dice_total: int
    temp_hp_removed: int
    hit_dice_restored: int | None = None
    slots_restored: dict[str, int] | None = None
    resources_restored: dict[str, int] | None = None
    death_saves_reset: bool | None = None

    @property
    def type(self) -> str:
        return "long_rest"

    def to_payload(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "type": self.type,
            "actor": self.actor,
            "hp_before": self.hp_before,
            "hp_after": self.hp_after,
            "hit_dice_total": self.hit_dice_total,
            "temp_hp_removed": self.temp_hp_removed,
        }
        if self.hit_dice_restored is not None:
            payload["hit_dice_restored"] = self.hit_dice_restored
        if self.slots_restored is not None:
            payload["slots_restored"] = dict(self.slots_restored)
        if self.resources_restored is not None:
            payload["resources_restored"] = dict(self.resources_restored)
        if self.death_saves_reset is not None:
            payload["death_saves_reset"] = self.death_saves_reset
        return payload


@dataclass(frozen=True)
class CombatEvent:
    initiative: tuple[InitiativeEntry, ...] = ()
    events: tuple[Any, ...] = ()
    version: int = COMBAT_EVENT_VERSION
    note: str | None = None
    round: int | None = None
    combat_over: bool | None = None

    @property
    def type(self) -> str:
        return "combat"

    def to_payload(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "version": self.version,
            "kind": self.type,
            "initiative": [entry.to_payload() for entry in self.initiative],
            "events": [event.to_payload() for event in self.events],
        }
        if self.note is not None:
            payload["note"] = self.note
        if self.round is not None:
            payload["round"] = self.round
        if self.combat_over is not None:
            payload["combat_over"] = self.combat_over
        return payload


def events_payload(events: tuple[Any, ...] | list[Any]) -> list[dict[str, Any]]:
    return [event.to_payload() for event in events]
