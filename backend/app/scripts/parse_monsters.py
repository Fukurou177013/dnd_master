from __future__ import annotations

import argparse
import hashlib
import json
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.rules.conditions import CONDITION_KEYS
from app.scripts._markdown import (
    dump_rows as _dump_rows,
)
from app.scripts._markdown import (
    split_row as _split_row,
)
from app.scripts._markdown import (
    strip_emphasis as _strip_emphasis,
)
from app.scripts.parse_catalog import CATALOG_LICENSE, SRD_ATTRIBUTION

DEFAULT_CORPUS = (
    Path(__file__).resolve().parents[2] / "data" / "srd" / "srd-5.2.1.md"
)
MONSTERS_DIR = Path(__file__).resolve().parents[2] / "data" / "monsters"
MONSTERS_FILENAME = "monsters.jsonl"
MONSTERS_FILE = MONSTERS_DIR / MONSTERS_FILENAME

EXPECTED_MONSTERS = 330

SIZES = ("Tiny", "Small", "Medium", "Large", "Huge", "Gargantuan")
SIZE_PATTERN = "|".join(SIZES)
ABILITY_COLUMNS = ("Str.", "Dex.", "Con.", "Int.", "Wis.", "Cha.")
ABILITY_NAMES = {
    "Str.": "strength",
    "Dex.": "dexterity",
    "Con.": "constitution",
    "Int.": "intelligence",
    "Wis.": "wisdom",
    "Cha.": "charisma",
}
SECTION_NAMES = (
    "Traits",
    "Actions",
    "Bonus Actions",
    "Legendary Actions",
    "Reactions",
)

TYPE_LINE_RE = re.compile(
    rf"^(?P<size>{SIZE_PATTERN}(?: or {SIZE_PATTERN})*) "
    r"(?P<type>[A-Za-z][^,]*), (?P<alignment>.+)$"
)
BULLET_RE = re.compile(
    r"^-\s+\*\*(AC|Initiative|HP|Speed|Gear|Skills|Resistances|"
    r"Immunities|Vulnerabilities|Senses|Languages|CR)\*\*\s*(.*)$"
)
HP_RE = re.compile(r"^(\d+) \((\d+d\d+(?:\s*[+-]\s*\d+)?)\)$")
INITIATIVE_RE = re.compile(r"^([+-]\d+)")
SPEED_SPLIT_RE = re.compile(r",\s*")
SPEED_ITEM_RE = re.compile(
    r"(?:(?P<kind>Burrow|Climb|Fly|Swim)\s+)?(?P<value>\d+)\s*ft\."
)
SKILL_ITEM_RE = re.compile(r"([A-Za-z' ]+?)\s+([+-]\d+)")
SENSE_ITEM_RE = re.compile(
    r"(Blindsight|Darkvision|Tremorsense|Truesight)\s+(\d+)\s*ft\."
)
PASSIVE_PERCEPTION_RE = re.compile(r"Passive Perception (\d+)")
CR_RE = re.compile(
    r"^(?P<rating>\d+(?:/\d+)?)\s*\("
    r"(?:XP (?P<xp_word>[\d,]+)|(?P<xp_suffix>[\d,]+) XP)"
    r"(?:, or [\d,]+ in lair)?; PB \+(?P<pb>\d+)\)$"
)
DAMAGE_DICE_RE = re.compile(
    r"(\d+)\s*\((\d+d\d+(?:\s*[+-]\s*\d+)?)\)\s+([A-Za-z]+) damage"
)
FLAT_DAMAGE_RE = re.compile(r"\b(\d+)\s+([A-Za-z]+) damage")
_DAMAGE_SENTENCE_END_RE = re.compile(r"\.(?:\s|$)")
_DAMAGE_SEGMENT_SPLIT_RE = re.compile(
    r"(,\s*or\s+|\s+or\s+|,\s*plus\s+|\s+plus\s+|,\s*and\s+|\s+and\s+)",
    re.IGNORECASE,
)
_CONDITIONAL_DAMAGE_RE = re.compile(
    r"\b(?:if|when|unless|while)\b", re.IGNORECASE
)
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")
_CONDITIONAL_SENTENCE_RE = re.compile(
    r"\b(?:if|when|unless|while)\b|\bor smaller\b",
    re.IGNORECASE,
)
_SAVE_RIDER_SENTENCE_RE = re.compile(
    r"Saving Throw|Failure:|Success:",
    re.IGNORECASE,
)
_ATTACK_BONUS_PATTERN = r"\+(\d+)(?:\s+to hit)?(?:\s*\([^)]*\))?"
_RANGE_UNIT = r"(?:ft\.|feet)"
MELEE_ATTACK_RE = re.compile(
    rf"Melee(?: or Ranged)? Attack Roll:\s*{_ATTACK_BONUS_PATTERN},\s*"
    rf"reach (\d+) {_RANGE_UNIT}"
    rf"(?:\s*or\s*range (\d+)(?:/(\d+))? {_RANGE_UNIT})?"
)
RANGED_ATTACK_RE = re.compile(
    rf"Ranged Attack Roll:\s*{_ATTACK_BONUS_PATTERN},\s*"
    rf"range (\d+)(?:/(\d+))? {_RANGE_UNIT}"
)
SAVE_ACTION_RE = re.compile(
    r"(Strength|Dexterity|Constitution|Intelligence|Wisdom|Charisma) "
    r"Saving Throw:\s*DC (\d+)"
)
SAVE_FAILURE_RE = re.compile(
    r"Failure:\s*(\d+)\s*\((\d+d\d+(?:\s*[+-]\s*\d+)?)\)\s+([A-Za-z]+) damage"
)
SAVE_HALF_RE = re.compile(r"Success:\s*Half damage")
CONDITION_RE = re.compile(r"has the ([A-Za-z]+) condition")
# Сложные эффекты провала, которые не сводятся к «цель получает состояние X».
SAVE_COMPLEX_RE = re.compile(r"repeats the save|Hit Points or fewer")
SAVE_COMPLEX_NAMES_RE = re.compile(
    r"Dominate|Command|Suggestion|Geas|Sleep", re.IGNORECASE
)
RECHARGE_RE = re.compile(r"\s*\(Recharge (\d+)(?:\s*-\s*(\d+))?\)\s*$")
USES_PER_DAY_RE = re.compile(r"\s*\((\d+)/Day\)\s*$")
MULTIATTACK_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")
_MULTIATTACK_PREFIX_RE = re.compile(r"^[A-Za-z][\w' -]*?(?=\bmakes\s+)")
MULTIATTACK_MANY_RE = re.compile(
    r"^makes (two|three|four|five|\d+)\s+([A-Z][\w' -]*?)\s+attacks\.?$"
)
MULTIATTACK_ONE_RE = re.compile(
    r"^makes one ([A-Z][\w' -]*?) attack and one ([A-Z][\w' -]*?) attack\.?$"
)
_MULTIATTACK_WORDS: dict[str, int] = {
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
}
PARAGRAPH_NAME_RE = re.compile(r"^_\*\*(.+?)\.\*\*_\s*(.*)$", re.DOTALL)
CONDITION_KEYS_LOWER = frozenset(key.casefold() for key in CONDITION_KEYS)

