from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

from app.rules.character_options import SKILL_ABILITIES

IntentKind = Literal[
    "check",
    "passive",
    "ambiguous",
    "mechanic_deferred",
    "attack",
    "cast",
    "rest",
    "death_save",
    "ability",
]

ABILITY_ACTION_KEYS = (
    "rage",
    "rage_end",
    "dodge",
    "second_wind",
    "lay_on_hands",
    "divine_spark",
    "turn_undead",
    "channel_divinity",
    "flurry",
    "step_of_the_wind",
    "stunning_strike",
    "bardic_inspiration",
    "magical_cunning",
    "sorcery_conversion",
)

SKILL_CATEGORIES: dict[str, str] = {
    "Acrobatics": "physical",
    "Animal Handling": "social",
    "Arcana": "investigative",
    "Athletics": "physical",
    "Deception": "social",
    "History": "investigative",
    "Insight": "investigative",
    "Intimidation": "social",
    "Investigation": "investigative",
    "Medicine": "investigative",
    "Nature": "investigative",
    "Perception": "investigative",
    "Performance": "social",
    "Persuasion": "social",
    "Religion": "investigative",
    "Sleight of Hand": "physical",
    "Stealth": "physical",
    "Survival": "investigative",
}

ABILITY_CATEGORIES: dict[str, str] = {
    "strength": "physical",
    "dexterity": "physical",
    "constitution": "physical",
    "intelligence": "investigative",
    "wisdom": "investigative",
    "charisma": "social",
}

TOOL_ABILITIES: dict[str, str] = {
    "Thieves' Tools": "dexterity",
    "Herbalism Kit": "wisdom",
    "Calligrapher's Supplies": "dexterity",
}

TOOL_SKILLS: dict[str, str] = {
    "Thieves' Tools": "Sleight of Hand",
    "Herbalism Kit": "Medicine",
}

TOOL_CATEGORIES: dict[str, str] = {
    "Thieves' Tools": "physical",
    "Herbalism Kit": "investigative",
    "Calligrapher's Supplies": "investigative",
}


@dataclass(frozen=True)
class TurnIntent:
    kind: IntentKind
    ability: str | None = None
    skill: str | None = None
    tool: str | None = None
    category: str | None = None
    check_key: str | None = None
    contest: bool = False
    ambiguous_reason: str | None = None
    rest_kind: str | None = None
    slot_level: int | None = None
    hit_dice_count: int | None = None
    ability_key: str | None = None
    amount: int | None = None
    ability_mode: str | None = None
    stunning_strike: bool = False
    weapon_grip: str | None = None


_ABILITY_WORDS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("strength", re.compile(r"\bсил(?:а|ы|е|у|ой|ою)?\b")),
    ("dexterity", re.compile(r"\b(?:ловкост|рефлекс)\w*")),
    ("constitution", re.compile(r"\b(?:телосложени|стойкост)\w*")),
    ("intelligence", re.compile(r"\bинтеллект\w*")),
    ("wisdom", re.compile(r"\b(?:мудрост\w*|вол(?:и|я|е|ю|ей|ью))\b")),
    ("charisma", re.compile(r"\bхаризм\w*")),
)

_SKILL_NAME_PATTERNS: dict[str, re.Pattern[str]] = {
    "Acrobatics": re.compile(r"\bакробатик\w*"),
    "Animal Handling": re.compile(
        r"\b(?:обращени\w*\s+с\s+животн\w*|уход\w*\s+за\s+животн\w*)"
    ),
    "Arcana": re.compile(r"\b(?:аркан\w*|магическ\w*\s+знани\w*)"),
    "Athletics": re.compile(r"\bатлетик\w*"),
    "Deception": re.compile(r"\bобман\w*"),
    "History": re.compile(r"\bистори\w*"),
    "Insight": re.compile(r"\bпроницательност\w*"),
    "Intimidation": re.compile(r"\bзапугивани\w*"),
    "Investigation": re.compile(r"\b(?:расследовани\w*|исследовани\w*)"),
    "Medicine": re.compile(r"\bмедицин\w*"),
    "Nature": re.compile(r"\bприрод\w*"),
    "Perception": re.compile(r"\bвосприяти\w*"),
    "Performance": re.compile(r"\bвыступлени\w*"),
    "Persuasion": re.compile(r"\bубеждени\w*"),
    "Religion": re.compile(r"\bрелиги\w*"),
    "Sleight of Hand": re.compile(r"\bловкост\w*\s+рук"),
    "Stealth": re.compile(r"\bскрытност\w*"),
    "Survival": re.compile(r"\bвыживани\w*"),
}

