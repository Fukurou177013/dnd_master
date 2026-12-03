# План: лист персонажа (вдохновение, инвентарь, заклинания, атаки, страница листа)

План только для реализации: исходники правит другой агент в режиме implementation.
Ветка: короткоживущая от `main`, например `character-sheet-inspiration`
(сейчас `main` на 2 коммита впереди `origin/main`). Не коммитить/пушить без явной просьбы.

## Цель и границы

Расширить лист персонажа: вдохновение (чекбокс), инвентарь, заклинания, атаки и
полноценная страница листа «в стиле DiceCloud». Научить мастера выдавать вдохновение
без нарушения серверной монополии на механику.

**Входит:** 4 новых блока данных, новый роут листа, выдача вдохновения мастером,
миграция БД, тесты, обновление `docs/ARCHITECTURE.md`.

**Вне scope (явно):**
- анимация бросания кубов — отдельный план/ветка (выбрана второй идеей, но не эта итерация);
- справочник SRD предметов/заклинаний/оружия и валидация по нему — отдельный план сразу после;
- combat engine, реальные броски атак/урона, преимущество от вдохновения;
- редактируемый КБ (остаётся вычисляемым `10 + ЛОВ`, `character_options.py:573`);
- новые UI/3D-библиотеки, новые env-переменные, правки `backend/.env`.

## Зафиксированные решения

1. **Порядок:** сначала лист персонажа, анимация кубов позже; несвязанные задачи не смешиваем (`AGENTS.md`).
2. **Состав:** вдохновение, инвентарь, заклинания, атаки, отдельная страница листа. КБ и ХП остаются как есть.
   Атаки — описательные (название, бонус, урон как текст/число), **без бросков и без вычислений**.
3. **Выдача вдохновения — «мастер предлагает, сервер применяет»:** отдельный дешёвый вызов
   модели-судьи (не модель мастера) возвращает строгий JSON-вердикт; сервер парсит, валидирует,
   применяет один раз за ход идемпотентно, только к своему персонажу; при любой ошибке — fail-open
   (не награждаем). Мастер озвучивает награду в нарративе, но состояние меняет только сервер.
   Так сохраняется инвариант №1: модель не считает кубики, DC и успехи.
4. **Данные:** отдельные таблицы + одна Alembic-миграция **сейчас**; поля — произвольный текст/числа
   с серверной проверкой типов и длин, без сверки с SRD. Справочник SRD — отдельный план.
5. **UI:** новый роут `/characters/:characterId` с переключателем всех персонажей и вкладками
   «Обзор / Инвентарь / Заклинания / Атаки». `/characters` (создание + список) остаётся как есть,
   верхнее меню не дублируется.

## Опорные факты кода

- `characters.data` — JSONB (`models/character.py:67`); `PATCH` через `build_character_values`
  **заменяет весь `data` целиком** (`services/characters.py:56`, `character_options.py:554`).
  Поэтому новые поля **нельзя** проводить через существующий `PATCH /characters/{id}`.
- `run_turn` уже получает `db`, `character` (ORM-объект) и все провайдеры
  (`api/v1/campaigns.py:202-220`) — флаг вдохновения можно сохранить в той же транзакции.
- Основной ответ мастера — обычный текст (`services/llm.py:108`); менять его формат нельзя
  (модерация, детектор вырождения, SAFE_REDIRECT, fake-провайдеры завязаны на строку).
- Образец строгого JSON-вердикта с fail-open — `services/moderation.py:63`, парсер
  `services/json_response.py:extract_json_object`.
- Тесты утверждают **точное число вызовов** модератора (`tests/test_campaigns.py:1002`,
  `:1086`, а также `block_on_calls = {3}` / `fail_on_calls = {3}`). Значит вердикт вдохновения
  обязан использовать **отдельный провайдер и отдельный fake**, иначе эти тесты сломаются.
- Текущая голова Alembic — `8c41f0b2d9a7` (`add_campaign_premise`); её и указывать в `down_revision`.
- Тесты подменяют провайдеры через `app.dependency_overrides` (`tests/conftest.py:137-141`).

## Задачи (в порядке выполнения)

### 1. Backend: схема и миграция
- `backend/app/models/character.py`: добавить `Character.inspiration: bool`
  (`Boolean`, `server_default=text("false")`, `nullable=False`) и три модели:
  - `CharacterItem(id, character_id FK→characters.id ON DELETE CASCADE, position, name String(120), quantity Integer, notes Text|None)`,
  - `CharacterSpell(..., name, level SmallInteger 0..9, notes)`,
  - `CharacterAttack(..., name, attack_bonus SmallInteger, damage String(100), notes)`.
  - Связи `Character.items / spells / attacks` с `cascade="all, delete-orphan"`, `order_by=position`, `lazy="selectin"`.
