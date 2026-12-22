export interface User {
  id: string;
  email: string;
  display_name: string;
  created_at: string;
}

export interface AbilityOption {
  key: AbilityKey;
  label: string;
}

export type AbilityKey =
  | "strength"
  | "dexterity"
  | "constitution"
  | "intelligence"
  | "wisdom"
  | "charisma";

export interface SpeciesOption {
  name: string;
  speed: number;
  darkvision: number;
  bonus_origin_feat: boolean;
}

export interface LanguageGrant {
  language: string;
  level: number;
}

export interface LanguageChoiceGrant {
  count: number;
  level: number;
}

export interface ClassOption {
  name: string;
  hit_die: number;
  saving_throws: AbilityKey[];
  skill_choices: string[];
  skill_count: number;
  fighting_style_level: number | null;
  asi_levels: number[];
  fixed_languages: LanguageGrant[];
  extra_language_choices: LanguageChoiceGrant[];
}

export interface BackgroundOption {
  name: string;
  skills: string[];
  ability_scores: AbilityKey[];
  feat: string | null;
  origin_feat: string | null;
}

export interface LanguageRules {
  fixed: string[];
  standard: string[];
  rare: string[];
  standard_choices: number;
}

export interface SubspeciesOption {
  key: string;
  name: string;
  parent_key: string | null;
  speed: number | null;
  darkvision: number | null;
  resistances: string[];
}

export interface SubclassOption {
  key: string;
  name: string;
  parent_key: string | null;
  level_requirement: number;
}

export interface FeatOption {
  key: string;
  name: string;
  category: string | null;
  level_requirement: number;
  prerequisites: string | null;
  repeatable: boolean;
  effects: Record<string, unknown>;
  deferred_features: string[];
  mechanics_status: "supported" | "partial" | "deferred";
}

export interface Currency {
  gp: number;
  sp: number;
  cp: number;
}

export interface StartingEquipmentEntry {
  items: { name: string; quantity: number }[];
  currency: Currency;
}

export interface StartingEquipmentOptions {
  classes: Record<string, StartingEquipmentEntry>;
  backgrounds: Record<string, StartingEquipmentEntry>;
}

export type AsiAllocation =
  | { mode: "single"; ability: AbilityKey }
  | { mode: "split"; abilities: [AbilityKey, AbilityKey] };

export interface RuleSelections {
  subspecies?: string | null;
  subclass?: string | null;
  feats?: string[];
  languages?: string[];
  asi_allocations?: AsiAllocation[];
}

export interface RuleOptions {
  species: string;
  subspecies: string | null;
  background: string;
  class: string;
  subclass: string | null;
  feats: string[];
  languages: string[];
  asi_allocations: AsiAllocation[];
}

export interface PassiveEffects {
  speed?: number;
  darkvision?: number;
  resistances?: string[];
  languages?: string[];
  weapon_proficiencies?: string | null;
  armor_training?: string | null;
  tool_proficiencies?: string[];
  background_feature?: string | null;
  subclass?: string | null;
  feats?: string[];
  feat_effects?: Record<string, unknown>;
}

export type BackgroundBonusMode = "two_one" | "one_one_one";

export interface BackgroundBonusModeOption {
  key: BackgroundBonusMode;
  label: string;
  values: number[];
}

export interface BackgroundAbilityBonus {
  max_score: number;
  modes: BackgroundBonusModeOption[];
}

export interface SkillOption {
  name: string;
  ability: AbilityKey;
}

export type AbilityScoreMethod =
  | "manual"
  | "standard_array"
  | "point_buy"
  | "roll_4d6";

export interface AbilityGenerationMethod {
  key: AbilityScoreMethod;
  label: string;
  values?: number[];
  budget?: number;
  min?: number;
  max?: number;
  costs?: Record<string, number>;
  dice?: { count: number; sides: number; drop_lowest: number };
}

export interface AbilityGeneration {
  score_range: { min: number; max: number };
  methods: AbilityGenerationMethod[];
}