ALIASES_RU: dict[str, tuple[str, ...]] = {
    "Aboleth": ("аболет",),
    "Allosaurus": ("аллозавр",),
    "Animated Armor": ("анимированный доспех", "живой доспех"),
    "Animated Flying Sword": ("анимированный меч", "летающий меч"),
    "Animated Rug of Smothering": ("ковёр-душитель", "ковер-душитель"),
    "Ankheg": ("анкег", "анкхег"),
    "Ankylosaurus": ("анкилозавр",),
    "Archmage": ("архимаг",),
    "Assassin": ("убийца", "ассасин"),
    "Axe Beak": ("топороклюв",),
    "Azer Sentinel": ("азер",),
    "Baboon": ("бабуин",),
    "Badger": ("барсук",),
    "Bandit": ("бандит", "разбойник"),
    "Bandit Captain": ("главарь бандитов", "атаман разбойников"),
    "Basilisk": ("базилиск",),
    "Bat": ("летучая мышь",),
    "Berserker": ("берсерк", "варвар-берсерк"),
    "Black Bear": ("чёрный медведь", "черный медведь"),
    "Black Pudding": ("чёрная слизь", "черная слизь"),
    "Blink Dog": ("мигающая собака",),
    "Blood Hawk": ("кровавый ястреб",),
    "Boar": ("кабан", "вепрь"),
    "Brown Bear": ("бурый медведь", "медведь"),
    "Bugbear Stalker": ("багбир-ловчий", "багбир"),
    "Bugbear Warrior": ("багбир-воин", "багбир", "багбар"),
    "Camel": ("верблюд",),
    "Cat": ("кошка", "кот"),
    "Centaur Trooper": ("кентавр",),
    "Chimera": ("химера",),
    "Cockatrice": ("кокатрис",),
    "Commoner": ("простолюдин", "крестьянин", "горожанин"),
    "Constrictor Snake": ("удав",),
    "Couatl": ("коатль", "коатл"),
    "Crab": ("краб",),
    "Crocodile": ("крокодил",),
    "Cultist": ("культист",),
    "Cultist Fanatic": ("фанатик культа",),
    "Darkmantle": ("тёмный плащ", "темный плащ"),
    "Death Dog": ("собака смерти",),
    "Deer": ("олень",),
    "Deva": ("дева",),
    "Dire Wolf": ("лютоволк", "ужасный волк"),
    "Djinni": ("джинн", "джинни"),
    "Doppelganger": ("доппельгангер", "двойник"),
    "Draft Horse": ("ломовая лошадь", "лошадь"),
    "Dragon Turtle": ("драконья черепаха",),
    "Dretch": ("дретч",),
    "Drider": ("драйдер",),
    "Dryad": ("дриада",),
    "Dust Mephit": ("пылевой мефит",),
    "Eagle": ("орёл", "орел"),
    "Efreeti": ("эфрит",),
    "Elephant": ("слон",),
    "Elk": ("лось", "олень"),
    "Erinyes": ("эриния",),
    "Ettercap": ("эттеркап",),
    "Ettin": ("эттин", "двухголовый великан"),
    "Fire Giant": ("огненный великан",),
    "Frost Giant": ("ледяной великан", "морозный великан"),
    "Cloud Giant": ("облачный великан",),
    "Hill Giant": ("холмовой великан",),
    "Stone Giant": ("каменный великан",),
    "Storm Giant": ("штормовой великан", "грозовой великан"),
    "Gargoyle": ("гаргулья",),
    "Gelatinous Cube": ("желатиновый куб",),
    "Ghast": ("гаст", "вурдалак"),
    "Ghost": ("призрак",),
    "Ghoul": ("гуль",),
    "Giant Ape": ("гигантская обезьяна", "кинг-конг"),
    "Giant Badger": ("гигантский барсук",),
    "Giant Bat": ("гигантская летучая мышь", "большая летучая мышь"),
    "Giant Boar": ("гигантский кабан",),
    "Giant Centipede": ("гигантская сороконожка",),
    "Giant Constrictor Snake": ("гигантский удав",),
    "Giant Crab": ("гигантский краб",),
    "Giant Crocodile": ("гигантский крокодил",),
    "Giant Eagle": ("гигантский орёл", "большой орёл"),
    "Giant Elk": ("гигантский лось",),
    "Giant Fire Beetle": ("огненный жук",),
    "Giant Frog": ("гигантская жаба", "большая жаба"),
    "Giant Goat": ("гигантская коза",),
    "Giant Hyena": ("гигантская гиена",),
    "Giant Lizard": ("гигантская ящерица",),
    "Giant Octopus": ("гигантский осьминог",),
    "Giant Owl": ("гигантская сова",),
    "Giant Rat": ("гигантская крыса", "большая крыса"),
    "Giant Scorpion": ("гигантский скорпион",),
    "Giant Seahorse": ("гигантский морской конёк",),
    "Giant Shark": ("гигантская акула", "большая акула"),
    "Giant Spider": ("гигантский паук", "большой паук"),
    "Giant Toad": ("гигантская жаба",),
    "Giant Venomous Snake": ("гигантская ядовитая змея",),
    "Giant Vulture": ("гигантский стервятник",),
    "Giant Wasp": ("гигантская оса",),
    "Giant Weasel": ("гигантская ласка",),
    "Giant Wolf Spider": ("гигантский волчий паук",),
    "Gibbering Mouther": ("бормочущая пасть",),
    "Glabrezu": ("глабрезу",),
    "Gladiator": ("гладиатор",),
    "Gnoll Warrior": ("гнолл", "гнолл-воин"),
    "Goblin Boss": ("гоблин-вожак", "вожак гоблинов"),
    "Goblin Minion": ("гоблин-прислужник",),
    "Goblin Warrior": ("гоблин", "гоблин-воин"),
    "Gold Golem": (),
    "Gorgon": ("горгона",),
    "Gray Ooze": ("серая слизь",),
    "Green Hag": ("зелёная карга", "болотная карга"),
    "Grick": ("грик",),
    "Griffon": ("грифон",),
    "Grimlock": ("гримлок",),
    "Guard": ("стражник", "охранник", "часовой"),
    "Guard Captain": ("капитан стражи",),
    "Guardian Naga": ("нага-хранитель", "нага"),
    "Half-Dragon": ("полудракон",),
    "Harpy": ("гарпия",),
    "Hawk": ("ястреб",),
    "Hell Hound": ("адский пёс", "адская гончая"),
    "Hezrou": ("хезроу",),
    "Hippogriff": ("гиппогриф",),
    "Hobgoblin Captain": ("хобгоблин-капитан",),
    "Hobgoblin Warrior": ("хобгоблин", "хобгоблин-воин"),
    "Homunculus": ("гомункул",),
    "Hunter Shark": ("акула-охотница", "акула"),
    "Hydra": ("гидра",),
    "Hyena": ("гиена",),
    "Ice Mephit": ("ледяной мефит",),
    "Imp": ("имп",),
    "Incubus": ("инкуб",),
    "Invisible Stalker": ("невидимый охотник",),
    "Jackal": ("шакал",),
    "Killer Whale": ("косатка",),
    "Knight": ("рыцарь",),
    "Kobold Warrior": ("кобольд", "кобольд-воин"),
    "Kraken": ("кракен",),
    "Lamia": ("ламия",),
    "Lemure": ("лему́р", "лемур"),
    "Lich": ("лич",),
    "Lion": ("лев",),
    "Lizard": ("ящерица",),
    "Magma Mephit": ("магмовый мефит",),
    "Magmin": ("магмин",),
    "Mammoth": ("мамонт",),
    "Manticore": ("мантикора",),
    "Marilith": ("марилит",),
    "Mastiff": ("мастиф", "собака"),
    "Medusa": ("медуза",),
    "Merfolk Skirmisher": ("мерфолк",),
    "Merrow": ("мерроу",),
    "Mimic": ("мимик",),
    "Minotaur of Baphomet": ("минотавр",),
    "Minotaur Skeleton": ("скелет минотавра",),
    "Mule": ("мул", "осёл"),
    "Mummy": ("мумия",),
    "Mummy Lord": ("владыка мумий",),
    "Nalfeshnee": ("налфешни",),
    "Night Hag": ("ночная карга",),
    "Nightmare": ("кошмар", "кошмарная кобыла"),
    "Noble": ("дворянин", "знать"),
    "Ochre Jelly": ("охра-слизь", "жёлтая слизь"),
    "Octopus": ("осьминог",),
    "Ogre": ("огр",),
    "Ogre Zombie": ("огр-зомби", "зомби-огр"),
    "Oni": ("они",),
    "Otyugh": ("отьюг",),
    "Owl": ("сова",),
    "Owlbear": ("совомедведь", "сова-медведь"),
    "Panther": ("пантера", "пума"),
    "Pegasus": ("пегас",),
    "Phase Spider": ("фазовый паук",),
    "Piranha": ("пиранья", "квиппер"),
    "Pirate": ("пират",),
    "Pirate Captain": ("капитан пиратов",),
    "Polar Bear": ("полярный медведь", "белый медведь"),
    "Pony": ("пони",),
    "Priest": ("жрец", "священник"),
    "Priest Acolyte": ("аколит",),
    "Pseudodragon": ("псевдодракон",),
    "Pteranodon": ("птеранодон",),
    "Purple Worm": ("фиолетовый червь", "пурпурный червь"),
    "Quasit": ("куазит",),
    "Rakshasa": ("ракшаса",),
    "Rat": ("крыса",),
    "Raven": ("ворон",),
    "Reef Shark": ("рифовая акула",),
    "Remorhaz": ("реморхаз",),
    "Rhinoceros": ("носорог",),
    "Riding Horse": ("верховая лошадь", "лошадь"),
    "Roc": ("рок", "рух"),
    "Roper": ("ропер",),
    "Rust Monster": ("ржавляк", "ржавый монстр"),
    "Saber-Toothed Tiger": ("саблезубый тигр", "саблезуб"),
    "Sahuagin Warrior": ("сахуагин",),
    "Salamander": ("саламандра",),
    "Satyr": ("сатир",),
    "Scorpion": ("скорпион",),
    "Scout": ("разведчик", "скаут"),
    "Sea Hag": ("морская карга",),
    "Seahorse": ("морской конёк",),
    "Shadow": ("тень",),
    "Shambling Mound": ("шатающаяся груда", "ходячий куст"),
    "Shield Guardian": ("щитовой страж",),
    "Shrieker Fungus": ("визжащий гриб",),
    "Skeleton": ("скелет",),
    "Solar": ("соляр",),
    "Specter": ("спектр", "призрак"),
    "Sphinx of Lore": ("сфинкс знания", "сфинкс"),
    "Sphinx of Valor": ("сфинкс доблести", "сфинкс"),
    "Sphinx of Wonder": ("сфинкс чуда", "сфинкс"),
    "Spider": ("паук",),
    "Spirit Naga": ("дух-нага",),
    "Sprite": ("спрайт", "фея"),
    "Spy": ("шпион",),
    "Steam Mephit": ("паровой мефит",),
    "Stirge": ("стирг", "кровосос"),
    "Succubus": ("суккуб",),
    "Swarm of Bats": ("стая летучих мышей",),
    "Swarm of Crawling Claws": ("стая ползающих кистей",),
    "Swarm of Insects": ("стая насекомых", "рой насекомых"),
    "Swarm of Piranhas": ("стая пираний",),
    "Swarm of Rats": ("стая крыс",),
    "Swarm of Ravens": ("стая воронов",),
    "Swarm of Venomous Snakes": ("стая ядовитых змей",),
    "Tarrasque": ("тарраск",),
    "Tiger": ("тигр",),
    "Tough": ("громила",),
    "Tough Boss": ("главарь громил",),
    "Treant": ("треант", "энт"),
    "Triceratops": ("трице́ратопс", "трицератопс"),
    "Troll": ("тролль",),
    "Troll Limb": ("конечность тролля",),
    "Tyrannosaurus Rex": ("тираннозавр", "тираннозавр рекс"),
    "Unicorn": ("единорог",),
    "Vampire": ("вампир",),
    "Vampire Familiar": ("фамильяр вампира",),
    "Vampire Spawn": ("отпрыск вампира",),
    "Violet Fungus": ("фиолетовый гриб",),
    "Vrock": ("врок",),
    "Vulture": ("стервятник", "гриф"),
    "Warhorse": ("боевой конь", "боевая лошадь"),
    "Warhorse Skeleton": ("скелет боевого коня",),
    "Warrior Infantry": ("пехотинец", "воин"),
    "Warrior Veteran": ("ветеран",),
    "Water Elemental": ("элементаль воды", "водяной элементаль"),
    "Air Elemental": ("элементаль воздуха", "воздушный элементаль"),
    "Earth Elemental": ("элементаль земли", "земляной элементаль"),
    "Fire Elemental": ("элементаль огня", "огненный элементаль"),
    "Weasel": ("ласка",),
    "Werebear": ("оборотень-медведь",),
    "Wereboar": ("оборотень-кабан",),
    "Wererat": ("оборотень-крыса",),
    "Weretiger": ("оборотень-тигр",),
    "Werewolf": ("оборотень-волк", "вервольф"),
    "Wight": ("вихт",),
    "Will-o'-Wisp": ("блуждающий огонёк", "блуждающий огонек"),
    "Winter Wolf": ("зимний волк", "белый волк"),
    "Wolf": ("волк",),
    "Worg": ("ворг",),
    "Wraith": ("врайт",),
    "Wyvern": ("виверна",),
    "Xorn": ("ксорн", "зорн"),
    "Young Black Dragon": ("молодой чёрный дракон", "черный дракон"),
    "Young White Dragon": ("молодой белый дракон", "белый дракон"),
    "Young Red Dragon": ("молодой красный дракон", "красный дракон"),
    "Young Green Dragon": ("молодой зелёный дракон", "зеленый дракон"),
    "Young Blue Dragon": ("молодой синий дракон", "синий дракон"),
    "Zombie": ("зомби",),
}