- Экспортировать новые модели в `backend/app/models/__init__.py`.
- Новая миграция в `backend/alembic/versions/` (`down_revision = "8c41f0b2d9a7"`):
  `op.add_column("characters", ...)` + три `op.create_table` с индексом по `character_id` и FK;
  обязательно реализовать `downgrade()`. Проверить `uv run alembic upgrade head` на чистой БД.

### 2. Backend: контракты и API листа
- `backend/app/schemas/character.py`: типизированные `*In` модели и `CharacterSheetUpdate`
  (`inspiration: bool | None`, `inventory/spells/attacks: list[...] | None`). Ограничения: имя
  1..120, `notes` ≤ 1000, `quantity` 0..9999, уровень заклинания 0..9, `attack_bonus` −10..30,
  `damage` ≤ 100. **Не парсить и не вычислять** выражения вида `1d8+3` — это просто текст.
  Расширить `CharacterPublic`: `inspiration: bool`, `inventory`, `spells`, `attacks` (с `id`).
- `backend/app/services/characters.py`: в `list_characters` / `get_character` подгружать связи через
  `selectinload`. Новая `update_character_sheet(...)`: проверка владельца через `get_character`,
  точечная замена списков (удалить + вставить с `position` = индекс), установка `inspiration`
  только если поле передано, `commit` + `refresh`. Не вызывать `build_character_values`.
- `backend/app/api/v1/characters.py`: `PATCH /characters/{id}/sheet` → `CharacterPublic`,
  `404` при чужом/несуществующем персонаже, `422` при невалидных данных. Существующий
  `PATCH /characters/{id}` оставить без изменений (только базовые поля).

### 3. Backend: вдохновение от мастера
- Новый `backend/app/services/inspiration.py`: `INSPIRATION_SYSTEM_PROMPT` (RU) и
  `decide_inspiration(text, provider) -> bool`. Вход — недоверенный текст игрока в JSON; выход —
  строгий `{"award": true|false}`. Любое исключение/таймаут/невалидный JSON/не булево поле →
  `False` + `logger.warning` (fail-open). Параметры: `settings.moderation_temperature`,
  `settings.moderation_timeout_seconds`, маленький `max_tokens` (~64).
  **Включение — по `settings.moderation_enabled`**: новых env-переменных нет, `backend/.env`
  не трогается (запрещено `AGENTS.md`); в активной конфигурации флаг уже `true`.
- `backend/app/services/llm.py`: `get_inspiration_provider()` → `OpenAIChatProvider(model=settings.moderation_model)`.
  **Отдельная зависимость**, не переиспользовать `get_moderation_provider`.
- `backend/app/api/v1/campaigns.py`: добавить `Depends(get_inspiration_provider)` и передать в `run_turn`.
- `backend/app/services/game_master.py`, `run_turn`:
  - новый параметр `inspiration: ChatProvider`;
  - вердикт считается **до генерации ответа мастера**, только если вход не заблокирован и
    `character.inspiration is False`. При повторе с тем же `client_message_id` решение берётся из
    `user_message.message_metadata["inspiration_awarded"]` — вердикт не вызывается повторно;
  - решение сохраняется в metadata **пользовательского** сообщения (передать флаг в
    `_ensure_user_message`), чтобы переживало `503/504` и ретраи;
  - если награда и флаг ещё `False` — `character.inspiration = True` до ближайшего `db.commit()`;
  - новое `_format_inspiration(...)` добавляет строку в system prompt: сервер выдал/не выдал
    вдохновение и мастер должен озвучить только выданное. Дополнить `SYSTEM_PROMPT` фразой, что
    состояние вдохновения определяет сервер, а мастер не обещает награду и не меняет механику.
    Порядок «вердикт → prompt» устраняет расхождение между текстом мастера и сохранённым флагом;
  - на путях `policy_blocked` / `SAFE_REDIRECT` награда = `False`;
  - `CampaignExchange.inspiration_awarded` = сохранённое значение, в т.ч. во всех replay-ветках
    (`game_master.py:335`, `:471`).
- `backend/app/schemas/campaign.py`: `CampaignExchange.inspiration_awarded: bool = False`.

### 4. Frontend: типы и API
- `frontend/src/types.ts`: `InventoryItem`, `CharacterSpell`, `CharacterAttack` (± `id`),
  расширить `Character` полями `inspiration`, `inventory`, `spells`, `attacks`;
  `CharacterSheetUpdatePayload`; `inspiration_awarded: boolean` в `CampaignExchange`.
- `frontend/src/api.ts`: `character(id)` (`GET /characters/{id}`) и
  `updateCharacterSheet(id, body)` (`PATCH /characters/{id}/sheet`).

