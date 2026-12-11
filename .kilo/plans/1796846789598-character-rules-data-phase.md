# План этапа: структурированные данные правил персонажа (ROADMAP §4.1, п. 1 §4.6)

## 1. Цель и границы

Перенести правила создания персонажа из констант `backend/app/rules/character_options.py`
в канонический каталог по образцу `catalog_items`, сделать все выборы персонажа
серверно-валидируемыми и машиночитаемыми, выдавать стартовое снаряжение и валюту сервером.

Берётся весь §4.1. Вне этапа (не реализовывать):
- поведение состояний, концентрации, отдыха, смертельных спасбросков (§4.3) — только данные;
- боевой движок, инициатива, атаки по AC, урон (§4.4);
- классовые ресурсы, слоты заклинаний, подклассовые особенности как механика,
  мультиклассирование, эпические дары (§4.5) — только данные/проверка выбора;
- полный слой проверок, сценарные DC, контест-проверки (§4.2);
- Magic Items A–Z, отдельный экран боя, fail-closed модерация.

## 2. Состояние на момент плана

- `main` чист, `main == origin/main`, последний коммит `d556995` (канонический roadmap);
  ветка `srd-catalog-phase2` полностью влита, расхождений нет.
- `catalog_items` + `GET /rules/catalog` уже есть (475 строк JSONL), загружаются отдельной
  командой `uv run python -m app.scripts.import_catalog`; каталог предметов не меняем.
- Правила персонажа сейчас: словари `SPECIES_SPEEDS`, `SPECIES_DARKVISION`,
  `CLASS_HIT_DICE`, `CLASS_SAVING_THROWS`, `BACKGROUND_SKILLS`,
  `BACKGROUND_ABILITY_SCORES`, `CLASS_SKILL_CHOICES`, `CLASS_SKILL_COUNTS` в
  `character_options.py`; `build_character_values` (`app/services/characters.py:78,97`)
  и `character_options()` (`app/api/v1/rules.py:31`) синхронные, без БД.
- Head миграций `d4a7c2e9f610`; CI (`ci.yml`) гоняет `alembic upgrade head` и `pytest`,
  но не запускает lifespan приложения; `conftest.py` создаёт схему из metadata и
  перед каждым тестом делает `TRUNCATE TABLE users, srd_chunks, catalog_items CASCADE`.
- Все существующие персонажи/кампании — тестовые данные: терять их можно, backfill не нужен.

## 3. Зафиксированные решения

1. Новый каталог правил = **отдельная таблица + закоммиченный JSONL**; `catalog_items`
   и `GET /rules/catalog` не трогаем. Выборы отдаёт расширенный
   `GET /rules/character-options`.
2. Выборы персонажа хранятся каноническими ключами в `characters.data` (JSONB),
   без новых колонок под выборы; `species`/`character_class`/`background` остаются
   каноническими именами.
3. Стартовое снаряжение **и** валюта выдаются сервером по классу/предыстории из
   каталога правил; валюта в `data.currency`, не принимается от клиента. Списание валюты
   при добавлении предмета через `CatalogPicker` **не делаем** (вне этапа).
4. Выданные сервером строки инвентаря хранятся отдельно (`character_items.source`),
   `PATCH /characters/{id}/sheet` заменяет только ручные строки и не может стереть
   выданное. Клиент не присылает готовый инвентарь как доверенные данные.
5. Производные значения считаются из каталога правил, словари вариантов SRD из
   `character_options.py` удаляются; fallback на константы нет.
6. Каталог правил загружается **при старте backend из JSONL** в lifespan; отдельная
   команда импорта для него не нужна. Если загрузка не удалась — приложение не
   поднимается с понятной ошибкой (fail-fast), а не работает по старому.
7. Валидация выбора по связям и условиям из каталога: подвид↔вид, подкласс↔класс/уровень,
   черта↔уровень/ASI/prerequisites, языки и владения из разрешённых наборов;
   нарушение — `422` с русским сообщением.
8. Фронтенд: форма и лист под новые правила (селекторы подвида/подкласса/черт, показ
   валюты и пассивных эффектов, пометка выданных строк), без отдельного экрана боя.

