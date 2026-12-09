# План: Фаза 2 — структурированный каталог SRD

**Статус:** реализован коммитами `b37ec54`, `dbb56db`, `d8cfded`; файл оставлен как история.
**Актуальный roadmap:** `docs/ROADMAP.md`.
**Дата:** 2026-12-08.
**Основа:** roadmap `.kilo/plans/1796308298028-retrieval-relevance-and-roadmap.md` §4, под-план
`1796312581079-stabilization-and-degeneration-guard.md` §103, `docs/ARCHITECTURE.md` §10,
`AGENTS.md`.

## 0. Состояние Git на 2026-12-08 (проверено, в т.ч. `git ls-remote origin`)

Условие «если никаких проблем нет» **не выполнено**: найдены две проблемы гигиены.
Обе не затрагивают код и вынесены в шаг 0; план составлен, поскольку они устраняются
отдельным явным разрешением пользователя.

| Проверка | Результат |
|---|---|
| Все изменения закоммичены | Да: `git status` — `nothing to commit, working tree clean` |
| Ветки слиты | Да: `git branch -a --merged main` возвращает все ветки; незавершённых наработок нет |
| Локальные «мёртвые» ветки | Нет: единственная локальная ветка — `main` |
| Stash / теги | Нет (`git stash list`, `git tag -l` пусты) |
| **Запушено** | **Нет:** `main` впереди `origin/main` на 1 коммит `72a7920` («Уточнил статус исторических планов в карте документов», правка `docs/README.md`). Реальный `refs/heads/main` на origin = `fdddbc6` |
| **«Мёртвые» удалённые ветки** | **Есть 6**, все полностью слиты в `main`: `answer-degeneration-guard`, `character-sheet-inspiration`, `feature/character-sheet`, `feature/game-master-next-steps`, `merge-17-11-2026`, `retrieval-relevance-threshold` |

`refs/pull/1..4` на origin — служебные ссылки GitHub, не «мёртвые» ветки и не удаляются вручную.
`origin/merge-17-11-2026` в под-плане A8 помечен «не трогать без проверки» — проверка пройдена:
`7efe9e1` является предком `main`.

### Шаг 0 (до создания ветки, требует отдельного явного разрешения)

0.1. `git push origin main` — опубликовать `72a7920`.
0.2. Удалить 6 слитых удалённых веток (`git push origin --delete <ветка>`), сверив список заново.
0.3. Повторить `git status -sb`, `git branch -a`, `git ls-remote origin`, убедиться, что `main`
синхронизирован и лишних веток нет.

Ограничение `AGENTS.md`: коммит, пуш, слияние, PR и удаление веток — только после явной просьбы;
принятие плана таким разрешением не является. В Plan Mode мутирующие команды не выполняются.

## 1. Цель и границы

Сделать структурированный каталог предметов/доспехов/снаряжения/заклинаний SRD каноническим
справочником: данные в Git, публичный API, пикер на листе персонажа и вычисляемые на сервере
атаки из оружия. Один этап, одна ветка от синхронизированного `main` (например `srd-catalog-phase2`).

**Зафиксированные решения:**

| № | Решение |
|---|---|
| 1 | Вся Фаза 2 в одном этапе (выбор пользователя). |
| 2 | `derived_attacks` — **вычисляемое поле** ответа `GET /characters/{id}`; `character_attacks` остаётся описательным, схема атак не меняется (решение №5 плана 1796308298028 подтверждено). |
| 3 | Magic Items A–Z (`requires_attunement`, редкость, цена) — вторым шагом, **вне этого этапа**. |
| 4 | Канонические английские `name`, русские подписи категорий/свойств, `name_ru` nullable (решение №3 плана). |
| 5 | Сохранить атрибуцию CC BY 4.0; не переиспользовать `srd_chunks`. |

**Инварианты:** механика только на сервере; все запросы персонажей/кампаний фильтруются по
`user_id`; `client_message_id`, advisory-lock, политика контента и журнал сообщений не трогаем;
секреты и текст игрока не логируем; новых зависимостей и новых переменных `.env` нет.