DRAGON_AGES_RU: tuple[tuple[str, str], ...] = (
    ("Wyrmling", "дракончик"),
    ("Young", "молодой"),
    ("Adult", "взрослый"),
    ("Ancient", "древний"),
)
DRAGON_COLORS_RU: dict[str, str] = {
    "Black": "чёрный",
    "Blue": "синий",
    "Brass": "латунный",
    "Bronze": "бронзовый",
    "Copper": "медный",
    "Gold": "золотой",
    "Green": "зелёный",
    "Red": "красный",
    "Silver": "серебряный",
    "White": "белый",
}

for _color, _color_ru in DRAGON_COLORS_RU.items():
    for _age, _age_ru in DRAGON_AGES_RU:
        _key = f"{_age} {_color} Dragon" if _age != "Wyrmling" else f"{_color} Dragon Wyrmling"
        _prefix = "" if _age == "Wyrmling" else _age_ru + " "
        ALIASES_RU[_key] = (f"{_prefix}{_color_ru} дракон",)
        if _age == "Wyrmling":
            ALIASES_RU[_key] = (f"{_color_ru} дракончик",)
del _color, _color_ru, _age, _age_ru, _key, _prefix


@dataclass(frozen=True)
class MonsterRow:
    key: str
    name: str
    name_ru: str | None = None
    properties: dict[str, Any] = field(default_factory=dict)
    license: str = CATALOG_LICENSE

    @property
    def chunk_key(self) -> str:
        return hashlib.sha256(f"monster|{self.key}".encode()).hexdigest()

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "name": self.name,
            "name_ru": self.name_ru,
            "properties": self.properties,
            "chunk_key": self.chunk_key,
            "license": self.license,
        }


