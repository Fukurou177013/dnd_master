import pytest

from app.rules.intent import detect_turn_intent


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
    intent = detect_turn_intent(text)
    assert intent.kind == "passive"
    assert intent.ability is None
    assert intent.skill is None
    assert not hasattr(intent, "dc")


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
    intent = detect_turn_intent(text)
    assert intent.kind == "check"
    assert intent.ability == ability
    assert intent.skill == skill
    assert intent.category in {"physical", "investigative", "social"}


@pytest.mark.parametrize(
    "text",
    [
        "Я ищу.",
        "Я осматриваю.",
        "Я поищу.",
    ],
)
def test_ambiguous_search_asks_for_clarification(text: str) -> None:
    intent = detect_turn_intent(text)
    assert intent.kind == "ambiguous"
    assert intent.ability is None
    assert intent.skill is None


@pytest.mark.parametrize("text", ["Я ищу выход.", "Я ищу ключ.", "Я ищу свидетелей."])
def test_search_with_object_is_not_ambiguous(text: str) -> None:
    intent = detect_turn_intent(text)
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
    intent = detect_turn_intent(text)
    assert intent.kind == "check"
    assert intent.ability == "charisma"
    assert intent.skill == skill
    assert intent.category == "social"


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
    assert detect_turn_intent(text).kind != "check"


@pytest.mark.parametrize(
    ("text", "ability"),
    [
        ("Я бросаю спасбросок ловкости.", "dexterity"),
        ("Хочу бросить спасбросок мудрости.", "wisdom"),
        ("Спасбросок на телосложение.", "constitution"),
        ("Спасбросок воли.", "wisdom"),
        ("Спасбросок рефлексов.", "dexterity"),
        ("Спасбросок стойкости.", "constitution"),
    ],
)
def test_explicit_saving_throw(text: str, ability: str) -> None:
    intent = detect_turn_intent(text)
    assert intent.kind == "check"
    assert intent.ability == ability
    assert intent.skill is None
    assert intent.check_key == f"save:{ability}"


def test_explicit_saving_throw_without_ability_is_ambiguous() -> None:
    intent = detect_turn_intent("Я бросаю спасбросок.")
    assert intent.kind == "ambiguous"
    assert intent.ambiguous_reason is not None


@pytest.mark.parametrize(
    ("text", "ability", "key"),
    [
        ("Бросаю проверку силы.", "strength", "ability:strength"),
        ("Проверка ловкости.", "dexterity", "ability:dexterity"),
    ],
)
def test_explicit_ability_check(text: str, ability: str, key: str) -> None:
    intent = detect_turn_intent(text)
    assert intent.kind == "check"
    assert intent.ability == ability
    assert intent.skill is None
    assert intent.check_key == key


def test_explicit_skill_check() -> None:
    intent = detect_turn_intent("Проверка скрытности.")
    assert intent.kind == "check"
    assert intent.ability == "dexterity"
    assert intent.skill == "Stealth"
    assert intent.check_key == "skill:Stealth"


def test_tool_check_from_text() -> None:
    intent = detect_turn_intent("Взламываю замок отмычками.")
    assert intent.kind == "check"
    assert intent.skill is None
    assert intent.tool == "Thieves' Tools"
    assert intent.ability == "dexterity"
    assert intent.category == "physical"


def test_hide_action_is_contest_stealth_check() -> None:
    intent = detect_turn_intent("Я прячусь за колонной.")
    assert intent.kind == "check"
    assert intent.skill == "Stealth"
    assert intent.ability == "dexterity"
    assert intent.check_key == "action:hide"
    assert intent.contest is True


@pytest.mark.parametrize(
    "text",
    ["Подкрадываюсь к стене.", "Крадусь вдоль стены."],
)
def test_first_person_stealth_forms_are_checks(text: str) -> None:
    intent = detect_turn_intent(text)
    assert intent.kind == "check"
    assert intent.skill == "Stealth"
    assert intent.ability == "dexterity"
    assert intent.contest is False


@pytest.mark.parametrize(
    "text",
    [
        "Я не бросаю спасбросок.",
        "Я не буду бросать спасбросок.",
        "Я не буду делать проверку скрытности.",
    ],
)
def test_negated_checks_do_not_roll(text: str) -> None:
    intent = detect_turn_intent(text)
    assert intent.kind == "passive"
    assert intent.skill is None
    assert intent.ability is None