Решения плана по форме контракта (вытекают из п. 2–4 и инварианта «клиенту не доверяем»):
- клиент передаёт выбранные ключи в `data.rule_selections`
  (`subspecies`, `subclass`, `feats`, `languages`) — как сегодня `data.skill_proficiencies`;
- серверные ключи `data.rule_options`, `data.currency`, `data.passive_effects` и все
  производные значения вычищаются из клиентского `data` и перезаписываются сервером;
- `PATCH /sheet` в поле `inventory` принимает только ручные строки; в ответе — полный
  список (выданные + ручные) с новым полем `source`.

## 4. Порядок работ

Создать короткоживущую ветку от `main` (например `character-rules-data-phase`),
не коммитить/пушить/создавать PR без явной просьбы.

1. **Данные и парсер.** `backend/data/rules/character_rules.jsonl` (в Git, LF,
   `json.dumps(sort_keys=True, ensure_ascii=False)`), `backend/app/scripts/parse_rules.py`
   — dev-time разбор локального корпуса `backend/data/srd/srd-5.2.1.md` по якорям
   `# Character Creation` (865), `### Starting Equipment` (1265), `# Classes` (1481),
   `## Character Backgrounds` (5497), `## Character Species` (5575), `# Feats` (5829),
   `# Equipment` (6013), `# Rules Glossary` (13830, состояния `[Condition]`).
   Строгая проверка ожидаемого объёма по категориям, отказ без якорей/таблиц,
   проверка дублей `chunk_key`, детерминированная запись, `read_rules` с пересчётом
   `chunk_key`. Корпус gitignored и отсутствует в CI ⇒ JSONL — канонический источник.
2. **Схема.** Модель `RuleOption` в `backend/app/models/rules.py`, экспорт в
   `app/models/__init__.py` и явный импорт в `alembic/env.py`; новая миграция от
   `d4a7c2e9f610` (симметричные `upgrade`/`downgrade`, именованные ограничения):
   таблица `rule_options` + колонка `character_items.source` (`granted`/`manual`,
   default `manual`).
3. **Загрузка и индекс.** `backend/app/scripts/import_rules.py`: `load_rules(db, rows,
   prune=False)` — идемпотентный upsert по `chunk_key` по образцу
   `import_catalog.py:21-78`; `load_rules_files(path)`. В `app/main.py:13-21` lifespan
   до `yield` грузит JSONL через `SessionLocal()` и логирует счётчики, при ошибке —
   fail-fast. `app/services/rules_catalog.py`: `get_rules_index(db)` (одна выборка
   `select(RuleOption)`, без кеша в памяти) + функции валидации связей/prerequisites.
4. **Правила персонажа.** Переписать `app/rules/character_options.py`:
   `character_options(rules)` и `build_character_values(values, *, rules, existing=None)`
   читают `RulesIndex`; удалить словари вариантов SRD. Оставить формулы и общие
   константы, используемые `services/dice.py`, `rules/intent.py`, `rules/attacks.py`
   (`ability_modifier`, `proficiency_bonus`, `ABILITIES`, `ABILITY_LABELS`,
   `SKILL_ABILITIES`, `STANDARD_ARRAY`, `POINT_BUY_*`, `ability_generation_options`) —
   это игровая математика, а не выборы; не трогать поток хода.
   Эффекты каталога: `speed`, `darkvision`, `resistance`, `languages`,
   `skill_proficiency`, `weapon/armor/tool_proficiency`, `saving_throw`, `hit_die`,
   `background_feature`, `starting_currency`, `starting_equipment`, `resource_table`.
   Применять только эффекты, влияющие на уже существующие производные значения;
   новую механику (AC от доспехов, преимущество, активные эффекты состояний) не вводить.
