import { useEffect, useId, useRef, useState, type FormEvent } from "react";

import { api, ApiError } from "./api";
import type {
  AbilityKey,
  AbilityScoreMethod,
  AsiAllocation,
  BackgroundBonusMode,
  CharacterCreatePayload,
  CharacterOptions,
  CharacterSummary,
  FeatOption,
  SpeciesOption,
} from "./types";

const ABILITIES: AbilityKey[] = [
  "strength",
  "dexterity",
  "constitution",
  "intelligence",
  "wisdom",
  "charisma",
];

const ASI_FEAT_KEY = "Ability Score Improvement";

const FEAT_MECHANICS_LABELS: Record<FeatOption["mechanics_status"], string> = {
  supported: "механика поддержана",
  partial: "механика поддержана частично",
  deferred: "механика отложена",
};

const FALLBACK_STANDARD_ARRAY = [15, 14, 13, 12, 10, 8];

type Stats = Record<AbilityKey, number>;

const DEFAULT_STATS: Stats = {
  strength: 8,
  dexterity: 8,
  constitution: 8,
  intelligence: 8,
  wisdom: 8,
  charisma: 8,
};

export interface BackgroundBonusSelection {
  mode: BackgroundBonusMode;
  plus_two: AbilityKey | null;
  plus_one: AbilityKey | null;
}

export interface CharacterDraft {
  name: string;
  level: number;
  species: string;
  character_class: string;
  background: string;
  ability_score_method: AbilityScoreMethod | null;
  background_bonus: BackgroundBonusSelection;
  stats: Stats;
  notes: string;
  skills: string[];
  subspecies: string;
  subclass: string;
  feats: string[];
  asi_allocations: AsiAllocation[];
  languages: string[];
}

function abilityBonusesFromAllocations(
  allocations: AsiAllocation[],
): Partial<Record<AbilityKey, number>> {
  const bonuses: Partial<Record<AbilityKey, number>> = {};
  for (const ability of ABILITIES) {
    bonuses[ability] = 0;
  }
  for (const allocation of allocations) {
    if (allocation.mode === "single") {
      bonuses[allocation.ability] = (bonuses[allocation.ability] ?? 0) + 2;
    } else {
      for (const ability of allocation.abilities) {
        bonuses[ability] = (bonuses[ability] ?? 0) + 1;
      }
    }
  }
  return bonuses;
}

function cloneAllocations(allocations: AsiAllocation[]): AsiAllocation[] {
  return allocations.map((allocation) =>
    allocation.mode === "single"
      ? { mode: "single", ability: allocation.ability }
      : {
          mode: "split",
          abilities: [
            allocation.abilities[0],
            allocation.abilities[1],
          ] as [AbilityKey, AbilityKey],
        },
  );
}

function storedFeatBonuses(
  character: CharacterSummary,
): Partial<Record<AbilityKey, number>> {
  const stored = character.data.feat_ability_bonuses;
  if (stored && typeof stored === "object") {
    return stored;
  }
  return abilityBonusesFromAllocations(
    character.data.rule_options?.asi_allocations ?? [],
  );
}

function bonusSelectionFromCharacter(
  character: CharacterSummary,
): BackgroundBonusSelection {
  const allocation = character.data.background_ability_bonus ?? {};
  const positive = ABILITIES.filter((ability) => (allocation[ability] ?? 0) > 0);
  if (
    positive.length === 3 &&
    positive.every((ability) => allocation[ability] === 1)
  ) {
    return { mode: "one_one_one", plus_two: null, plus_one: null };
  }
  const plusTwo = positive.find((ability) => allocation[ability] === 2);
  const plusOne = positive.find((ability) => allocation[ability] === 1);
  if (plusTwo && plusOne) {
    return { mode: "two_one", plus_two: plusTwo, plus_one: plusOne };
  }
  return { mode: "two_one", plus_two: null, plus_one: null };
}

export function draftFromCharacter(character: CharacterSummary): CharacterDraft {
  const legacySkills = Array.isArray(character.data.skills)
    ? (character.data.skills as string[])
    : [];
  const bonus = character.data.background_ability_bonus ?? {};
  const featBonus = storedFeatBonuses(character);
  return {
    name: character.name,
    level: character.level,
    species: character.species,
    character_class: character.character_class,
    background: character.background,
    ability_score_method: character.data.ability_score_method ?? "manual",
    background_bonus: bonusSelectionFromCharacter(character),
    stats: {
      strength:
        character.strength -
        (bonus.strength ?? 0) -
        (featBonus.strength ?? 0),
      dexterity:
        character.dexterity -
        (bonus.dexterity ?? 0) -
        (featBonus.dexterity ?? 0),
      constitution:
        character.constitution -
        (bonus.constitution ?? 0) -
        (featBonus.constitution ?? 0),
      intelligence:
        character.intelligence -
        (bonus.intelligence ?? 0) -
        (featBonus.intelligence ?? 0),
      wisdom:
        character.wisdom -
        (bonus.wisdom ?? 0) -
        (featBonus.wisdom ?? 0),
      charisma:
        character.charisma -
        (bonus.charisma ?? 0) -
        (featBonus.charisma ?? 0),
    },
    notes: character.notes ?? "",
    skills: [...(character.data.skill_proficiencies ?? legacySkills)],
    subspecies: character.data.rule_options?.subspecies ?? "",
    subclass: character.data.rule_options?.subclass ?? "",
    feats: [...(character.data.rule_options?.feats ?? [])],
    asi_allocations: cloneAllocations(
      character.data.rule_options?.asi_allocations ?? [],
    ),
    languages: [...(character.data.rule_options?.languages ?? [])],
  };
}

export function emptyDraft(options: CharacterOptions): CharacterDraft {
  const background = options.backgrounds[0];
  return {
    name: "",
    level: options.level.min,
    species: options.species[0]?.name ?? "",
    character_class: options.classes[0]?.name ?? "",
    background: background?.name ?? "",
    ability_score_method: null,
    background_bonus: { mode: "two_one", plus_two: null, plus_one: null },
    stats: { ...DEFAULT_STATS },
    notes: "",
    skills: background ? [...background.skills] : [],
    subspecies: "",
    subclass: "",
    feats: [],
    asi_allocations: [],
    languages: [...options.language_rules.fixed],
  };
}

function standardArrayValues(options: CharacterOptions): number[] {
  const method = options.ability_generation.methods.find(
    (item) => item.key === "standard_array",
  );
  return [...(method?.values ?? FALLBACK_STANDARD_ARRAY)].sort(
    (left, right) => right - left,
  );
}