_SKILL_ACTION_PATTERNS: dict[str, re.Pattern[str]] = {
    "Acrobatics": re.compile(
        r"\b(?:акробат\w*|кувыр\w*|сальто|балансир\w*|"
        r"удерж\w*\s+равновеси\w*)"
    ),
    "Animal Handling": re.compile(
        r"\b(?:обраща\w*\s+с\s+животн\w*|"
        r"успоко\w*\s+(?:животн|лошад|собак|звер)\w*|"
        r"прируч\w*|объезжа\w*|"
        r"управля\w*\s+(?:лошад|повозк|животн)\w*|наезднич\w*)"
    ),
    "Arcana": re.compile(
        r"\b(?:аркан\w*|магическ\w*\s+(?:знани|свойств|природ)\w*|"
        r"опозна\w*\s+(?:заклин|артефакт|магическ)\w*|"
        r"маги\w*\s+знани\w*)"
    ),
    "Athletics": re.compile(
        r"\b(?:атлет\w*|взбира\w*|залез\w*|вскарабк\w*|карабк\w*|"
        r"перепрыг\w*|прыга\w*|прыж\w*|плыв\w*|плава\w*|подтяг\w*|"
        r"толка\w*|затаскива\w*|"
        r"поднима\w*\s+(?:тяжел|груз|сундук|валун|бревн)\w*)"
    ),
    "History": re.compile(
        r"\b(?:вспомина\w*|припомина\w*)\s+(?:истор|событ|легенд)\w*"
        r"|\bзнани\w*\s+(?:по\s+)?истори\w*"
    ),
    "Insight": re.compile(
        r"\b(?:проницательност\w*|интуици\w*|"
        r"чувств\w*\s+намерен\w*|"
        r"понят\w*\s+(?:его|ее|их)?\s*намерен\w*|"
        r"раскуси\w*|правду\s+ли\s+говорит)"
    ),
    "Investigation": re.compile(
        r"(?:"
        r"\b(?:ищ|поищ|поиск)\w*\s+"
        r"(?:след|улик|тайник|потай|скрыт|ловушк|секрет|ход)\w*"
        r"|\b(?:обыскива|обшарива|прочесыва)\w*"
        r"|\bосматрива\w*\s+"
        r"(?:труп|тело|останк|вещ|карман|сундук|ящик)\w*"
        r"|\b(?:изуча|проверя)\w*\s+(?:след|улик)\w*"
        r"|\bисслед\w*\s+(?:место|комнат|сундук|тело|зону|помещен)\w*"
        r"|\bпроверк\w*\s+(?:след|улик)\w*"
        r"|\bроюсь\b"
        r")"
    ),
    "Medicine": re.compile(
        r"\b(?:медицин\w*|перевяз\w*|перевяза\w*|стабилизир\w*|"
        r"диагност\w*|"
        r"леч\w*\s+(?:ран|больн|союзник)\w*|"
        r"определ\w*\s+причин\w*\s+смерт\w*|"
        r"осматрива\w*\s+ран\w*)"
    ),
    "Nature": re.compile(
        r"\b(?:определ\w*\s+(?:растен|животн|погод)\w*|"
        r"знани\w*\s+о\s+природ\w*|"
        r"распозна\w*\s+(?:растен|животн)\w*|травовед\w*)"
    ),
    "Perception": re.compile(
        r"(?:"
        r"\bприслушива\w*|\bвслушива\w*|\bпринюхива\w*"
        r"|\bвысматрива\w*|\bвглядыва\w*"
        r"|\bищ\w*\s+(?:взгляд|глазами|кого|что-то|что то)\w*"
        r"|\bвосприят\w*"
        r")"
    ),
    "Performance": re.compile(
        r"\b(?:выступа\w*|выступлен\w*|"
        r"игра\w*\s+на\s+(?:лютн|арф|флейт|скрипк|инструмент|музык)\w*|"
        r"пою\b|танц\w*|представлен\w*|"
        r"разыгрыва\w*\s+сцен\w*|"
        r"исполня\w*\s+(?:песн|танец|музык|баллад)\w*|"
        r"спо\w*\s+(?:песн|баллад)\w*)"
    ),
    "Religion": re.compile(
        r"\b(?:молитв\w*|обряд\w*|"
        r"знани\w*\s+о\s+(?:бог|божеств|религи)\w*|"
        r"распозна\w*\s+(?:символ|обряд)\w*\s+веры|"
        r"символ\w*\s+веры\b)"
    ),
    "Sleight of Hand": re.compile(
        r"\b(?:ловкост\w*\s+рук|обкрад\w*|"
        r"среза\w*\s+(?:кошел|мешок)\w*|"
        r"вытащ\w*\s+(?:кошел|мешок|предмет)\w*|"
        r"подмен\w*\s+предмет\w*|"
        r"фокус\w*\s+(?:с\s+)?(?:карт|монет|предмет)\w*|"
        r"спрят\w*\s+предмет\s+в\s+руке)"
    ),
    "Stealth": re.compile(
        r"\b(?:скрытн\w*|стелс\w*|"
        r"пряч\w*(?:ся|сь)|спрят\w*(?:ся|сь)|скрыва\w*(?:ся|сь)|"
        r"крад\w*(?:ся|сь)|подкрад\w*(?:ся|сь)|незаметн\w*|"
        r"пробрат\w*ся\s+(?:тихо|незаметно)|"
        r"тихо\s+(?:подойт|пробрат|двигат)\w*)"
    ),
    "Survival": re.compile(
        r"\b(?:выживан\w*|выслеж\w*|отследи\w*|следопыт\w*|"
        r"ориентир\w*|разби\w*\s+лагер\w*|развести\s+огон\w*|"
        r"собира\w*\s+(?:ягод|гриб|пищ|трав)\w*|охот\w*|"
        r"найти\s+дорог\w*|выбрать\s+маршрут\w*)"
    ),
}