5. **API и сервисы.**
   - `app/api/v1/rules.py:28-33`: `GET /rules/character-options` получает `DbSession`,
     отдаёт прежний контракт плюс `subspecies`, `subclasses`, `feats`, `languages`,
     `starting_equipment`; сохранить проверку `401` до обращения к БД.
   - `app/services/characters.py`: в `create_character`/`update_character` получить
     `rules = await get_rules_index(db)` и передать в `build_character_values`;
     `create_character` в той же транзакции создаёт `source="granted"` строки инвентаря
     и `data.currency` из каталога правил, разрешая `catalog_item_id` через
     `select(CatalogItem)` по имени/категории из `catalog_items`.
   - `update_character_sheet` (`characters.py:146-174`): `_replace_items` меняет только
     `source="manual"`; выданные строки сохраняются, позиции/порядок ответа детерминированы
     (сначала выданные, затем ручные по `position`).
   - `app/schemas/character.py`: `CharacterItemPublic.source`, `data` в
     `CharacterCreate`/`CharacterUpdate` остаётся `dict`, серверные ключи вычищаются;
     `CharacterRulesError` → `422` с русским текстом (обработчик уже есть в
     `api/v1/characters.py:65,107`).
   - Проверить, что `derived_attacks` (`app/rules/attacks.py`) и `_format_character`
     (`app/services/game_master.py:203-217`) не ломаются; при необходимости добавить
     в prompt только машиночитаемые пассивки без выдуманной механики.
6. **Фронтенд.** `frontend/src/types.ts` (новые части `CharacterOptions`, `CharacterData`,
   `InventoryItem.source`, `data.rule_selections`), `api.ts` (типы контракта),
   `CharacterForm.tsx` (селекторы подвида/подкласса/черт/языков с фильтрацией по
   родителю и уровню, отправка `data.rule_selections`), `CharacterOverview.tsx`
   (валюта, скорость, тёмное зрение, сопротивления, языки, владения),
   `CharacterSheetPage.tsx` (бейдж «выдано сервером», запрет удаления выданных строк,
   `saveInventory` шлёт только ручные), `styles.css` по минимуму.
7. **Тесты.** `backend/tests/test_rules_catalog.py` (или расширение существующих) и
   правка `backend/tests/conftest.py`, `test_characters.py`, `test_character_sheet.py`.
8. **Документация.** `docs/ARCHITECTURE.md`, `docs/ROADMAP.md`, `AGENTS.md`
   (раздел «Текущее состояние»).

## 5. Контракт данных (что именно реализовать)

`rule_options`: `id` UUID, `category` String(32) индекс, `key` String(120),
`name` String(120), `name_ru` nullable, `properties` JSONB, `chunk_key` String(64)
уникальный индекс, `license` String(50), `created_at`; уникальность `(category, key)`.
Категории: `species`, `subspecies`, `background`, `class`, `subclass`, `feat`,
`condition`, `equipment_pack`, `resource_table`. В каждой строке `properties.attribution`
(строка `SRD_ATTRIBUTION` из `parse_catalog.py:15-21`), `license="CC BY 4.0"`,
`chunk_key = sha256("<category>|<key>")`, `parent_key` для подвидов/подклассов,
`effects`, `prerequisites`, `level_requirement`, `starting_equipment`/`starting_currency`.
`condition` и `resource_table` — данные без поведения и без отдельного endpoint
(пригодятся в §4.3/§4.5).

`characters.data`: `rule_options` (канонические ключи вида/подвида/предыстории/класса/
подкласса/черт/языков), `currency` (`{"gp","sp","cp"}`), `passive_effects`
(нормализованная карта эффектов), `rule_selections` не сохраняется как доверенное —
сохраняются только провалидированные ключи; существующие `ability_score_method`,
`background_ability_bonus`, `ability_modifiers`, `proficiency_bonus`, `initiative`,
`passive_perception`, `skill_proficiencies`, `skill_modifiers`, `saving_throws`,
`species_speed`, `darkvision` пересчитываются из эффектов каталога.

## 6. Крайние случаи, отказы и риски

- Старт без БД/с битым JSONL: fail-fast с понятной ошибкой (осознанный trade-off
  п. 3.6; `/health` раньше работал без БД). Новых переменных `.env` и зависимостей нет.
- `catalog_items` может быть пуст (импорт предметов — отдельный шаг, CI очищает таблицу):
  если предмет стартового набора не найден, **не выдумывать** строку, залогировать
  warning, пропустить её, персонажа и валюту всё равно создать; тест на этот исход.
- Тесты не запускают lifespan (`ASGITransport`): загружать JSONL правил в
  `pytest_sessionstart` после `_create_schema()` тем же `load_rules`, а
  `clean_database` **не** должен TRUNCATE `rule_options`; тесты не мутируют строки правил.