export interface ConditionOption {
  key: string;
  name: string;
  name_ru: string | null;
  effects: Record<string, unknown>;
}

export interface SpellSlotTable {
  columns: string[];
  rows: string[][];
}

export interface CharacterOptions {
  abilities: AbilityOption[];
  species: SpeciesOption[];
  classes: ClassOption[];
  backgrounds: BackgroundOption[];
  subspecies: SubspeciesOption[];
  subclasses: SubclassOption[];
  feats: FeatOption[];
  conditions: ConditionOption[];
  spell_slot_tables: Record<string, SpellSlotTable>;
  language_rules: LanguageRules;
  starting_equipment: StartingEquipmentOptions;
  skills: SkillOption[];
  level: { min: number; max: number };
  background_ability_bonus: BackgroundAbilityBonus;
  ability_generation: AbilityGeneration;
  limits: { max_message_length: number };
}

export interface HitDiceState {
  die: number;
  total: number;
  remaining: number;
}

export interface ClassResourceEntry {
  total: number;
  remaining: number;
  damage_bonus?: number;
  die?: string;
}

export interface ClassResourcesState {
  rages?: ClassResourceEntry;
  bardic_inspiration?: ClassResourceEntry;
  channel_divinity?: ClassResourceEntry;
  second_wind?: ClassResourceEntry;
  focus_points?: ClassResourceEntry;
  lay_on_hands?: ClassResourceEntry;
  sorcery_points?: ClassResourceEntry;
  magical_cunning?: ClassResourceEntry;
  martial_arts?: { die: string };
  sneak_attack?: { dice: string };
  [key: string]: unknown;
}

export interface RageState {
  rounds_left: number;
  damage_bonus: number;
  attacked?: boolean;
  damaged?: boolean;
}

export interface DodgeState {
  until: "start_of_next_turn";
  round?: number;
}

export interface SpellSlotEntry {
  total: number;
  remaining: number;
}

export interface FullCasterSlots {
  progression: "full" | "half";
  slots: Record<string, SpellSlotEntry>;
}

export interface WarlockSlots {
  progression: "warlock";
  total: number;
  remaining: number;
  slot_level: number;
}

export type SpellSlotsState = FullCasterSlots | WarlockSlots | null;

export interface DeathSavesState {
  successes: number;
  failures: number;
  stable: boolean;
  dead: boolean;
}

export interface ConcentrationState {
  catalog_item_id: string;
  name: string;
}

export interface CharacterData {
  ability_score_method?: AbilityScoreMethod;
  background_ability_bonus?: Partial<Record<AbilityKey, number>>;
  feat_ability_bonuses?: Partial<Record<AbilityKey, number>>;
  ability_modifiers?: Record<AbilityKey, number>;
  proficiency_bonus?: number;
  initiative?: number;
  passive_perception?: number;
  skill_proficiencies?: string[];
  skill_modifiers?: Record<string, number>;
  saving_throws?: Record<AbilityKey, number>;
  species_speed?: number;
  darkvision?: number;
  rule_options?: RuleOptions;
  currency?: Currency;
  passive_effects?: PassiveEffects;
  hit_dice?: HitDiceState;
  spell_slots?: SpellSlotsState;
  class_resources?: ClassResourcesState;
  rage?: RageState | null;
  dodge?: DodgeState | null;
  death_saves?: DeathSavesState;
  concentration?: ConcentrationState | null;
  [key: string]: unknown;
}

export interface InventoryItem {
  id: string;
  name: string;
  quantity: number;
  notes: string | null;
  catalog_item_id: string | null;
  source: "granted" | "manual";
}

export interface CatalogItemProperties {
  weapon_category: string | null;
  armor_category: string | null;
  damage: string | null;
  traits: string[];
  mastery: string | null;
  weight: string | null;
  cost: string | null;
  finesse: boolean;
  ranged: boolean;
  requires_attunement: boolean;
  armor_class: string | null;
  strength: string | null;
  stealth_disadvantage: boolean;
  classes: string[];
  concentration: boolean;
  ritual: boolean;
  material: boolean;
  casting_time: string | null;
  range: string | null;
  components: string | null;
  duration: string | null;
  description?: string | null;
  requires_attack_roll: boolean;
  attack_type: "melee" | "ranged" | null;
}