_HIDE_ACTION = re.compile(
    r"\b(?:пряч\w*(?:ся|сь)|спрят\w*(?:ся|сь)|скрыва\w*(?:ся|сь)|"
    r"действи\w*\s+скрыт\w*|скрыт\w*\s+действи\w*)\b"
)

_TOOL_ALIASES: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "Thieves' Tools",
        re.compile(
            r"\b(?:отмычк\w*|воровск\w*\s+инструмент\w*|"
            r"взлом\w*\s+замк\w*|вскры\w*\s+замк\w*|взламыва\w*)"
        ),
    ),
    (
        "Herbalism Kit",
        re.compile(
            r"\b(?:набор\w*\s+травник\w*|травнич\w*|зельевар\w*)"
        ),
    ),
    (
        "Calligrapher's Supplies",
        re.compile(
            r"\b(?:каллиграф\w*|писч\w*\s+принадлежност\w*|"
            r"письменн\w*\s+принадлежност\w*)"
        ),
    ),
)

_SOCIAL_ATTEMPT = re.compile(
    r"\b(?:хочу|хочется|пытаюсь|попробую|попытаюсь|собираюсь|решаю|"
    r"начинаю|попытка|попытаться|попробовать|буду)\b"
)

_SOCIAL_ACTIVE_FORMS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "Intimidation",
        re.compile(
            r"\b(?:запугиваю|угрожаю|грожу|пугаю|напугаю|"
            r"припугиваю|устрашаю)\b"
        ),
    ),
    (
        "Persuasion",
        re.compile(
            r"\b(?:убеждаю|уговариваю|склоняю|увещеваю|"
            r"дипломатничаю|торгуюсь)\b"
        ),
    ),
    (
        "Deception",
        re.compile(
            r"\b(?:обманываю|притворяюсь|лгу|вру|блефую|"
            r"ввожу\s+в\s+заблуждение)\b"
        ),
    ),
)

_SOCIAL_INFINITIVE_FORMS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "Intimidation",
        re.compile(
            r"\b(?:запугать|запугивать|припугнуть|напугать|угрожать|"
            r"пригрозить|пугать|грозить|устрашить|устрашать)\b"
        ),
    ),
    (
        "Persuasion",
        re.compile(
            r"\b(?:убедить|убеждать|уговорить|уговаривать|склонить|"
            r"склонять|увещевать|подкупить)\b"
        ),
    ),
    (
        "Deception",
        re.compile(
            r"\b(?:обмануть|обманывать|соврать|солгать|притвориться|"
            r"притворяться|сблефовать)\b"
        ),
    ),
)

_EXPLICIT_SAVE = re.compile(r"\bспасброс\w*")

_DEATH_SAVE = re.compile(
    r"(?:"
    r"\b(?:спасброс\w*|броск\w*|бросаю|кид\w*)\s+(?:от\s+)?смерт\w*"
    r"|\bсмертн\w*\s+спасброс\w*"
    r"|\bброс\w*\s+на\s+смерт\w*"
    r")"
)

_REST_ACTION = re.compile(
    r"\b(?:отдых\w*|отдохн\w*|лагер\w*|пристан\w*\s+на\s+ночлег)"
    r"\b"
)
_REST_SHORT = re.compile(r"\bкоротк\w*")
_REST_LONG = re.compile(r"\b(?:долг\w*|продолжительн\w*)")