def _clean(text: str) -> str:
    return re.sub(r"[*_]+", "", text).strip()


def _statblock_blocks(markdown: str) -> list[tuple[str, str]]:
    start = markdown.find("# Monsters A-Z")
    if start == -1:
        raise ValueError("Не найден раздел SRD: # Monsters A-Z")
    text = markdown[start:]
    result: list[tuple[str, str]] = []
    matches = list(re.finditer(r"^### (.+?)\s*$", text, re.MULTILINE))
    for index, match in enumerate(matches):
        block_end = (
            matches[index + 1].start() if index + 1 < len(matches) else len(text)
        )
        result.append((match.group(1).strip(), text[match.end() : block_end]))
    if not result:
        raise ValueError("Раздел монстров SRD не дал ни одного статблока")
    return result


def _ability_table(block: str) -> dict[str, Any]:
    lines = block.splitlines()
    header_index = next(
        (
            index
            for index, line in enumerate(lines)
            if "Str." in line and line.startswith("|")
        ),
        None,
    )
    if header_index is None:
        raise ValueError("В статблоке не найдена таблица характеристик")
    rows: dict[str, dict[str, int]] = {}
    for line in lines[header_index + 1 :]:
        cells = _split_row(line)
        if not cells:
            break
        row_name = _strip_emphasis(cells[0]).casefold()
        if row_name not in ("score", "modifier", "saving throw"):
            continue
        key = "saving_throws" if row_name == "saving throw" else row_name
        rows[key] = {
            ABILITY_NAMES[ability]: int(cell)
            for ability, cell in zip(ABILITY_COLUMNS, cells[1:], strict=False)
            if ability in ABILITY_NAMES and re.fullmatch(r"[+-]?\d+", cell)
        }
    if "score" not in rows or "modifier" not in rows or "saving_throws" not in rows:
        raise ValueError("Таблица характеристик монстра неполная")
    return rows


