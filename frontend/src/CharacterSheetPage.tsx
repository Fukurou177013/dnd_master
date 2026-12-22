import { useCallback, useEffect, useRef, useState } from "react";
import type { ReactNode } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";

import { api, ApiError } from "./api";
import { CharacterOverview } from "./CharacterOverview";
import type {
  CatalogCategory,
  CatalogItem,
  Character,
  CharacterAttackInput,
  CharacterSheetUpdatePayload,
  CharacterSpellInput,
  CharacterSummary,
  DerivedAttack,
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
  type: "text" | "number" | "readonly";
  min?: number;
  max?: number;
  maxLength?: number;
  wide?: boolean;
}

interface DraftRow {
  uid: string;
  values: Record<string, string>;
}

const MAX_SHEET_ROWS = 100;
const NAME_MAX_LENGTH = 120;
const NOTES_MAX_LENGTH = 1000;
const DAMAGE_MAX_LENGTH = 100;

const CATEGORY_LABELS: Record<CatalogCategory, string> = {
  weapon: "Оружие",
  armor: "Доспехи",
  gear: "Снаряжение",
  spell: "Заклинания",
};

const INVENTORY_CATEGORIES: CatalogCategory[] = ["weapon", "armor", "gear"];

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
  { key: "casting_time", label: "Время сотворения", type: "readonly" },
  { key: "range", label: "Дистанция", type: "readonly" },
  { key: "components", label: "Компоненты", type: "readonly" },
  { key: "duration", label: "Длительность", type: "readonly" },
  { key: "concentration", label: "Концентрация", type: "readonly" },
  {
    key: "description",
    label: "Описание",
    type: "readonly",
    wide: true,
  },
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

function numberValue(value: string | undefined, fallback = 0): number {
  const trimmed = (value ?? "").trim();
  if (trimmed === "") {
    return fallback;
  }
  const parsed = Number(trimmed);
  return Number.isFinite(parsed) ? parsed : fallback;
}

function makeRow(fields: ListField[], values: Record<string, string> = {}) {
  const initial: Record<string, string> = { ...values };
  for (const field of fields) {
    if (initial[field.key] === undefined) {
      initial[field.key] = "";
    }
  }
  return { uid: crypto.randomUUID(), values: initial };
}

function toInventoryRows(character: Character): DraftRow[] {
  return character.inventory.map((item) =>
    makeRow(INVENTORY_FIELDS, {
      name: item.name,
      quantity: String(item.quantity),
      notes: item.notes ?? "",
      catalog_item_id: item.catalog_item_id ?? "",
      source: item.source,
    }),
  );
}

function catalogSpellValues(item: CatalogItem | null): Record<string, string> {
  const properties = item?.properties;
  let concentration = "";
  if (item !== null) {
    concentration = properties?.concentration ? "Да" : "Нет";
  }
  return {
    casting_time: properties?.casting_time ?? "",
    range: properties?.range ?? "",
    components: properties?.components ?? "",
    duration: properties?.duration ?? "",
    concentration,
    description: properties?.description ?? "",
  };
}

