import type { ReactNode } from "react";

import type {
  AbilityKey,
  CharacterSummary,
  ClassResourceEntry,
  ClassResourcesState,
} from "./types";

const ABILITIES: AbilityKey[] = [
  "strength",
  "dexterity",
  "constitution",
  "intelligence",
  "wisdom",
  "charisma",
];

const RESOURCE_LABELS: Record<string, string> = {
  rages: "Ярость",
  bardic_inspiration: "Вдохновение барда",
  channel_divinity: "Божественный канал",
  second_wind: "Второе дыхание",
  focus_points: "Очки фокуса",
  lay_on_hands: "Наложение рук",
  sorcery_points: "Очки чародейства",
  magical_cunning: "Магическая хитрость",
};

const MARTIAL_ARTS_LABEL = "Боевые искусства";
const SNEAK_ATTACK_LABEL = "Скрытая атака";

function resourceEntries(
  resources: ClassResourcesState | undefined,
): Array<{ key: string; label: string; text: string }> {
  if (!resources) {
    return [];
  }
  const entries: Array<{ key: string; label: string; text: string }> = [];
  for (const [key, raw] of Object.entries(resources)) {
    if (key === "martial_arts") {
      const die = (raw as { die?: string } | null)?.die;
      if (die) {
        entries.push({
          key,
          label: MARTIAL_ARTS_LABEL,
          text: die,
        });
      }
      continue;
    }
    if (key === "sneak_attack") {
      const dice = (raw as { dice?: string } | null)?.dice;
      if (dice) {
        entries.push({
          key,
          label: SNEAK_ATTACK_LABEL,
          text: `${dice} · при преимуществе`,
        });
      }
      continue;
    }
    const entry = raw as ClassResourceEntry | null;
    if (
      !entry ||
      typeof entry.total !== "number" ||
      typeof entry.remaining !== "number"
    ) {
      continue;
    }
    let text = `${entry.remaining}/${entry.total}`;
    if (typeof entry.damage_bonus === "number" && entry.damage_bonus > 0) {
      text += ` · урон +${entry.damage_bonus}`;
    }
    if (typeof entry.die === "string" && entry.die) {
      text += ` · ${entry.die}`;
    }
    entries.push({
      key,
      label: RESOURCE_LABELS[key] ?? key,
      text,
    });
  }
  return entries;
}

function signed(value: number): string {
  return value >= 0 ? `+${value}` : `${value}`;
}

function slotsText(character: CharacterSummary): string | null {
  const slots = character.data.spell_slots;
  if (!slots) {
    return null;
  }
  if (slots.progression === "warlock") {
    return `Ячейки: ${slots.remaining}/${slots.total} (уровень ${slots.slot_level})`;
  }
  const entries = Object.entries(slots.slots)
    .filter(([, value]) => value.total > 0 || value.remaining > 0)
    .sort((left, right) => Number(left[0]) - Number(right[0]))
    .map(([level, value]) =>
      value.total > 0
        ? `${level}-й: ${value.remaining}/${value.total}`
        : `${level}-й: ${value.remaining} (создана)`,
    );
  return entries.length > 0 ? `Ячейки: ${entries.join(" · ")}` : null;
}

