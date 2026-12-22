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


@pytest.mark.parametrize(
    ("text", "ability_key"),
    [
        ("Впадаю в ярость!", "rage"),
        ("Я впадаю в ярость и бросаюсь на гоблина.", "rage"),
        ("Использую ярость.", "rage"),
        ("Завершаю ярость.", "rage_end"),
        ("Выхожу из ярости.", "rage_end"),
        ("Использую уклонение.", "dodge"),
        ("Уклоняюсь.", "dodge"),
        ("Бонусным действием использую второе дыхание.", "second_wind"),
        ("Использую второе дыхание.", "second_wind"),
        ("Накладываю руки, трачу 5 хитов.", "lay_on_hands"),
        ("Использую наложение рук.", "lay_on_hands"),
        ("Использую изгнание нежити.", "turn_undead"),
        ("Божественным каналом изгоняю нежить.", "turn_undead"),
        ("Бонусным действием использую магическую хитрость.", (
            "magical_cunning"
        )),
    ],
)
def test_ability_actions_detected(text: str, ability_key: str) -> None:
    intent = detect_turn_intent(text)
    assert intent.kind == "ability"
    assert intent.ability_key == ability_key


@pytest.mark.parametrize(
    "text",
    [
        ("Впадаю в ярость и использую второе дыхание."),
        ("Уклоняюсь и использую изгнание нежити."),
    ],
)
def test_multiple_ability_actions_are_ambiguous(text: str) -> None:
    intent = detect_turn_intent(text)
    assert intent.kind == "ambiguous"
    assert intent.ambiguous_reason is not None


def test_lay_on_hands_declares_amount() -> None:
    intent = detect_turn_intent("Накладываю руки, трачу 5 хитов.")
    assert intent.kind == "ability"
    assert intent.ability_key == "lay_on_hands"
    assert intent.amount == 5

    worded = detect_turn_intent("Накладываю руки, пять хитов.")
    assert worded.amount == 5

    missing = detect_turn_intent("Использую наложение рук.")
    assert missing.kind == "ability"
    assert missing.ability_key == "lay_on_hands"
    assert missing.amount is None

    conflicting = detect_turn_intent("Накладываю руки: 2 хита и 3 хита.")
    assert conflicting.kind == "ambiguous"


@pytest.mark.parametrize(
    ("text", "ability_key", "mode"),
    [
        ("Божественной искрой лечу себя.", "divine_spark", "heal"),
        ("Божественной искрой исцеляю союзника.", "divine_spark", "heal"),
        (
            "Божественной искрой наношу некротический урон гоблину.",
            "divine_spark",
            "damage",
        ),
        ("Шквал ударов по гоблину.", "flurry", None),
        ("Использую вихрь ударов.", "flurry", None),
        ("Шаг ветра.", "step_of_the_wind", None),
        ("Терпеливой защитой уклоняюсь.", "dodge", None),
        ("Использую бардовское вдохновение.", "bardic_inspiration", None),
        ("Вдохновляю союзника.", "bardic_inspiration", None),
    ],
)
def test_extended_ability_actions_detected(
    text: str,
    ability_key: str,
    mode: str | None,
) -> None:
    intent = detect_turn_intent(text)
    assert intent.kind == "ability"
    assert intent.ability_key == ability_key
    assert intent.ability_mode == mode


def test_channel_divinity_and_divine_spark_ambiguity() -> None:
    generic = detect_turn_intent("Использую божественный канал.")
    assert generic.kind == "ambiguous"
    assert generic.ambiguous_reason is not None
    assert "изгнание нежити" in generic.ambiguous_reason

    unclear = detect_turn_intent("Божественная искра.")
    assert unclear.kind == "ambiguous"
    assert "лечит или наносит урон" in unclear.ambiguous_reason

    both = detect_turn_intent(
        "Божественной искрой лечу и наношу урон гоблину."
    )
    assert both.kind == "ambiguous"


def test_stunning_strike_flag_in_attack() -> None:
    intent = detect_turn_intent("Бью гоблина посохом с оглушающим ударом.")
    assert intent.kind == "attack"
    assert intent.stunning_strike is True

    plain = detect_turn_intent("Бью гоблина посохом.")
    assert plain.kind == "attack"
    assert plain.stunning_strike is False

    verbal = detect_turn_intent("Оглушаю гоблина.")
    assert verbal.kind == "attack"
    assert verbal.stunning_strike is True


def test_sorcery_conversion_modes_and_levels() -> None:
    create = detect_turn_intent("Создаю ячейку 1 уровня из очков.")
    assert create.kind == "ability"
    assert create.ability_key == "sorcery_conversion"
    assert create.ability_mode == "slot_from_points"
    assert create.amount == 1

    convert = detect_turn_intent("Трачу ячейку 2 уровня на очки.")
    assert convert.kind == "ability"
    assert convert.ability_key == "sorcery_conversion"
    assert convert.ability_mode == "points_from_slot"
    assert convert.amount == 2

    missing_level = detect_turn_intent("Конвертирую очки в ячейку.")
    assert missing_level.kind == "ambiguous"
    assert "уровень ячейки" in (missing_level.ambiguous_reason or "")

    too_high = detect_turn_intent("Трачу ячейку 6 уровня на очки.")
    assert too_high.kind == "ambiguous"
    assert "1–5" in (too_high.ambiguous_reason or "")

@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Атакую гоблина мечом одной рукой.", "one_handed"),
        ("Бью гоблина мечом в одной руке.", "one_handed"),
        ("Атакую гоблина мечом двумя руками.", "two_handed"),
        ("Бью гоблина обеими руками.", "two_handed"),
        ("Атакую гоблина двуручным хватом.", "two_handed"),
        ("Атакую гоблина мечом одноручным хватом.", "one_handed"),
    ],
)
def test_weapon_grip_detection(text: str, expected: str) -> None:
    intent = detect_turn_intent(text)
    assert intent.kind == "attack"
    assert intent.weapon_grip == expected


def test_conflicting_weapon_grip_is_ambiguous() -> None:
    intent = detect_turn_intent(
        "Атакую гоблина мечом одной рукой, а затем двумя руками."
    )
    assert intent.kind == "ambiguous"
    assert intent.category == "combat"
    assert intent.weapon_grip is None
    assert "хват" in (intent.ambiguous_reason or "")


def test_attack_without_grip_keeps_none() -> None:
    intent = detect_turn_intent("Атакую гоблина мечом.")
    assert intent.kind == "attack"
    assert intent.weapon_grip is None
