import math

import pytest

from app.core.config import EMBEDDING_DIMENSIONS
from app.models import SrdChunk
from app.services.retrieval import (
    check_rules_query,
    retrieve_srd_chunks,
    turn_rules_query,
)
from tests.fakes import FakeEmbeddingProvider


def unit_vector(index: int) -> list[float]:
    vector = [0.0] * EMBEDDING_DIMENSIONS
    vector[index] = 1.0
    return vector


def vector_at_distance(distance: float) -> list[float]:
    cosine = 1.0 - distance
    vector = [0.0] * EMBEDDING_DIMENSIONS
    vector[0] = cosine
    vector[1] = math.sqrt(max(0.0, 1.0 - cosine**2))
    return vector


def make_chunk(chunk_key: str, vector: list[float]) -> SrdChunk:
    return SrdChunk(
        chunk_key=chunk_key,
        source="SRD 5.2.1",
        section="Combat / Actions",
        title=chunk_key,
        content="On your turn you can take one action.",
        embedding=vector,
        license="CC BY 4.0",
        chunk_metadata={},
    )


async def test_all_candidates_beyond_max_distance_are_dropped(db_session) -> None:
    chunks = [
        make_chunk("far-1", unit_vector(1)),
        make_chunk("far-2", unit_vector(2)),
    ]
    db_session.add_all(chunks)
    await db_session.commit()

    result = await retrieve_srd_chunks(
        db_session,
        FakeEmbeddingProvider(response_vector=unit_vector(0)),
        "search the room",
        limit=4,
        max_distance=0.6,
        relative_margin=0.12,
    )

    assert result == []


async def test_relative_margin_keeps_only_the_best_match(db_session) -> None:
    best = make_chunk("best", vector_at_distance(0.3))
    near = make_chunk("near", vector_at_distance(0.35))
    far = make_chunk("far", vector_at_distance(0.5))
    db_session.add_all([best, near, far])
    await db_session.commit()

    result = await retrieve_srd_chunks(
        db_session,
        FakeEmbeddingProvider(response_vector=unit_vector(0)),
        "search the room",
        limit=4,
        max_distance=2.0,
        relative_margin=0.1,
    )

    assert [chunk.chunk_key for chunk in result] == ["best", "near"]
    assert result[0].id == best.id


async def test_max_distance_drops_only_the_worse_candidates(db_session) -> None:
    best = make_chunk("best", vector_at_distance(0.1))
    far = make_chunk("far", vector_at_distance(0.9))
    db_session.add_all([best, far])
    await db_session.commit()

    result = await retrieve_srd_chunks(
        db_session,
        FakeEmbeddingProvider(response_vector=unit_vector(0)),
        "search the room",
        limit=4,
        max_distance=0.6,
        relative_margin=2.0,
    )

    assert [chunk.chunk_key for chunk in result] == ["best"]
    assert result[0].id == best.id


async def test_equal_distances_return_all_within_limit(db_session) -> None:
    chunks = [make_chunk(f"same-{index}", unit_vector(0)) for index in range(3)]
    db_session.add_all(chunks)
    await db_session.commit()

    result = await retrieve_srd_chunks(
        db_session,
        FakeEmbeddingProvider(response_vector=unit_vector(0)),
        "search the room",
        limit=10,
        max_distance=0.6,
        relative_margin=0.12,
    )

    assert {chunk.id for chunk in result} == {chunk.id for chunk in chunks}


async def test_rollback_settings_disable_filtering(db_session) -> None:
    chunks = [
        make_chunk("near", unit_vector(0)),
        make_chunk("mid", vector_at_distance(1.0)),
        make_chunk("far", vector_at_distance(1.5)),
    ]
    db_session.add_all(chunks)
    await db_session.commit()

    result = await retrieve_srd_chunks(
        db_session,
        FakeEmbeddingProvider(response_vector=unit_vector(0)),
        "search the room",
        limit=10,
        max_distance=2.0,
        relative_margin=2.0,
    )

    assert {chunk.id for chunk in result} == {chunk.id for chunk in chunks}