_SLOT_LEVEL_WORDS: dict[str, int] = {
    "первого": 1,
    "второго": 2,
    "третьего": 3,
    "четвертого": 4,
    "пятого": 5,
    "шестого": 6,
    "седьмого": 7,
    "восьмого": 8,
    "девятого": 9,
}
_SLOT_LEVEL_RE = re.compile(
    r"\b(?:ячейк\w*|слот\w*)\s+(\d{1,2})(?:-?го)?(?:\s*уровн\w*)?"
    r"|\b(?:ячейк\w*|слот\w*)\s+("
    + "|".join(_SLOT_LEVEL_WORDS)
    + r")(?:\s*уровн\w*)?"
)
_HIT_DICE_WORDS: dict[str, int] = {
    "одну": 1,
    "один": 1,
    "две": 2,
    "два": 2,
    "три": 3,
    "четыре": 4,
    "пять": 5,
    "шесть": 6,
    "семь": 7,
    "восемь": 8,
    "девять": 9,
    "десять": 10,
}
_HIT_DICE_COUNT_RE = re.compile(
    r"(?:(?:по)?трат\w*\s+)?(\d{1,2}|одну|один|две|два|три|четыре|пять|шесть|семь|восемь|девять|десять)\s+кост(?:ь|и|ей)(?:\s+хитов)?\b"
)

_ABILITY_ACTION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "rage_end",
        re.compile(
            r"\b(?:заверш\w*|прекращ\w*|оканчив\w*|выхож\w*)\s+"
            r"(?:из\s+)?ярост\w*"
        ),
    ),
    (
        "rage",
        re.compile(
            r"\b(?:впад\w*|приход\w*|вход\w*|обращ\w*|погруж\w*)\s+в\s+ярост\w*"
            r"|\b(?:использ\w*|активиру\w*|включ\w*)\s+ярост\w*"
            r"|\bярост\w*\s+(?:дар\w*|способност\w*)"
        ),
    ),
    (
        "dodge",
        re.compile(
            r"\b(?:использ\w*\s+)?(?:уклон\w+|защитн\w*\s+стойк\w*|"
            r"терпелив\w*\s+защит\w*)"
        ),
    ),
    ("second_wind", re.compile(r"\bвтор\w*\s+дыхани\w*")),
    (
        "lay_on_hands",
        re.compile(
            r"\b(?:накладыва\w*|налаг\w*|налож\w*)\s+рук\w*"
            r"|\bналожени\w*\s+рук\w*"
        ),
    ),
    (
        "divine_spark",
        re.compile(r"\bбожественн\w*\s+искр\w*"),
    ),
    (
        "turn_undead",
        re.compile(
            r"\b(?:изгнани\w*\s+нежити|изгоня\w*\s+нежит\w*)"
        ),
    ),
    (
        "channel_divinity",
        re.compile(r"\bбожественн\w*\s+канал\w*"),
    ),
    (
        "flurry",
        re.compile(
            r"\b(?:шквал\w*\s+удар\w*|вихр\w*\s+удар\w*"
            r"|flurry(?:\s+of\s+blows)?)"
        ),
    ),
    (
        "step_of_the_wind",
        re.compile(r"\bшаг\w*\s+ветр\w*|step\s+of\s+the\s+wind"),
    ),
    (
        "bardic_inspiration",
        re.compile(
            r"\b(?:бардовск\w*\s+вдохновени\w*|вдохновля\w*)"
        ),
    ),
    (
        "magical_cunning",
        re.compile(r"\bмагическ\w*\s+хитрост\w*"),
    ),
    (
        "sorcery_conversion",
        re.compile(
            r"(?=.*\bячейк\w*\b)(?=.*\bочк\w*\b)"
            r"\b(?:конверт\w*|превращ\w*|обмен\w*|"
            r"перераспредел\w*|созда\w*|трачу|потрач\w*|потратить)\b"
        ),
    ),
)
_LAY_ON_HANDS_AMOUNT_RE = re.compile(
    r"(\d{1,3}|одну|один|две|два|три|четыре|пять|шесть|семь|восемь|девять|десять)"
    r"\s+хит\w*"
)
_DIVINE_SPARK_HEAL_RE = re.compile(
    r"\b(?:леч\w*|исцел\w*|восстанов\w*|зажив\w*|подлеч\w*)\b"
)
_DIVINE_SPARK_DAMAGE_RE = re.compile(
    r"\b(?:урон\w*|рани\w*|раня\w*|ранить|некротич\w*|"
    r"бью|бьет|атак\w*|сжига\w*)\b"
)
_SORCERY_SLOT_TO_POINTS_RE = re.compile(r"\b(?:на|в)\s+очк\w*")
_STUNNING_STRIKE_RE = re.compile(
    r"\b(?:оглуша\w*|оглуши\w*|оглушающ\w*|stunning\s+strike)"
)
_GRIP_ONE_HANDED_RE = re.compile(
    r"\b(?:одной|одною)\s+рукой\b"
    r"|\bв\s+одной\s+руке\b"
    r"|\bодноручн\w*\s+хват\w*"
)
_GRIP_TWO_HANDED_RE = re.compile(
    r"\b(?:двумя|обеими)\s+руками\b"
    r"|\bв\s+двух\s+руках\b"
    r"|\bдвуручн\w*\s+хват\w*"
)