def _speed(value: str) -> dict[str, int]:
    speed: dict[str, int] = {}
    for item in SPEED_SPLIT_RE.split(value):
        match = SPEED_ITEM_RE.search(item)
        if match is None:
            continue
        kind = (match.group("kind") or "walk").casefold()
        speed[kind] = int(match.group("value"))
    if not speed:
        raise ValueError(f"Не разобрана скорость монстра: {value}")
    return speed


def _skills(value: str) -> dict[str, int]:
    skills: dict[str, int] = {}
    for match in SKILL_ITEM_RE.finditer(value):
        skills[match.group(1).strip()] = int(match.group(2))
    return skills


def _senses(value: str) -> dict[str, Any]:
    senses: dict[str, Any] = {}
    for match in SENSE_ITEM_RE.finditer(value):
        senses[match.group(1).casefold()] = int(match.group(2))
    perception = PASSIVE_PERCEPTION_RE.search(value)
    if perception is not None:
        senses["passive_perception"] = int(perception.group(1))
    if "passive_perception" not in senses:
        raise ValueError(f"Не найдена пассивная Внимательность: {value}")
    return senses


def _immunities(value: str) -> tuple[list[str], list[str]]:
    if ";" in value:
        damage_part, condition_part = value.split(";", 1)
        damage = [item.strip() for item in damage_part.split(",") if item.strip()]
        conditions = [
            item.strip() for item in condition_part.split(",") if item.strip()
        ]
        return damage, conditions
    damage: list[str] = []
    conditions = []
    for item in value.split(","):
        token = item.strip()
        if not token:
            continue
        if token.casefold() in CONDITION_KEYS_LOWER:
            conditions.append(token)
        else:
            damage.append(token)
    return damage, conditions


def _challenge(value: str) -> dict[str, Any]:
    match = CR_RE.match(value)
    if match is None:
        raise ValueError(f"Не разобран CR монстра: {value}")
    return {
        "rating": match.group("rating"),
        "xp": int((match.group("xp_word") or match.group("xp_suffix")).replace(",", "")),
        "proficiency_bonus": int(match.group("pb")),
    }


def _sections(block: str) -> dict[str, list[str]]:
    lines = block.splitlines()
    sections: dict[str, list[str]] = {}
    current: str | None = None
    for line in lines:
        match = re.match(r"^#### (.+?)\s*$", line)
        if match is not None and match.group(1) in SECTION_NAMES:
            current = match.group(1)
            sections.setdefault(current, [])
            continue
        if current is not None:
            sections[current].append(line)
    return sections


def _paragraphs(lines: list[str]) -> list[tuple[str, str]]:
    text = "\n".join(lines)
    result: list[tuple[str, str]] = []
    for chunk in re.split(r"\n\s*\n", text):
        cleaned = chunk.strip()
        if not cleaned:
            continue
        match = PARAGRAPH_NAME_RE.match(cleaned)
        if match is None:
            continue
        result.append((match.group(1).strip(), match.group(2).strip()))
    return result


