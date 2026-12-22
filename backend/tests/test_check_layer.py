from types import SimpleNamespace
from uuid import UUID

import pytest
from sqlalchemy import select

from app.main import app
from app.models import CampaignSceneState
from app.rules.character_options import (
    ABILITY_LABELS,
    SKILL_ABILITIES,
    CharacterRulesError,
)
from app.rules.checks import (
    DIFFICULTY_CLASSES,
    CheckDecision,
    decide_check,
    has_gnomish_cunning_save,
    normalize_scene_state,
    passive_value,
)
from app.rules.intent import TurnIntent, detect_turn_intent
from app.rules.rules_catalog import RULES_FILE
from app.scripts.parse_rules import load_rules_file
from app.services.campaigns import list_messages
from app.services.dice import resolve_check, resolve_contest
from app.services.game_master import _format_roll
from app.services.retrieval import check_rules_query, turn_rules_query
from app.services.scene_state import (
    apply_turn_scene_effects,
    default_scene_state,
    get_or_create_scene_state,
)
from tests.fakes import FixedRollGenerator

PASSWORD = "correct horse battery staple"


def character_payload() -> dict:
    return {
        "name": "Ariel",
        "level": 1,
        "species": "Elf",
        "character_class": "Wizard",
        "background": "Sage",
        "ability_score_method": "manual",
        "background_ability_bonus": {"constitution": 2, "intelligence": 1},
        "strength": 8,
        "dexterity": 14,
        "constitution": 12,
        "intelligence": 16,
        "wisdom": 10,
        "charisma": 10,
        "data": {"skills": ["Arcana", "History"]},
    }


def make_character(
    *,
    level: int = 1,
    data: dict | None = None,
    **scores: int,
) -> SimpleNamespace:
    values = {
        "level": level,
        "strength": 12,
        "dexterity": 12,
        "constitution": 12,
        "intelligence": 12,
        "wisdom": 12,
        "charisma": 12,
        "data": data or {},
    }
    values.update(scores)
    return SimpleNamespace(**values)


async def register_and_login(client, email: str = "hero@example.com") -> None:
    response = await client.post(
        "/api/v1/auth/register",
        json={
            "email": email,
            "password": PASSWORD,
            "display_name": "Test User",
        },
    )
    assert response.status_code == 201, response.text
    response = await client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": PASSWORD},
    )
    assert response.status_code == 200, response.text


async def setup_campaign(client) -> tuple[str, str]:
    await register_and_login(client)
    response = await client.post("/api/v1/characters", json=character_payload())
    assert response.status_code == 201, response.text
    character_id = response.json()["id"]
    response = await client.post(
        "/api/v1/campaigns",
        json={"name": "Lost Mine", "character_id": character_id},
    )
    assert response.status_code == 201, response.text
    return character_id, response.json()["id"]


async def get_scene_row(db_session, campaign_id: str) -> CampaignSceneState:
    row = await db_session.scalar(
        select(CampaignSceneState).where(
            CampaignSceneState.campaign_id == UUID(str(campaign_id))
        )
    )
    assert row is not None
    return row


async def set_scene(db_session, campaign_id: str, state: dict) -> None:
    row = await get_scene_row(db_session, campaign_id)
    row.state = state
    await db_session.commit()


def test_difficulty_classes_match_srd() -> None:
    assert DIFFICULTY_CLASSES == {
        "very_easy": 5,
        "easy": 10,
        "medium": 15,
        "hard": 20,
        "very_hard": 25,
    }


def test_no_global_default_dc_constant() -> None:
    import app.rules.intent as intent_module

    assert not hasattr(intent_module, "SEARCH_DC")
    assert "default_difficulty" not in default_scene_state()


def test_scene_override_has_priority_over_table() -> None:
    intent = TurnIntent(
        kind="check",
        ability="wisdom",
        skill="Perception",
        category="investigative",
        check_key="skill:Perception",
    )
    decision = decide_check(
        intent,
        {
            "dc_overrides": {
                "skill:Perception": {
                    "difficulty": "hard",
                    "mode": "disadvantage",
                }
            }
        },
        {},
    )
    assert decision is not None
    assert decision.dc == 20
    assert decision.difficulty == "hard"
    assert decision.dc_source == "scene"
    assert decision.mode == "disadvantage"
    assert decision.mode_source == "scene"


def test_action_override_precedes_skill_override() -> None:
    intent = detect_turn_intent("Я прислушиваюсь к двери.")
    decision = decide_check(
        intent,
        {
            "dc_overrides": {
                "action:search_hidden": {"difficulty": "easy"},
                "skill:Perception": {"difficulty": "hard"},
            }
        },
        {},
    )
    assert decision is not None
    assert decision.dc == 10
    assert decision.difficulty == "easy"
    assert decision.dc_source == "scene"


def test_invalid_override_is_ignored_fail_closed() -> None:
    intent = detect_turn_intent("Я прислушиваюсь к двери.")
    decision = decide_check(
        intent,
        {"dc_overrides": {"skill:Perception": {"dc": 99}}},
        {},
    )
    assert decision is not None
    assert decision.dc == 15
    assert decision.difficulty == "medium"
    assert decision.dc_source == "difficulty_table:medium"


def test_undecided_check_returns_none_instead_of_default_dc() -> None:
    assert (
        decide_check(
            TurnIntent(kind="check", check_key="skill:UnknownSkill"),
            default_scene_state(),
            {},
        )
        is None
    )
    assert (
        decide_check(
            TurnIntent(
                kind="check",
                ability="strength",
                check_key="ability:strength",
                category="combat",
            ),
            default_scene_state(),
            {},
        )
        is None
    )


def test_tool_and_skill_advantage_cancels_with_scene_disadvantage() -> None:
    intent = TurnIntent(
        kind="check",
        ability="dexterity",
        tool="Thieves' Tools",
        category="physical",
        check_key="tool:Thieves' Tools",
    )
    data = {
        "skill_proficiencies": ["Sleight of Hand"],
        "passive_effects": {"tool_proficiencies": ["Thieves' Tools"]},
    }
    decision = decide_check(
        intent,
        {"dc_overrides": {"tool:Thieves' Tools": {"mode": "disadvantage"}}},
        data,
    )
    assert decision is not None
    assert decision.mode == "normal"
    assert decision.mode_source == "cancelled"

    decision = decide_check(intent, default_scene_state(), data)
    assert decision is not None
    assert decision.mode == "advantage"
    assert decision.mode_source == "tool_and_skill"

    cancelled = decide_check(
        intent,
        {"dc_overrides": {"tool:Thieves' Tools": {"mode": "disadvantage"}}},
        data,
    )
    assert cancelled is not None
    generator = FixedRollGenerator(d20_sequence=[7, 19])
    roll = resolve_check(
        make_character(
            dexterity=12,
            data=data,
        ),
        ability=cancelled.ability,
        skill=None,
        tool=cancelled.tool,
        dc=cancelled.dc,
        generator=generator,
        kind=cancelled.kind,
        mode=cancelled.mode,
    )
    assert generator.calls == 1
    assert roll["dice"] == [7]
    assert roll["d20"] == 7


