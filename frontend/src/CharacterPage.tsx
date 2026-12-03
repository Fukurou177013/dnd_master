import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";

import { api, ApiError } from "./api";
import { CharacterForm, draftFromCharacter, emptyDraft } from "./CharacterForm";
import { CharacterOverview, clampHp } from "./CharacterOverview";
import type {
  CharacterCreatePayload,
  CharacterOptions,
  CharacterSummary,
  CharacterUpdatePayload,
} from "./types";

function errorMessage(error: unknown): string {
  return error instanceof ApiError
    ? error.message
    : "Не удалось выполнить запрос";
}

export function CharacterPage() {
  const [options, setOptions] = useState<CharacterOptions | null>(null);
  const [characters, setCharacters] = useState<CharacterSummary[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [creating, setCreating] = useState(false);
  const [createError, setCreateError] = useState<string | null>(null);
  const [createKey, setCreateKey] = useState(0);

  const [editingId, setEditingId] = useState<string | null>(null);
  const [savingEdit, setSavingEdit] = useState(false);
  const [editError, setEditError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [nextOptions, nextCharacters] = await Promise.all([
        api.characterOptions(),
        api.characters(),
      ]);
      setOptions(nextOptions);
      setCharacters(nextCharacters);
    } catch (loadError) {
      setError(errorMessage(loadError));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  async function handleCreate(payload: CharacterCreatePayload) {
    setCreating(true);
    setCreateError(null);
    try {
      const created = await api.createCharacter(payload);
      setCharacters((previous) => [created, ...previous]);
      setCreateKey((previous) => previous + 1);
    } catch (createFailure) {
      setCreateError(errorMessage(createFailure));
    } finally {
      setCreating(false);
    }
  }

  async function handleUpdate(
    characterId: string,
    payload: CharacterUpdatePayload,
  ) {
    setSavingEdit(true);
    setEditError(null);
    try {
      const updated = await api.updateCharacter(characterId, payload);
      setCharacters((previous) =>
        previous.map((character) =>
          character.id === characterId ? updated : character,
        ),
      );
      setEditingId(null);
    } catch (updateFailure) {
      setEditError(errorMessage(updateFailure));
    } finally {
      setSavingEdit(false);
    }
  }

  async function handleAdjustHp(character: CharacterSummary, delta: number) {
    const next = clampHp(character, delta);
    if (next === character.current_hp) {
      return;
    }
    try {
      const updated = await api.updateCharacter(character.id, {
        current_hp: next,
      });
      setCharacters((previous) =>
        previous.map((item) => (item.id === character.id ? updated : item)),
      );
    } catch (hpFailure) {
      setError(errorMessage(hpFailure));
    }
  }

  async function handleDelete(characterId: string) {
    if (!window.confirm("Удалить персонажа и связанные кампании?")) {
      return;
    }
    try {
      await api.deleteCharacter(characterId);
      setCharacters((previous) =>
        previous.filter((character) => character.id !== characterId),
      );
    } catch (deleteError) {
      setError(errorMessage(deleteError));
    }
  }

  if (loading) {
    return <p className="muted">Загружаем лист персонажа...</p>;
  }

  return (
    <div className="page">
      <header className="page-header">
        <div>
          <p className="eyebrow">Шаг 1</p>
          <h2>Персонаж</h2>
          <p className="muted">
            Выберите стартовые опции SRD. Хиты, класс брони, скорость и навыки
            рассчитывает сервер.
          </p>
        </div>
      </header>

      {error && <p className="alert error">{error}</p>}

      <div className="two-column">
        <section className="card">
          <h3>Новый персонаж</h3>
          {!options ? (
            <p className="muted">Не удалось загрузить каталог опций.</p>
          ) : (
            <CharacterForm
              key={createKey}
              options={options}
              initial={emptyDraft(options)}
              submitLabel="Создать персонажа"
              pendingLabel="Создаём..."
              submitting={creating}
              error={createError}
              onSubmit={(payload) => void handleCreate(payload)}
            />
          )}
        </section>

        <section className="stack">
          <div className="card">
            <h3>Мои персонажи</h3>
            {characters.length === 0 ? (
              <p className="muted">
                Пока нет персонажей. Заполните форму слева, чтобы начать.
              </p>
            ) : (
              <div className="stack">
                {characters.map((character) => {
                  if (options && editingId === character.id) {
                    return (
                      <article key={character.id} className="sheet">
                        <header className="sheet-header">
                          <div>
                            <h4>Редактирование листа</h4>
                            <p className="muted small">{character.name}</p>
                          </div>
                        </header>
                        <CharacterForm
                          options={options}
                          initial={draftFromCharacter(character)}
                          submitLabel="Сохранить изменения"
                          pendingLabel="Сохраняем..."
                          submitting={savingEdit}
                          error={editError}
                          onSubmit={(payload) =>
                            void handleUpdate(character.id, payload)
                          }
                          onCancel={() => {
                            setEditingId(null);
                            setEditError(null);
                          }}
                        />
                      </article>
                    );
                  }
                  return (
                    <CharacterSheet
                      key={character.id}
                      character={character}
                      onEdit={() => {
                        setEditingId(character.id);
                        setEditError(null);
                      }}
                      onDelete={() => void handleDelete(character.id)}
                      onAdjustHp={(delta) => handleAdjustHp(character, delta)}
                    />
                  );
                })}
              </div>
            )}
          </div>
        </section>
      </div>
    </div>
  );
}

function CharacterSheet({
  character,
  onEdit,
  onDelete,
  onAdjustHp,
}: {
  character: CharacterSummary;
  onEdit: () => void;
  onDelete: () => void;
  onAdjustHp: (delta: number) => Promise<void>;
}) {
  return (
    <article className="sheet">
      <header className="sheet-header">
        <div>
          <h4>{character.name}</h4>
          <p className="muted small">
            {character.species} · {character.character_class} ·{" "}
            {character.background} · уровень {character.level}
          </p>
        </div>
        <div className="sheet-actions">
          <Link className="button primary" to={`/characters/${character.id}`}>
            Открыть лист
          </Link>
          <button className="button ghost" type="button" onClick={onEdit}>
            Редактировать
          </button>
          <button
            className="button ghost danger"
            type="button"
            onClick={onDelete}
          >
            Удалить
          </button>
        </div>
      </header>

      <CharacterOverview character={character} onAdjustHp={onAdjustHp} />
    </article>
  );
}