def _damage_entries(text: str) -> list[dict[str, Any]]:
    """Базовый урон из первой фразы «Hit:».

    Условные и альтернативные ветки («, or ... if ...», «plus ... if ...»,
    следующие предложения «If ... extra ...») не структурируются;
    безусловный «plus ... damage» и плоский урон «Hit: 1 Slashing damage»
    включаются."""
    hit_at = text.find("Hit:")
    clause = text[hit_at + 4 :] if hit_at != -1 else text
    end = _DAMAGE_SENTENCE_END_RE.search(clause)
    if end is not None:
        clause = clause[: end.start()]
    tokens = _DAMAGE_SEGMENT_SPLIT_RE.split(clause)
    entries: list[dict[str, Any]] = []
    connector = ""
    for index, token in enumerate(tokens):
        if index % 2 == 1:
            connector = token
            continue
        segment = token
        is_or_branch = connector.strip().casefold().startswith("or")
        connector = ""
        if is_or_branch or _CONDITIONAL_DAMAGE_RE.search(segment):
            continue
        found: list[dict[str, Any]] = [
            {"dice": re.sub(r"\s+", "", match.group(2)), "type": match.group(3)}
            for match in DAMAGE_DICE_RE.finditer(segment)
        ]
        if not found:
            found = [
                {"dice": match.group(1), "type": match.group(2)}
                for match in FLAT_DAMAGE_RE.finditer(segment)
            ]
        entries.extend(found)
    return entries


def _unconditional_condition_on_hit(
    text: str,
) -> str | None:
    """Состояние при попадании только из безусловного предложения.

    Предложения с «if/when/unless/while» или «or smaller» (порог размера,
    движение, преимущество) не структурируются."""
    for sentence in _SENTENCE_SPLIT_RE.split(text):
        match = CONDITION_RE.search(sentence)
        if match is None:
            continue
        if _CONDITIONAL_SENTENCE_RE.search(sentence) or (
            _SAVE_RIDER_SENTENCE_RE.search(sentence)
        ):
            continue
        return match.group(1)
    return None


def _clean_action_name(name: str) -> tuple[str, dict[str, Any]]:
    """Отделяет от имени действия «(Recharge 5-6)» и «(N/Day)»."""
    extras: dict[str, Any] = {}
    uses = USES_PER_DAY_RE.search(name)
    if uses is not None:
        extras["uses_per_day"] = int(uses.group(1))
        name = USES_PER_DAY_RE.sub("", name).strip()
    recharge = RECHARGE_RE.search(name)
    if recharge is not None:
        low = int(recharge.group(1))
        high = int(recharge.group(2) or low)
        extras["recharge"] = [low, high]
        name = RECHARGE_RE.sub("", name).strip()
    return name, extras


def _multiattack_structure(name: str, cleaned: str) -> dict[str, Any] | None:
    """Структурирует только простые формулировки Multiattack.

    Разбирается «makes N <Attack> attacks» и «makes one <A> attack and
    one <B> attack» — одним предложением, без замен и Spellcasting.
    """
    del name
    sentences = MULTIATTACK_SENTENCE_SPLIT_RE.split(cleaned.strip())
    if len(sentences) != 1:
        return None
    sentence = sentences[0].strip()
    prefix = _MULTIATTACK_PREFIX_RE.match(sentence)
    if prefix is None:
        return None
    remainder = sentence[prefix.end() :]
    many = MULTIATTACK_MANY_RE.fullmatch(remainder)
    if many is not None:
        token = many.group(1)
        count = int(token) if token.isdigit() else _MULTIATTACK_WORDS[token]
        return {
            "kind": "multiattack",
            "attacks": [{"name": many.group(2).strip(), "count": count}],
        }
    one = MULTIATTACK_ONE_RE.fullmatch(remainder)
    if one is not None:
        return {
            "kind": "multiattack",
            "attacks": [
                {"name": one.group(1).strip(), "count": 1},
                {"name": one.group(2).strip(), "count": 1},
            ],
        }
    return None


def _save_failure_conditions(name: str, cleaned: str) -> list[str]:
    """Простые состояния провала спасброска («цель получает состояние X»).

    Доминирование, повторные спасброски и условные пороги хитов
    не структурируются."""
    if SAVE_COMPLEX_NAMES_RE.search(name) or SAVE_COMPLEX_RE.search(cleaned):
        return []
    failure_at = cleaned.find("Failure:")
    if failure_at == -1:
        return []
    success_at = cleaned.find("Success:", failure_at)
    clause = cleaned[failure_at : success_at if success_at != -1 else None]
    conditions: list[str] = []
    for match in CONDITION_RE.finditer(clause):
        condition = match.group(1)
        if condition not in CONDITION_KEYS:
            continue
        if condition not in conditions:
            conditions.append(condition)
    return conditions