function picksFromStats(
  stats: Stats,
  values: number[],
): Partial<Record<AbilityKey, number>> {
  const remaining = [...values];
  const picks: Partial<Record<AbilityKey, number>> = {};
  for (const ability of ABILITIES) {
    const index = remaining.indexOf(stats[ability]);
    if (index !== -1) {
      picks[ability] = stats[ability];
      remaining.splice(index, 1);
    }
  }
  return picks;
}

function standardPickedStats(
  picks: Partial<Record<AbilityKey, number>>,
): Stats {
  const stats = { ...DEFAULT_STATS };
  for (const ability of ABILITIES) {
    stats[ability] = picks[ability] ?? stats[ability];
  }
  return stats;
}

function clampStats(stats: Stats, min: number, max: number): Stats {
  const next = { ...stats };
  for (const ability of ABILITIES) {
    const score = Number.isFinite(next[ability]) ? next[ability] : min;
    next[ability] = Math.min(max, Math.max(min, Math.round(score)));
  }
  return next;
}

function sortedKey(values: number[]): string {
  return [...values].sort((left, right) => left - right).join(",");
}

function speciesOptionLabel(item: SpeciesOption): string {
  const darkvision = item.darkvision
    ? `, тёмное зрение ${item.darkvision} фт`
    : "";
  return `${item.name} (скорость ${item.speed} фт${darkvision})`;
}

interface FeatSelectionContext {
  level: number;
  bonusOriginFeat: boolean;
  backgroundOriginFeat: string | null;
  fightingStyleLevel: number | null;
}

function featSelectionContext(
  options: CharacterOptions,
  level: number,
  species: string,
  characterClass: string,
  background: string,
): FeatSelectionContext {
  const speciesOption = options.species.find((item) => item.name === species);
  const backgroundOption = options.backgrounds.find(
    (item) => item.name === background,
  );
  const classOption = options.classes.find(
    (item) => item.name === characterClass,
  );
  return {
    level,
    bonusOriginFeat: Boolean(speciesOption?.bonus_origin_feat),
    backgroundOriginFeat: backgroundOption?.origin_feat ?? null,
    fightingStyleLevel: classOption?.fighting_style_level ?? null,
  };
}

function isFeatSelectable(
  feat: FeatOption,
  context: FeatSelectionContext,
): boolean {
  if (feat.level_requirement > context.level) {
    return false;
  }
  if (feat.category === "Origin") {
    if (!context.bonusOriginFeat) {
      return false;
    }
    if (
      context.backgroundOriginFeat === feat.key &&
      !feat.repeatable
    ) {
      return false;
    }
    return true;
  }
  if (feat.category === "Fighting Style") {
    return (
      context.fightingStyleLevel !== null &&
      context.level >= context.fightingStyleLevel
    );
  }
  return true;
}

function fixedLanguagesFor(
  options: CharacterOptions,
  characterClass: string,
  level: number,
): string[] {
  const fixed = new Set(options.language_rules.fixed);
  const classOption = options.classes.find(
    (item) => item.name === characterClass,
  );
  for (const grant of classOption?.fixed_languages ?? []) {
    if (grant.level <= level) {
      fixed.add(grant.language);
    }
  }
  return [...fixed];
}

function extraLanguageChoicesFor(
  options: CharacterOptions,
  characterClass: string,
  level: number,
): number {
  const classOption = options.classes.find(
    (item) => item.name === characterClass,
  );
  return (classOption?.extra_language_choices ?? [])
    .filter((grant) => grant.level <= level)
    .reduce((total, grant) => total + grant.count, 0);
}

function reconcileLanguages(
  previous: string[],
  options: CharacterOptions,
  characterClass: string,
  level: number,
): string[] {
  const fixed = fixedLanguagesFor(options, characterClass, level);
  const extraChoices = extraLanguageChoicesFor(options, characterClass, level);
  const standard = new Set(options.language_rules.standard);
  const rare = new Set(options.language_rules.rare);
  const maxChoices = options.language_rules.standard_choices + extraChoices;
  const result: string[] = [];
  let rareCount = 0;
  for (const language of previous) {
    if (fixed.includes(language) || result.includes(language)) {
      continue;
    }
    if (result.length >= maxChoices) {
      continue;
    }
    if (standard.has(language)) {
      result.push(language);
    } else if (rare.has(language) && rareCount < extraChoices) {
      result.push(language);
      rareCount += 1;
    }
  }
  return [...fixed, ...result];
}

interface CharacterFormProps {
  options: CharacterOptions;
  initial: CharacterDraft;
  submitLabel: string;
  pendingLabel: string;
  submitting: boolean;
  error: string | null;
  onSubmit: (payload: CharacterCreatePayload) => void;
  onCancel?: () => void;
}