export type CatalogCategory = "weapon" | "armor" | "gear" | "spell";

export interface CatalogItem {
  id: string;
  category: CatalogCategory;
  name: string;
  name_ru: string | null;
  level: number | null;
  school: string | null;
  properties: CatalogItemProperties;
  license: string;
}

export interface CatalogQuery {
  category?: CatalogCategory;
  q?: string;
  limit?: number;
}

export interface CatalogList {
  items: CatalogItem[];
}

export interface CharacterSpell {
  id: string;
  name: string;
  level: number;
  notes: string | null;
  catalog_item_id: string | null;
  catalog: CatalogItem | null;
}

export interface CharacterAttack {
  id: string;
  name: string;
  attack_bonus: number;
  damage: string;
  notes: string | null;
}

export interface InventoryItemInput {
  name: string;
  quantity: number;
  notes: string | null;
  catalog_item_id: string | null;
}

export interface CharacterSpellInput {
  name: string;
  level: number;
  notes: string | null;
  catalog_item_id: string | null;
}

export interface CharacterAttackInput {
  name: string;
  attack_bonus: number;
  damage: string;
  notes: string | null;
}

export type DerivedAttackAbility =
  | "strength"
  | "dexterity"
  | "intelligence"
  | "wisdom"
  | "charisma";

export interface DerivedAttack {
  name: string;
  attack_bonus: number;
  damage: string;
  ability: DerivedAttackAbility;
  kind: "weapon" | "spell";
  catalog_item_id: string | null;
  applied_feats?: string[];
}

export interface Character {
  id: string;
  name: string;
  level: number;
  species: string;
  character_class: string;
  background: string;
  strength: number;
  dexterity: number;
  constitution: number;
  intelligence: number;
  wisdom: number;
  charisma: number;
  max_hp: number;
  current_hp: number;
  temp_hp: number;
  armor_class: number;
  speed: number;
  notes: string | null;
  data: CharacterData;
  inspiration: boolean;
  inventory: InventoryItem[];
  spells: CharacterSpell[];
  attacks: CharacterAttack[];
  derived_attacks: DerivedAttack[];
  created_at: string;
  updated_at: string;
}

export type CharacterSummary = Omit<
  Character,
  "inventory" | "spells" | "attacks" | "derived_attacks"
>;

export interface CampaignSummary {
  facts: string[];
  goals: string[];
  npcs: string[];
  locations: string[];
  open_threads: string[];
}

export interface Campaign {
  id: string;
  name: string;
  character_id: string;
  premise: string | null;
  summary: CampaignSummary;
  created_at: string;
  updated_at: string;
}

export type RollMode = "normal" | "advantage" | "disadvantage";

export interface RollContest {
  opponent: string;
  resolution: string;
  target: number;
  opponent_d20: number | null;
  opponent_modifier: number | null;
  opponent_total: number;
  success: boolean;
}

export interface Roll {
  kind: "ability" | "skill" | "saving_throw" | "tool";
  ability: AbilityKey;
  ability_label: string;
  skill: string | null;
  tool?: string | null;
  label?: string;
  difficulty?: string | null;
  dc_source?: string | null;
  mode?: RollMode | null;
  mode_source?: string | null;
  dice?: number[];
  d20: number;
  modifier: number;
  proficient: boolean;
  dc: number;
  total: number;
  success: boolean;
  auto_fail?: boolean;
  exhaustion_penalty?: number;
  contest?: RollContest | null;
}

export interface Source {
  id: string;
  source: string;
  section: string;
  title: string;
  license: string;
  excerpt: string;
}

export interface CombatInitiativeEntry {
  combatant: string;
  bonus: number;
  d20: number;
  total: number;
}