def test_passive_value_adjusts_by_five() -> None:
    assert passive_value(4) == 14
    assert passive_value(4, "advantage") == 19
    assert passive_value(4, "disadvantage") == 9


def test_hide_uses_canonical_rule_dc() -> None:
    intent = detect_turn_intent("Я прячусь.")
    decision = decide_check(intent, default_scene_state(), {})
    assert decision is not None
    assert decision.kind == "skill"
    assert decision.skill == "Stealth"
    assert decision.dc == 15
    assert decision.difficulty == "medium"
    assert decision.dc_source == "rule:hide"
    assert decision.contest == "hide"


def test_scene_state_normalization_drops_invalid_entries() -> None:
    normalized = normalize_scene_state(
        {
            "dc_overrides": {
                "skill:Perception": {"difficulty": "hard"},
                "skill:Stealth": {"dc": 99},
                "skill:Athletics": {"mode": "bogus"},
                "bad": "value",
            },
            "opposition": {
                "name": "",
                "passive_perception": 12,
                "perception_modifier": 2,
            },
            "hidden_total": "not-a-number",
        }
    )
    assert normalized == {
        "dc_overrides": {"skill:Perception": {"difficulty": "hard"}},
        "opposition": None,
        "hidden_total": None,
        "creatures": {},
        "combat": None,
    }


def test_scene_state_combat_block_validation() -> None:
    valid = {
        "round": 2,
        "order": [
            {
                "id": "c-abc",
                "kind": "creature",
                "name": "Гоблин",
                "d20": 16,
                "bonus": 2,
                "total": 18,
            },
            {
                "id": "character",
                "kind": "character",
                "name": "Ariel",
                "d20": 14,
                "bonus": 2,
                "total": 16,
            },
        ],
    }
    normalized = normalize_scene_state({"combat": valid})
    assert normalized["combat"] == valid

    broken_blocks = [
        "not-a-dict",
        {},
        {"round": 0, "order": []},
        {"round": 1, "order": "not-a-list"},
        {"round": 1, "order": [{"id": "c-1", "kind": "monster", "name": "X",
                                "d20": 10, "bonus": 0, "total": 10}]},
        {"round": 1, "order": [{"id": "", "kind": "creature", "name": "X",
                                "d20": 10, "bonus": 0, "total": 10}]},
        {"round": 1, "order": [{"id": "c-1", "kind": "creature", "name": "X",
                                "d20": 21, "bonus": 0, "total": 21}]},
        {"round": 1, "order": [{"id": "c-1", "kind": "creature", "name": "X",
                                "d20": 10, "bonus": 2, "total": 11}]},
        {"round": 1, "order": [
            {"id": "c-1", "kind": "creature", "name": "X",
             "d20": 10, "bonus": 0, "total": 10},
            {"id": "c-1", "kind": "creature", "name": "Y",
             "d20": 11, "bonus": 0, "total": 11},
        ]},
    ]
    for block in broken_blocks:
        assert normalize_scene_state({"combat": block})["combat"] is None


def test_scene_state_combat_block_survives_turn_effects() -> None:
    combat = {
        "round": 1,
        "order": [
            {"id": "character", "kind": "character", "name": "Ariel",
             "d20": 15, "bonus": 2, "total": 17},
        ],
    }
    scene = {"dc_overrides": {}, "combat": combat}
    hide_decision = decide_check(
        detect_turn_intent("Я прячусь."),
        scene,
        {},
    )
    assert hide_decision is not None
    updated = apply_turn_scene_effects(
        scene,
        decision=hide_decision,
        roll={"success": True, "total": 20},
    )
    assert updated["combat"] == combat
    assert updated["hidden_total"] == 20


def test_hidden_total_is_clamped_to_dc_range() -> None:
    assert normalize_scene_state({"hidden_total": 35})["hidden_total"] == 30
    assert normalize_scene_state({"hidden_total": 2})["hidden_total"] == 5
    assert (
        normalize_scene_state({"hidden_total": "not-a-number"})["hidden_total"]
        is None
    )
    hide_decision = decide_check(
        detect_turn_intent("Я прячусь."),
        default_scene_state(),
        {},
    )
    assert hide_decision is not None
    updated = apply_turn_scene_effects(
        {"dc_overrides": {}, "opposition": None, "hidden_total": 14},
        decision=hide_decision,
        roll={"success": True, "total": 35},
    )
    assert updated["hidden_total"] == 30
    perceive_decision = decide_check(
        detect_turn_intent("Я прислушиваюсь к двери."),
        {"dc_overrides": {}, "opposition": None, "hidden_total": 35},
        {},
    )
    assert perceive_decision is not None
    assert perceive_decision.dc == 30
    assert perceive_decision.dc_source == "contest:passive"


def test_perceive_with_scene_override_keeps_hidden_total() -> None:
    scene = {
        "dc_overrides": {"skill:Perception": {"dc": 10}},
        "opposition": None,
        "hidden_total": 22,
    }
    decision = decide_check(
        detect_turn_intent("Я прислушиваюсь к двери."),
        scene,
        {},
    )
    assert decision is not None
    assert decision.dc == 10
    assert decision.dc_source == "scene"
    assert decision.contest == "perceive"
    updated = apply_turn_scene_effects(
        scene,
        decision=decision,
        roll={"success": True, "total": 20},
    )
    assert updated["hidden_total"] == 22

    direct = {"dc_overrides": {}, "opposition": None, "hidden_total": 22}
    direct_decision = decide_check(
        detect_turn_intent("Я прислушиваюсь к двери."),
        direct,
        {},
    )
    assert direct_decision is not None
    assert direct_decision.dc_source == "contest:passive"
    cleared = apply_turn_scene_effects(
        direct,
        decision=direct_decision,
        roll={"success": True, "total": 22},
    )
    assert cleared["hidden_total"] is None