def _action(name: str, text: str) -> dict[str, Any]:
    cleaned = _clean(text)
    name, extras = _clean_action_name(name)
    entry: dict[str, Any] = {"name": name, "text": cleaned}
    entry.update(extras)
    melee_match = MELEE_ATTACK_RE.search(cleaned)
    ranged_match = (
        None if melee_match is not None else RANGED_ATTACK_RE.search(cleaned)
    )
    if melee_match is not None:
        entry["attack_bonus"] = int(melee_match.group(1))
        entry["reach"] = int(melee_match.group(2))
        if " or Ranged" in cleaned:
            entry["kind"] = "melee_or_ranged"
            if melee_match.group(3):
                entry["range"] = [
                    int(melee_match.group(3)),
                    int(melee_match.group(4) or melee_match.group(3)),
                ]
        else:
            entry["kind"] = "melee"
    elif ranged_match is not None:
        entry["kind"] = "ranged"
        entry["attack_bonus"] = int(ranged_match.group(1))
        entry["range"] = [
            int(ranged_match.group(2)),
            int(ranged_match.group(3) or ranged_match.group(2)),
        ]
    else:
        save_match = SAVE_ACTION_RE.search(cleaned)
        if save_match is not None:
            entry["kind"] = "save"
            entry["ability"] = save_match.group(1)
            entry["dc"] = int(save_match.group(2))
            failure = SAVE_FAILURE_RE.search(cleaned)
            if failure is not None:
                entry["damage"] = [
                    {
                        "dice": re.sub(r"\s+", "", failure.group(2)),
                        "type": failure.group(3),
                    }
                ]
            if SAVE_HALF_RE.search(cleaned):
                entry["save_effect"] = "half"
            conditions = _save_failure_conditions(name, cleaned)
            if conditions:
                entry["conditions_on_fail"] = conditions
            return entry
        if name.casefold() == "multiattack":
            structure = _multiattack_structure(name, cleaned)
            if structure is not None:
                entry.update(structure)
        return entry
    damage = _damage_entries(cleaned)
    if damage:
        entry["damage"] = damage
    condition = _unconditional_condition_on_hit(cleaned)
    if condition is not None:
        entry["condition_on_hit"] = condition
    return entry


def _finalize_multiattacks(actions: list[dict[str, Any]]) -> None:
    """Структурированный Multiattack валиден, только если все имена его
    атак существуют среди атак того же статблока (fail-closed)."""
    attack_names = {
        str(action.get("name")).casefold()
        for action in actions
        if isinstance(action, dict)
        and action.get("kind") in ("melee", "ranged", "melee_or_ranged")
    }
    for action in actions:
        if not isinstance(action, dict) or action.get("kind") != "multiattack":
            continue
        entries = action.get("attacks") or []
        valid = bool(entries) and all(
            isinstance(item, dict)
            and str(item.get("name", "")).casefold() in attack_names
            for item in entries
        )
        if valid:
            continue
        action.pop("kind", None)
        action.pop("attacks", None)


def parse_monster(name: str, block: str) -> MonsterRow:
    lines = block.splitlines()
    type_line = next(
        (line for line in lines if line.strip() and not line.startswith("|")),
        None,
    )
    if type_line is None:
        raise ValueError(f"Монстр {name}: не найдена строка типа")
    type_match = TYPE_LINE_RE.match(_clean(type_line))
    if type_match is None:
        raise ValueError(f"Монстр {name}: не разобрана строка типа {type_line}")
    properties: dict[str, Any] = {
        "size": type_match.group("size"),
        "type": type_match.group("type"),
        "alignment": type_match.group("alignment"),
    }

    bullets: dict[str, str] = {}
    for line in lines:
        match = BULLET_RE.match(line)
        if match is not None:
            bullets[match.group(1)] = match.group(2).strip()
    for required in ("AC", "HP", "Speed", "Senses", "CR"):
        if required not in bullets:
            raise ValueError(f"Монстр {name}: нет обязательной строки {required}")

    properties["ac"] = int(bullets["AC"])
    hp = HP_RE.match(bullets["HP"])
    if hp is None:
        raise ValueError(f"Монстр {name}: не разобраны хиты {bullets['HP']}")
    properties["hp"] = {
        "average": int(hp.group(1)),
        "dice": re.sub(r"\s+", "", hp.group(2)),
    }
    properties["speed"] = _speed(bullets["Speed"])
    abilities = _ability_table(block)
    properties["abilities"] = abilities["score"]
    properties["modifiers"] = abilities["modifier"]
    properties["saving_throws"] = abilities["saving_throws"]
    initiative = INITIATIVE_RE.match(bullets.get("Initiative", ""))
    if initiative is not None:
        properties["initiative"] = int(initiative.group(1))
    else:
        properties["initiative"] = properties["modifiers"]["dexterity"]
    if "Skills" in bullets:
        properties["skills"] = _skills(bullets["Skills"])
    if "Gear" in bullets:
        properties["gear"] = bullets["Gear"]
    if "Resistances" in bullets:
        properties["damage_resistances"] = [
            item.strip() for item in bullets["Resistances"].split(",") if item.strip()
        ]
    if "Vulnerabilities" in bullets:
        properties["damage_vulnerabilities"] = [
            item.strip()
            for item in bullets["Vulnerabilities"].split(",")
            if item.strip()
        ]
    if "Immunities" in bullets:
        damage, conditions = _immunities(bullets["Immunities"])
        properties["damage_immunities"] = damage
        properties["condition_immunities"] = conditions
    properties["senses"] = _senses(bullets["Senses"])
    properties["languages"] = bullets.get("Languages")
    properties["challenge"] = _challenge(bullets["CR"])
    properties["aliases_ru"] = list(ALIASES_RU.get(name, ()))

    sections = _sections(block)
    trait_paragraphs = _paragraphs(sections.get("Traits", []))
    action_section_paragraphs = _paragraphs(sections.get("Actions", []))
    if not action_section_paragraphs and trait_paragraphs:
        for index, (trait_name, trait_text) in enumerate(trait_paragraphs):
            cleaned_trait = _clean(trait_text)
            if (
                "Attack Roll:" in cleaned_trait
                or trait_name.casefold() == "multiattack"
            ):
                action_section_paragraphs = trait_paragraphs[index:]
                trait_paragraphs = trait_paragraphs[:index]
                break
    properties["traits"] = [
        {"name": trait_name, "text": _clean(trait_text)}
        for trait_name, trait_text in trait_paragraphs
    ]

    for section, key in (
        ("Actions", "actions"),
        ("Bonus Actions", "bonus_actions"),
        ("Reactions", "reactions"),
    ):
        paragraphs = (
            action_section_paragraphs
            if section == "Actions"
            else _paragraphs(sections.get(section, []))
        )
        actions = [
            _action(action_name, action_text)
            for action_name, action_text in paragraphs
        ]
        if actions:
            _finalize_multiattacks(actions)
            properties[key] = actions

    legendary_lines = sections.get("Legendary Actions", [])
    if legendary_lines:
        legend_text = "\n".join(legendary_lines).strip()
        intro = re.match(r"^_([^_]+)_\s*$", legend_text.split("\n", 1)[0])
        if intro is not None:
            properties["legendary_intro"] = _clean(intro.group(1))
        legendary = [
            _action(action_name, action_text)
            for action_name, action_text in _paragraphs(legendary_lines)
        ]
        if legendary:
            _finalize_multiattacks(legendary)
            properties["legendary_actions"] = legendary

    properties["attribution"] = SRD_ATTRIBUTION
    return MonsterRow(
        key=name,
        name=name,
        properties=properties,
        license=CATALOG_LICENSE,
    )