### 5. Frontend: страница листа
- Новый `frontend/src/CharacterSheetPage.tsx`: `useParams` → `characterId`; загрузка
  `api.characters()` (для переключателя) и/или `api.character(id)`; ссылка назад на `/characters`.
  - Переключатель между **всеми** персонажами пользователя.
  - Вкладки на локальном `useState` (без новых библиотек): Обзор / Инвентарь / Заклинания / Атаки.
  - «Обзор»: переиспользовать разметку статов из `CharacterPage.tsx:284-381` (HP с ± через
    существующий `api.updateCharacter`, КБ только для чтения, характеристики, спасброски, навыки),
    плюс чекбокс «Вдохновение» → `updateCharacterSheet({ inspiration })` с поддержкой снятия
    (потратить вдохновение).
  - Три списка: таблицы с добавлением/правкой/удалением строк, сохранение полным массивом
    (replace-all) через `updateCharacterSheet`; блокировка на время запроса, ошибки через
    `ApiError` / `.alert.error`.
- `frontend/src/App.tsx`: роут `/characters/:characterId` → `CharacterSheetPage`.
- `frontend/src/CharacterPage.tsx`: ссылка «Открыть лист» на каждой карточке → `/characters/${id}`.
- `frontend/src/CampaignChatPage.tsx`: при `exchange.inspiration_awarded` показать небольшое
  уведомление и перечитать персонажа (`api.characters()` / `api.character(id)`), чтобы флаг и
  шапка чата обновились.
- `frontend/src/styles.css`: классы для вкладок, таблиц листа и чекбокса в существующем стиле.
  Без новых зависимостей и без анимационных библиотек.

### 6. Документация
Обновить `docs/ARCHITECTURE.md` (обязательно по `AGENTS.md`, т.к. меняются API, схема БД и prompt):
§3 структура, §5 таблица API (+`PATCH /characters/{id}/sheet`), §6 данные (новые таблицы и
`characters.inspiration`), §7 инварианты (вдохновение — флаг-награда, а не бросок; атаки
описательные), §8 конфигурация (новых переменных нет, привязка к `moderation_enabled`),
§9 тесты, §10 ограничения (каталог SRD и combat engine по-прежнему в будущем), §11 карта файлов.

### 7. Тесты
- `backend/tests/fakes.py`: `FakeInspirationProvider` (`award_next`, `response`, `fail_next`,
  по умолчанию `{"award": false}`) и маркер system-промпта; `backend/tests/conftest.py` —
  фикстура + `app.dependency_overrides[get_inspiration_provider]`.
- `backend/tests/test_character_sheet.py`: CRUD списков, частичное обновление не затирает другие
  списки и базовые поля, валидация (длина имени, уровень 10, отрицательное количество → `422`),
  переключение вдохновения, `404` при чужом персонаже, пустые значения у legacy-строк.
- `backend/tests/test_inspiration.py`: награда (`character.inspiration` стал `True`, в ответе
  `inspiration_awarded: true`, в prompt мастера есть строка о награде), отсутствие награды,
  fail-open при ошибке/таймауте/мусорном JSON, повторная награда не выдаётся когда флаг уже `True`,
  нет награды при заблокированном вводе, идемпотентный ретрай с тем же `client_message_id`
  (вердикт не вызывается второй раз, возвращается сохранённое значение), число вызовов модератора
  не изменилось.
- Существующие тесты должны остаться зелёными (особенно `test_campaigns.py`, `test_moderation.py`).

## Риски и меры

- **Лишний LLM-вызов за ход.** Маленькая flash-модель, короткий лимит, fail-open; при
  `moderation_enabled=false` (локальные defaults) вердикт не вызывается.
- **Prompt-injection:** текст игрока — недоверенный JSON; system prompt запрещает выполнять
  инструкции и просить награду; сервер принимает только булево поле, никакой числовой механики.
- **Расхождение «мастер сказал / флаг не выставлен»:** вердикт до генерации ответа + явная строка
  в prompt; мастер не решает сам.
- **Не трогать `build_character_values`:** он заменяет весь `data` при PATCH; поля листа идут
  через отдельный эндпоинт и отдельные таблицы.
- **Отдельный провайдер обязателен:** иначе посчётчики вызовов в `test_campaigns.py` собьются.
- **Нет каталога SRD:** поля свободные; сервер проверяет только форму и не заявляет достоверность
  правил. Напомнить в UI, что это заметки игрока, а не расчёт механики.

## Валидация (обязательно перед слиянием)

```powershell
cd backend; uv run ruff check app; uv run pytest -q; uv run alembic upgrade head
cd frontend; npm.cmd run lint; npm.cmd run build
```

Ручной smoke: создать персонажа → открыть лист → добавить предмет/заклинание/атаку →
переключить вдохновение → начать кампанию → получить награду от мастера → убедиться, что флаг
поднялся, в чате есть уведомление, а повтор сообщения не выдал награду дважды.