def test_perceive_with_active_opposition_is_passive_contest() -> None:
    scene = {
        "dc_overrides": {},
        "opposition": {
            "name": "Страж",
            "passive_perception": 12,
            "perception_modifier": 2,
            "active": True,
        },
        "hidden_total": 16,
    }
    decision = decide_check(
        detect_turn_intent("Я прислушиваюсь к двери."),
        scene,
        {},
    )
    assert decision is not None
    assert decision.dc_source == "contest:passive"
    base_roll = resolve_check(
        make_character(wisdom=10),
        ability=decision.ability,
        skill=decision.skill,
        dc=decision.dc,
        generator=FixedRollGenerator(d20=16),
        kind=decision.kind,
        difficulty=decision.difficulty,
        dc_source=decision.dc_source,
    )
    generator = FixedRollGenerator()
    resolved = resolve_contest(
        decision=decision,
        roll=base_roll,
        generator=generator,
        scene_state=scene,
    )
    assert generator.calls == 0
    assert resolved["contest"]["resolution"] == "contest:passive"
    assert resolved["contest"]["opponent_d20"] is None


def test_decide_check_survives_fully_invalid_scene_state() -> None:
    assert normalize_scene_state([1, 2, 3]) == default_scene_state()
    decision = decide_check(
        detect_turn_intent("Я прислушиваюсь к двери."),
        "not-a-dict",
        {},
    )
    assert decision is not None
    assert decision.dc == 15
    assert decision.dc_source == "difficulty_table:medium"


@pytest.mark.parametrize(("skill", "ability"), sorted(SKILL_ABILITIES.items()))
def test_resolve_check_covers_all_skills(skill: str, ability: str) -> None:
    character = make_character(data={"skill_proficiencies": list(SKILL_ABILITIES)})
    generator = FixedRollGenerator(d20=10)
    roll = resolve_check(
        character,
        ability=ability,
        skill=skill,
        dc=10,
        generator=generator,
        kind="skill",
        label="label",
    )
    assert roll["kind"] == "skill"
    assert roll["ability"] == ability
    assert roll["ability_label"] == ABILITY_LABELS[ability]
    assert roll["skill"] == skill
    assert roll["modifier"] == 3
    assert roll["proficient"] is True
    assert roll["d20"] == 10
    assert roll["total"] == 13
    assert roll["success"] is True
    assert roll["label"] == "label"


@pytest.mark.parametrize("ability", list(ABILITY_LABELS))
def test_resolve_check_covers_all_abilities(ability: str) -> None:
    character = make_character()
    roll = resolve_check(
        character,
        ability=ability,
        skill=None,
        dc=10,
        generator=FixedRollGenerator(d20=9),
        kind="ability",
    )
    assert roll["kind"] == "ability"
    assert roll["ability"] == ability
    assert roll["skill"] is None
    assert roll["tool"] is None
    assert roll["modifier"] == 1
    assert roll["proficient"] is False
    assert roll["success"] is True


@pytest.mark.parametrize("ability", list(ABILITY_LABELS))
def test_resolve_check_covers_all_saving_throws(ability: str) -> None:
    base = 1
    saving_throws = {name: base for name in ABILITY_LABELS}
    saving_throws["intelligence"] = base + 2
    saving_throws["wisdom"] = base + 2
    character = make_character(data={"saving_throws": saving_throws})
    roll = resolve_check(
        character,
        ability=ability,
        skill=None,
        dc=10,
        generator=FixedRollGenerator(d20=10),
        kind="saving_throw",
    )
    assert roll["kind"] == "saving_throw"
    assert roll["modifier"] == saving_throws[ability]
    assert roll["proficient"] is (ability in {"intelligence", "wisdom"})


def test_saving_throw_without_stored_totals_is_unproficient() -> None:
    character = make_character(dexterity=14, data={})
    roll = resolve_check(
        character,
        ability="dexterity",
        skill=None,
        dc=10,
        generator=FixedRollGenerator(d20=10),
        kind="saving_throw",
    )
    assert roll["kind"] == "saving_throw"
    assert roll["modifier"] == 2
    assert roll["proficient"] is False
    assert roll["total"] == 12


def test_resolve_check_tool_proficiency() -> None:
    character = make_character(
        dexterity=14,
        data={
            "passive_effects": {
                "tool_proficiencies": ["Thieves' Tools"],
            }
        },
    )
    proficient = resolve_check(
        character,
        ability="dexterity",
        skill=None,
        tool="Thieves' Tools",
        dc=10,
        generator=FixedRollGenerator(d20=10),
        kind="tool",
    )
    assert proficient["kind"] == "tool"
    assert proficient["tool"] == "Thieves' Tools"
    assert proficient["modifier"] == 4
    assert proficient["proficient"] is True

    not_proficient = resolve_check(
        character,
        ability="dexterity",
        skill=None,
        tool="Herbalism Kit",
        dc=10,
        generator=FixedRollGenerator(d20=10),
        kind="tool",
    )
    assert not_proficient["modifier"] == 2
    assert not_proficient["proficient"] is False


def test_resolve_check_advantage_and_disadvantage_use_two_dice() -> None:
    character = make_character()
    generator = FixedRollGenerator(d20_sequence=[4, 18])
    roll = resolve_check(
        character,
        ability="dexterity",
        skill=None,
        dc=10,
        generator=generator,
        kind="ability",
        mode="advantage",
    )
    assert roll["dice"] == [4, 18]
    assert roll["d20"] == 18
    assert roll["mode"] == "advantage"
    assert generator.calls == 2

    generator = FixedRollGenerator(d20_sequence=[4, 18])
    roll = resolve_check(
        character,
        ability="dexterity",
        skill=None,
        dc=10,
        generator=generator,
        kind="ability",
        mode="disadvantage",
    )
    assert roll["dice"] == [4, 18]
    assert roll["d20"] == 4
    assert generator.calls == 2


def test_resolve_check_validates_generator_and_dc() -> None:
    character = make_character()
    with pytest.raises(CharacterRulesError):
        resolve_check(
            character,
            ability="dexterity",
            skill=None,
            dc=10,
            generator=FixedRollGenerator(d20=0),
        )
    with pytest.raises(CharacterRulesError):
        resolve_check(
            character,
            ability="dexterity",
            skill=None,
            dc=31,
            generator=FixedRollGenerator(d20=10),
        )
    with pytest.raises(CharacterRulesError):
        resolve_check(
            character,
            ability="dexterity",
            skill=None,
            dc=10,
            generator=FixedRollGenerator(d20=10),
            mode="invalid",
        )