def test_conflicting_explicit_checks_are_ambiguous() -> None:
    intent = detect_turn_intent("Бросаю проверку скрытности и убеждения.")
    assert intent.kind == "ambiguous"
    assert intent.ambiguous_reason is not None


def test_conflicting_action_checks_are_ambiguous() -> None:
    intent = detect_turn_intent("Я ищу следы и прислушиваюсь.")
    assert intent.kind == "ambiguous"


@pytest.mark.parametrize(
    ("text", "category", "kind"),
    [
        ("Я атакую ближайшего грузчика.", "combat", "attack"),
        ("Бонусным действием я кастую Hex.", "magic", "cast"),
    ],
)
def test_combat_and_magic_actions_classified(
    text: str,
    category: str,
    kind: str,
) -> None:
    intent = detect_turn_intent(text)
    assert intent.kind == kind
    assert intent.category == category
    assert intent.ability is None
    assert intent.skill is None


def test_death_save_and_rest_classification() -> None:
    intent = detect_turn_intent("Делаю спасбросок от смерти.")
    assert intent.kind == "death_save"
    intent = detect_turn_intent("Я делаю спасброски от смерти, пытаясь выкарабкаться.")
    assert intent.kind == "death_save"
    intent = detect_turn_intent("Устраиваю короткий отдых.")
    assert intent.kind == "rest"
    assert intent.rest_kind == "short"
    intent = detect_turn_intent("Мы делаем долгий отдых в лагере.")
    assert intent.kind == "rest"
    assert intent.rest_kind == "long"
    intent = detect_turn_intent("Я отдыхаю.")
    assert intent.kind == "ambiguous"
    assert intent.ambiguous_reason is not None


@pytest.mark.parametrize(
    ("text", "slot_level"),
    [
        ("Кастую исцеление ран ячейкой 3 уровня.", 3),
        ("Кастую исцеление ран ячейкой 2-го.", 2),
        ("Кастую огненный шар ячейкой пятого уровня.", 5),
        ("Накладываю заклинание ячейкой девятого.", 9),
        ("Кастую лечение слотом 4 уровня.", 4),
        ("Кастую огненный шар.", None),
        ("Бонусным действием я кастую Hex.", None),
    ],
)
def test_cast_declares_slot_level(text: str, slot_level: int | None) -> None:
    intent = detect_turn_intent(text)
    assert intent.kind == "cast"
    assert intent.slot_level == slot_level


@pytest.mark.parametrize(
    "text",
    [
        "Кастую сон ячейкой 2, а исцеление ячейкой 3 уровня.",
        "Кастую огненный шар ячейкой 10 уровня.",
        "Кастую огненный шар ячейкой 0 уровня.",
    ],
)
def test_conflicting_slot_levels_are_ambiguous(text: str) -> None:
    intent = detect_turn_intent(text)
    assert intent.kind == "ambiguous"
    assert intent.ambiguous_reason is not None


@pytest.mark.parametrize(
    ("text", "count"),
    [
        ("Короткий отдых, трачу 2 кости хитов.", 2),
        ("Короткий отдых, потрачу 3 кости хитов.", 3),
        ("Делаю короткий отдых, 2 кости.", 2),
        ("Короткий отдых, трачу одну кость хитов.", 1),
        ("Делаю короткий отдых.", None),
        ("Короткий отдых, потрачу две кости.", 2),
        ("Короткий отдых, 5 костей.", 5),
    ],
)
def test_short_rest_declares_hit_dice_count(
    text: str,
    count: int | None,
) -> None:
    intent = detect_turn_intent(text)
    assert intent.kind == "rest"
    assert intent.rest_kind == "short"
    assert intent.hit_dice_count == count


@pytest.mark.parametrize(
    "text",
    [
        "Короткий отдых, трачу 0 костей хитов.",
        "Короткий отдых, трачу 1 кость и 2 кости.",
    ],
)
def test_conflicting_hit_dice_counts_are_ambiguous(text: str) -> None:
    intent = detect_turn_intent(text)
    assert intent.kind == "ambiguous"
    assert intent.ambiguous_reason is not None


def test_long_rest_does_not_declare_hit_dice() -> None:
    intent = detect_turn_intent("Долгий отдых, трачу 2 кости хитов.")
    assert intent.kind == "rest"
    assert intent.rest_kind == "long"
    assert intent.hit_dice_count is None
