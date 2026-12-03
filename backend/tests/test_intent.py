import pytest

from app.rules.intent import SEARCH_DC, detect_search_intent


@pytest.mark.parametrize(
    "text",
    [
        "Я осматриваюсь.",
        "Я оглядываюсь.",
        "Я смотрю вокруг.",
        "Что я вижу вокруг?",
        "Что вокруг меня находится?",
        "Хочу понять, что вокруг меня находится.",
        "Я осматриваю окрестности.",
        "Я изучаю обстановку.",
        "Я осматриваю комнату.",
    ],
)
def test_passive_observation_needs_no_check(text: str) -> None:
    intent = detect_search_intent(text)
    assert intent.kind == "passive"
    assert intent.ability is None
    assert intent.skill is None
    assert intent.dc == SEARCH_DC


@pytest.mark.parametrize(
    ("text", "ability", "skill"),
    [
        ("Я ищу следы на полу.", "intelligence", "Investigation"),
        ("Я ищу тайник в стене.", "intelligence", "Investigation"),
        ("Я осматриваю труп.", "intelligence", "Investigation"),
        ("Я обшариваю сундук.", "intelligence", "Investigation"),
        ("Я проверяю следы у двери.", "intelligence", "Investigation"),
        ("Я прислушиваюсь к двери.", "wisdom", "Perception"),
        ("Я вглядываюсь в темноту.", "wisdom", "Perception"),
        ("Я высматриваю часовых.", "wisdom", "Perception"),
    ],
)
def test_active_search_uses_server_check(
    text: str,
    ability: str,
    skill: str,
) -> None:
    intent = detect_search_intent(text)
    assert intent.kind == "check"
    assert intent.ability == ability
    assert intent.skill == skill
    assert intent.dc == SEARCH_DC


@pytest.mark.parametrize(
    "text",
    [
        "Я ищу.",
        "Я осматриваю.",
        "Я поищу.",
    ],
)
def test_ambiguous_search_asks_for_clarification(text: str) -> None:
    intent = detect_search_intent(text)
    assert intent.kind == "ambiguous"
    assert intent.ability is None
    assert intent.skill is None


@pytest.mark.parametrize("text", ["Я ищу выход.", "Я ищу ключ.", "Я ищу свидетелей."])
def test_search_with_object_is_not_ambiguous(text: str) -> None:
    intent = detect_search_intent(text)
    assert intent.kind == "passive"


@pytest.mark.parametrize(
    ("text", "skill"),
    [
        (
            "Я хочу попытаться запугать мразь, которая лезла на меня с ножом.",
            "Intimidation",
        ),
        ("Запугиваю стражника.", "Intimidation"),
        ("Пытаюсь убедить купца снизить цену.", "Persuasion"),
        ("Убеждаю стражника.", "Persuasion"),
        ("Уговариваю купца.", "Persuasion"),
        ("Я хочу обмануть стражника.", "Deception"),
    ],
)
def test_social_action_uses_server_check(text: str, skill: str) -> None:
    intent = detect_search_intent(text)
    assert intent.kind == "check"
    assert intent.ability == "charisma"
    assert intent.skill == skill
    assert intent.dc == SEARCH_DC


@pytest.mark.parametrize(
    "text",
    [
        "а где бросок? или ты типо сделал скрытый бросок и мне не удалось его запугать?",
        "мне не удалось его запугать",
        "Я беру свиток из его рук",
        "Хочу понять, что вокруг меня находится.",
        "Хочу убедиться, что дверь заперта.",
        "Собираюсь склониться над картой.",
        "Хочу сделать это вручную.",
    ],
)
def test_narrative_and_meta_text_does_not_start_a_check(text: str) -> None:
    assert detect_search_intent(text).kind != "check"