def parse_monsters(
    markdown: str,
    *,
    license: str = CATALOG_LICENSE,
    validate_complete: bool = True,
) -> list[MonsterRow]:
    result: list[MonsterRow] = []
    for name, block in _statblock_blocks(markdown):
        row = parse_monster(name, block)
        if row.license != license:
            row = MonsterRow(
                key=row.key,
                name=row.name,
                properties=row.properties,
                license=license,
            )
        result.append(row)
    if validate_complete and len(result) != EXPECTED_MONSTERS:
        raise ValueError(
            f"Статблоков монстров: {len(result)}, ожидалось {EXPECTED_MONSTERS}"
        )
    keys = [row.chunk_key for row in result]
    if len(keys) != len(set(keys)):
        raise ValueError("В монстрах обнаружены повторяющиеся chunk_key")
    return sorted(result, key=lambda row: row.key.casefold())


def write_monsters(rows: Iterable[MonsterRow], output_dir: Path) -> Path:
    output_dir.mkdir(parents=True, exist_ok=True)
    path = output_dir / MONSTERS_FILENAME
    path.write_text(_dump_rows(rows), encoding="utf-8", newline="\n")
    return path


def read_monsters(path: Path) -> list[MonsterRow]:
    rows: list[MonsterRow] = []
    for line_number, line in enumerate(
        path.read_text(encoding="utf-8").splitlines(), start=1
    ):
        if not line.strip():
            continue
        try:
            data = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(
                f"Некорректный JSON в {path.name}, строка {line_number}"
            ) from exc
        key = str(data.get("key", "")).strip()
        if not key:
            raise ValueError(f"Пустой ключ в {path.name}, строка {line_number}")
        properties = data.get("properties") or {}
        if not isinstance(properties, dict):
            raise TypeError(
                f"properties должен быть объектом в {path.name}, "
                f"строка {line_number}"
            )
        row = MonsterRow(
            key=key,
            name=str(data.get("name", key)).strip() or key,
            name_ru=data.get("name_ru"),
            properties=dict(properties),
            license=str(data.get("license", CATALOG_LICENSE)),
        )
        stored_key = data.get("chunk_key")
        if stored_key is not None and stored_key != row.chunk_key:
            raise ValueError(
                f"chunk_key не совпадает с данными в {path.name}, "
                f"строка {line_number}"
            )
        rows.append(row)
    return rows


def validate_monsters_rows(rows: Iterable[MonsterRow]) -> None:
    items = list(rows)
    if len(items) != EXPECTED_MONSTERS:
        raise ValueError(
            f"Статблоков монстров: {len(items)}, ожидалось {EXPECTED_MONSTERS}"
        )
    for row in items:
        if row.license != CATALOG_LICENSE:
            raise ValueError(f"Неверная лицензия монстра {row.key}")
        if not row.properties.get("attribution"):
            raise ValueError(f"Нет атрибуции у монстра {row.key}")
        if not isinstance(row.properties.get("ac"), int):
            raise TypeError(f"Монстр {row.key}: некорректный AC")
        if not isinstance(row.properties.get("initiative"), int):
            raise TypeError(f"Монстр {row.key}: некорректная инициатива")


def load_monsters_file(path: Path) -> list[MonsterRow]:
    if path.is_dir():
        path = path / MONSTERS_FILENAME
    if not path.exists():
        raise ValueError(f"Не найден файл монстров: {path}")
    rows = read_monsters(path)
    validate_monsters_rows(rows)
    return rows


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Разбирает статблоки SRD 5.2.1 в детерминированный JSONL."
    )
    parser.add_argument(
        "--source",
        type=Path,
        default=DEFAULT_CORPUS,
        help="Путь к srd-5.2.1.md",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=MONSTERS_DIR,
        help="Каталог для monsters.jsonl",
    )
    parser.add_argument(
        "--license",
        default=CATALOG_LICENSE,
        help="Лицензия каталога монстров",
    )
    return parser


def _main() -> None:
    args = _build_parser().parse_args()
    if not args.source.exists():
        raise SystemExit(f"Файл не найден: {args.source}")
    rows = parse_monsters(
        args.source.read_text(encoding="utf-8"),
        license=args.license,
    )
    path = write_monsters(rows, args.out)
    print(f"Статблоков монстров: {len(rows)}")
    print(f"Файл: {path}")


if __name__ == "__main__":
    _main()