async def test_blank_query_returns_empty_without_embedding(db_session) -> None:
    embeddings = FakeEmbeddingProvider()

    assert (
        await retrieve_srd_chunks(
            db_session,
            embeddings,
            "   ",
            limit=4,
            max_distance=0.6,
            relative_margin=0.12,
        )
        == []
    )
    assert embeddings.calls == 0


def test_check_rules_query_follows_server_roll() -> None:
    assert check_rules_query(None) is None
    for skill, expected in (
        ("Investigation", "Investigation skill"),
        ("Intimidation", "Influence action"),
        ("Persuasion", "Persuasion skill"),
        ("Deception", "Deception skill"),
        ("UnknownSkill", "UnknownSkill skill"),
    ):
        query = check_rules_query({"skill": skill})
        assert query is not None
        assert expected in query
        assert query.isascii()
    ability_query = check_rules_query({"skill": None})
    assert ability_query is not None
    assert "Ability checks" in ability_query


def test_check_rules_query_never_contains_player_text() -> None:
    player_text = "а где бросок? или ты типо сделал скрытый бросок"
    query = check_rules_query({"skill": "Intimidation"})
    assert query is not None
    assert player_text not in query


SPELL_TURN = (
    'Бонусным действием я кастую "Hex" на мудрость, а потом основным '
    'действием "eldritch blast" в грузчика'
)


def test_turn_rules_query_prefers_check_query() -> None:
    roll = {"skill": "Intimidation"}
    assert turn_rules_query("что угодно", roll) == check_rules_query(roll)


def test_turn_rules_query_detects_spell_turn() -> None:
    query = turn_rules_query(SPELL_TURN, None)
    assert query is not None
    assert query.isascii()
    folded = query.casefold()
    assert "hex spell description" in folded
    assert "eldritch blast spell description" in folded
    assert "casting time" in folded


def test_turn_rules_query_answers_direct_rules_question() -> None:
    query = turn_rules_query("Как работает спасбросок?", None)
    assert query is not None
    assert query.isascii()
    assert "ability checks" in query.casefold()


@pytest.mark.parametrize(
    "text",
    [
        "Я беру свиток из его рук",
        "Я оглядываюсь.",
        "а где бросок? или ты типо сделал скрытый бросок и мне не удалось его запугать?",
        "Прыг-Прыг смотрит на меня с ужасом",
    ],
)
def test_turn_rules_query_skips_pure_narrative(text: str) -> None:
    assert turn_rules_query(text, None) is None


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Впадаю в ярость!", "rage barbarian feature"),
        ("Использую второе дыхание.", "second wind fighter feature"),
        (
            "Божественной искрой лечу себя.",
            "channel divinity cleric feature, divine spark",
        ),
        ("Использую изгнание нежити.", "turn undead"),
        ("Шквал ударов по гоблину.", "focus points monk feature"),
        ("Шаг ветра.", "step of the wind"),
        (
            "Бью гоблина с оглушающим ударом.",
            "stunning strike",
        ),
        (
            "Использую бардовское вдохновение.",
            "bardic inspiration bard feature",
        ),
        (
            "Использую магическую хитрость.",
            "magical cunning warlock feature",
        ),
        (
            "Создаю ячейку 1 уровня из очков.",
            "sorcery points sorcerer feature",
        ),
        ("Использую скрытую атаку.", "sneak attack rogue feature"),
        ("Внезапная атака по гоблину.", "sneak attack rogue feature"),
        (
            "I use Sneak Attack against the goblin.",
            "sneak attack rogue feature",
        ),
    ],
)
def test_turn_rules_query_ability_queries(text: str, expected: str) -> None:
    query = turn_rules_query(text, None)
    assert query is not None
    assert query.isascii()
    assert expected in query.casefold()