def test_resolve_contest_hide_passive_and_active_opponent() -> None:
    character = make_character(dexterity=14)
    scene_state = {
        "dc_overrides": {"action:hide": {"difficulty": "easy"}},
        "opposition": {
            "name": "Страж",
            "passive_perception": 12,
            "perception_modifier": 2,
            "active": False,
        },
        "hidden_total": None,
    }
    decision = decide_check(detect_turn_intent("Я прячусь."), scene_state, {})
    assert isinstance(decision, CheckDecision)
    base_roll = resolve_check(
        character,
        ability=decision.ability,
        skill=decision.skill,
        dc=decision.dc,
        generator=FixedRollGenerator(d20=10),
        kind=decision.kind,
        label=decision.label,
        difficulty=decision.difficulty,
        dc_source=decision.dc_source,
        mode_source=decision.mode_source,
    )
    assert base_roll["dc"] == 10
    roll = resolve_contest(
        decision=decision,
        roll=base_roll,
        generator=FixedRollGenerator(),
        scene_state=scene_state,
    )
    assert roll["total"] == 12
    assert roll["success"] is False
    assert roll["contest"] == {
        "opponent": "Страж",
        "resolution": "contest:passive",
        "target": 12,
        "opponent_d20": None,
        "opponent_modifier": 2,
        "opponent_total": 12,
        "success": False,
    }

    scene_state["opposition"] = {
        "name": "Страж",
        "passive_perception": 12,
        "perception_modifier": 2,
        "active": True,
    }
    decision = decide_check(detect_turn_intent("Я прячусь."), scene_state, {})
    assert decision is not None
    generator = FixedRollGenerator(d20_sequence=[18, 15])
    base_roll = resolve_check(
        character,
        ability=decision.ability,
        skill=decision.skill,
        dc=decision.dc,
        generator=generator,
        kind=decision.kind,
        difficulty=decision.difficulty,
        dc_source=decision.dc_source,
    )
    roll = resolve_contest(
        decision=decision,
        roll=base_roll,
        generator=generator,
        scene_state=scene_state,
    )
    assert roll["total"] == 20
    assert roll["success"] is True
    assert roll["contest"]["resolution"] == "contest:active"
    assert roll["contest"]["opponent_d20"] == 15
    assert roll["contest"]["opponent_total"] == 17
    assert roll["contest"]["target"] == 17
    assert generator.calls == 2


def test_resolve_contest_without_opposition_has_no_invented_numbers() -> None:
    character = make_character(dexterity=14)
    decision = decide_check(detect_turn_intent("Я прячусь."), default_scene_state(), {})
    assert decision is not None
    assert decision.contest == "hide"
    base_roll = resolve_check(
        character,
        ability=decision.ability,
        skill=decision.skill,
        dc=decision.dc,
        generator=FixedRollGenerator(d20=18),
        kind=decision.kind,
        difficulty=decision.difficulty,
        dc_source=decision.dc_source,
    )
    roll = resolve_contest(
        decision=decision,
        roll=base_roll,
        generator=FixedRollGenerator(),
        scene_state=default_scene_state(),
    )
    assert roll == base_roll
    assert "contest" not in roll


def test_perceive_contest_tie_is_found() -> None:
    character = make_character(wisdom=10)
    scene_state = {
        "dc_overrides": {},
        "opposition": {
            "name": "Страж",
            "passive_perception": 12,
            "perception_modifier": 2,
            "active": False,
        },
        "hidden_total": 16,
    }
    decision = decide_check(
        detect_turn_intent("Я прислушиваюсь к двери."),
        scene_state,
        {},
    )
    assert decision is not None
    assert decision.contest == "perceive"
    assert decision.dc == 16
    assert decision.dc_source == "contest:passive"
    base_roll = resolve_check(
        character,
        ability=decision.ability,
        skill=decision.skill,
        dc=decision.dc,
        generator=FixedRollGenerator(d20=16),
        kind=decision.kind,
        difficulty=decision.difficulty,
        dc_source=decision.dc_source,
    )
    roll = resolve_contest(
        decision=decision,
        roll=base_roll,
        generator=FixedRollGenerator(),
        scene_state=scene_state,
    )
    assert roll["success"] is True
    assert roll["contest"]["opponent"] == "Страж"
    assert roll["contest"]["target"] == 16
    assert roll["contest"]["opponent_d20"] is None
    assert roll["contest"]["success"] is True


def test_apply_turn_scene_effects_clears_or_keeps_hidden_total() -> None:
    hide_decision = decide_check(
        detect_turn_intent("Я прячусь."),
        default_scene_state(),
        {},
    )
    assert hide_decision is not None
    failed_hide = apply_turn_scene_effects(
        {
            "dc_overrides": {},
            "opposition": None,
            "hidden_total": 14,
        },
        decision=hide_decision,
        roll={"success": False, "total": 9},
    )
    assert failed_hide["hidden_total"] is None

    perceive_decision = decide_check(
        detect_turn_intent("Я прислушиваюсь к двери."),
        {
            "dc_overrides": {},
            "opposition": None,
            "hidden_total": 14,
        },
        {},
    )
    assert perceive_decision is not None
    kept = apply_turn_scene_effects(
        {
            "dc_overrides": {},
            "opposition": None,
            "hidden_total": 14,
        },
        decision=perceive_decision,
        roll={"success": False, "total": 9},
    )
    assert kept["hidden_total"] == 14
    cleared = apply_turn_scene_effects(
        kept,
        decision=perceive_decision,
        roll={"success": True, "total": 14},
    )
    assert cleared["hidden_total"] is None


def test_format_roll_renders_legacy_and_extended_rolls() -> None:
    legacy = {
        "kind": "skill",
        "ability": "intelligence",
        "ability_label": "Интеллект",
        "skill": "Investigation",
        "d20": 20,
        "modifier": 3,
        "proficient": False,
        "dc": 15,
        "total": 23,
        "success": True,
    }
    legacy_text = _format_roll(legacy)
    assert "d20=20" in legacy_text
    assert "сложность=15" in legacy_text

    extended = {
        **legacy,
        "kind": "skill",
        "label": "Ловкость · Скрытность",
        "difficulty": "hard",
        "dc_source": "scene",
        "mode": "disadvantage",
        "mode_source": "scene",
        "dice": [4, 18],
        "d20": 4,
        "success": False,
        "contest": {
            "opponent": "Страж",
            "resolution": "contest:active",
            "target": 17,
            "opponent_d20": 15,
            "opponent_modifier": 2,
            "opponent_total": 17,
            "success": False,
        },
    }
    text = _format_roll(extended)
    assert "Ловкость · Скрытность" in text
    assert "кости=[4, 18]" in text
    assert "режим=помеха" in text
    assert "уровень сложная" in text
    assert "Контест с Страж" in text