function toSpellRows(character: Character): DraftRow[] {
  return character.spells.map((spell) =>
    makeRow(SPELL_FIELDS, {
      name: spell.name,
      level: String(spell.level),
      notes: spell.notes ?? "",
      catalog_item_id: spell.catalog_item_id ?? "",
      ...catalogSpellValues(spell.catalog),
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
  const spellDraftRef = useRef(spellDraft);
  useEffect(() => {
    spellDraftRef.current = spellDraft;
  }, [spellDraft]);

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
    const requestCharacterId = character.id;
    setPending(true);
    setActionError(null);
    try {
      const updated = await api.updateCharacterSheet(
        requestCharacterId,
        payload,
      );
      if (updated.id !== activeCharacterIdRef.current) {
        return null;
      }
      setCharacter(updated);
      setCharacters((previous) =>
        previous.map((item) => (item.id === updated.id ? updated : item)),
      );
      return updated;
    } catch (updateFailure) {
      if (activeCharacterIdRef.current === requestCharacterId) {
        setActionError(errorMessage(updateFailure));
      }
      return null;
    } finally {
      setPending(false);
    }
  }

  async function saveInventory(rows: DraftRow[]) {
    const inventory: InventoryItemInput[] = rows
      .filter(
        (row) =>
          row.values.source !== "granted" &&
          (row.values.name ?? "").trim().length > 0,
      )
      .map((row) => ({
        name: (row.values.name ?? "").trim(),
        quantity: numberValue(row.values.quantity, 1),
        notes: nullableText(row.values.notes),
        catalog_item_id: row.values.catalog_item_id
          ? row.values.catalog_item_id
          : null,
      }));
    const updated = await runUpdate({ inventory });
    if (updated) {
      setInventoryDraft(toInventoryRows(updated));
    }
  }

  function addCatalogItem(item: CatalogItem) {
    const manualCount = inventoryDraft.filter(
      (row) => row.values.source !== "granted",
    ).length;
    if (manualCount >= MAX_SHEET_ROWS) {
      setActionError(
        `В инвентаре уже ${MAX_SHEET_ROWS} ручных строк — лимит листа исчерпан.`,
      );
      return;
    }
    setInventoryDraft((rows) => [
      ...rows,
      makeRow(INVENTORY_FIELDS, {
        name: item.name,
        quantity: "1",
        notes: "",
        catalog_item_id: item.id,
        source: "manual",
      }),
    ]);
    setActionError(null);
  }

  async function addCatalogSpell(item: CatalogItem) {
    const requestCharacterId = activeCharacterIdRef.current;
    const limitMessage = `В списке заклинаний уже ${MAX_SHEET_ROWS} строк — лимит листа исчерпан.`;
    if (spellDraftRef.current.length >= MAX_SHEET_ROWS) {
      setActionError(limitMessage);
      return;
    }
    let detailed: CatalogItem;
    try {
      detailed = await api.catalogItem(item.id);
    } catch {
      detailed = item;
    }
    if (activeCharacterIdRef.current !== requestCharacterId) {
      return;
    }
    if (spellDraftRef.current.length >= MAX_SHEET_ROWS) {
      setActionError(limitMessage);
      return;
    }
    const row = makeRow(SPELL_FIELDS, {
      name: detailed.name,
      level: String(detailed.level ?? 0),
      notes: "",
      catalog_item_id: detailed.id,
      ...catalogSpellValues(detailed),
    });
    setSpellDraft((rows) =>
      rows.length >= MAX_SHEET_ROWS ? rows : [...rows, row],
    );
    setActionError(null);
  }

  async function saveSpells(rows: DraftRow[]) {
    const spells: CharacterSpellInput[] = rows
      .filter((row) => (row.values.name ?? "").trim().length > 0)
      .map((row) => ({
        name: (row.values.name ?? "").trim(),
        level: numberValue(row.values.level),
        notes: nullableText(row.values.notes),
        catalog_item_id: row.values.catalog_item_id
          ? row.values.catalog_item_id
          : null,
      }));
    const updated = await runUpdate({ spells });
    if (updated) {
      setSpellDraft(toSpellRows(updated));
    }
  }

  async function saveAttacks(rows: DraftRow[]) {
    const attacks: CharacterAttackInput[] = rows
      .filter(
        (row) =>
          (row.values.name ?? "").trim().length > 0 &&
          (row.values.damage ?? "").trim().length > 0,
      )
      .map((row) => ({
        name: (row.values.name ?? "").trim(),
        attack_bonus: numberValue(row.values.attack_bonus),
        damage: (row.values.damage ?? "").trim(),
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
          <p className="muted small">
            Хиты, кости хитов, ячейки заклинаний и спасброски от смерти
            отслеживает сервер: они меняются через ходы в кампании (атаки,
            заклинания, отдых), а не кнопками листа.
          </p>
        </section>
      )}

      {tab === "inventory" && (
        <SheetListEditor
          title="Инвентарь"
          hint="Строки «выдано сервером» принадлежат серверу: их нельзя менять или удалять. Сохраняются только ручные строки."
          fields={INVENTORY_FIELDS}
          rows={inventoryDraft}
          onRowsChange={setInventoryDraft}
          onSave={saveInventory}
          pending={pending}
          saveLabel="Сохранить инвентарь"
          extra={
            <CatalogPicker
              categories={INVENTORY_CATEGORIES}
              disabled={pending}
              onAdd={addCatalogItem}
            />
          }
        />
      )}

      {tab === "spells" && (
        <SheetListEditor
          title="Заклинания"
          hint="Уровень 0 — заговор. Время, дистанция, компоненты, длительность и описание берутся из каталога SRD; текст заметок не является расчётом механики."
          fields={SPELL_FIELDS}
          rows={spellDraft}
          onRowsChange={setSpellDraft}
          onSave={saveSpells}
          pending={pending}
          saveLabel="Сохранить заклинания"
          extra={
            <CatalogPicker
              categories={["spell"]}
              disabled={pending}
              onAdd={addCatalogSpell}
            />
          }
        />
      )}

      {tab === "attacks" && (
        <SheetListEditor
          title="Атаки"
          hint="Бонус и урон хранятся как текст и используются сервером при атаках в кампании (например «атакую кинжалом»)."
          fields={ATTACK_FIELDS}
          rows={attackDraft}
          onRowsChange={setAttackDraft}
          onSave={saveAttacks}
          pending={pending}
          saveLabel="Сохранить атаки"
          extra={<DerivedAttackList attacks={character.derived_attacks ?? []} />}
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
  extra,
}: {
  title: string;
  hint: string;
  fields: ListField[];
  rows: DraftRow[];
  onRowsChange: (rows: DraftRow[]) => void;
  onSave: (rows: DraftRow[]) => Promise<void>;
  pending: boolean;
  saveLabel: string;
  extra?: ReactNode;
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
      {extra}

      {rows.length === 0 ? (
        <p className="muted">Пока пусто. Добавьте первую строку.</p>
      ) : (
        <div className="sheet-table-wrap">
          <table className="sheet-table sheet-table--editor">
            <thead>
              <tr>
                {fields.map((field) => (
                  <th key={field.key}>{field.label}</th>
                ))}
                <th aria-label="Действия" />
              </tr>
            </thead>
            <tbody>
              {rows.map((row, index) => {
                const locked = row.values.source === "granted";
                const catalogLocked = Boolean(row.values.catalog_item_id);
                return (
                  <tr key={row.uid}>
                    {fields.map((field) => (
                      <td key={field.key}>
                        {field.type === "readonly" ? (
                          <span
                            className={
                              field.wide
                                ? "sheet-readonly sheet-readonly--wide"
                                : "sheet-readonly"
                            }
                            title={row.values[field.key] ?? ""}
                          >
                            {row.values[field.key] || "—"}
                          </span>
                        ) : (
                          <input
                            type={field.type}
                            value={row.values[field.key] ?? ""}
                            min={field.min}
                            max={field.max}
                            maxLength={field.maxLength}
                            disabled={
                              pending ||
                              locked ||
                              (catalogLocked &&
                                (field.key === "name" ||
                                  field.key === "level"))
                            }
                            onChange={(event) =>
                              updateCell(index, field.key, event.target.value)
                            }
                          />
                        )}
                      </td>
                    ))}
                    <td>
                      {locked ? (
                        <span className="badge">выдано сервером</span>
                      ) : (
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
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}

      <div className="button-row">
        <button
          className="button ghost"
          type="button"
          disabled={
            pending ||
            rows.filter((row) => row.values.source !== "granted").length >=
              MAX_SHEET_ROWS
          }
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

function catalogCategoryLabel(category: CatalogCategory): string {
  return CATEGORY_LABELS[category];
}

function catalogItemDetails(item: CatalogItem): string[] {
  const properties = item.properties;
  if (item.category === "spell") {
    const level =
      item.level === 0 ? "заговор" : `уровень ${item.level ?? "?"}`;
    return [
      level,
      item.school,
      properties.casting_time,
      properties.concentration ? "концентрация" : null,
    ].filter((value): value is string => Boolean(value));
  }
  return [properties.damage, properties.cost].filter(
    (value): value is string => Boolean(value),
  );
}

function CatalogPicker({
  categories,
  onAdd,
  disabled,
}: {
  categories: CatalogCategory[];
  onAdd: (item: CatalogItem) => void | Promise<void>;
  disabled: boolean;
}) {
  const [category, setCategory] = useState<CatalogCategory | "">(
    categories[0] ?? "",
  );
  const [query, setQuery] = useState("");
  const [items, setItems] = useState<CatalogItem[]>([]);
  const [searching, setSearching] = useState(false);
  const [searched, setSearched] = useState(false);
  const [searchError, setSearchError] = useState<string | null>(null);
  const requestRef = useRef(0);

  function resetResults() {
    requestRef.current += 1;
    setItems([]);
    setSearched(false);
    setSearchError(null);
    setSearching(false);
  }

  async function search() {
    const token = ++requestRef.current;
    setSearching(true);
    setSearchError(null);
    try {
      const result = await api.catalog({
        category: category || undefined,
        q: query.trim() || undefined,
        limit: category ? 20 : 100,
      });
      if (token !== requestRef.current) {
        return;
      }
      setItems(
        result.items
          .filter((item) => categories.includes(item.category))
          .slice(0, 20),
      );
      setSearched(true);
    } catch (failure) {
      if (token === requestRef.current) {
        setSearchError(errorMessage(failure));
      }
    } finally {
      if (token === requestRef.current) {
        setSearching(false);
      }
    }
  }

  return (
    <div className="catalog-picker">
      <h4>Добавить из каталога SRD</h4>
      <div className="button-row">
        <select
          value={category}
          aria-label="Категория каталога"
          disabled={disabled || searching}
          onChange={(event) => {
            resetResults();
            setCategory(event.target.value as CatalogCategory | "");
          }}
        >
          {categories.length > 1 && (
            <option value="">Все категории</option>
          )}
          {categories.map((key) => (
            <option key={key} value={key}>
              {CATEGORY_LABELS[key]}
            </option>
          ))}
        </select>
        <input
          value={query}
          placeholder="Название (англ.)"
          aria-label="Поиск по каталогу"
          maxLength={120}
          disabled={disabled || searching}
          onChange={(event) => {
            resetResults();
            setQuery(event.target.value);
          }}
          onKeyDown={(event) => {
            if (event.key === "Enter") {
              event.preventDefault();
              void search();
            }
          }}
        />
        <button
          className="button ghost"
          type="button"
          disabled={disabled || searching}
          onClick={() => void search()}
        >
          {searching ? "Ищем..." : "Найти"}
        </button>
      </div>
      {searchError && <p className="alert error">{searchError}</p>}
      {searched && items.length === 0 && (
        <p className="muted small">
          Ничего не найдено. Каталог мог не быть импортирован на сервере.
        </p>
      )}
      {items.length > 0 && (
        <ul className="catalog-results">
          {items.map((item) => (
            <li key={item.id}>
              <span>
                {item.name}
                <small className="muted">
                  {" "}
                  {catalogCategoryLabel(item.category)}
                  {catalogItemDetails(item).map((detail, index) => (
                    <span key={`${detail}-${index}`}> · {detail}</span>
                  ))}
                </small>
              </span>
              <button
                className="button ghost"
                type="button"
                disabled={disabled || searching}
                aria-label={`Добавить ${item.name}`}
                onClick={() => void onAdd(item)}
              >
                Добавить
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

const DERIVED_ABILITY_LABELS: Record<DerivedAttack["ability"], string> = {
  strength: "Сила",
  dexterity: "Ловкость",
  intelligence: "Интеллект",
  wisdom: "Мудрость",
  charisma: "Харизма",
};

function DerivedAttackList({ attacks }: { attacks: DerivedAttack[] }) {
  return (
    <div className="derived-attacks">
      <h4>Атаки из каталога (рассчитано сервером)</h4>
      {attacks.length === 0 ? (
        <p className="muted small">
          Связанных с каталогом атак нет. Добавьте оружие в инвентарь или
          заклинание с броском атаки в список заклинаний и сохраните лист.
        </p>
      ) : (
        <div className="sheet-table-wrap">
          <table className="sheet-table">
            <thead>
              <tr>
                <th>Название</th>
                <th>Тип</th>
                <th>Бонус</th>
                <th>Урон</th>
                <th>Характеристика</th>
                <th>Черты</th>
              </tr>
            </thead>
            <tbody>
              {attacks.map((attack, index) => (
                <tr
                  key={`${attack.catalog_item_id ?? attack.name}-${index}`}
                >
                  <td>{attack.name}</td>
                  <td>{attack.kind === "spell" ? "Заклинание" : "Оружие"}</td>
                  <td>
                    {attack.attack_bonus >= 0 ? "+" : ""}
                    {attack.attack_bonus}
                  </td>
                  <td>{attack.damage}</td>
                  <td>{DERIVED_ABILITY_LABELS[attack.ability]}</td>
                  <td>{attack.applied_feats?.join(", ") || "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
