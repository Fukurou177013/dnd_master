import { useCallback, useEffect, useRef, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";

import { api, ApiError } from "./api";
import { CharacterOverview, clampHp } from "./CharacterOverview";
import type {
  Character,
  CharacterAttackInput,
  CharacterSheetUpdatePayload,
  CharacterSpellInput,
  CharacterSummary,
  InventoryItemInput,
} from "./types";

function errorMessage(error: unknown): string {
  return error instanceof ApiError
    ? error.message
    : "Не удалось выполнить запрос";
}

type Tab = "overview" | "inventory" | "spells" | "attacks";

const TABS: { key: Tab; label: string }[] = [
  { key: "overview", label: "Обзор" },
  { key: "inventory", label: "Инвентарь" },
  { key: "spells", label: "Заклинания" },
  { key: "attacks", label: "Атаки" },
];

interface ListField {
  key: string;
  label: string;
  type: "text" | "number";
  min?: number;
  max?: number;
  maxLength?: number;
}

interface DraftRow {
  uid: string;
  values: Record<string, string>;
}

const MAX_SHEET_ROWS = 100;
const NAME_MAX_LENGTH = 120;
const NOTES_MAX_LENGTH = 1000;
const DAMAGE_MAX_LENGTH = 100;

const INVENTORY_FIELDS: ListField[] = [
  {
    key: "name",
    label: "Предмет",
    type: "text",
    maxLength: NAME_MAX_LENGTH,
  },
  { key: "quantity", label: "Кол-во", type: "number", min: 0, max: 9999 },
  {
    key: "notes",
    label: "Заметки",
    type: "text",
    maxLength: NOTES_MAX_LENGTH,
  },
];

const SPELL_FIELDS: ListField[] = [
  {
    key: "name",
    label: "Заклинание",
    type: "text",
    maxLength: NAME_MAX_LENGTH,
  },
  { key: "level", label: "Уровень", type: "number", min: 0, max: 9 },
  {
    key: "notes",
    label: "Заметки",
    type: "text",
    maxLength: NOTES_MAX_LENGTH,
  },
];

const ATTACK_FIELDS: ListField[] = [
  {
    key: "name",
    label: "Атака",
    type: "text",
    maxLength: NAME_MAX_LENGTH,
  },
  { key: "attack_bonus", label: "Бонус", type: "number", min: -10, max: 30 },
  {
    key: "damage",
    label: "Урон",
    type: "text",
    maxLength: DAMAGE_MAX_LENGTH,
  },
  {
    key: "notes",
    label: "Заметки",
    type: "text",
    maxLength: NOTES_MAX_LENGTH,
  },
];

function nullableText(value: string | undefined): string | null {
  const trimmed = (value ?? "").trim();
  return trimmed === "" ? null : trimmed;
}

function numberValue(value: string | undefined): number {
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : 0;
}

function makeRow(fields: ListField[], values: Record<string, string> = {}) {
  const initial: Record<string, string> = {};
  for (const field of fields) {
    initial[field.key] = values[field.key] ?? "";
  }
  return { uid: crypto.randomUUID(), values: initial };
}

function toInventoryRows(character: Character): DraftRow[] {
  return character.inventory.map((item) =>
    makeRow(INVENTORY_FIELDS, {
      name: item.name,
      quantity: String(item.quantity),
      notes: item.notes ?? "",
    }),
  );
}

function toSpellRows(character: Character): DraftRow[] {
  return character.spells.map((spell) =>
    makeRow(SPELL_FIELDS, {
      name: spell.name,
      level: String(spell.level),
      notes: spell.notes ?? "",
    }),
  );
}

function toAttackRows(character: Character): DraftRow[] {
  return character.attacks.map((attack) =>
    makeRow(ATTACK_FIELDS, {
      name: attack.name,
      attack_bonus: String(attack.attack_bonus),
      damage: attack.damage,
      notes: attack.notes ?? "",
    }),
  );
}

export function CharacterSheetPage() {
  const { characterId = "" } = useParams();
  const navigate = useNavigate();

  const [characters, setCharacters] = useState<CharacterSummary[]>([]);
  const [character, setCharacter] = useState<Character | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [pending, setPending] = useState(false);
  const [tab, setTab] = useState<Tab>("overview");

  const [inventoryDraft, setInventoryDraft] = useState<DraftRow[]>([]);
  const [spellDraft, setSpellDraft] = useState<DraftRow[]>([]);
  const [attackDraft, setAttackDraft] = useState<DraftRow[]>([]);

  const loadTokenRef = useRef(0);
  const activeCharacterIdRef = useRef(characterId);

  const load = useCallback(async () => {
    if (!characterId) {
      return;
    }
    const token = ++loadTokenRef.current;
    setLoading(true);
    setError(null);
    try {
      const [nextCharacter, nextCharacters] = await Promise.all([
        api.character(characterId),
        api.characters(),
      ]);
      if (token !== loadTokenRef.current) {
        return;
      }
      setCharacter(nextCharacter);
      setCharacters(nextCharacters);
      setInventoryDraft(toInventoryRows(nextCharacter));
      setSpellDraft(toSpellRows(nextCharacter));
      setAttackDraft(toAttackRows(nextCharacter));
    } catch (loadError) {
      if (token !== loadTokenRef.current) {
        return;
      }
      setCharacter(null);
      setInventoryDraft([]);
      setSpellDraft([]);
      setAttackDraft([]);
      setError(errorMessage(loadError));
    } finally {
      if (token === loadTokenRef.current) {
        setLoading(false);
      }
    }
  }, [characterId]);

  useEffect(() => {
    activeCharacterIdRef.current = characterId;
  }, [characterId]);

  useEffect(() => {
    void load();
  }, [load]);

  async function runUpdate(
    payload: CharacterSheetUpdatePayload,
  ): Promise<Character | null> {
    if (!character) {
      return null;
    }
    setPending(true);
    setActionError(null);
    try {
      const updated = await api.updateCharacterSheet(character.id, payload);
      if (updated.id !== activeCharacterIdRef.current) {
        return null;
      }
      setCharacter(updated);
      setCharacters((previous) =>
        previous.map((item) => (item.id === updated.id ? updated : item)),
      );
      return updated;
    } catch (updateFailure) {
      setActionError(errorMessage(updateFailure));
      return null;
    } finally {
      setPending(false);
    }
  }

  async function handleAdjustHp(delta: number) {
    if (!character) {
      return;
    }
    const next = clampHp(character, delta);
    if (next === character.current_hp) {
      return;
    }
    setPending(true);
    setActionError(null);
    try {
      const updated = await api.updateCharacter(character.id, {
        current_hp: next,
      });
      if (updated.id !== activeCharacterIdRef.current) {
        return;
      }
      setCharacter(updated);
      setCharacters((previous) =>
        previous.map((item) => (item.id === updated.id ? updated : item)),
      );
    } catch (hpFailure) {
      setActionError(errorMessage(hpFailure));
    } finally {
      setPending(false);
    }
  }

  async function saveInventory(rows: DraftRow[]) {
    const inventory: InventoryItemInput[] = rows.map((row) => ({
      name: row.values.name ?? "",
      quantity: numberValue(row.values.quantity),
      notes: nullableText(row.values.notes),
    }));
    const updated = await runUpdate({ inventory });
    if (updated) {
      setInventoryDraft(toInventoryRows(updated));
    }
  }

  async function saveSpells(rows: DraftRow[]) {
    const spells: CharacterSpellInput[] = rows.map((row) => ({
      name: row.values.name ?? "",
      level: numberValue(row.values.level),
      notes: nullableText(row.values.notes),
    }));
    const updated = await runUpdate({ spells });
    if (updated) {
      setSpellDraft(toSpellRows(updated));
    }
  }

  async function saveAttacks(rows: DraftRow[]) {
    const attacks: CharacterAttackInput[] = rows.map((row) => ({
      name: row.values.name ?? "",
      attack_bonus: numberValue(row.values.attack_bonus),
      damage: row.values.damage ?? "",
      notes: nullableText(row.values.notes),
    }));
    const updated = await runUpdate({ attacks });
    if (updated) {
      setAttackDraft(toAttackRows(updated));
    }
  }

  if (loading) {
    return <p className="muted">Открываем лист персонажа...</p>;
  }

  if (!character) {
    return (
      <div className="page">
        <p className="alert error">{error ?? "Персонаж не найден"}</p>
        <Link className="button ghost" to="/characters">
          Вернуться к персонажам
        </Link>
      </div>
    );
  }

  return (
    <div className="page">
      <header className="page-header">
        <div>
          <p className="eyebrow">Лист персонажа</p>
          <h2>{character.name}</h2>
          <p className="muted">
            {character.species} · {character.character_class} ·{" "}
            {character.background} · уровень {character.level}
          </p>
        </div>
        <div className="sheet-actions">
          <select
            value={character.id}
            aria-label="Выбор персонажа"
            disabled={pending}
            onChange={(event) => navigate(`/characters/${event.target.value}`)}
          >
            {characters.map((item) => (
              <option key={item.id} value={item.id}>
                {item.name}
              </option>
            ))}
          </select>
          <Link className="button ghost" to="/characters">
            К персонажам
          </Link>
        </div>
      </header>

      {error && <p className="alert error">{error}</p>}
      {actionError && <p className="alert error">{actionError}</p>}

      <div className="tabs sheet-tabs" role="tablist">
        {TABS.map((item) => (
          <button
            key={item.key}
            className={tab === item.key ? "tab active" : "tab"}
            type="button"
            role="tab"
            aria-selected={tab === item.key}
            onClick={() => {
              setTab(item.key);
              setActionError(null);
            }}
          >
            {item.label}
          </button>
        ))}
      </div>

      {tab === "overview" && (
        <section className="card">
          <CharacterOverview
            character={character}
            onAdjustHp={handleAdjustHp}
            disabled={pending}
            extra={
              <label className="check inspiration-check">
                <input
                  type="checkbox"
                  checked={character.inspiration}
                  disabled={pending}
                  onChange={(event) =>
                    void runUpdate({ inspiration: event.target.checked })
                  }
                />
                Вдохновение
                <small className="muted">
                  Флаг награды; тратится вручную
                </small>
              </label>
            }
          />
        </section>
      )}

      {tab === "inventory" && (
        <SheetListEditor
          title="Инвентарь"
          hint="Свободные заметки игрока: сервер проверяет только формат, а не правила SRD."
          fields={INVENTORY_FIELDS}
          rows={inventoryDraft}
          onRowsChange={setInventoryDraft}
          onSave={saveInventory}
          pending={pending}
          saveLabel="Сохранить инвентарь"
        />
      )}

      {tab === "spells" && (
        <SheetListEditor
          title="Заклинания"
          hint="Уровень 0 — заговор. Текст заметок не является расчётом механики."
          fields={SPELL_FIELDS}
          rows={spellDraft}
          onRowsChange={setSpellDraft}
          onSave={saveSpells}
          pending={pending}
          saveLabel="Сохранить заклинания"
        />
      )}

      {tab === "attacks" && (
        <SheetListEditor
          title="Атаки"
          hint="Описательные атаки: бонус и урон хранятся как текст и не бросаются сервером."
          fields={ATTACK_FIELDS}
          rows={attackDraft}
          onRowsChange={setAttackDraft}
          onSave={saveAttacks}
          pending={pending}
          saveLabel="Сохранить атаки"
        />
      )}
    </div>
  );
}

function SheetListEditor({
  title,
  hint,
  fields,
  rows,
  onRowsChange,
  onSave,
  pending,
  saveLabel,
}: {
  title: string;
  hint: string;
  fields: ListField[];
  rows: DraftRow[];
  onRowsChange: (rows: DraftRow[]) => void;
  onSave: (rows: DraftRow[]) => Promise<void>;
  pending: boolean;
  saveLabel: string;
}) {
  function updateCell(index: number, key: string, value: string) {
    onRowsChange(
      rows.map((row, rowIndex) =>
        rowIndex === index
          ? { ...row, values: { ...row.values, [key]: value } }
          : row,
      ),
    );
  }

  return (
    <section className="card">
      <h3>{title}</h3>
      <p className="muted small">{hint}</p>

      {rows.length === 0 ? (
        <p className="muted">Пока пусто. Добавьте первую строку.</p>
      ) : (
        <div className="sheet-table-wrap">
          <table className="sheet-table">
            <thead>
              <tr>
                {fields.map((field) => (
                  <th key={field.key}>{field.label}</th>
                ))}
                <th aria-label="Действия" />
              </tr>
            </thead>
            <tbody>
              {rows.map((row, index) => (
                <tr key={row.uid}>
                  {fields.map((field) => (
                    <td key={field.key}>
                      <input
                        type={field.type}
                        value={row.values[field.key] ?? ""}
                        min={field.min}
                        max={field.max}
                        maxLength={field.maxLength}
                        disabled={pending}
                        onChange={(event) =>
                          updateCell(index, field.key, event.target.value)
                        }
                      />
                    </td>
                  ))}
                  <td>
                    <button
                      className="button ghost danger"
                      type="button"
                      disabled={pending}
                      onClick={() =>
                        onRowsChange(
                          rows.filter(
                            (_row, rowIndex) => rowIndex !== index,
                          ),
                        )
                      }
                    >
                      Удалить
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      <div className="button-row">
        <button
          className="button ghost"
          type="button"
          disabled={pending || rows.length >= MAX_SHEET_ROWS}
          onClick={() => onRowsChange([...rows, makeRow(fields)])}
        >
          Добавить строку
        </button>
        <button
          className="button primary"
          type="button"
          disabled={pending}
          onClick={() => void onSave(rows)}
        >
          {pending ? "Сохраняем..." : saveLabel}
        </button>
      </div>
    </section>
  );
}