_NEGATED_CHECK = re.compile(
    r"\bне\s+(?:\w+\s+)?"
    r"(?:броса\w*|кида\w*|дела\w*|проход\w*|провож\w*|хочу\s+брос\w*)"
    r"\s+(?:спасброс\w*|проверк\w*|бросок\w*)"
)

_EXPLICIT_CHECK_CONTEXT = re.compile(
    r"(?:"
    r"\b(?:броса\w*|кида\w*|дела\w*|выполня\w*|прохожу|проходить|провожу)"
    r"\s+(?:проверк\w*|бросок\w*)"
    r"|\bпроверк\w*\s+(?:навык\w*|характеристик\w*|на\s+\w+|[а-я][а-я-]*)"
    r")"
)

_AMBIGUOUS = re.compile(
    r"(?:"
    r"\b(?:ищу|ищ|поищу)\s*[.!?…]*$"
    r"|\bосматриваю\s*(?:$|[.,!?])"
    r")"
)

_COMBAT = re.compile(
    r"\b(?:атак\w*|бью|ударя\w*|удар\w*|напада\w*|стреля\w*|"
    r"выстрел\w*|замахива\w*|рублю|режу|колю|прокалыва\w*|"
    r"убива\w*|добива\w*|инициатив\w*|бросков?\s+атаки|"
    r"оглуша\w*|оглуши\w*|оглушающ\w*)\b"
)

_MAGIC = re.compile(
    r"\b(?:касту\w*|кастую|накладыва\w*|заклинани\w*|спелл\w*|"
    r"чаро\w*|колдую|призыва\w*|бонусн\w*\s+действи\w*|реакци\w*)\b"
)

_PASSIVE = re.compile(
    r"(?:"
    r"\bосматриваюсь\b|\bоглядываюсь\b|\bосмотреться\b|\bоглядеться\b"
    r"|\bсмотрю\s+вокруг\b"
    r"|\bоглядыва\w*\s+(?:окрестност|вокруг|обстановк)\w*"
    r"|\bосматрива\w*\s+(?:окрестност|обстановк)\w*"
    r"|\bчто\s+(?:я\s+)?вижу(?:\s+вокруг)?\b|\bчто\s+вокруг\b"
    r"|\bчто\s+(?:здесь|тут)\b"
    r"|\bизуча\w*\s+обстановк\w*|\bоценива\w*\s+обстановк\w*"
    r"|\bхочу\s+понять,\s+что\s+вокруг\b"
    r")"
)


def _normalize(text: str) -> str:
    return re.sub(r"\s+", " ", text.casefold().replace("ё", "е")).strip()


def _check_intent(
    *,
    ability: str | None = None,
    skill: str | None = None,
    tool: str | None = None,
    category: str | None = None,
    check_key: str | None = None,
    contest: bool = False,
) -> TurnIntent:
    if skill is not None:
        ability = SKILL_ABILITIES[skill]
        category = category or SKILL_CATEGORIES.get(skill)
        check_key = check_key or f"skill:{skill}"
    elif tool is not None:
        ability = ability or TOOL_ABILITIES.get(tool, "dexterity")
        category = category or TOOL_CATEGORIES.get(tool, "physical")
        check_key = check_key or f"tool:{tool}"
    elif ability is not None:
        category = category or ABILITY_CATEGORIES.get(ability)
        check_key = check_key or f"ability:{ability}"
    return TurnIntent(
        kind="check",
        ability=ability,
        skill=skill,
        tool=tool,
        category=category,
        check_key=check_key,
        contest=contest,
    )