export function CharacterOverview({
  character,
  extra,
}: {
  character: CharacterSummary;
  extra?: ReactNode;
}) {
  const modifiers = character.data.ability_modifiers;
  const skills = character.data.skill_proficiencies ?? [];
  const skillModifiers = character.data.skill_modifiers ?? {};
  const savingThrows = character.data.saving_throws;
  const currency = character.data.currency;
  const passive = character.data.passive_effects;
  const toolProficiencies = (passive?.tool_proficiencies ?? []).filter(
    (item): item is string => Boolean(item),
  );
  const hitDice = character.data.hit_dice;
  const deathSaves = character.data.death_saves;
  const concentration = character.data.concentration;
  const classResources = resourceEntries(character.data.class_resources);
  const rage = character.data.rage;
  const dodge = character.data.dodge;
  const deathSavesActive =
    deathSaves !== undefined &&
    (deathSaves.successes > 0 ||
      deathSaves.failures > 0 ||
      deathSaves.stable ||
      deathSaves.dead);
  const slots = slotsText(character);
  const tempHp = character.temp_hp;

  return (
    <>
      <div className="stat-row">
        <div className="stat">
          <span className="stat-label">HP</span>
          <strong>
            {character.current_hp}/{character.max_hp}
            {tempHp > 0 ? ` (+${tempHp})` : ""}
          </strong>
          <small className="muted">отслеживает сервер</small>
        </div>
        {rage && (
          <div className="stat">
            <span className="stat-label">Ярость</span>
            <strong>активна</strong>
            <small className="muted">
              урон +{rage.damage_bonus} · раундов {rage.rounds_left}
            </small>
          </div>
        )}
        {dodge && (
          <div className="stat">
            <span className="stat-label">Уклонение</span>
            <strong>активно</strong>
            <small className="muted">до начала следующего хода</small>
          </div>
        )}
        <div className="stat">
          <span className="stat-label">КБ</span>
          <strong>{character.armor_class}</strong>
        </div>
        <div className="stat">
          <span className="stat-label">Скорость</span>
          <strong>{character.speed} фт</strong>
        </div>
        <div className="stat">
          <span className="stat-label">Тёмное зрение</span>
          <strong>
            {character.data.darkvision
              ? `${character.data.darkvision} фт`
              : "—"}
          </strong>
        </div>
        <div className="stat">
          <span className="stat-label">Инициатива</span>
          <strong>{signed(character.data.initiative ?? 0)}</strong>
        </div>
        <div className="stat">
          <span className="stat-label">Бонус владения</span>
          <strong>{signed(character.data.proficiency_bonus ?? 2)}</strong>
        </div>
        <div className="stat">
          <span className="stat-label">Пасс. внимательность</span>
          <strong>{character.data.passive_perception ?? 10}</strong>
        </div>
      </div>

      {(hitDice || slots || concentration?.name || deathSavesActive || classResources.length > 0) && (
        <div className="rule-summary">
          {hitDice && (
            <div>
              <p className="stat-label">Кости хитов</p>
              <div className="tag-row">
                <span className="tag">
                  d{hitDice.die} · {hitDice.remaining}/{hitDice.total}
                </span>
              </div>
            </div>
          )}

          {slots && (
            <div>
              <p className="stat-label">Ячейки заклинаний</p>
              <div className="tag-row">
                <span className="tag">{slots}</span>
              </div>
            </div>
          )}

          {classResources.length > 0 && (
            <div>
              <p className="stat-label">Классовые ресурсы</p>
              <div className="tag-row">
                {classResources.map((resource) => (
                  <span key={resource.key} className="tag">
                    {resource.label} · {resource.text}
                  </span>
                ))}
              </div>
            </div>
          )}

          {concentration?.name && (
            <div>
              <p className="stat-label">Концентрация</p>
              <div className="tag-row">
                <span className="tag">{concentration.name}</span>
              </div>
            </div>
          )}

          {deathSavesActive && deathSaves && (
            <div>
              <p className="stat-label">Спасброски от смерти</p>
              <div className="tag-row">
                {deathSaves.dead ? (
                  <span className="tag tag-danger">персонаж погиб</span>
                ) : deathSaves.stable ? (
                  <span className="tag">стабилен</span>
                ) : (
                  <>
                    <span className="tag">
                      успехи {deathSaves.successes}/3
                    </span>
                    <span className="tag tag-danger">
                      провалы {deathSaves.failures}/3
                    </span>
                  </>
                )}
              </div>
            </div>
          )}
        </div>
      )}

      {(currency || passive) && (
        <div className="rule-summary">
          {currency && (
            <div>
              <p className="stat-label">Валюта</p>
              <div className="tag-row">
                <span className="tag">{currency.gp} зм</span>
                <span className="tag">{currency.sp} см</span>
                <span className="tag">{currency.cp} мм</span>
              </div>
            </div>
          )}

          {(passive?.resistances?.length ?? 0) > 0 && (
            <div>
              <p className="stat-label">Сопротивления</p>
              <div className="tag-row">
                {passive?.resistances?.map((value) => (
                  <span key={value} className="tag">
                    {value}
                  </span>
                ))}
              </div>
            </div>
          )}

          {(passive?.languages?.length ?? 0) > 0 && (
            <div>
              <p className="stat-label">Языки</p>
              <div className="tag-row">
                {passive?.languages?.map((value) => (
                  <span key={value} className="tag">
                    {value}
                  </span>
                ))}
              </div>
            </div>
          )}

          {passive?.weapon_proficiencies && (
            <div>
              <p className="stat-label">Оружие</p>
              <p className="muted small">{passive.weapon_proficiencies}</p>
            </div>
          )}

          {passive?.armor_training && (
            <div>
              <p className="stat-label">Доспехи</p>
              <p className="muted small">{passive.armor_training}</p>
            </div>
          )}

          {toolProficiencies.length > 0 && (
            <div>
              <p className="stat-label">Инструменты</p>
              <div className="tag-row">
                {toolProficiencies.map((value) => (
                  <span key={value} className="tag">
                    {value}
                  </span>
                ))}
              </div>
            </div>
          )}

          {passive?.background_feature && (
            <div>
              <p className="stat-label">Черта предыстории</p>
              <p className="muted small">{passive.background_feature}</p>
            </div>
          )}
        </div>
      )}

      {extra}

      <div className="ability-grid">
        {ABILITIES.map((ability) => (
          <div key={ability} className="ability">
            <span>{ability.slice(0, 3).toUpperCase()}</span>
            <strong>{character[ability]}</strong>
            <small>
              {signed(
                modifiers?.[ability] ??
                  Math.floor((character[ability] - 10) / 2),
              )}
            </small>
          </div>
        ))}
      </div>

      <div>
        <p className="stat-label">Спасброски</p>
        <div className="tag-row">
          {ABILITIES.map((ability) => (
            <span key={ability} className="tag">
              {ability.slice(0, 3).toUpperCase()}{" "}
              {savingThrows ? signed(savingThrows[ability] ?? 0) : "—"}
            </span>
          ))}
        </div>
      </div>

      <div>
        <p className="stat-label">Навыки с владением</p>
        <div className="tag-row">
          {skills.length === 0 ? (
            <span className="muted small">Нет выбранных навыков</span>
          ) : (
            skills.map((skill) => (
              <span key={skill} className="tag">
                {skill} {signed(skillModifiers[skill] ?? 0)}
              </span>
            ))
          )}
        </div>
      </div>

      {character.notes && <p className="notes">{character.notes}</p>}
    </>
  );
}