- `PATCH /sheet` меняет контракт (клиент шлёт только ручные строки): обновить тесты
  `test_character_sheet.py` и фронтенд вместе; выданные строки нельзя стереть,
  `validate_catalog_ids` и лимит 100 строк сохраняются для ручных строк.
- `GET /rules/character-options` стал DB-backed: проверить `401` без сессии и
  деградацию при пустом `rule_options` (fail-fast старта делает её недостижимой в бою,
  но тесты контракта обязательны).
- Legacy-строки персонажей и тесты на них (`test_characters.py:620-728`): данные
  disposable, backfill не нужен; тесты переписать под загруженный каталог, а не
  сохранять fallback на константы.
- Не ломать инварианты: кубик/модификаторы/DC/урон считает сервер, LLM не источник
  правил; все запросы персонажей/кампаний фильтруются по `user_id`;
  `client_message_id` идемпотентен; секреты и `.env` не логируются;
  `start.bat` и команда `import_catalog` остаются прежними.

## 7. Валидация

Обязательные локальные проверки (из `AGENTS.md`):
`uv run ruff check app`, `uv run pytest -q`, `uv run alembic upgrade head`,
`npm.cmd run lint`, `npm.cmd run build`; успешный CI не отменяет их.

Новые/обновлённые тесты:
- парсер: детерминизм LF, ожидаемые объёмы по категориям, отказ без якорей и при
  несовпадении счётчиков, дубли `chunk_key`, `read_rules` с пересчётом ключа;
- `load_rules`: идемпотентность/prune; загрузка при старте с пустым/битым файлом
  → ошибка; `get_rules_index`;
- `GET /rules/character-options`: `401`, новый контракт, данные из БД;
- создание/PATCH: валидные выборы, `422` на неизвестный подвид/подкласс/черту/язык,
  нарушение связи «подвид↔вид», недоступный по уровню подкласс/черта, русский текст ошибки;
  производные значения (HP, скорость, тёмное зрение, навыки, спасброски) из каталога;
- стартовая валюта и выданные предметы со ссылкой на `catalog_items`,
  пропуск отсутствующих предметов без выдумывания, `derived_attacks` по выданному оружию;
- `PATCH /sheet`: выданные строки не стираются, `data.currency` не поддаётся подмене
  клиентом, частичные обновления и `404` по-прежнему работают;
- регрессия: существующие тесты потока хода, идемпотентности, модерации, retrieval
  и каталога предметов остаются зелёными; тесты используют `FixedRollGenerator`
  и fake-провайдеры, реальный ключ не нужен.

Ручная проверка: `start.bat`, `GET /rules/character-options` содержит новые ключи,
создание персонажа с валидным и невалидным выбором, в листе видны валюта, пассивки
и выданные предметы, сохранение инвентаря их не теряет.

Документация после реализации:
- `docs/ARCHITECTURE.md`: §3 структура, §5 API (`GET /rules/character-options`
  DB-backed, новая семантика `PATCH /sheet`), §6 данные (`rule_options`,
  `character_items.source`, ключи `characters.data`), §7 инварианты (каталог правил
  каноничен, грузится при старте; валюта/выданный инвентарь серверные), §8 конфигурация
  (без новых `.env`), §9 тесты, §10 ограничения, §11 карта изменений;
- `docs/ROADMAP.md`: §2 добавить сделанный этап, §3 убрать закрытые ограничения,
  §4.1 отметить «Сделано», §5.2 снять вопрос «кто задаёт стартовые деньги и списывать
  ли валюту» (сервер задаёт, списания нет), оставить открытыми слоты заклинаний и экран боя;
- `AGENTS.md`: обновить «Текущее состояние».

## 8. Явно вне области / открытые вопросы

- Где хранить слоты заклинаний (§5.2) — решается в фазе §4.5.
- Нужен ли отдельный структурированный экран боя (§5.2) — решается в фазе §4.4.
- Полный русский перевод каталога, Magic Items A–Z, мультиклассирование, эпические дары,
  fail-closed модерация, смена провайдера — по прежнему «Позже».