def _detect_save(normalized: str) -> TurnIntent | None:
    if _EXPLICIT_SAVE.search(normalized) is None:
        return None
    abilities = [
        ability
        for ability, pattern in _ABILITY_WORDS
        if pattern.search(normalized)
    ]
    unique = list(dict.fromkeys(abilities))
    if len(unique) == 1:
        ability = unique[0]
        return _check_intent(
            ability=ability,
            check_key=f"save:{ability}",
            category=ABILITY_CATEGORIES.get(ability),
        )
    if not unique:
        return TurnIntent(
            kind="ambiguous",
            ambiguous_reason="не указано, какой спасбросок требуется",
        )
    return TurnIntent(
        kind="ambiguous",
        ambiguous_reason="указано несколько спасбросков",
    )


def _detect_tools(
    normalized: str,
    character_data: dict | None,
) -> list[str]:
    tools: list[str] = []
    for tool, pattern in _TOOL_ALIASES:
        if pattern.search(normalized) and tool not in tools:
            tools.append(tool)
    if isinstance(character_data, dict):
        passive_effects = character_data.get("passive_effects") or {}
        for raw_tool in passive_effects.get("tool_proficiencies") or []:
            if not isinstance(raw_tool, str):
                continue
            tool = raw_tool.strip()
            if (
                not tool
                or tool.casefold() == "none"
                or tool.casefold().startswith("choose")
            ):
                continue
            if tool not in tools and tool.casefold() in normalized:
                tools.append(tool)
    return tools


def _detect_skills_from_names(normalized: str) -> list[str]:
    return [
        skill
        for skill, pattern in _SKILL_NAME_PATTERNS.items()
        if pattern.search(normalized)
    ]


def _detect_abilities(normalized: str) -> list[str]:
    return [
        ability
        for ability, pattern in _ABILITY_WORDS
        if pattern.search(normalized)
    ]


def _detect_social(normalized: str) -> str | None:
    for skill, pattern in _SOCIAL_ACTIVE_FORMS:
        if pattern.search(normalized):
            return skill
    if _SOCIAL_ATTEMPT.search(normalized) is None:
        return None
    for skill, pattern in _SOCIAL_INFINITIVE_FORMS:
        if pattern.search(normalized):
            return skill
    return None


def _detect_explicit_check(
    normalized: str,
    character_data: dict | None,
) -> TurnIntent | None:
    if _EXPLICIT_CHECK_CONTEXT.search(normalized) is None:
        return None
    skills = list(dict.fromkeys(_detect_skills_from_names(normalized)))
    tools = list(dict.fromkeys(_detect_tools(normalized, character_data)))
    abilities = list(dict.fromkeys(_detect_abilities(normalized)))

    if len(skills) == 1:
        ability = SKILL_ABILITIES[skills[0]]
        abilities = [item for item in abilities if item != ability]
        if tools:
            return TurnIntent(
                kind="ambiguous",
                ambiguous_reason="несколько возможных проверок",
            )
        if abilities:
            return TurnIntent(
                kind="ambiguous",
                ambiguous_reason="несколько возможных проверок",
            )
        return _check_intent(skill=skills[0])
    if len(skills) > 1:
        return TurnIntent(
            kind="ambiguous",
            ambiguous_reason="несколько возможных проверок",
        )
    if tools:
        if len(tools) > 1 or abilities:
            return TurnIntent(
                kind="ambiguous",
                ambiguous_reason="несколько возможных проверок",
            )
        tool = tools[0]
        return _check_intent(
            tool=tool,
            ability=TOOL_ABILITIES.get(tool, "dexterity"),
        )
    if len(abilities) == 1:
        ability = abilities[0]
        return _check_intent(
            ability=ability,
            check_key=f"ability:{ability}",
            category=ABILITY_CATEGORIES.get(ability),
        )
    if len(abilities) > 1:
        return TurnIntent(
            kind="ambiguous",
            ambiguous_reason="несколько возможных проверок",
        )
    return None


def _detect_action_checks(
    normalized: str,
    character_data: dict | None,
) -> tuple[list[TurnIntent], bool]:
    intents: list[TurnIntent] = []
    hide_matches = _HIDE_ACTION.search(normalized) is not None
    for skill, pattern in _SKILL_ACTION_PATTERNS.items():
        if pattern.search(normalized) is None:
            continue
        if skill == "Stealth" and hide_matches:
            continue
        if skill in {"Investigation", "Perception"}:
            key = "action:search_hidden"
        else:
            key = f"skill:{skill}"
        intents.append(_check_intent(skill=skill, check_key=key))
    if hide_matches:
        intents.append(
            _check_intent(
                skill="Stealth",
                check_key="action:hide",
                contest=True,
            )
        )
    social = _detect_social(normalized)
    if social is not None:
        intents.append(_check_intent(skill=social))
    tools = list(dict.fromkeys(_detect_tools(normalized, character_data)))
    for tool in tools:
        intents.append(_check_intent(tool=tool))
    return intents, hide_matches