def test_retrieval_queries_for_new_check_types() -> None:
    queries = [
        check_rules_query(
            {"kind": "saving_throw", "ability": "dexterity", "skill": None}
        ),
        check_rules_query(
            {
                "kind": "tool",
                "ability": "dexterity",
                "skill": None,
                "tool": "Thieves' Tools",
            }
        ),
        check_rules_query(
            {"kind": "ability", "ability": "strength", "skill": None}
        ),
        check_rules_query(
            {
                "kind": "skill",
                "skill": "Stealth",
                "ability": "dexterity",
                "contest": {"opponent": "Страж"},
            }
        ),
        check_rules_query(
            {
                "kind": "skill",
                "skill": "Perception",
                "ability": "wisdom",
                "dc_source": "contest:passive",
            }
        ),
        check_rules_query(
            {
                "kind": "skill",
                "skill": "Stealth",
                "ability": "dexterity",
                "dc_source": "rule:hide",
            }
        ),
    ]
    assert all(query is not None for query in queries)
    assert all(query.isascii() for query in queries if query is not None)
    assert "Dexterity saving throw" in queries[0]
    assert "Thieves' Tools tool check" in queries[1]
    assert "Strength ability check" in queries[2]
    assert "Hide action" in queries[3]
    assert "passive Perception" in queries[4]
    assert "Hide action" in queries[5]


def test_mechanic_hint_covers_saves_tools_and_stealth() -> None:
    for text in (
        "Я бросаю спасбросок ловкости.",
        "Взламываю замок отмычками.",
        "Я прячусь за колонной.",
    ):
        query = turn_rules_query(text, None)
        assert query is not None
        assert query.isascii()


async def test_create_campaign_creates_default_scene_state(
    client,
    db_session,
) -> None:
    _, campaign_id = await setup_campaign(client)
    row = await get_scene_row(db_session, campaign_id)
    assert normalize_scene_state(row.state) == default_scene_state()