export interface CombatDamageRoll {
  dice: string;
  amount: number;
  type: string | null;
  critical: boolean;
  applied_feats?: string[];
  alternate_amount?: number | null;
  feature?: string | null;
}

export interface CombatEvent {
  type:
    | "attack"
    | "monster_attack"
    | "save"
    | "damage"
    | "heal"
    | "temp_hp"
    | "death_save"
    | "death_save_failure"
    | "condition"
    | "concentration_save"
    | "concentration_break"
    | "short_rest"
    | "long_rest"
    | "resource"
    | "ability"
    | "rage";
  attacker?: string;
  actor?: string;
  target?: string;
  action?: string;
  attack_bonus?: number;
  d20?: number;
  dice?: number[];
  mode?: string;
  target_ac?: number | null;
  hit?: boolean;
  critical?: boolean;
  attack_total?: number;
  damage?: CombatDamageRoll[];
  exhaustion_penalty?: number;
  ability?: string;
  dc?: number;
  modifier?: number;
  total?: number;
  success?: boolean;
  save_effect?: string | null;
  amount?: number;
  hp_before?: number;
  hp_after?: number;
  temp_hp_before?: number;
  temp_hp_after?: number;
  damage_type?: string | null;
  knocked_out?: boolean;
  dead?: boolean;
  outcome?: string;
  successes?: number;
  failures?: number;
  failures_added?: number;
  stable?: boolean;
  hp_regained?: number;
  condition?: string;
  source?: string;
  spell?: string;
  hit_dice_spent?: number;
  hit_dice_remaining?: number;
  hit_dice_total?: number;
  temp_hp_removed?: number;
  slot_level?: number;
  slots_restored?: Record<string, number>;
  hit_dice_restored?: number;
  death_saves_reset?: boolean;
  resources_restored?: Record<string, number>;
  reason?: string;
  level?: number;
  resource?: string;
  spent?: number;
  restored?: number;
  remaining?: number;
  detail?: string;
  state?: string;
  rounds_left?: number;
  damage_bonus?: number;
}

export interface CombatPayload {
  version: number;
  kind: "combat";
  initiative: CombatInitiativeEntry[];
  events: CombatEvent[];
  note?: string | null;
  round?: number;
  combat_over?: boolean;
}

export interface CampaignMessage {
  id: string;
  role: "user" | "assistant";
  content: string;
  sequence: number;
  roll: Roll | null;
  combat: CombatPayload | null;
  sources: Source[];
  created_at: string;
}

export interface CampaignExchange {
  user_message: CampaignMessage;
  assistant_message: CampaignMessage;
  memory_update_scheduled: boolean;
  inspiration_awarded: boolean;
}

export interface MessageRequest {
  content: string;
  client_message_id: string;
}

export interface AbilityScoreRoll {
  method: AbilityScoreMethod;
  scores: Record<AbilityKey, number>;
}

export interface CharacterCreatePayload {
  name: string;
  level: number;
  species: string;
  character_class: string;
  background: string;
  ability_score_method: AbilityScoreMethod;
  background_ability_bonus: Partial<Record<AbilityKey, number>>;
  strength: number;
  dexterity: number;
  constitution: number;
  intelligence: number;
  wisdom: number;
  charisma: number;
  notes: string | null;
  data: { skill_proficiencies: string[]; rule_selections?: RuleSelections };
}

export interface CharacterUpdatePayload {
  name?: string;
  level?: number;
  species?: string;
  character_class?: string;
  background?: string;
  ability_score_method?: AbilityScoreMethod;
  background_ability_bonus?: Partial<Record<AbilityKey, number>>;
  strength?: number;
  dexterity?: number;
  constitution?: number;
  intelligence?: number;
  wisdom?: number;
  charisma?: number;
  notes?: string | null;
  data?: { skill_proficiencies?: string[]; rule_selections?: RuleSelections };
}

export interface CharacterSheetUpdatePayload {
  inspiration?: boolean;
  inventory?: InventoryItemInput[];
  spells?: CharacterSpellInput[];
  attacks?: CharacterAttackInput[];
}