## 2. Подтверждённые факты о коде (проверено в этой сессии)

- Корпус `backend/data/srd/srd-5.2.1.md` есть локально, но загитнорен
  (`backend/data/srd/.gitignore`: `*` / `!.gitignore`). Якоря парсера подтверждены:
  `# Equipment` 6013, `## Weapons` 6031, `## Armor` 6186, `## Adventuring Gear` 6506,
  `### Level 1 Bard Spells` 1862, `# Magic Items` 15728, `## Magic Items A-Z` 16049.
- `backend/data/catalog/` не существует → JSONL надо **закоммитить**: в CI корпуса нет,
  пересобрать каталог там нельзя.
- `proficiency_bonus(level) = 2 + (level-1)//4` — `app/rules/character_options.py:219`;
  `data.proficiency_bonus` уже пишется при создании (`:593`).
- Образец эндпоинта: `app/api/v1/rules.py:22-27` — `GET /rules/character-options` за `CurrentUser`.
- `CharacterItem`: `app/models/character.py:107-131` (`position`, `name`, `quantity`, `notes`).
- Схемы листа: `app/schemas/character.py:90-156` — `CharacterItemIn`, `CharacterItemPublic`,
  `CharacterSheetUpdate`, `CharacterPublic`, `CharacterSummary`.
- `_replace_items` (`app/services/characters.py:107-117`) **заменяет список целиком** →
  `catalog_item_id` обязан возвращаться клиентом при каждом `PATCH`.
- Frontend: `frontend/src/types.ts` (`InventoryItem` 108, `Character` 149,
  `CharacterSheetUpdatePayload` 285), `api.ts`, `CharacterSheetPage.tsx`.
- pytest строит схему из metadata, а не из миграций (`ARCHITECTURE.md` §9) → данные каталога в
  тесты должны приходить из переиспользуемого загрузчика, а не только из data-миграции.

## 3. Задачи (в порядке выполнения)

### 3.1 Ветка

`git switch -c srd-catalog-phase2 main` — только после шага 0.

### 3.2 Парсер и данные

`backend/app/scripts/parse_catalog.py` (по образцу `app/scripts/import_srd.py`, dev-time инструмент):

- Читает 4 якоря: таблицы Weapons/Armor/Adventuring Gear и списки `### Level N <Class> Spells`.
- Пишет **детерминированные** JSONL в `backend/data/catalog/` (например `equipment.jsonl`,
  `spells.jsonl`), по одной записи на строку: `category`, `name` (каноническое английское),
  `name_ru` nullable, `level`/`school` для заклинаний, `properties` JSONB (`damage`, `mastery`,
  `cost`, `weight`, `finesse`, `requires_attunement`), стабильный `chunk_key`, `license` с
  атрибуцией CC BY 4.0.
- Повторный запуск даёт байтово идентичные файлы; при отсутствии/смене якорей падает с понятной
  ошибкой, а не молча выдаёт пустой каталог.
- JSONL и парсер **коммитятся**; `srd-5.2.1.md` остаётся вне Git.

### 3.3 Схема БД и миграция Alembic

- Новая модель `CatalogItem` (`app/models/catalog.py`), таблица `catalog_items`: `id` UUID PK,
  `category`, `name`, `name_ru` nullable, `level` SmallInt nullable, `school` nullable,
  `properties` JSONB, `chunk_key` уникален, `license`. **Без `VECTOR(1024)` и HNSW** — это не
  `srd_chunks`; поиск по каталогу `ILIKE`/префикс, embeddings не вызываются.
- В `character_items` добавить `catalog_item_id` UUID nullable, FK → `catalog_items.id`
  `ON DELETE SET NULL` (`app/models/character.py:107`).
- Одна миграция: создать таблицу и колонку. **Данные миграция не сидит** (pytest строит схему из
  metadata). Проверить `uv run alembic upgrade head` на отдельной БД.

### 3.4 Загрузчик