def _unique_check_intents(intents: list[TurnIntent]) -> list[TurnIntent]:
    unique: dict[tuple, TurnIntent] = {}
    for intent in intents:
        key = (
            intent.check_key,
            intent.skill,
            intent.tool,
            intent.ability,
        )
        unique.setdefault(key, intent)
    return list(unique.values())


def _detect_slot_level(normalized: str) -> tuple[int | None, str | None]:
    """Уровень объявленной ячейки и причина конфликта, если он есть."""
    levels: list[int] = []
    for match in _SLOT_LEVEL_RE.finditer(normalized):
        digits = match.group(1)
        if digits is not None:
            levels.append(int(digits))
        else:
            levels.append(_SLOT_LEVEL_WORDS[match.group(2)])
    unique = list(dict.fromkeys(levels))
    if any(level < 1 or level > 9 for level in unique):
        return None, "указан недопустимый уровень ячейки"
    if len(unique) > 1:
        return None, "указано несколько уровней ячеек"
    if not unique:
        return None, None
    return unique[0], None


def _detect_hit_dice_count(normalized: str) -> tuple[int | None, str | None]:
    """Число костей хитов на короткий отдых и причина конфликта."""
    counts: list[int] = []
    for match in _HIT_DICE_COUNT_RE.finditer(normalized):
        token = match.group(1)
        if token.isdigit():
            counts.append(int(token))
        else:
            counts.append(_HIT_DICE_WORDS[token])
    unique = list(dict.fromkeys(counts))
    if any(count < 1 for count in unique):
        return None, "указано некорректное число костей хитов"
    if len(unique) > 1:
        return None, "указано несколько чисел костей хитов"
    if not unique:
        return None, None
    return unique[0], None


def _detect_weapon_grip(normalized: str) -> tuple[str | None, str | None]:
    one_handed = _GRIP_ONE_HANDED_RE.search(normalized) is not None
    two_handed = _GRIP_TWO_HANDED_RE.search(normalized) is not None
    if one_handed and two_handed:
        return None, "указано противоречивое указание хвата оружия"
    if one_handed:
        return "one_handed", None
    if two_handed:
        return "two_handed", None
    return None, None


def _detect_ability_action(normalized: str) -> TurnIntent | None:
    """Классовые способности как действия хода.

    Паттерны стоят раньше боевых и магических ключей, чтобы «бонусное
    действие» не уходило в нераспознанный ход. Несколько совпавших
    способностей — уточняющий вопрос."""
    matches = [
        key for key, pattern in _ABILITY_ACTION_PATTERNS
        if pattern.search(normalized)
    ]
    unique = list(dict.fromkeys(matches))
    if not unique:
        return None
    if "channel_divinity" in unique:
        specific = [
            key
            for key in unique
            if key in ("turn_undead", "divine_spark")
        ]
        if not specific:
            return TurnIntent(
                kind="ambiguous",
                category="combat",
                ambiguous_reason=(
                    "уточни способность божественного канала: "
                    "изгнание нежити или божественная искра"
                ),
            )
        unique = specific
    if len(unique) > 1:
        return TurnIntent(
            kind="ambiguous",
            category="combat",
            ambiguous_reason="указано несколько способностей одновременно",
        )
    ability_key = unique[0]
    amount: int | None = None
    ability_mode: str | None = None
    if ability_key == "lay_on_hands":
        amounts: list[int] = []
        for match in _LAY_ON_HANDS_AMOUNT_RE.finditer(normalized):
            token = match.group(1)
            if token.isdigit():
                amounts.append(int(token))
            else:
                amounts.append(_HIT_DICE_WORDS[token])
        unique_amounts = list(dict.fromkeys(amounts))
        if any(value < 1 for value in unique_amounts):
            return TurnIntent(
                kind="ambiguous",
                category="combat",
                ambiguous_reason="указано некорректное число хитов",
            )
        if len(unique_amounts) > 1:
            return TurnIntent(
                kind="ambiguous",
                category="combat",
                ambiguous_reason="указано несколько чисел хитов",
            )
        if unique_amounts:
            amount = unique_amounts[0]
    elif ability_key == "divine_spark":
        heal = bool(_DIVINE_SPARK_HEAL_RE.search(normalized))
        damage = bool(_DIVINE_SPARK_DAMAGE_RE.search(normalized))
        if heal == damage:
            return TurnIntent(
                kind="ambiguous",
                category="combat",
                ambiguous_reason=(
                    "уточни, божественная искра лечит или наносит урон"
                ),
            )
        ability_mode = "heal" if heal else "damage"
    elif ability_key == "sorcery_conversion":
        slot_level, level_conflict = _detect_slot_level(normalized)
        if level_conflict is not None:
            return TurnIntent(
                kind="ambiguous",
                category="combat",
                ambiguous_reason=level_conflict,
            )
        if slot_level is None:
            return TurnIntent(
                kind="ambiguous",
                category="combat",
                ambiguous_reason="укажи уровень ячейки для конвертации",
            )
        if slot_level < 1 or slot_level > 5:
            return TurnIntent(
                kind="ambiguous",
                category="combat",
                ambiguous_reason=(
                    "конвертация чародейства доступна для ячеек 1–5 уровня"
                ),
            )
        amount = slot_level
        ability_mode = (
            "points_from_slot"
            if _SORCERY_SLOT_TO_POINTS_RE.search(normalized)
            else "slot_from_points"
        )
    return TurnIntent(
        kind="ability",
        category="combat",
        ability_key=ability_key,
        amount=amount,
        ability_mode=ability_mode,
    )