async def test_legacy_campaign_gets_scene_state_lazily(
    client,
    db_session,
) -> None:
    _, campaign_id = await setup_campaign(client)
    row = await get_scene_row(db_session, campaign_id)
    await db_session.delete(row)
    await db_session.commit()

    response = await client.post(
        f"/api/v1/campaigns/{campaign_id}/messages",
        json={
            "content": "Я ищу следы на полу.",
            "client_message_id": "legacy-scene",
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()["assistant_message"]["roll"] is not None
    row = await get_scene_row(db_session, campaign_id)
    assert normalize_scene_state(row.state) == default_scene_state()


async def test_scene_service_creates_missing_row(db_session) -> None:
    from app.models import Campaign, CampaignMemory, CampaignMessage, Character, User

    user = User(
        email="scene@example.com",
        password_hash="hash",
        display_name="Scene",
    )
    db_session.add(user)
    await db_session.flush()
    character = Character(
        user_id=user.id,
        name="Ariel",
        level=1,
        species="Elf",
        character_class="Wizard",
        background="Sage",
        strength=8,
        dexterity=14,
        constitution=12,
        intelligence=16,
        wisdom=10,
        charisma=10,
        max_hp=7,
        current_hp=7,
        armor_class=12,
        speed=30,
        data={},
    )
    db_session.add(character)
    await db_session.flush()
    campaign = Campaign(
        user_id=user.id,
        character_id=character.id,
        name="Legacy",
        memory=CampaignMemory(summary={}),
    )
    db_session.add(campaign)
    await db_session.flush()
    db_session.add(
        CampaignMessage(
            campaign_id=campaign.id,
            role="assistant",
            content="intro",
            sequence=1,
            message_metadata={"intro": True, "roll": None, "sources": []},
        )
    )
    await db_session.commit()

    row = await get_or_create_scene_state(db_session, campaign.id)
    assert normalize_scene_state(row.state) == default_scene_state()


def test_no_client_scene_write_endpoint() -> None:
    paths = {getattr(route, "path", "") for route in app.routes}
    assert not any("scene" in path for path in paths)


async def test_saving_throw_turn_uses_card_and_retrieval(
    client,
    db_session,
    fake_embeddings,
) -> None:
    _, campaign_id = await setup_campaign(client)
    response = await client.post(
        f"/api/v1/campaigns/{campaign_id}/messages",
        json={
            "content": "Я бросаю спасбросок ловкости.",
            "client_message_id": "save-turn",
        },
    )
    assert response.status_code == 200, response.text
    roll = response.json()["assistant_message"]["roll"]
    assert roll["kind"] == "saving_throw"
    assert roll["ability"] == "dexterity"
    assert roll["skill"] is None
    assert roll["label"] == "Спасбросок: Ловкость"
    assert roll["dc"] == 15
    assert roll["difficulty"] == "medium"
    assert roll["dc_source"] == "difficulty_table:medium"
    assert roll["mode"] == "normal"
    assert roll["dice"] == [20]
    assert fake_embeddings.calls == 1
    query = fake_embeddings.texts[0][0]
    assert "Dexterity saving throw" in query
    assert query.isascii()

    messages = await list_messages(db_session, campaign_id, limit=10)
    user_message = next(message for message in messages if message.role == "user")
    intent_meta = user_message.message_metadata["intent"]
    assert "dc" not in intent_meta
    assert "automatic" not in intent_meta
    assert intent_meta["check_key"] == "save:dexterity"


async def test_tool_and_ability_turns_use_cards(
    client,
    fake_embeddings,
) -> None:
    _, campaign_id = await setup_campaign(client)
    response = await client.post(
        f"/api/v1/campaigns/{campaign_id}/messages",
        json={
            "content": "Взламываю замок отмычками.",
            "client_message_id": "tool-turn",
        },
    )
    assert response.status_code == 200, response.text
    tool_roll = response.json()["assistant_message"]["roll"]
    assert tool_roll["kind"] == "tool"
    assert tool_roll["tool"] == "Thieves' Tools"
    assert tool_roll["skill"] is None
    assert tool_roll["label"] == "Инструмент: Воровские инструменты"
    assert tool_roll["dc"] == 15
    assert tool_roll["dc_source"] == "difficulty_table:medium"
    assert "Thieves' Tools tool check" in fake_embeddings.texts[-1][0]
    assert fake_embeddings.texts[-1][0].isascii()

    response = await client.post(
        f"/api/v1/campaigns/{campaign_id}/messages",
        json={
            "content": "Бросаю проверку силы.",
            "client_message_id": "ability-turn",
        },
    )
    assert response.status_code == 200, response.text
    ability_roll = response.json()["assistant_message"]["roll"]
    assert ability_roll["kind"] == "ability"
    assert ability_roll["ability"] == "strength"
    assert ability_roll["skill"] is None
    assert ability_roll["label"] == "Проверка: Сила"
    assert ability_roll["modifier"] == -1
    assert ability_roll["dc"] == 15


async def test_scene_override_sets_difficulty_and_mode(
    client,
    db_session,
    roll_generator,
) -> None:
    character_id, campaign_id = await setup_campaign(client)
    assert character_id
    await set_scene(
        db_session,
        campaign_id,
        {
            "dc_overrides": {
                "skill:Perception": {
                    "difficulty": "hard",
                    "mode": "disadvantage",
                }
            },
            "opposition": None,
            "hidden_total": None,
        },
    )
    roll_generator.d20_sequence = [4, 18]

    response = await client.post(
        f"/api/v1/campaigns/{campaign_id}/messages",
        json={
            "content": "Я прислушиваюсь к двери.",
            "client_message_id": "override-turn",
        },
    )
    assert response.status_code == 200, response.text
    roll = response.json()["assistant_message"]["roll"]
    assert roll["dc"] == 20
    assert roll["difficulty"] == "hard"
    assert roll["dc_source"] == "scene"
    assert roll["mode"] == "disadvantage"
    assert roll["mode_source"] == "scene"
    assert roll["dice"] == [4, 18]
    assert roll["d20"] == 4
    assert roll_generator.calls == 2


async def test_invalid_scene_override_falls_back_to_table(
    client,
    db_session,
) -> None:
    _, campaign_id = await setup_campaign(client)
    await set_scene(
        db_session,
        campaign_id,
        {
            "dc_overrides": {"skill:Perception": {"dc": 99, "mode": "bogus"}},
            "opposition": None,
            "hidden_total": None,
        },
    )

    response = await client.post(
        f"/api/v1/campaigns/{campaign_id}/messages",
        json={
            "content": "Я прислушиваюсь к двери.",
            "client_message_id": "invalid-override",
        },
    )
    assert response.status_code == 200, response.text
    roll = response.json()["assistant_message"]["roll"]
    assert roll["dc"] == 15
    assert roll["difficulty"] == "medium"
    assert roll["dc_source"] == "difficulty_table:medium"


async def test_hide_contest_updates_scene_and_perception_clears_it(
    client,
    db_session,
    roll_generator,
) -> None:
    _, campaign_id = await setup_campaign(client)
    await set_scene(
        db_session,
        campaign_id,
        {
            "dc_overrides": {},
            "opposition": {
                "name": "Страж",
                "passive_perception": 12,
                "perception_modifier": 2,
                "active": False,
            },
            "hidden_total": None,
        },
    )

    response = await client.post(
        f"/api/v1/campaigns/{campaign_id}/messages",
        json={
            "content": "Я прячусь за колонной.",
            "client_message_id": "hide-turn",
        },
    )
    assert response.status_code == 200, response.text
    roll = response.json()["assistant_message"]["roll"]
    assert roll["kind"] == "skill"
    assert roll["skill"] == "Stealth"
    assert roll["dc"] == 15
    assert roll["dc_source"] == "rule:hide"
    assert roll["total"] == 22
    assert roll["success"] is True
    assert roll["contest"] == {
        "opponent": "Страж",
        "resolution": "contest:passive",
        "target": 12,
        "opponent_d20": None,
        "opponent_modifier": 2,
        "opponent_total": 12,
        "success": True,
    }
    row = await get_scene_row(db_session, campaign_id)
    assert row.state["hidden_total"] == 22

    response = await client.post(
        f"/api/v1/campaigns/{campaign_id}/messages",
        json={
            "content": "Я прислушиваюсь к двери.",
            "client_message_id": "search-fail",
        },
    )
    assert response.status_code == 200, response.text
    roll = response.json()["assistant_message"]["roll"]
    assert roll["dc"] == 22
    assert roll["dc_source"] == "contest:passive"
    assert roll["total"] == 20
    assert roll["success"] is False
    assert roll["contest"]["target"] == 22
    assert roll["contest"]["opponent"] == "Страж"
    row = await get_scene_row(db_session, campaign_id)
    assert row.state["hidden_total"] == 22

    await set_scene(
        db_session,
        campaign_id,
        {
            "dc_overrides": {},
            "opposition": {
                "name": "Страж",
                "passive_perception": 12,
                "perception_modifier": 2,
                "active": False,
            },
            "hidden_total": 15,
        },
    )
    response = await client.post(
        f"/api/v1/campaigns/{campaign_id}/messages",
        json={
            "content": "Я прислушиваюсь к двери.",
            "client_message_id": "search-success",
        },
    )
    assert response.status_code == 200, response.text
    roll = response.json()["assistant_message"]["roll"]
    assert roll["dc"] == 15
    assert roll["total"] == 20
    assert roll["success"] is True
    assert roll["contest"]["success"] is True
    row = await get_scene_row(db_session, campaign_id)
    assert row.state["hidden_total"] is None


async def test_replay_does_not_reroll_or_reapply_scene(
    client,
    db_session,
    roll_generator,
    fake_chat,
) -> None:
    _, campaign_id = await setup_campaign(client)
    await set_scene(
        db_session,
        campaign_id,
        {
            "dc_overrides": {},
            "opposition": {
                "name": "Страж",
                "passive_perception": 12,
                "perception_modifier": 2,
                "active": False,
            },
            "hidden_total": None,
        },
    )
    payload = {
        "content": "Я прячусь за колонной.",
        "client_message_id": "hide-replay",
    }
    first = await client.post(
        f"/api/v1/campaigns/{campaign_id}/messages",
        json=payload,
    )
    assert first.status_code == 200, first.text
    assert roll_generator.calls == 1
    row = await get_scene_row(db_session, campaign_id)
    assert row.state["hidden_total"] == 22

    row.state = {
        "dc_overrides": {},
        "opposition": row.state["opposition"],
        "hidden_total": 5,
    }
    await db_session.commit()
    answer_calls_before = len(fake_chat.answer_calls)

    second = await client.post(
        f"/api/v1/campaigns/{campaign_id}/messages",
        json=payload,
    )
    assert second.status_code == 200, second.text
    assert second.json()["assistant_message"]["id"] == (
        first.json()["assistant_message"]["id"]
    )
    assert roll_generator.calls == 1
    assert len(fake_chat.answer_calls) == answer_calls_before
    row = await get_scene_row(db_session, campaign_id)
    assert row.state["hidden_total"] == 5


async def test_deferred_combat_and_ambiguous_turns_do_not_roll(
    client,
    db_session,
    roll_generator,
    fake_chat,
) -> None:
    _, campaign_id = await setup_campaign(client)

    response = await client.post(
        f"/api/v1/campaigns/{campaign_id}/messages",
        json={
            "content": "Я атакую ближайшего грузчика.",
            "client_message_id": "combat-deferred",
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()["assistant_message"]["roll"] is None
    assert roll_generator.calls == 0
    system_prompt = fake_chat.answer_calls[-1][0].content
    assert "результат не определён" in system_prompt
    assert "боевой или магической" in system_prompt
    assert '"passive_skills"' in fake_chat.answer_calls[-1][1].content

    response = await client.post(
        f"/api/v1/campaigns/{campaign_id}/messages",
        json={
            "content": "Я ищу.",
            "client_message_id": "ambiguous-turn",
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()["assistant_message"]["roll"] is None
    assert roll_generator.calls == 0
    system_prompt = fake_chat.answer_calls[-1][0].content
    assert "уточняющий вопрос" in system_prompt
    assert "не уточнено" in system_prompt

    row = await get_scene_row(db_session, campaign_id)
    assert normalize_scene_state(row.state) == default_scene_state()


async def test_blocked_input_does_not_roll_or_change_scene(
    client,
    db_session,
    roll_generator,
    fake_moderation,
) -> None:
    _, campaign_id = await setup_campaign(client)
    fake_moderation.block_next = True

    response = await client.post(
        f"/api/v1/campaigns/{campaign_id}/messages",
        json={
            "content": "Я прячусь за колонной.",
            "client_message_id": "blocked-hide",
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()["assistant_message"]["roll"] is None
    assert roll_generator.calls == 0
    row = await get_scene_row(db_session, campaign_id)
    assert normalize_scene_state(row.state) == default_scene_state()


async def test_character_data_includes_passive_skills(client) -> None:
    await register_and_login(client, "passives@example.com")
    response = await client.post("/api/v1/characters", json=character_payload())
    assert response.status_code == 201, response.text
    data = response.json()["data"]
    passive_skills = data["passive_skills"]
    assert set(passive_skills) == set(SKILL_ABILITIES)
    for skill, modifier in data["skill_modifiers"].items():
        assert passive_skills[skill] == 10 + modifier
    assert data["passive_perception"] == passive_skills["Perception"]


def test_condition_disadvantage_and_cancellation() -> None:
    intent = TurnIntent(
        kind="check",
        ability="strength",
        skill="Athletics",
        category="physical",
        check_key="skill:Athletics",
    )
    poisoned = {"disadvantage_on": ["ability_checks", "attack_roll"]}
    decision = decide_check(
        intent,
        default_scene_state(),
        {},
        condition_flags=poisoned,
    )
    assert decision is not None
    assert decision.mode == "disadvantage"
    assert decision.mode_source == "condition"

    scene_advantage = {
        "dc_overrides": {"skill:Athletics": {"mode": "advantage"}}
    }
    cancelled = decide_check(
        intent,
        scene_advantage,
        {},
        condition_flags=poisoned,
    )
    assert cancelled is not None
    assert cancelled.mode == "normal"
    assert cancelled.mode_source == "cancelled"

    invisible = {"advantage_on": ["attack_roll"]}
    untouched = decide_check(
        intent,
        default_scene_state(),
        {},
        condition_flags=invisible,
    )
    assert untouched is not None
    assert untouched.mode == "normal"
    assert untouched.mode_source is None


def test_rage_advantage_only_for_strength() -> None:
    strength_intent = TurnIntent(
        kind="check",
        ability="strength",
        category="physical",
        check_key="ability:strength",
    )
    decision = decide_check(
        strength_intent,
        default_scene_state(),
        {},
        raging=True,
    )
    assert decision is not None
    assert decision.mode == "advantage"
    assert decision.mode_source == "rage"

    save_intent = TurnIntent(
        kind="check",
        ability="strength",
        category="physical",
        check_key="save:strength",
    )
    save_decision = decide_check(
        save_intent,
        default_scene_state(),
        {},
        raging=True,
    )
    assert save_decision is not None
    assert save_decision.mode == "advantage"
    assert save_decision.mode_source == "rage"

    dexterity_intent = TurnIntent(
        kind="check",
        ability="dexterity",
        category="physical",
        check_key="ability:dexterity",
    )
    dex_decision = decide_check(
        dexterity_intent,
        default_scene_state(),
        {},
        raging=True,
    )
    assert dex_decision is not None
    assert dex_decision.mode == "normal"
    assert dex_decision.mode_source is None


def test_decide_check_auto_fail_from_conditions() -> None:
    save_intent = TurnIntent(
        kind="check",
        ability="strength",
        category="physical",
        check_key="save:strength",
    )
    paralyzed = {"auto_fail": ["str_saves", "dex_saves"]}
    decision = decide_check(
        save_intent,
        default_scene_state(),
        {},
        condition_flags=paralyzed,
    )
    assert decision is not None
    assert decision.auto_fail is True

    perception_intent = TurnIntent(
        kind="check",
        ability="wisdom",
        skill="Perception",
        category="investigative",
        check_key="skill:Perception",
    )
    blinded = {"auto_fail": ["sight_checks"]}
    perception = decide_check(
        perception_intent,
        default_scene_state(),
        {},
        condition_flags=blinded,
    )
    assert perception is not None
    assert perception.auto_fail is True

    clean = decide_check(
        perception_intent,
        default_scene_state(),
        {},
    )
    assert clean is not None
    assert clean.auto_fail is False


def test_resolve_check_exhaustion_penalty_and_auto_fail() -> None:
    character = make_character(
        strength=14,
        data={"saving_throws": {"strength": 4}},
    )
    generator = FixedRollGenerator(d20_sequence=[10])
    roll = resolve_check(
        character,
        ability="strength",
        skill=None,
        dc=12,
        generator=generator,
        kind="saving_throw",
        exhaustion_penalty=4,
    )
    assert roll["d20"] == 10
    assert roll["modifier"] == 4
    assert roll["exhaustion_penalty"] == 4
    assert roll["total"] == 10
    assert roll["success"] is False

    generator = FixedRollGenerator(d20_sequence=[20])
    auto_failed = resolve_check(
        character,
        ability="strength",
        skill=None,
        dc=5,
        generator=generator,
        kind="saving_throw",
        auto_fail=True,
    )
    assert auto_failed["auto_fail"] is True
    assert auto_failed["success"] is False
    assert auto_failed["d20"] == 20


def test_scene_state_validates_creature_condition_durations() -> None:
    scene = {
        "creatures": {
            "c-1": {
                "id": "c-1",
                "name": "Гоблин",
                "hp": 10,
                "max_hp": 10,
                "ac": 15,
                "conditions": {
                    "Frightened": {
                        "source": "изгнание нежити",
                        "duration": {"kind": "rounds", "rounds": 10},
                    },
                    "Unknown": {"source": "источник"},
                    "Blinded": {"source": "  "},
                    "Stunned": {"source": "x", "duration": "nonsense"},
                },
            }
        }
    }
    normalized = normalize_scene_state(scene)
    conditions = normalized["creatures"]["c-1"]["conditions"]
    assert set(conditions) == {"Frightened"}
    assert conditions["Frightened"] == {
        "source": "изгнание нежити",
        "level": None,
        "duration": {"kind": "rounds", "rounds": 10},
        "applied_sequence": None,
    }


def _save_intent(ability: str) -> TurnIntent:
    from app.rules.intent import ABILITY_CATEGORIES

    return TurnIntent(
        kind="check",
        ability=ability,
        category=ABILITY_CATEGORIES[ability],
        check_key=f"save:{ability}",
    )


@pytest.mark.parametrize("ability", ["intelligence", "wisdom", "charisma"])
def test_gnomish_cunning_grants_advantage_on_mental_saves(
    ability: str,
) -> None:
    decision = decide_check(
        _save_intent(ability),
        default_scene_state(),
        {},
        species="Gnome",
    )
    assert decision is not None
    assert decision.mode == "advantage"
    assert decision.mode_source == "gnomish_cunning"
    assert has_gnomish_cunning_save("Gnome", ability) is True


@pytest.mark.parametrize("ability", ["strength", "dexterity", "constitution"])
def test_gnomish_cunning_does_not_affect_physical_saves(ability: str) -> None:
    decision = decide_check(
        _save_intent(ability),
        default_scene_state(),
        {},
        species="Gnome",
    )
    assert decision is not None
    assert decision.mode == "normal"
    assert decision.mode_source is None


@pytest.mark.parametrize("ability", ["intelligence", "wisdom", "charisma"])
def test_gnomish_cunning_requires_gnome_and_saving_throw(ability: str) -> None:
    non_gnome = decide_check(
        _save_intent(ability),
        default_scene_state(),
        {},
        species="Elf",
    )
    assert non_gnome is not None
    assert non_gnome.mode == "normal"
    assert non_gnome.mode_source is None
    check = TurnIntent(
        kind="check",
        ability=ability,
        category="investigative",
        check_key=f"ability:{ability}",
    )
    plain_check = decide_check(check, default_scene_state(), {}, species="Gnome")
    assert plain_check is not None
    assert plain_check.mode == "normal"
    assert plain_check.mode_source is None
    skill = TurnIntent(
        kind="check",
        ability="intelligence",
        skill="Arcana",
        category="investigative",
        check_key="skill:Arcana",
    )
    skill_decision = decide_check(
        skill, default_scene_state(), {}, species="Gnome"
    )
    assert skill_decision is not None
    assert skill_decision.mode == "normal"
    assert skill_decision.mode_source is None
    unknown = decide_check(
        _save_intent(ability),
        default_scene_state(),
        {},
        species=None,
    )
    assert unknown is not None
    assert unknown.mode == "normal"


def test_gnomish_cunning_cancels_with_disadvantage_and_stacks_once() -> None:
    cancelled = decide_check(
        _save_intent("wisdom"),
        {"dc_overrides": {"save:wisdom": {"mode": "disadvantage"}}},
        {},
        species="Gnome",
    )
    assert cancelled is not None
    assert cancelled.mode == "normal"
    assert cancelled.mode_source == "cancelled"

    stacked = decide_check(
        _save_intent("wisdom"),
        {"dc_overrides": {"save:wisdom": {"mode": "advantage"}}},
        {},
        species="Gnome",
    )
    assert stacked is not None
    assert stacked.mode == "advantage"
    assert stacked.mode_source == "scene"

    penalized = decide_check(
        _save_intent("wisdom"),
        {"dc_overrides": {"save:wisdom": {"mode": "disadvantage"}}},
        {},
        species="Elf",
    )
    assert penalized is not None
    assert penalized.mode == "disadvantage"


def test_canonical_gnome_has_gnomish_cunning_trait() -> None:
    rows = load_rules_file(RULES_FILE)
    gnome = next(row for row in rows if row.category == "species" and row.key == "Gnome")
    assert "Gnomish Cunning" in gnome.properties["traits"]
    human = next(row for row in rows if row.category == "species" and row.key == "Human")
    assert "Resourceful" in human.properties["traits"]
    dwarf = next(row for row in rows if row.category == "species" and row.key == "Dwarf")
    assert "Dwarven Resilience" in dwarf.properties["traits"]


async def test_gnomish_cunning_explicit_save_uses_two_dice_and_replays(
    client,
    roll_generator,
) -> None:
    await register_and_login(client, "gnome-save@example.com")
    payload = character_payload()
    payload["species"] = "Gnome"
    created = await client.post("/api/v1/characters", json=payload)
    assert created.status_code == 201, created.text
    character_id = created.json()["id"]
    campaign = await client.post(
        "/api/v1/campaigns",
        json={"name": "Gnome Trial", "character_id": character_id},
    )
    assert campaign.status_code == 201, campaign.text
    campaign_id = campaign.json()["id"]

    roll_generator.d20_sequence = [4, 17]
    response = await client.post(
        f"/api/v1/campaigns/{campaign_id}/messages",
        json={
            "content": "Я бросаю спасбросок мудрости.",
            "client_message_id": "gnome-save-turn",
        },
    )
    assert response.status_code == 200, response.text
    roll = response.json()["assistant_message"]["roll"]
    assert roll["kind"] == "saving_throw"
    assert roll["ability"] == "wisdom"
    assert roll["mode"] == "advantage"
    assert roll["mode_source"] == "gnomish_cunning"
    assert roll["dice"] == [4, 17]
    calls_after = roll_generator.calls

    replay = await client.post(
        f"/api/v1/campaigns/{campaign_id}/messages",
        json={
            "content": "Я бросаю спасбросок мудрости.",
            "client_message_id": "gnome-save-turn",
        },
    )
    assert replay.status_code == 200, replay.text
    assert replay.json()["assistant_message"]["roll"] == roll
    assert roll_generator.calls == calls_after