`backend/app/scripts/import_catalog.py`: читает закоммиченные JSONL, идемпотентный upsert по
`chunk_key`; логирует только счётчики и служебные названия. Вынести переиспользуемую функцию
`load_catalog(db, rows)`, чтобы тесты сидили фикстурные строки без обращения к файлам корпуса.
Задокументировать шаг развёртывания: после `alembic upgrade head` запустить импорт, иначе
`GET /rules/catalog` отдаёт пустой список.

### 3.5 API `GET /rules/catalog?category=&q=&limit=`

- В `app/api/v1/rules.py` по образцу `/character-options`, за `CurrentUser` (`del current_user`).
- `category` — whitelist; `q` — `ILIKE`/префикс по `name` и `name_ru`; `limit` 1..100
  (default 20), детерминированный порядок. Пустой каталог → `200` и `[]`, не ошибка.
- Pydantic-ответ в `app/schemas/` (`CatalogItemPublic` и обёртка): отдавать типизированные поля,
  не сырой дамп `properties`. Владелец не нужен, но эндпоинт за `get_current_user` для
  единообразия.
- Никаких вызовов embeddings и изменений `run_turn`/`game_master.py`.

### 3.6 `derived_attacks` (вычисляемое поле, без новой таблицы)

- Серверная функция в `app/rules/` (`derive_attacks(character)`): для строк `character_items` со
  связанным оружием каталога `attack_bonus = proficiency_bonus + ability_modifier`
  (STR или DEX по свойству `finesse` из `properties`), `damage` — из `properties.damage`.
  Брать `data.proficiency_bonus`, для legacy-строк без него — fallback `proficiency_bonus(level)`
  из `character_options.py:219`.
- Добавить `derived_attacks` в `CharacterPublic` (`app/schemas/character.py:147`), заполнять на
  пути ответа `GET /characters/{id}`. `CharacterSummary`/`GET /characters` не меняется.
- `character_attacks` и его схема не меняются.

### 3.7 Контракт `PATCH` и `catalog_item_id`

- Добавить `catalog_item_id: uuid.UUID | None = None` в `CharacterItemIn` и `CharacterItemPublic`
  (`app/schemas/character.py:103,116`); `_replace_items` (`characters.py:107`) копирует его в строку.
- Валидировать переданные id: неизвестный → `422` с русским сообщением; `None` допустим
  (ручные строки, существующие строки остаются с NULL).
- **Риск:** замена списка целиком теряет связь, если клиент не прислал id. Mitigation: фронтенд
  всегда возвращает id при сохранении + регрессионный тест «id переживает повторный PATCH»;
  задокументировать обратную совместимость со старыми клиентами.

### 3.8 Frontend

- `frontend/src/types.ts`: `CatalogItem`, `CatalogQuery`, `DerivedAttack`; расширить
  `InventoryItem`/`InventoryItemInput`/`Character` полями `catalog_item_id` и `derived_attacks`.
- `frontend/src/api.ts`: `getCatalog(params)` → `GET /rules/catalog`.
- `frontend/src/CharacterSheetPage.tsx`: пикер «добавить из каталога» в секции инвентаря
  (поиск по категории/имени, подставляет `name`/`quantity`/`catalog_item_id`) и read-only блок
  `derived_attacks` в секции атак. При сохранении полного списка передавать `catalog_item_id`
  обратно. Без новых UI-библиотек.

### 3.9 Тесты (fake-провайдеры, реальная `dnd_test` с pgvector)

- Новый `backend/tests/test_catalog.py`: парсер на фикстурных таблицах, детерминизм JSONL,
  идемпотентный `load_catalog`, фильтры/лимит/пустой каталог/`401` API, валидация `name`/`category`.
- `derived_attacks`: кинжал (Finesse) → бонус от DEX; без Finesse → STR; нет связанных предметов →
  `[]`; legacy `data` без `proficiency_bonus` → fallback.
- `PATCH`: `catalog_item_id` переживает повторный PATCH; неизвестный id → `422`; ручная строка с
  `null` → ок; `GET /characters` (сводка) без изменений.
- Существующие ~238 тестов остаются зелёными; имя `test_character_options_catalog`
  (`test_characters.py:258`) относится к character-options — не переименовывать, новые тесты
  назвать отдельно.