def detect_turn_intent(
    text: str,
    character_data: dict | None = None,
) -> TurnIntent:
    normalized = _normalize(text)
    if not normalized:
        return TurnIntent(kind="passive")
    if _NEGATED_CHECK.search(normalized):
        return TurnIntent(kind="passive")

    if _DEATH_SAVE.search(normalized):
        return TurnIntent(
            kind="death_save",
            category="combat",
        )

    save_intent = _detect_save(normalized)
    if save_intent is not None:
        return save_intent

    ability_action = _detect_ability_action(normalized)
    if ability_action is not None:
        return ability_action

    explicit = _detect_explicit_check(normalized, character_data)
    if explicit is not None:
        return explicit

    action_intents, _ = _detect_action_checks(
        normalized,
        character_data,
    )
    action_intents = _unique_check_intents(action_intents)
    if len(action_intents) > 1:
        skills = {intent.skill for intent in action_intents if intent.skill}
        tools = {intent.tool for intent in action_intents if intent.tool}
        if len(skills) == 1 and len(tools) == 1:
            skill = next(iter(skills))
            tool = next(iter(tools))
            if TOOL_SKILLS.get(tool) == skill:
                tool_intent = next(
                    intent for intent in action_intents if intent.tool
                )
                return tool_intent
        return TurnIntent(
            kind="ambiguous",
            ambiguous_reason="несколько возможных проверок",
        )
    if len(action_intents) == 1:
        return action_intents[0]

    if _REST_ACTION.search(normalized):
        if _REST_LONG.search(normalized):
            return TurnIntent(kind="rest", category="combat", rest_kind="long")
        if _REST_SHORT.search(normalized):
            dice_count, dice_conflict = _detect_hit_dice_count(normalized)
            if dice_conflict is not None:
                return TurnIntent(
                    kind="ambiguous",
                    category="combat",
                    ambiguous_reason=dice_conflict,
                )
            return TurnIntent(
                kind="rest",
                category="combat",
                rest_kind="short",
                hit_dice_count=dice_count,
            )
        return TurnIntent(
            kind="ambiguous",
            category="combat",
            ambiguous_reason="не уточнено, какой отдых: короткий или долгий",
        )
    if _COMBAT.search(normalized):
        weapon_grip, grip_conflict = _detect_weapon_grip(normalized)
        if grip_conflict is not None:
            return TurnIntent(
                kind="ambiguous",
                category="combat",
                ambiguous_reason=grip_conflict,
            )
        return TurnIntent(
            kind="attack",
            category="combat",
            ambiguous_reason=None,
            stunning_strike=bool(_STUNNING_STRIKE_RE.search(normalized)),
            weapon_grip=weapon_grip,
        )
    if _MAGIC.search(normalized):
        slot_level, slot_conflict = _detect_slot_level(normalized)
        if slot_conflict is not None:
            return TurnIntent(
                kind="ambiguous",
                category="magic",
                ambiguous_reason=slot_conflict,
            )
        return TurnIntent(
            kind="cast",
            category="magic",
            slot_level=slot_level,
        )
    if _AMBIGUOUS.search(normalized):
        return TurnIntent(
            kind="ambiguous",
            ambiguous_reason="не уточнено, что именно искать",
        )
    if _PASSIVE.search(normalized):
        return TurnIntent(kind="passive")
    return TurnIntent(kind="passive")