export function CharacterForm({
  options,
  initial,
  submitLabel,
  pendingLabel,
  submitting,
  error,
  onSubmit,
  onCancel,
}: CharacterFormProps) {
  const standardValues = standardArrayValues(options);
  const hintId = useId();
  const subspeciesHintId = `${hintId}-subspecies`;
  const subclassHintId = `${hintId}-subclass`;
  const [name, setName] = useState(initial.name);
  const [level, setLevel] = useState(initial.level);
  const [species, setSpecies] = useState(initial.species);
  const [characterClass, setCharacterClass] = useState(initial.character_class);
  const [background, setBackground] = useState(initial.background);
  const [method, setMethod] = useState<AbilityScoreMethod | null>(
    initial.ability_score_method,
  );
  const methodRef = useRef(method);
  useEffect(() => {
    methodRef.current = method;
  }, [method]);
  const [stats, setStats] = useState<Stats>(initial.stats);
  const [standardPicks, setStandardPicks] = useState<
    Partial<Record<AbilityKey, number>>
  >(() =>
    initial.ability_score_method === "standard_array"
      ? picksFromStats(initial.stats, standardValues)
      : {},
  );
  const [pointsFlash, setPointsFlash] = useState(false);
  const pointsFlashTimer = useRef<number | null>(null);
  const [rolled, setRolled] = useState(
    initial.ability_score_method === "roll_4d6",
  );
  const [rolling, setRolling] = useState(false);
  const [bonusMode, setBonusMode] = useState<BackgroundBonusMode>(
    initial.background_bonus.mode,
  );
  const [bonusPlusTwo, setBonusPlusTwo] = useState<AbilityKey | null>(
    initial.background_bonus.plus_two,
  );
  const [bonusPlusOne, setBonusPlusOne] = useState<AbilityKey | null>(
    initial.background_bonus.plus_one,
  );
  const [notes, setNotes] = useState(initial.notes);
  const [selectedSkills, setSelectedSkills] = useState<string[]>(initial.skills);
  const [subspecies, setSubspecies] = useState(initial.subspecies);
  const [subclass, setSubclass] = useState(initial.subclass);
  const [feats, setFeats] = useState<string[]>(initial.feats);
  const [asiAllocations, setAsiAllocations] = useState<AsiAllocation[]>(
    initial.asi_allocations,
  );
  const [languages, setLanguages] = useState<string[]>(initial.languages);
  const [formError, setFormError] = useState<string | null>(null);

  useEffect(() => {
    return () => {
      if (pointsFlashTimer.current !== null) {
        window.clearTimeout(pointsFlashTimer.current);
      }
    };
  }, []);

  const speciesOption = options.species.find(
    (item) => item.name === species,
  );
  const classOption = options.classes.find(
    (item) => item.name === characterClass,
  );
  const backgroundOption = options.backgrounds.find(
    (item) => item.name === background,
  );
  const fixedLanguages = fixedLanguagesFor(options, characterClass, level);
  const extraLanguageChoices = extraLanguageChoicesFor(
    options,
    characterClass,
    level,
  );
  const maxLanguageChoices =
    options.language_rules.standard_choices + extraLanguageChoices;
  const chosenLanguages = languages.filter(
    (language) => !fixedLanguages.includes(language),
  );
  const rareLanguagesSelected = chosenLanguages.filter((language) =>
    options.language_rules.rare.includes(language),
  ).length;
  const backgroundSkills = new Set(backgroundOption?.skills ?? []);
  const backgroundAbilityScores = backgroundOption?.ability_scores ?? [];
  const bonusModes = options.background_ability_bonus.modes;
  const classChoices = new Set(classOption?.skill_choices ?? []);
  const availableSkills = options.skills.filter(
    (skill) =>
      backgroundSkills.has(skill.name) || classChoices.has(skill.name),
  );
  const classSkillCount = selectedSkills.filter(
    (skill) => classChoices.has(skill) && !backgroundSkills.has(skill),
  ).length;
  const maxClassSkills = classOption?.skill_count ?? 2;
  const subspeciesOptions = options.subspecies.filter(
    (item) => item.parent_key === species,
  );
  const subclassOptions = options.subclasses.filter(
    (item) =>
      item.parent_key === characterClass && item.level_requirement <= level,
  );
  const classSubclassLevels = options.subclasses
    .filter((item) => item.parent_key === characterClass)
    .map((item) => item.level_requirement);
  const subclassMinLevel = classSubclassLevels.length
    ? Math.min(...classSubclassLevels)
    : null;
  const featContext = featSelectionContext(
    options,
    level,
    species,
    characterClass,
    background,
  );
  const featByKey = new Map(
    options.feats.map((item) => [item.key, item]),
  );
  const featOptions = options.feats.filter(
    (item) =>
      item.key !== ASI_FEAT_KEY && isFeatSelectable(item, featContext),
  );
  const backgroundFeatOption = backgroundOption?.origin_feat
    ? featByKey.get(backgroundOption.origin_feat)
    : undefined;
  const availableAsiSlots = (classOption?.asi_levels ?? []).filter(
    (slotLevel) => slotLevel <= level,
  ).length;
  const asiBonuses = abilityBonusesFromAllocations(asiAllocations);

  const standardPickedCount = ABILITIES.filter(
    (ability) => standardPicks[ability] !== undefined,
  ).length;
  const currentStandardValue = standardValues[standardPickedCount] ?? null;
  const unassignedStandardAbilities = ABILITIES.filter(
    (ability) => standardPicks[ability] === undefined,
  );
  const pointBuyMethod = options.ability_generation.methods.find(
    (item) => item.key === "point_buy",
  );
  const pointBuyBudget = pointBuyMethod?.budget ?? 27;
  const pointBuyMin = pointBuyMethod?.min ?? 8;
  const pointBuyMax = pointBuyMethod?.max ?? 15;
  const pointBuyCosts = pointBuyMethod?.costs ?? {};
  const rollMethod = options.ability_generation.methods.find(
    (item) => item.key === "roll_4d6",
  );
  const rollDice = rollMethod?.dice ?? {
    count: 4,
    sides: 6,
    drop_lowest: 1,
  };
  const pointBuySpent = ABILITIES.reduce(
    (total, ability) => total + (pointBuyCosts[String(stats[ability])] ?? 0),
    0,
  );
  const pointBuyLeft = pointBuyBudget - pointBuySpent;

  function abilityLabel(key: AbilityKey): string {
    return options.abilities.find((item) => item.key === key)?.label ?? key;
  }

  function bonusAllocation(): Partial<Record<AbilityKey, number>> | null {
    if (backgroundAbilityScores.length !== 3) {
      return null;
    }
    if (bonusMode === "one_one_one") {
      return Object.fromEntries(
        backgroundAbilityScores.map((ability) => [ability, 1]),
      ) as Partial<Record<AbilityKey, number>>;
    }
    if (
      !bonusPlusTwo ||
      !bonusPlusOne ||
      bonusPlusTwo === bonusPlusOne ||
      !backgroundAbilityScores.includes(bonusPlusTwo) ||
      !backgroundAbilityScores.includes(bonusPlusOne)
    ) {
      return null;
    }
    return { [bonusPlusTwo]: 2, [bonusPlusOne]: 1 };
  }

  function validateBackgroundBonus(): string | null {
    if (!bonusAllocation()) {
      return "Выберите бонусы характеристик от предыстории (+2/+1 или +1/+1/+1)";
    }
    return null;
  }

  function statsWithBonus(
    allocation: Partial<Record<AbilityKey, number>> | null,
    source: Stats = stats,
  ): Stats {
    const next = { ...source };
    if (allocation) {
      for (const ability of ABILITIES) {
        next[ability] += allocation[ability] ?? 0;
      }
    }
    for (const ability of ABILITIES) {
      next[ability] += asiBonuses[ability] ?? 0;
    }
    return next;
  }

  function flashPoints() {
    if (pointsFlashTimer.current !== null) {
      window.clearTimeout(pointsFlashTimer.current);
    }
    setPointsFlash(true);
    pointsFlashTimer.current = window.setTimeout(() => {
      setPointsFlash(false);
      pointsFlashTimer.current = null;
    }, 800);
  }

  function handlePointBuyChange(ability: AbilityKey, nextValue: number) {
    const clamped = Math.min(
      pointBuyMax,
      Math.max(pointBuyMin, Math.round(nextValue)),
    );
    if (clamped === stats[ability]) {
      return;
    }
    const nextSpent =
      pointBuySpent -
      (pointBuyCosts[String(stats[ability])] ?? 0) +
      (pointBuyCosts[String(clamped)] ?? 0);
    if (nextSpent > pointBuyBudget) {
      flashPoints();
      return;
    }
    setScore(ability, clamped);
  }

  function assignStandardValue(ability: AbilityKey) {
    if (currentStandardValue === null) {
      return;
    }
    setStandardPicks((previous) => ({
      ...previous,
      [ability]: currentStandardValue,
    }));
    setScore(ability, currentStandardValue);
  }

  function resetStandardArray() {
    setStandardPicks({});
    setStats({ ...DEFAULT_STATS });
  }

  function reconcileFeats(
    nextLevel: number,
    nextSpecies: string,
    nextClass: string,
    nextBackground: string,
  ) {
    const nextContext = featSelectionContext(
      options,
      nextLevel,
      nextSpecies,
      nextClass,
      nextBackground,
    );
    const nextClassOption = options.classes.find(
      (item) => item.name === nextClass,
    );
    const nextAsiSlots = (nextClassOption?.asi_levels ?? []).filter(
      (slotLevel) => slotLevel <= nextLevel,
    ).length;
    let asiKept = 0;
    const nextFeats = feats.filter((key) => {
      if (key === ASI_FEAT_KEY) {
        if (asiKept < nextAsiSlots) {
          asiKept += 1;
          return true;
        }
        return false;
      }
      const feat = featByKey.get(key);
      return (
        !feat ||
        (isFeatSelectable(feat, nextContext) &&
          feat.mechanics_status !== "deferred")
      );
    });
    setFeats(nextFeats);
    setAsiAllocations((previous) => previous.slice(0, asiKept));
  }

  function handleBackgroundChange(nextBackground: string) {
    setBackground(nextBackground);
    reconcileFeats(level, species, characterClass, nextBackground);
    const nextOption = options.backgrounds.find(
      (item) => item.name === nextBackground,
    );
    const nextBackgroundSkills = nextOption?.skills ?? [];
    const nextBackgroundSet = new Set(nextBackgroundSkills);
    setSelectedSkills((previous) => {
      const retainedClassSkills = previous
        .filter(
          (skill) => !backgroundSkills.has(skill) && classChoices.has(skill),
        )
        .slice(0, maxClassSkills);
      return [
        ...nextBackgroundSkills,
        ...retainedClassSkills.filter(
          (skill) => !nextBackgroundSet.has(skill),
        ),
      ];
    });
    const nextAbilities = nextOption?.ability_scores ?? [];
    setBonusPlusTwo((previous) =>
      previous && nextAbilities.includes(previous) ? previous : null,
    );
    setBonusPlusOne((previous) =>
      previous && nextAbilities.includes(previous) ? previous : null,
    );
  }

  function handleClassChange(nextClass: string) {
    setCharacterClass(nextClass);
    setSubclass("");
    reconcileFeats(level, species, nextClass, background);
    setLanguages((previous) =>
      reconcileLanguages(previous, options, nextClass, level),
    );
    const nextClassOption = options.classes.find(
      (item) => item.name === nextClass,
    );
    const allowed = new Set(nextClassOption?.skill_choices ?? []);
    const maxSkills = nextClassOption?.skill_count ?? 2;
    setSelectedSkills((previous) => {
      const retainedBackgroundSkills = previous.filter((skill) =>
        backgroundSkills.has(skill),
      );
      const retainedClassSkills = previous
        .filter(
          (skill) => !backgroundSkills.has(skill) && allowed.has(skill),
        )
        .slice(0, maxSkills);
      return [...retainedBackgroundSkills, ...retainedClassSkills];
    });
  }

  function handleSpeciesChange(nextSpecies: string) {
    setSpecies(nextSpecies);
    setSubspecies("");
    reconcileFeats(level, nextSpecies, characterClass, background);
  }

  function handleLevelChange(nextLevel: number) {
    if (!Number.isFinite(nextLevel)) {
      return;
    }
    const clamped = Math.min(
      Math.max(Math.trunc(nextLevel), options.level.min),
      options.level.max,
    );
    setLevel(clamped);
    if (subclass) {
      const selectedSubclass = options.subclasses.find(
        (item) => item.key === subclass,
      );
      if (selectedSubclass && selectedSubclass.level_requirement > clamped) {
        setSubclass("");
      }
    }
    reconcileFeats(clamped, species, characterClass, background);
    setLanguages((previous) =>
      reconcileLanguages(previous, options, characterClass, clamped),
    );
  }

  function reconcileLevel() {
    if (subclass) {
      const selectedSubclass = options.subclasses.find(
        (item) => item.key === subclass,
      );
      if (selectedSubclass && selectedSubclass.level_requirement > level) {
        setSubclass("");
      }
    }
    reconcileFeats(level, species, characterClass, background);
  }

  function toggleFeat(key: string) {
    if (key === ASI_FEAT_KEY) {
      return;
    }
    const feat = featByKey.get(key);
    if (!feat || feat.mechanics_status === "deferred") {
      return;
    }
    setFeats((previous) => {
      if (previous.includes(key)) {
        return previous.filter((item) => item !== key);
      }
      let next = previous;
      if (feat.category === "Origin") {
        next = next.filter((item) => {
          const other = featByKey.get(item);
          return !(
            other?.category === "Origin" &&
            item !== featContext.backgroundOriginFeat
          );
        });
      }
      if (feat.category === "Fighting Style") {
        next = next.filter(
          (item) => featByKey.get(item)?.category !== "Fighting Style",
        );
      }
      return [...next, key];
    });
  }

  function addAsiAllocation() {
    if (asiAllocations.length >= availableAsiSlots) {
      return;
    }
    setFeats((previous) => [...previous, ASI_FEAT_KEY]);
    setAsiAllocations((previous) => [
      ...previous,
      { mode: "single", ability: "strength" },
    ]);
  }

  function removeAsiAllocation(index: number) {
    let seen = -1;
    let featIndex = -1;
    for (let current = 0; current < feats.length; current += 1) {
      if (feats[current] === ASI_FEAT_KEY) {
        seen += 1;
        if (seen === index) {
          featIndex = current;
          break;
        }
      }
    }
    if (featIndex !== -1) {
      setFeats((previous) =>
        previous.filter((_, current) => current !== featIndex),
      );
    }
    setAsiAllocations((previous) =>
      previous.filter((_, current) => current !== index),
    );
  }

  function setAsiMode(index: number, mode: AsiAllocation["mode"]) {
    setAsiAllocations((previous) =>
      previous.map((entry, current) => {
        if (current !== index) {
          return entry;
        }
        if (mode === "single") {
          const ability =
            entry.mode === "single" ? entry.ability : entry.abilities[0];
          return { mode: "single", ability };
        }
        if (entry.mode === "split") {
          return entry;
        }
        const first = entry.ability;
        const second = ABILITIES.find((item) => item !== first) ?? "dexterity";
        return {
          mode: "split",
          abilities: [first, second] as [AbilityKey, AbilityKey],
        };
      }),
    );
  }

  function setAsiSingleAbility(index: number, ability: AbilityKey) {
    setAsiAllocations((previous) =>
      previous.map((entry, current) =>
        current === index && entry.mode === "single"
          ? { mode: "single", ability }
          : entry,
      ),
    );
  }

  function setAsiSplitAbility(
    index: number,
    slot: 0 | 1,
    ability: AbilityKey,
  ) {
    setAsiAllocations((previous) =>
      previous.map((entry, current) => {
        if (current !== index || entry.mode !== "split") {
          return entry;
        }
        let [first, second] = entry.abilities;
        if (slot === 0) {
          first = ability;
          if (second === first) {
            second =
              ABILITIES.find((item) => item !== first) ?? second;
          }
        } else {
          second = ability;
        }
        return {
          mode: "split",
          abilities: [first, second] as [AbilityKey, AbilityKey],
        };
      }),
    );
  }

  function toggleLanguage(language: string) {
    if (fixedLanguages.includes(language)) {
      return;
    }
    setLanguages((previous) => {
      const normalized = reconcileLanguages(
        previous,
        options,
        characterClass,
        level,
      );
      if (normalized.includes(language)) {
        return normalized.filter((item) => item !== language);
      }
      const chosen = normalized.filter(
        (item) => !fixedLanguages.includes(item),
      );
      if (chosen.length >= maxLanguageChoices) {
        return normalized;
      }
      if (options.language_rules.rare.includes(language)) {
        const rareCount = chosen.filter((item) =>
          options.language_rules.rare.includes(item),
        ).length;
        if (rareCount >= extraLanguageChoices) {
          return normalized;
        }
      }
      return [...normalized, language];
    });
  }

  function toggleSkill(skill: string) {
    if (backgroundSkills.has(skill)) {
      return;
    }
    setSelectedSkills((previous) => {
      if (previous.includes(skill)) {
        return previous.filter((item) => item !== skill);
      }
      const currentClassCount = previous.filter(
        (item) => classChoices.has(item) && !backgroundSkills.has(item),
      ).length;
      if (currentClassCount >= maxClassSkills) {
        return previous;
      }
      return [...previous, skill];
    });
  }

  function handleMethodChange(nextMethod: AbilityScoreMethod) {
    setMethod(nextMethod);
    setRolled(false);
    setFormError(null);
    if (nextMethod === "standard_array") {
      setStandardPicks({});
      setStats({ ...DEFAULT_STATS });
    } else if (nextMethod === "point_buy") {
      setStats((previous) => clampStats(previous, pointBuyMin, pointBuyMax));
    } else if (nextMethod === "roll_4d6") {
      setStats({ ...DEFAULT_STATS });
    }
  }

  async function handleRoll() {
    const requestMethod = method;
    setRolling(true);
    setFormError(null);
    try {
      const result = await api.rollAbilityScores();
      if (methodRef.current !== requestMethod) {
        return;
      }
      setStats({ ...result.scores });
      setRolled(true);
    } catch (rollError) {
      setFormError(
        rollError instanceof ApiError
          ? rollError.message
          : "Не удалось бросить кубики",
      );
    } finally {
      setRolling(false);
    }
  }

  function setScore(ability: AbilityKey, value: number) {
    setStats((previous) => ({ ...previous, [ability]: value }));
  }

  function validateScores(): string | null {
    if (method === null) {
      return "Выберите способ генерации характеристик";
    }

    if (method === "manual" || method === "roll_4d6") {
      if (method === "roll_4d6" && !rolled) {
        return "Нажмите «Бросить», чтобы сгенерировать характеристики";
      }
      const { min, max } = options.ability_generation.score_range;
      for (const ability of ABILITIES) {
        const score = stats[ability];
        if (!Number.isInteger(score) || score < min || score > max) {
          return `Характеристики должны быть целыми числами от ${min} до ${max}`;
        }
      }
      return null;
    }

    if (method === "standard_array") {
      const current: number[] = [];
      for (const ability of ABILITIES) {
        const value = standardPicks[ability];
        if (value === undefined) {
          return "Распределите все значения стандартного массива";
        }
        current.push(value);
      }
      if (sortedKey(current) !== sortedKey(standardValues)) {
        return "Назначьте стандартный массив без повторов";
      }
      return null;
    }

    for (const ability of ABILITIES) {
      const score = stats[ability];
      if (
        !Number.isInteger(score) ||
        score < pointBuyMin ||
        score > pointBuyMax
      ) {
        return `При покупке очков характеристики должны быть от ${pointBuyMin} до ${pointBuyMax}`;
      }
    }
    if (pointBuyLeft < 0) {
      return `Перерасход очков характеристик: ${-pointBuyLeft}`;
    }
    return null;
  }

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setFormError(null);

    if (method === null) {
      setFormError("Выберите способ генерации характеристик");
      return;
    }
    if (!name.trim()) {
      setFormError("Укажите имя персонажа");
      return;
    }
    if (
      !Number.isInteger(level) ||
      level < options.level.min ||
      level > options.level.max
    ) {
      setFormError(
        `Уровень должен быть от ${options.level.min} до ${options.level.max}`,
      );
      return;
    }
    const scoreError = validateScores();
    if (scoreError) {
      setFormError(scoreError);
      return;
    }
    const bonusError = validateBackgroundBonus();
    const allocation = bonusAllocation();
    if (bonusError || !allocation) {
      setFormError(bonusError ?? "Выберите бонусы характеристик от предыстории");
      return;
    }

    const baseStatsForSubmit =
      method === "standard_array" ? standardPickedStats(standardPicks) : stats;
    const finalStats = statsWithBonus(allocation, baseStatsForSubmit);
    const maxScore = options.background_ability_bonus.max_score;
    if (ABILITIES.some((ability) => finalStats[ability] > maxScore)) {
      setFormError(
        `Итоговая характеристика не может быть выше ${maxScore}`,
      );
      return;
    }
    if (asiAllocations.length > availableAsiSlots) {
      setFormError(
        "Выбрано больше Ability Score Improvement, чем доступно слотов класса",
      );
      return;
    }
    const selectableFeatKeys = new Set(
      featOptions
        .filter((item) => item.mechanics_status !== "deferred")
        .map((item) => item.key),
    );
    const submittedFeats = feats.filter(
      (key) => key === ASI_FEAT_KEY || selectableFeatKeys.has(key),
    );
    const submittedAsiCount = submittedFeats.filter(
      (key) => key === ASI_FEAT_KEY,
    ).length;
    const submittedAllocations = asiAllocations.slice(0, submittedAsiCount);
    const submittedLanguages = reconcileLanguages(
      languages,
      options,
      characterClass,
      level,
    );

    onSubmit({
      name: name.trim(),
      level,
      species,
      character_class: characterClass,
      background,
      ability_score_method: method,
      background_ability_bonus: allocation,
      ...finalStats,
      notes: notes.trim() ? notes.trim() : null,
      data: {
        skill_proficiencies: selectedSkills,
        rule_selections: {
          subspecies: subspecies || null,
          subclass: subclass || null,
          feats: submittedFeats,
          asi_allocations: submittedAllocations,
          languages: submittedLanguages,
        },
      },
    });
  }

  const message = formError ?? error;
  const allocation = bonusAllocation();
  const baseStats =
    method === "standard_array" ? standardPickedStats(standardPicks) : stats;
  const totalStats = statsWithBonus(allocation, baseStats);
  const scoreMin =
    method === "point_buy"
      ? pointBuyMin
      : options.ability_generation.score_range.min;
  const scoreMax =
    method === "point_buy"
      ? pointBuyMax
      : options.ability_generation.score_range.max;
  const totalOverMax = ABILITIES.some(
    (ability) =>
      totalStats[ability] > options.background_ability_bonus.max_score,
  );

  return (
    <form className="stack" onSubmit={handleSubmit}>
      <label className="field">
        <span>Имя</span>
        <input
          value={name}
          onChange={(event) => setName(event.target.value)}
          maxLength={100}
          placeholder="Например, Ариэль"
          required
        />
      </label>

      <div className="form-grid">
        <label className="field">
          <span>Вид</span>
          <select
            value={species}
            onChange={(event) => handleSpeciesChange(event.target.value)}
          >
            {species && !options.species.some((item) => item.name === species) && (
              <option value={species}>
                {species} — недоступно, выберите заново
              </option>
            )}
            {options.species.map((item) => (
              <option key={item.name} value={item.name}>
                {speciesOptionLabel(item)}
              </option>
            ))}
          </select>
        </label>

        <label className="field">
          <span>Класс</span>
          <select
            value={characterClass}
            onChange={(event) => handleClassChange(event.target.value)}
          >
            {characterClass &&
              !options.classes.some(
                (item) => item.name === characterClass,
              ) && (
                <option value={characterClass}>
                  {characterClass} — недоступно, выберите заново
                </option>
              )}
            {options.classes.map((item) => (
              <option key={item.name} value={item.name}>
                {item.name} (d{item.hit_die})
              </option>
            ))}
          </select>
        </label>

        <label className="field">
          <span>Предыстория</span>
          <select
            value={background}
            onChange={(event) => handleBackgroundChange(event.target.value)}
          >
            {background &&
              !options.backgrounds.some(
                (item) => item.name === background,
              ) && (
                <option value={background}>
                  {background} — недоступно, выберите заново
                </option>
              )}
            {options.backgrounds.map((item) => (
              <option key={item.name} value={item.name}>
                {item.name}: {item.skills.join(", ")}
              </option>
            ))}
          </select>
        </label>
      </div>

      <fieldset className="fieldset">
        <legend>Правила SRD</legend>
        <div className="form-grid">
          <label className="field">
            <span>Подвид / происхождение</span>
            <select
              aria-label="Подвид / происхождение"
              aria-describedby={
                subspeciesOptions.length === 0 ? subspeciesHintId : undefined
              }
              value={subspecies}
              onChange={(event) => setSubspecies(event.target.value)}
              disabled={subspeciesOptions.length === 0}
            >
              <option value="">—</option>
              {subspeciesOptions.map((item) => (
                <option key={item.key} value={item.key}>
                  {item.name}
                  {item.speed ? ` · скорость ${item.speed} фт` : ""}
                  {item.darkvision ? ` · тёмное зрение ${item.darkvision} фт` : ""}
                </option>
              ))}
            </select>
            {subspeciesOptions.length === 0 && (
              <span id={subspeciesHintId} className="muted small">
                У вида {species || "—"} нет подвидов в каталоге SRD.
              </span>
            )}
          </label>

          <label className="field">
            <span>Подкласс</span>
            <select
              aria-label="Подкласс"
              aria-describedby={
                subclassOptions.length === 0 ? subclassHintId : undefined
              }
              value={subclass}
              onChange={(event) => setSubclass(event.target.value)}
              disabled={subclassOptions.length === 0}
            >
              <option value="">—</option>
              {subclassOptions.map((item) => (
                <option key={item.key} value={item.key}>
                  {item.name} (с {item.level_requirement} уровня)
                </option>
              ))}
            </select>
            {subclassOptions.length === 0 &&
              (subclassMinLevel !== null ? (
                <span id={subclassHintId} className="muted small">
                  Подклассы {characterClass} доступны с {subclassMinLevel} уровня.
                </span>
              ) : (
                <span id={subclassHintId} className="muted small">
                  Для класса {characterClass} подклассов в каталоге SRD нет.
                </span>
              ))}
          </label>
        </div>

        <div className="field">
          <span>Фиксированная черта предыстории</span>
          <p className="muted small">
            {backgroundOption?.feat ?? "нет"}
          </p>
          {backgroundFeatOption && (
            <p className="muted small">
              {backgroundFeatOption.name} —{" "}
              {FEAT_MECHANICS_LABELS[backgroundFeatOption.mechanics_status]}
              {backgroundFeatOption.deferred_features.length > 0
                ? ` · ограничения: ${backgroundFeatOption.deferred_features.join(", ")}`
                : ""}
            </p>
          )}
        </div>

        <div className="field">
          <span>Дополнительные черты (доступны с текущего уровня)</span>
          {speciesOption?.bonus_origin_feat && (
            <p className="muted small">
              Вид {species} даёт одну дополнительную черту происхождения на
              выбор.
            </p>
          )}
          {featOptions.length === 0 ? (
            <p className="muted small">
              Нет доступных дополнительных черт для этого уровня.
            </p>
          ) : (
            <div className="skill-grid">
              {featOptions.map((feat) => {
                const deferred = feat.mechanics_status === "deferred";
                return (
                  <label key={feat.key} className="check">
                    <input
                      type="checkbox"
                      checked={feats.includes(feat.key)}
                      disabled={deferred}
                      onChange={() => toggleFeat(feat.key)}
                    />
                    <span>{feat.name}</span>
                    <small className="muted">
                      {[
                        feat.category ?? "черта",
                        feat.prerequisites,
                        feat.repeatable ? "повторяемая" : null,
                        deferred
                          ? "механика пока не поддерживается"
                          : feat.mechanics_status === "partial"
                            ? FEAT_MECHANICS_LABELS.partial
                            : null,
                        feat.deferred_features.length > 0
                          ? `ограничения: ${feat.deferred_features.join(", ")}`
                          : null,
                      ]
                        .filter(Boolean)
                        .join(" · ")}
                    </small>
                  </label>
                );
              })}
            </div>
          )}
        </div>

        <div className="field">
          <span>
            Ability Score Improvement (слоты: {asiAllocations.length}/
            {availableAsiSlots})
          </span>
          <p className="muted small">
            Слоты открываются по таблице класса на текущем уровне. Заполнять
            все слоты необязательно.
          </p>
          {asiAllocations.length === 0 ? (
            <p className="muted small">
              {availableAsiSlots > 0
                ? "Слоты ASI открыты, но ещё не использованы."
                : "На этом уровне слотов ASI нет."}
            </p>
          ) : (
            <div className="stack">
              {asiAllocations.map((entry, index) => (
                <div key={index} className="form-grid">
                  <label className="field compact-field">
                    <span>Слот ASI {index + 1}</span>
                    <select
                      value={entry.mode}
                      onChange={(event) =>
                        setAsiMode(
                          index,
                          event.target.value as AsiAllocation["mode"],
                        )
                      }
                    >
                      <option value="single">+2 к одной</option>
                      <option value="split">+1 к двум разным</option>
                    </select>
                  </label>
                  {entry.mode === "single" ? (
                    <label className="field compact-field">
                      <span>Характеристика +2</span>
                      <select
                        value={entry.ability}
                        onChange={(event) =>
                          setAsiSingleAbility(
                            index,
                            event.target.value as AbilityKey,
                          )
                        }
                      >
                        {ABILITIES.map((ability) => (
                          <option key={ability} value={ability}>
                            {abilityLabel(ability)}
                          </option>
                        ))}
                      </select>
                    </label>
                  ) : (
                    <>
                      <label className="field compact-field">
                        <span>Первая +1</span>
                        <select
                          value={entry.abilities[0]}
                          onChange={(event) =>
                            setAsiSplitAbility(
                              index,
                              0,
                              event.target.value as AbilityKey,
                            )
                          }
                        >
                          {ABILITIES.map((ability) => (
                            <option key={ability} value={ability}>
                              {abilityLabel(ability)}
                            </option>
                          ))}
                        </select>
                      </label>
                      <label className="field compact-field">
                        <span>Вторая +1</span>
                        <select
                          value={entry.abilities[1]}
                          onChange={(event) =>
                            setAsiSplitAbility(
                              index,
                              1,
                              event.target.value as AbilityKey,
                            )
                          }
                        >
                          {ABILITIES.filter(
                            (ability) => ability !== entry.abilities[0],
                          ).map((ability) => (
                            <option key={ability} value={ability}>
                              {abilityLabel(ability)}
                            </option>
                          ))}
                        </select>
                      </label>
                    </>
                  )}
                  <div className="field compact-field">
                    <span>&nbsp;</span>
                    <button
                      className="button ghost"
                      type="button"
                      onClick={() => removeAsiAllocation(index)}
                    >
                      Убрать ASI
                    </button>
                  </div>
                </div>
              ))}
            </div>
          )}
          <div className="button-row">
            <button
              className="button ghost"
              type="button"
              onClick={addAsiAllocation}
              disabled={asiAllocations.length >= availableAsiSlots}
            >
              Добавить ASI
            </button>
          </div>
        </div>

        <div className="field">
          <span>Языки</span>
          <p className="muted small">
            Common известен всегда. Можно выбрать до {maxLanguageChoices}{" "}
            языков из стандартных.
            {extraLanguageChoices > 0
              ? ` Класс ${characterClass} даёт ещё ${extraLanguageChoices} язык(а) на выбор, включая редкие.`
              : " Редкие языки доступны только по классовым особенностям."}
          </p>
          <div className="skill-grid">
            {fixedLanguages.map((language) => (
              <label key={language} className="check">
                <input
                  type="checkbox"
                  checked
                  disabled
                  onChange={() => {}}
                />
                <span>{language}</span>
                <small className="muted">всегда</small>
              </label>
            ))}
            {options.language_rules.standard
              .filter((language) => !fixedLanguages.includes(language))
              .map((language) => {
                const checked = languages.includes(language);
                const disabled =
                  !checked && chosenLanguages.length >= maxLanguageChoices;
                return (
                  <label key={language} className="check">
                    <input
                      type="checkbox"
                      checked={checked}
                      disabled={disabled}
                      onChange={() => toggleLanguage(language)}
                    />
                    <span>{language}</span>
                  </label>
                );
              })}
            {extraLanguageChoices > 0 &&
              options.language_rules.rare
                .filter((language) => !fixedLanguages.includes(language))
                .map((language) => {
                  const checked = languages.includes(language);
                  const disabled =
                    !checked &&
                    (chosenLanguages.length >= maxLanguageChoices ||
                      rareLanguagesSelected >= extraLanguageChoices);
                  return (
                    <label key={language} className="check">
                      <input
                        type="checkbox"
                        checked={checked}
                        disabled={disabled}
                        onChange={() => toggleLanguage(language)}
                      />
                      <span>{language}</span>
                      <small className="muted">редкий</small>
                    </label>
                  );
                })}
          </div>
        </div>
      </fieldset>

      <div className="form-grid">
        <label className="field">
          <span>Уровень</span>
          <input
            type="number"
            min={options.level.min}
            max={options.level.max}
            value={level}
            onChange={(event) => handleLevelChange(Number(event.target.value))}
            onBlur={reconcileLevel}
          />
        </label>

        <label className="field">
          <span>Генерация характеристик</span>
          <select
            value={method ?? ""}
            onChange={(event) =>
              handleMethodChange(event.target.value as AbilityScoreMethod)
            }
          >
            <option value="" disabled>
              Выберите способ
            </option>
            {options.ability_generation.methods.map((item) => (
              <option key={item.key} value={item.key}>
                {item.label}
              </option>
            ))}
          </select>
        </label>
      </div>

      <fieldset className="fieldset">
        <legend>Бонус от предыстории</legend>
        <p className="muted small">
          {background}: {backgroundAbilityScores.map(abilityLabel).join(", ")}
        </p>
        <div className="ability-inputs">
          <label className="field compact-field">
            <span>Распределение</span>
            <select
              value={bonusMode}
              onChange={(event) =>
                setBonusMode(event.target.value as BackgroundBonusMode)
              }
            >
              {bonusModes.map((mode) => (
                <option key={mode.key} value={mode.key}>
                  {mode.label}
                </option>
              ))}
            </select>
          </label>
          {bonusMode === "two_one" && (
            <>
              <label className="field compact-field">
                <span>Куда +2</span>
                <select
                  value={bonusPlusTwo ?? ""}
                  onChange={(event) => {
                    const next = event.target.value;
                    setBonusPlusTwo(next === "" ? null : (next as AbilityKey));
                    if (next !== "" && next === bonusPlusOne) {
                      setBonusPlusOne(null);
                    }
                  }}
                >
                  <option value="" disabled>
                    —
                  </option>
                  {backgroundAbilityScores.map((ability) => (
                    <option key={ability} value={ability}>
                      {abilityLabel(ability)}
                    </option>
                  ))}
                </select>
              </label>
              <label className="field compact-field">
                <span>Куда +1</span>
                <select
                  value={bonusPlusOne ?? ""}
                  onChange={(event) => {
                    const next = event.target.value;
                    setBonusPlusOne(next === "" ? null : (next as AbilityKey));
                  }}
                >
                  <option value="" disabled>
                    —
                  </option>
                  {backgroundAbilityScores
                    .filter((ability) => ability !== bonusPlusTwo)
                    .map((ability) => (
                      <option key={ability} value={ability}>
                        {abilityLabel(ability)}
                      </option>
                    ))}
                </select>
              </label>
            </>
          )}
        </div>
        {bonusMode === "one_one_one" && (
          <p className="muted small">
            Каждая из трёх характеристик получает +1.
          </p>
        )}
        {!allocation && (
          <p className="muted small">
            Выберите +2 и +1 среди характеристик предыстории.
          </p>
        )}
      </fieldset>

      <fieldset className="fieldset">
        <legend>Характеристики</legend>
        <div className="score-grid">
          {ABILITIES.map((ability) => (
            <div key={ability} className="score-cell">
              <span>{abilityLabel(ability)}:</span>
              <strong>{totalStats[ability]}</strong>
            </div>
          ))}
        </div>
        {method === null ? (
          <p className="muted small">
            Выберите способ генерации характеристик, чтобы задать значения.
          </p>
        ) : (
          <>
          {method === "standard_array" ? (
            <>
              <div className="ability-inputs">
                {ABILITIES.map((ability) => (
                  <div key={ability} className="field compact-field">
                    <span>{abilityLabel(ability)}</span>
                    <strong>{standardPicks[ability] ?? "—"}</strong>
                  </div>
                ))}
              </div>
              {currentStandardValue === null ? (
                <p className="muted small">
                  Все значения распределены. Нажмите «Сбросить», чтобы начать
                  заново.
                </p>
              ) : (
                <>
                  <p>
                    Отдайте значение <strong>{currentStandardValue}</strong>{" "}
                    характеристике:
                  </p>
                  <div className="button-row">
                    {unassignedStandardAbilities.map((ability) => (
                      <button
                        key={ability}
                        className="button ghost"
                        type="button"
                        onClick={() => assignStandardValue(ability)}
                      >
                        {abilityLabel(ability)}
                      </button>
                    ))}
                  </div>
                </>
              )}
              <div className="button-row">
                <button
                  className="button ghost"
                  type="button"
                  onClick={resetStandardArray}
                  disabled={standardPickedCount === 0}
                >
                  Сбросить
                </button>
              </div>
              {currentStandardValue !== null && (
                <p className="muted small">
                  Осталось значений:{" "}
                  {standardValues.slice(standardPickedCount).join(", ") || "—"}
                </p>
              )}
            </>
          ) : method === "point_buy" ? (
            <div className="ability-sliders">
              {ABILITIES.map((ability) => (
                <label key={ability} className="field compact-field slider-field">
                  <span>
                    {abilityLabel(ability)}: <strong>{stats[ability]}</strong>
                  </span>
                  <input
                    type="range"
                    min={pointBuyMin}
                    max={pointBuyMax}
                    step={1}
                    value={stats[ability]}
                    onChange={(event) =>
                      handlePointBuyChange(ability, Number(event.target.value))
                    }
                  />
                </label>
              ))}
            </div>
          ) : method === "roll_4d6" ? (
            <div className="ability-inputs">
              {ABILITIES.map((ability) => (
                <label key={ability} className="field compact-field">
                  <span>{abilityLabel(ability)}</span>
                  <input
                    type="number"
                    min={scoreMin}
                    max={scoreMax}
                    value={rolled ? stats[ability] : ""}
                    placeholder="—"
                    readOnly
                  />
                </label>
              ))}
            </div>
          ) : (
            <div className="ability-inputs">
              {ABILITIES.map((ability) => (
                <label key={ability} className="field compact-field">
                  <span>{abilityLabel(ability)}</span>
                  <input
                    type="number"
                    min={scoreMin}
                    max={scoreMax}
                    value={stats[ability]}
                    onChange={(event) =>
                      setScore(ability, Number(event.target.value))
                    }
                  />
                </label>
              ))}
            </div>
          )}
          {method === "point_buy" && (
            <p
              className={
                pointsFlash || pointBuyLeft < 0
                  ? "point-buy-left flash"
                  : "point-buy-left muted small"
              }
              aria-live="polite"
            >
              Осталось очков: {pointBuyLeft} из {pointBuyBudget}
            </p>
          )}
          {method === "roll_4d6" && (
            <>
              <div className="button-row">
                <button
                  className="button"
                  type="button"
                  onClick={() => void handleRoll()}
                  disabled={rolling || submitting}
                >
                  {rolling ? "Бросаем..." : "Бросить"}
                </button>
              </div>
              <p className="muted small">
                Бросьте {rollDice.count}d{rollDice.sides} для каждой
                характеристики; худший результат отбрасывается.
              </p>
            </>
          )}
          </>
        )}
      </fieldset>

      <fieldset className="fieldset">
        <legend>
          Навыки
          <span className="muted small">
            {" "}
            классовых: {classSkillCount}/{maxClassSkills}
          </span>
        </legend>
        <div className="skill-grid">
          {availableSkills.map((skill) => {
            const isBackground = backgroundSkills.has(skill.name);
            const checked = selectedSkills.includes(skill.name);
            const disabled =
              isBackground ||
              (!checked && classSkillCount >= maxClassSkills);
            return (
              <label
                key={skill.name}
                className={isBackground ? "check background" : "check"}
              >
                <input
                  type="checkbox"
                  checked={checked}
                  disabled={disabled}
                  onChange={() => toggleSkill(skill.name)}
                />
                <span>{skill.name}</span>
                <small className="muted">
                  {isBackground ? "предыстория" : skill.ability}
                </small>
              </label>
            );
          })}
        </div>
      </fieldset>

      <label className="field">
        <span>Заметки</span>
        <textarea
          value={notes}
          onChange={(event) => setNotes(event.target.value)}
          maxLength={10000}
          rows={3}
          placeholder="Внешность, характер, цели"
        />
      </label>

      {message && <p className="alert error">{message}</p>}

      <div className="button-row">
        <button
          className="button primary"
          type="submit"
          disabled={
            submitting ||
            method === null ||
            (method === "point_buy" && pointBuyLeft < 0) ||
            (method === "roll_4d6" && !rolled) ||
            totalOverMax
          }
        >
          {submitting ? pendingLabel : submitLabel}
        </button>
        {onCancel && (
          <button className="button ghost" type="button" onClick={onCancel}>
            Отмена
          </button>
        )}
      </div>
    </form>
  );
}