### 3.10 Документация и проверки

- Обновить `docs/ARCHITECTURE.md` **в той же задаче**: §3 (новые модель/скрипты), §5 (новый
  эндпоинт + `derived_attacks`), §6 (`catalog_items`, `catalog_item_id`), §7 (каталог —
  канонический справочник; атаки считает сервер; embeddings для каталога не используются),
  §8 (явно отметить: новых переменных нет), §9 (новые тесты), §10 (снять «каталога нет»,
  зафиксировать отложенные Magic Items A–Z), §11 (строки «куда смотреть»).
- `.env` и `.env.example` не трогать; `docs/README.md` не трогать; коммит, пуш, PR, слияние —
  только после отдельного явного разрешения.
- Команды: `uv run ruff check app`, `uv run pytest -q`, `uv run alembic upgrade head` (из `backend`),
  `npm.cmd run lint`, `npm.cmd run build` (из `frontend`).
- Ручная проверка на живой БД: выполнить импорт, открыть лист, добавить Dagger из каталога,
  увидеть `derived_attacks`, проверить `GET /rules/catalog?q=dagger`; убедиться, что нарративный
  ход мастера не вызывает embeddings и что `sources` не изменились.

## 4. Риски и режимы отказа

- Корпус не в Git → JSONL обязателен в коммите; парсер — только dev-time; тесты и CI не должны
  требовать `srd-5.2.1.md`.
- Каталог не загружен после миграции → API отдаёт `[]`, `derived_attacks` — `[]`; это описанный
  шаг развёртывания, не ошибка.
- `PATCH` полным списком теряет `catalog_item_id` → регрессионный тест и обязательный echo на
  фронтенде.
- Переиспользование `srd_chunks` запрещено: у неё `VECTOR(1024)` + HNSW и иное назначение.
- Атрибуция CC BY 4.0 обязательна в JSONL и в поле `license`.
- Русский `q` против английского `name` → `ILIKE` по обоим полям и `name_ru`; кросс-языкового
  retrieval здесь нет.
- Смена версии SRD ломает якоря → парсер падает явно, а не выдаёт пустой каталог.
- `ON DELETE SET NULL` при удалении записи каталога: атаки исчезают, битых FK нет.
- Логи — только счётчики и служебные имена; без текста игрока, системного промпта, секретов.

## 5. Откат

Откатить ветку/коммит; Alembic-downgrade удаляет колонку `catalog_item_id` и таблицу
`catalog_items`; JSONL убрать из Git; фронтенд вернуть к ручному листу. `character_attacks`
не менялся → ручные строки не теряются. Мягкий откат без downgrade: выставить
`catalog_item_id = NULL` у всех строк — `derived_attacks` станет пустым.

## 6. Критерии готовности

Все пять проверок зелёные; `docs/ARCHITECTURE.md` свёрена с кодом; ручной сценарий с Dagger
проходит; секреты в логи не попали; до слияния `git status -sb` чист, ветка удалена только после
явного разрешения.

## 7. Исторический срез: что было вне области

Актуальный порядок следующих фаз — в `docs/ROADMAP.md`. Ниже — срез на момент плана.

1. **Фаза 3** — лист: валюта cp/sp/ep/gp/pp, `equipped`/`attuned`, лимит ≤3 настроенных
   предметов, слоты заклинаний «класс + уровень» на сервере, компактный `_format_character`.
2. **Magic Items A–Z** — второй шаг Фазы 2: `requires_attunement`, редкость, цены.
3. **Combat engine** — броски атаки/урона, структурированное состояние сцены, преимущество от
   вдохновения; сейчас попадание `Eldritch Blast` описывается нарративно без d20.
4. Открытые вопросы плана 1796308298028 §6 (списание валюты, где хранить слоты) — к Фазе 3.
5. Полный RU-перевод каталога, fail-closed модерация, смена провайдера.
6. Шаг 0 (пуш `72a7920` и удаление 6 мёртвых веток) — только по явному разрешению.
