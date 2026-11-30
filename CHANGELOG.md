# Changelog

## Unreleased — T-515 browser and legacy connection boundary (draft)

- Production legacy credential and browser mutation routes restricted to operators. Exact HTTPS probe host and cookie-domain boundary checks. Real mobile browser login remains a separate provider-evidence gate.

## Unreleased — T-515 client Telegram login (draft)

- Isolated five-minute Telegram initial login wizard, scoped flow and final encrypted save, no blind retries. Legacy production client login denied. Flag off by default; live provider acceptance pending.

## Unreleased — T-517 installable Web app (draft)

- Manifest and install controls for admin/client; network-first app navigation with public offline page only. No private API caching, background replay, push or real device acceptance. Feature off by default.

## Unreleased — T-515 initial client API connections (draft)

- Client-owned Telegraph/Instagram token entry, validation before atomic encrypted save, actor generation fence and no existing connection overwrite. Default off; other platforms remain assisted.

## 2026-11-28 — T-409 fresh MFA step-up and enrollment audit (draft)

- Invitation issue/renew/revoke and recovery issuance recheck password and consume a fresh factor in the business writer transaction; failures roll back factor consumption. Owner enrollment/replacement persists a secret-free event atomically with the generation change.
- Remaining sensitive settings, external operations and integrated UI retain their own release gates.

## 2026-11-28 — T-409 local owner MFA enrollment (draft)

- Encrypted TOTP secret and hashed one-use backup codes; local interactive enrollment or replacement revokes prior sessions. Enrolled owners require a factor at login, unenrolled production owners are denied.
- Serialized TOTP/backup consumption; legacy login UI accepts a code. Fresh MFA step-up for sensitive actions, durable full operator audit and new UX integration remain release blockers.

## 2026-11-28 — T-409 server-side logout (draft)

- Logout advances the authenticated generation atomically before clearing the cookie; stale logout cannot invalidate a newer generation. All devices of that account and outstanding recovery tokens are invalidated; unrelated accounts unaffected.
- Legacy browser pages retain authenticated state on logout request failure and offer retry. In-flight protected mutation fences, MFA, integrated UX and rollout remain open.

## 2026-11-27 — T-409 CSRF (draft)

- Same-origin proof endpoint, HttpOnly browser nonce and session-bound HMAC; all unsafe HTTP methods checked before handler. Explicit production HTTPS origin; cross-site and sibling-origin requests refused.
- Shared browser helper for current admin/client/account pages, including XHR media upload. No automatic replay. New UX stack integration and browser acceptance remain pending.

## 2026-11-27 — T-409 authentication admission and cookie policy (draft)

- Persistent admission before password verification: IP 5/15 min, subject 20/hour, family 300/15 min; no raw IP/login/token stored. Successful attempts count too. Production mode requires HTTPS and rate limiting; HTTPS always uses Secure cookie.
- Credential route validation returns generic errors without input echo. CSRF, server-side logout and MFA are still release blockers.

## 2026-11-27 — T-408 owner support card (draft)

- Явный выбор профиля, серверная admin-only карточка, запись просмотра с actor/profile до ответа.
- Сохранённые подключения, аккаунты, модерация, счётчики расписания и 10 наблюдаемых результатов; без секретов, impersonation или мутаций настроек. Полный аудит support-изменений остаётся отдельной задачей.

## 2026-11-27 — T-407 owner invitations (draft)

- Новый профиль и приглашение создаются атомарно; хранится только SHA-256 токена, 24 часа, ротация/отзыв. Погашение и создание CLIENT в одной транзакции.
- Отдельная мобильная страница регистрации/восстановления и выдачи владельцем; токен в URL fragment, не HTTP query. По умолчанию регистрация выключена до T-409 и допуска.


## 2026-11-27 — T-402 in-app publication attention (draft)

- Недавние зафиксированные отказы, неподтверждённые результаты, необходимость повторного входа и другие предупреждения видны на главной клиента; переход в историю без мутаций.
- Ограничено последними 20 сохранёнными записями. Нет внешней доставки уведомлений, фонового polling, нового хранилища или автоповтора.

## 2026-11-27 — T-515 client connection preparation (draft)

- Клиент видит подробные инструкции мастера, ссылки из декларации, фильтры «Требуют внимания» и «Не подключены», предупреждения о сохранённых состояниях на главной.
- Только чтение профильных состояний; не меняет сессии, учётные данные или внешние площадки. Это не автоматический мониторинг, не push-уведомления и не самостоятельный мастер.

## Unreleased — T-406: owner-controlled client access recovery

- Только админ после повторного подтверждения своего пароля может выпустить
  15-минутный recovery-токен для client; новый пароль задаёт сам клиент.
- При успешной смене пароля атомарный CAS увеличивает `users.session_generation`: старые
  HMAC-cookie немедленно отвергаются, повторное погашение и гонка двух запросов не проходят.
- Контекст токена разделён с авторизационной cookie; администратор не может сбросить свой
  пароль через клиентский endpoint. Журнал фиксирует события без токенов и паролей.
- Alembic мигрирует существующих пользователей с нулевой версией сессий.

## 2026-11-27 — UX-02–08 (stacked draft validation, not release)

- UX-02/03: общие темы, навигация ролей, защита переходов и история браузера, реальные счётчики активного расписания профиля.
- UX-04: необязательный приблизительный предпросмотр текста, вложений и выбранных целей, без изменения отправки.
- UX-05: общий календарь день/неделя/месяц/список, фильтр статусов и профильная зона; legacy вынесен отдельно. Управление остаётся в существующих формах.
- UX-06: профильная read-only история плановых и наблюдаемых немедленных публикаций; устойчивый курсор при равных датах, отображение отдельных поканальных результатов без ложного общего успеха. Поиск только загруженных записей.
- UX-08: клиент видит состояния площадок и этапы подготовки, без ввода секретов; администратор различает ограничение и неизвестный статус, обычные действия в этих состояниях скрыты.
- Не завершены: полная единая история, создание/перенос непосредственно из календаря, общий редактор, self-service подключения, авторизация/tenant gates и поставка. Никаких изменений main, production или адаптеров.

## 2026-11-27 — UX-01 R3 (draft delivery candidate)

- Ревизия черновика связывается с durable operation reservation до отправки; повтор той же ревизии блокируется, включая stale tabs.
- Доказанный pre-effect отказ отличается от неизвестного результата; полный набор квитанций и proof проверяются перед снятием защиты, неполный итог сохраняет черновик.
- Canonical UTC строки сортируются по instant/ID, legacy wall-time slots сохраняются без угадывания зоны; route-smoke расширен.
- Независимая проверка пяти находок пройдена на validation SHA `83912d1`; не production release. Открытые критерии: [docs/UX01_DELIVERY.md](docs/UX01_DELIVERY.md).

## 2026-11-25 — T-215 (draft, первый серверный guard)

- Прямые клиентские действия (publish, retry, publish-now, PATCH, import commit) отклоняются при включённой модерации; создание поста на проверку остаётся доступным.
- Pending-пост нельзя вручную запустить или редактировать; отмена — CAS в CANCELLED, запись и медиа сохраняются. Claim возвращает результат и фиксирует свежий снимок.
- Клиентский экран показывает правила модерации и скрывает недопустимые действия. Неизвестная настройка блокирует отправку.

## 2026-11-20 — T-210: отдельный SUBMITTED и проверенная причина

- Журнал различает подтверждённый `done`, неподтверждённый `submitted`, выполняющийся `in_progress` и неуспех; фильтр «Требуют внимания» включает `submitted`.
- После исчерпания bounded verify у стены/канала ВК сохраняется типизированный `no_match`; неизвестные ошибки проверки не превращаются в выдуманную сетевую ошибку.
- `PublishService` фильтрует причины SUBMITTED через фиксированный allowlist до БД и ответа. Нет изменений retry, schema, breaker, credential fence или удаления медиа.

## 2026-11-22 — T-304: readiness и внешний мониторинг (source PR QA PASS; combined validation pending)

- R2 по независимому QA: readiness закрыт до успешного первого тика и повторно
  проверяет планировщик после DB I/O; монитор строго валидирует JSON и
  `IncompleteRead`; диагностика ошибок ограничена индексом, `LIMIT` и кэшем,
  её сбой не переводит живой сервис в 503. Миграция `t304_log_health_index`.

- Разделены `/health/live` (ответ живого HTTP) и `/health` (доступность SQLite,
  запущенный и прогрессирующий планировщик; fail-closed 503 при недоступности).
- Монотонный heartbeat и контроль последовательных ошибок тиков не влияют
  на планирование/публикации; агрегированная вспышка ошибок отдельно помечается,
  не создавая restart loop.
- Независимый от приложения скрипт проверки по HTTPS раз в минуту: одно
  Telegram-уведомление на смену состояния с повторами при неудачной доставке;
  учётные данные только в env. Доступность внешнего сервиса, доставки сообщений
  и время обнаружения должны быть подтверждены операторским drill на VPS.

## 2026-11-19 — safety fixes T-203-R2

- Подтверждённые ban/auth сохраняют Connection даже для legacy credential без строки подключения; INSERT и UPDATE защищены снимком credential blob.
- Проверка Connection и учёт попытки выполняются одним условным SQL-запросом; демотированный канал не меняет статус/счётчик публикации и освобождает неиспользованную lease.
- Детерминированные регрессии покрывают immediate/scheduled/manual, CLOSED/HALF_OPEN, новые и существующие публикации, stale credentials и конкурентные DONE/SUBMITTED.

## 2026-11-18 — persistent circuit breaker, доработка T-203-R1

- Единый guard для immediate, scheduled и manual retry: подключение → breaker/lease → попытка.
- Типизированные FloodWait/HTTP 429 открывают breaker сразу; подтверждённый ban блокирует подключение без таймера.
- Атомарная HALF_OPEN lease, fencing результатов по epoch, явное отклонение устаревших конкурентных сбоев.
- Истёкшая проба помещается в карантин; SUBMITTED не закрывает breaker и не пересылается.
- Ошибки площадок сохраняются как безопасные категории; deferred-ретрай не теряет снимок публикации.
- Интеграционная проверка включает T-209 retention и T-202 credential CAS; контракт CB-01…CB-18 — `docs/T-203-R1.md`.

## 2026-11-18 — T-207: безопасные SQLite snapshots (смержен в main)

- `scripts/sqlite_backup.py`: консистентный SQLite online backup (WAL), CLI `backup/verify/restore`;
  восстановление только в новый файл, без перезаписи существующей БД.
- HMAC-манифест, SHA256, fingerprint внешнего `VAULT_KEY`, приватные права,
  ротация только собственных пар. Ключ не попадает в бэкап.
- `tests/ops/test_sqlite_backup.py`: WAL, restore, wrong key, tamper, no-clobber,
  ротация, права. Операторский drill на копии реальных данных ещё требуется.

## 2026-11-18 — диагностика медиа-хранилища (T-213; смержена в main)

- Добавлена команда `python -m crosspost.media.diagnostics`: отчёт по каталогам,
  размерам, ссылкам SQLite и кандидатам в orphan без изменения файлов и БД.
- Вывод в текстовом или JSON-формате; симлинки не обходятся, ошибка структуры
  БД/JSON приводит к остановке. Кандидаты **не подлежат автоматическому удалению**.
- Одиннадцать синтетических тестов; реальный запуск на операторской базе ожидает smoke.

## 2026-11-11 — отключено автоудаление медиа (T-209)

- Все пути удаления медиа (финализация в executor, retry, cancel, PATCH, reject, publish_now)
  перестали удалять файлы. Медиа накапливается до ручной чистки (T-214).
- Тест на каждый путь: падает при возврате вызова `cleanup_media`.

## 2026-11-18 — Health-check сессий и fail-closed dispatch (T-202)

- `sessions/health.py`: `HealthChecker` — фоновый asyncio.Task, периодически проверяет LIVE-подключения
  по всем профилям. Временные сбои сети → состояние сохраняется (`confirmed_dead=False`).
  `confirmed_dead=True` → атомарный blob-CAS (`set_needs_relogin_if_live`). BANNED никогда не перезаписывается.
- `db/profile_repo.py`: `get_credential_with_blob` — единый согласованный снимок (plaintext + raw blob).
  `set_needs_relogin_if_live` — один SQL `UPDATE WHERE EXISTS(blob=snapshot)`, без отдельного SELECT.
- `orchestrator/adapter_factory.py`: fail-closed — `needs_relogin` или `banned` → `build_profile_adapter`
  возвращает None без попытки публикации.
- `web/app.py`: `HealthChecker` запускается в lifespan; флаг `HEALTH_CHECK_ENABLED`, интервал `HEALTH_CHECK_POLL_SECONDS`.
- Внешние исключения в `run_forever`/`run_once`/`_check_profile` логируются только как `type(exc).__name__` (без трейсбека).
- Тесты (39 новых): мёртвая сессия, временный сбой, бан, fail-closed dispatch, изоляция профилей,
  VK shared session, отмена, изоляция ошибок, Telegraph 429/5xx, Instagram 5xx/token_error,
  Telegram network error, browser network error, ScheduledExecutor retry, blob-CAS (5 сценариев), outer-loop secret sanitization (2).
- Итог: 1161 passed, 0 failed.

## 2026-11-05 — контракт VK (T-208)

- После клика VK возвращает submitted без реальной квитанции, включая таймаут
  и ошибку подтверждения. Ошибки до клика остаются ошибками.
- Текст сравнивается целиком после нормализации пробелов в обоих адаптерах.
- DOM-кандидаты не повышаются до DONE; реальные квитанции — T-502 после живого smoke.
- Оба интерфейса показывают «Отправлено, подтверждение недоступно».
- Удалён тест стабилизации, который не обнаруживал её отключение.

## 2026-11-05 (T-208, первоначальное исправление; контракт уточнён выше)

- `vk_wall` и `vk_channel`: успех требует поста с совпадающим текстом и непустым ID.
  После отправки ID должен отсутствовать в снимке ленты до отправки. Старый чужой пост,
  исчезнувшая/очищенная форма, живой JavaScript, таймаут и квитанция-заглушка не дают DONE.
- Ошибки чтения ленты пробрасываются без checkpoint; повтор проверяет ленту до отправки.
  Без текста публикация отклоняется до отправки: сопоставление медиа пока не реализовано.
- Регрессии охватывают ветки кнопок, загрузки, ожиданий, исключений и чтения квитанции.
  Тест Яндекса достигает отправки и проверяет ошибку ожидания карточки; адаптер не изменён.

## 2026-11-04 (T-204)

### Российский прокси для браузерных каналов (T-204)

- `proxy_env_var`: `VK_PROXY_URL` для `vk_wall` и `vk_channel`, `YANDEX_PROXY_URL` для `yandex`.
- `base_browser._get_proxy(channel)` определяет обязательный прокси для публикации,
  проверки сессии и UI/CLI-логина. Пустая обязательная настройка вызывает явную ошибку.
- Proxy credentials декодируются и передаются Playwright отдельно; непроксируемый WebRTC/UDP
  отключён аргументом Chromium. Ошибка старта логина через прокси возвращает HTTP 400.
- Старый браузерный канал `vk` удалён; CLI предлагает `vk_wall`.

## 2026-11-04 (T-201)

### Единая система миграций Alembic

- Исправлено по ревью PR #11: batch-перестройка сохраняет `ON DELETE CASCADE` из старого inline-DDL. Схема всех таблиц после миграции сверяется с пустой БД из моделей, включая FK, ограничения и индексы; проверен откат при сбое после перестройки.
- При старте выполняется `upgrade head` через async-соединение; ручные миграции из `engine.py` удалены.
- Базы без версии проверяются, получают исходную ревизию и обновляются до `head`.
- Новая ревизия создаёт недостающие таблицы, переносит изменения колонок, индексов, уникальности целей и статусов планировщика. Данные и квитанции сохраняются.
- Миграции входят в Python-пакет. SQLite DDL и версия фиксируется одной транзакцией.
- Проверены пустая БД, исходная ревизия, замороженная схема `ede92c0`, старые ручные изменения, CLI и повторный запуск.

## 2026-11-03 (T-108)

### Обновлены ссылки на архивные доки (T-108)

- 11 заглушек: `# TODO: реализовать по PRD_BACKLOG.` → `# TODO T-NNN: ... (see docs/BACKLOG.md)`
  с правильными ID задач (T-205 для мёртвых, T-505 для будущих каналов, T-202 для сессий).
- `src/crosspost/channels/validators.py`: `PRD_BACKLOG` → `docs/BACKLOG.md`.
- `src/crosspost/__main__.py`: убрана ссылка на `MILESTONES.md`.
- `Makefile`: `SETUP.md` → `docs/OPERATIONS.md §2`.
- `grep -rnE "PRD_BACKLOG|SETUP\.md|PROJECT_GUIDE|AGENT_BRIEF|MILESTONES" src Makefile` — пусто.

## 2026-11-03 (T-107)

### Тест согласованности документации (T-107)

- `tests/test_doc_consistency.py`: два новых теста — (1) каждый ключ из `VALIDATORS`
  присутствует в таблице §1 `docs/STATUS.md`; (2) все относительные ссылки в `AGENTS.md`
  и `docs/*.md` (кроме `docs/archive/`) ведут на существующие файлы.

## 2026-11-03 (T-105)

### Команда запуска dev-сервера (T-105)

- `src/crosspost/web/__main__.py`: добавлен — `python -m crosspost.web` запускает uvicorn на порту 8001 с `--reload`.
- `Makefile`: `make run` теперь явно указывает `--port 8001`.
- `docs/OPERATIONS.md` §1: убрана устаревшая заметка про K-4 и "порт 8001 исторически"; единая команда `make run`.

## 2026-11-03 (T-106)

### Единые имена переменных Telegram (T-106)

- `src/crosspost/config.py`: `load_config()` теперь при наличии `TG_API_ID`/`TG_API_HASH` автоматически
  создаёт `TELEGRAM_API_ID`/`TELEGRAM_API_HASH` с `DeprecationWarning`.
- `src/crosspost/__main__.py`: CLI-клиент использует каноническое `TELEGRAM_API_ID` / `TELEGRAM_API_HASH`.
- `.env.example`: `TG_API_ID` / `TG_API_HASH` заменены на закомментированные deprecated-алиасы.
- `tests/test_config.py`: два новых теста — алиас работает, каноническое имя побеждает.
- Итог: 982 passed, 0 failed.

## 2026-11-03 (T-104)

### `.env.example` соответствует коду (T-104)

- `.env.example`: полностью переписан по реальным переменным (41 ключ); удалены устаревшие
  `APP_ENV`, `REDIS_URL`, `STATE_DB_URL`, `VAULT_DIR`, `TELEGRAPH_ACCESS_TOKEN` и др.;
  добавлены `SESSION_SECRET`, `DB_URL`, `SCHEDULER_*`, `IMPORT_*`, `INSTAGRAM_*`,
  `TELEGRAM_API_*`, `VK_*`, `YANDEX_*`, `BROWSER_SESSION_COOLDOWN_SECONDS` и другие.
- `tests/test_env_example.py`: новый тест — сканирует `src/` на обращения к `os.environ` /
  `os.getenv` / `cfg[…]` и проверяет, что множество ключей совпадает с `.env.example`;
  добавление новой переменной без записи в `.env.example` роняет тест.
- Итог: 980 passed, 0 failed.

## 2026-11-03 (T-101)

### CI зелёный и равен DoD (T-101)

- `.github/workflows/ci.yml`: переход на `astral-sh/setup-uv@v5`, матрица Python 3.11 + 3.13,
  установка `.[dev,browser,infra,crypto]`, `playwright install chromium --with-deps`.
- `Makefile`: новая цель `check` — ровно четыре команды DoD (`ruff check`, `ruff format --check`,
  `mypy src`, `pytest -q`) через `uv run`; CI вызывает `make check`.
- `.python-version`: добавлен со значением `3.13`.
- Итог: CI зелёный на обеих версиях Python; `make check` локально = CI.

## 2026-11-03 (T-103)

### Герметичные тесты (T-103)

- `tests/conftest.py`: autouse-фикстура `_hermetic_env` удаляет все проектные переменные
  окружения, перенаправляет пути (`MEDIA_DIR`, `SCREENSHOT_DIR`, `RUNTIME_SETTINGS_PATH`,
  `BROWSER_PROFILES_DIR`, `TG_SESSION_PATH`) в `tmp_path`, `DB_URL` → `:memory:`, патчит
  `DEFAULT_ENV_PATH` на несуществующий tmp-путь — `load_config()` никогда не читает `runtime/.env`.
- `tests/conftest.py`: сессионный guard `_runtime_guard` — если `runtime/` не было до прогона,
  после прогона его быть не должно.
- `src/crosspost/config.py`: `load_config(env_path=None)` — `DEFAULT_ENV_PATH` резолвится
  в момент вызова, что позволяет тестам подменять его через `monkeypatch.setattr`.
- Итог: `env -i HOME=… PATH=… uv run pytest -q` → 979 passed, 0 failed.

## 2026-11-03 (T-102)

### `load_config()` читает все переменные окружения (T-102)

- Удалён белый список `_KNOWN_KEYS`; `load_config()` теперь делает `cfg.update(os.environ)` —
  любой ключ, заданный только через env (`BROWSER_HEADLESS`, `SCHEDULER_*`, CLI-ключи ВК/Яндекса),
  виден в возвращаемом словаре без `runtime/.env`.
- Добавлен тест `test_env_only_key_visible_in_load_config` в `tests/test_config.py`.
- Итог в чистом клоне: 976 passed, 3 failed (K-3, ждёт T-103).

## 2026-11-03

### Документация (T-100)

- Документация перестроена под продакшен и работу двух агентов.
- `AGENTS.md` — единый источник правил; `CLAUDE.md` подключает его и описывает роль исполнителя.
- Новые `docs/STATUS.md`, `ROADMAP.md`, `BACKLOG.md`, `WORKFLOW.md`, `ARCHITECTURE.md`, `OPERATIONS.md`.
- Старые документы этапа MVP перенесены в `docs/archive/` без правок.
- Шаблон PR `.github/pull_request_template.md`.
- Зафиксированы известные проблемы K-1…K-12 и задачи по фазам 1–5.

## 2026-10-31

### Telegram forum topics

- `channel_targets` now stores `topic_id`, `topic_title`, `peer_access_hash`; idempotent migration in `db/engine.py`.
- Publishing to a forum topic: `reply_to=topic_id` (plain int) passed to `send_message`/`send_file`.
- General topic (`topic_id=1`) normalised to `NULL` — no `reply_to` needed.
- `parse_telegram_link()` in `content/telegram_text.py` resolves `t.me` URLs to `(target_value, raw_topic_id)`.

### Telegram discovery

- New `channels/telegram_discovery.py`: `list_postable_dialogs`, `list_forum_topics`.
- New routes in `web/routes/telegram_discovery.py`: dialogs list, topic list, bulk target create, from-link target create. Router added to `create_app()` (was missing — caused silent 404s).
- `topic_title` stored at creation time; listing never calls Telethon.
- `POST .../targets/from-link`: paste a `t.me` URL, resolves entity + topic, creates target idempotently.

### UI

- Telegram ChannelCard: "Найти чаты" button opens picker panel (moved next to "Цели:" label, was buried in card footer).
- Paste input in TargetList for Telegram: paste a `t.me` link → auto-create target.
- TargetRow shows "Ветка: \<topic title\>" when `topic_id` is set.
- Platform grouping in PublishView and ImportView: channels grouped by `platform` / `platform_title` from validator declarations.

### Tests & tooling

- `tests/web/test_app_routes_smoke.py`: builds real app via `create_app()`, asserts all 44 routes used by `index.html` are registered. Catches missing router includes.
- `tests/web/test_index_html_syntax.py`: esbuild syntax check of the module script in `index.html`.
- `scripts/diagnostics/tg_topic_probe.py`: live probe for Telegram forum topic publishing (admin use).
- `scripts/diagnostics/backfill_topic_title.py`: one-off CLI to set `topic_title` on existing targets.

### Fixes

- `scheduled_posts.reject_reason` column migration added (was missing, caused startup crash on existing DBs).
- `telegram_discovery.router` included in `create_app()` (was missing).


## 2026-11-22 — T-302: HTTPS ingress и защищённый публичный медиа URL (стековый Draft PR)

- Caddy 2.11.9 в отдельном контейнере: владелец указывает DNS-имя, автоматическое TLS/redirect HTTP→HTTPS, постоянные тома сертификатов, наружу только 80/443; FastAPI по-прежнему доступен только на loopback/в контейнерной сети.
- Instagram принимает только канонический публичный HTTPS-origin; Compose выводит URL из того же `CROSSPOST_DOMAIN`, что и Caddy. Подписанная раздача `/public-media/{token}` не менялась, статическое монтирование медиа запрещено.
- Доверие к `X-Forwarded-*` ограничено фиксированным IP Caddy, raw access-логи Uvicorn выключены; тестируется запрет подмены клиентского IP.
- Нет реальных DNS, сертификатов или публикаций; после мержа T-301 нужны перенос ветки на актуальный main, повторные CI/QA и операторский VPS-smoke.
- R1 CI: устранён конфликт адресов Docker bridge при старте app перед Caddy — выделены два фиксированных непересекающихся IP и тест на контракт резервации.
- R2 QA: глобальный runtime/error-логгер Caddy удаляет request/URI и заголовки при 502 (не только access logs). Docker smoke с фиктивным bearer-токеном проверяет отсутствие утечки в журнале ошибки при остановленном app. Instagram отклоняет HTTPS-origin даже с пустыми `?`/`#`.


## 2026-11-22 — T-301: контейнер Docker/VPS (на ревью, не развёрнут)

- Образ Python 3.13 устанавливает зависимости по `uv.lock`, Playwright Chromium и системные библиотеки.
- Compose запускает один процесс FastAPI/SQLite на `127.0.0.1:8001`; БД/WAL, медиа, настройки, браузерные профили и резервные копии сохраняются в томах при пересоздании контейнера. Redis/Postgres удалены из Compose.
- Секреты поступают с хоста; процесс работает без root, SIGTERM даёт до 120 секунд на остановку.
- Отдельный GitHub Actions smoke проверяет сборку, старт и сохранность томов; живые проверки VPS, браузерного входа T-303 и TLS T-302 ещё нужны.
- T-301-R2: запуск Docker smoke теперь охватывает изменения всех входов образа (`src`, `scripts`, `pyproject.toml`, `uv.lock`); smoke независимо проверяет сохранность обоих томов, медиа, браузерных профилей и runtime-настроек после пересоздания.



## Unreleased — integrated VPS recovery rehearsal

- Include original T-207 offline recovery bundle and tests, plus Docker quiesced synthetic backup/verify/restore under no network. No production recovery or deployment.


## Unreleased — T-410 session admission fence

- Serialize draft writes and publication/schedule admission against session revocation and profile replacement. Version public draft admission/recovery scopes to include session generation while retaining the private draft revision and consumed state across ordinary logout. Retain old records, require history reconciliation before resend.


## Unreleased — production source containment

- Disable server-selected folders and remote media/table sources in production until a tenant-safe network and filesystem implementation is reviewed. Uploaded files remain supported. Scheduled edits cannot fetch replacement media or add remote article image blocks.

## Unreleased — T-410 calendar mutation fence

- Serialize calendar edits, cancellation, moderation decisions and schedule policy writes against revoked sessions. Preserve existing status and time CAS.

## Unreleased — T-515 connection recovery UX

- Refresh self-service capabilities together with channel state; distinguish disabled and unavailable, block blind resubmission after unknown connection result and require confirmed Telegram cancellation.

## Unreleased — account completion UX

- Distinguish confirmed password creation from unknown results; guide clients to login rather than repeating an uncertain registration/recovery request.

## Unreleased — source capability UX

- Match admin editor and import controls to the actual external-source gate, retaining direct uploads and ordinary scheduled edits.

## Unreleased — support and moderation visibility

- Show scheduling zone and pending count in audited client support; preserve partial queue errors, refresh uncertain decisions and avoid false zero counts.

## Unreleased — moderation history

- Retain the distinction between newly rejected and cancelled posts and show the optional moderation reason in scoped history. Historical NULL markers are unchanged.

## Unreleased — shared attention center

- Share recent publication warnings across both roles with refresh, expansion and history navigation; show moderation reasons without automatic resend.

## Unreleased — diagnostics state

- Fence admin diagnostic filter requests, distinguish loading from empty, serialize paging and use explicit refresh instead of potentially incomplete incremental polling.

## Unreleased — live publication capability UX

- Match both editors and immediate retry controls to the live-publication gate; keep draft and schedule workflows available when closed.

## Unreleased — functional checkpoint

- Prevent empty client submission and distinguish unknown, pending, submitted and failed outcomes in admin cards and reports.

## Unreleased — local frontend assets

- Serve integrity-pinned browser libraries from the application and remove external font requests. Prepare assets at build time; add real login-page viewport regression.

## Unreleased — dialog accessibility

- Keep keyboard focus in the active admin dialog, restore focus on close and support tall content on small screens.

## Unreleased — authenticated workspace responsiveness

- Handle long names and narrow controls in both workspaces, accessible client file picker and labelled editor fields; add actual-page synthetic viewport checks.

## Unreleased — editor guidance

- Put text first in the client composer and explain blocked action prerequisites in both role editors. Require a selected date before client scheduling.

## Unreleased — closed-pilot readiness

- Add a distinct fail-closed pilot health endpoint without weakening scheduler readiness or enabling external calls.

## Unreleased — isolated release images

- Configure separate SHA-tagged pilot images and verify container identity; document controlled update and non-destructive rollback boundaries.

## Unreleased — storage headroom

- Add a read-only runtime/backup filesystem headroom probe for operator monitoring and preflight; report insufficient free bytes or inodes without deleting data.

## Unreleased — verified scheduled backup job

- Add lock-protected online SQLite backup job with disk headroom guard and verified receipt; no automatic deletion or external transfer.

## Unreleased — backup freshness

- Check the newest scheduled SQLite backup's integrity and authenticated age without creating or deleting backups.

## Unreleased — closed-pilot monitoring

- Support a distinct closed-pilot external health monitor mode and separate transition state, without reporting the ability to publish.

## Unreleased — proposed bulk import containment

- Disable bulk scheduling in production until atomic admission and replay-safe batch creation are implemented and reviewed; preserve preview and individual scheduling.

## Unreleased — atomic bulk planning proposal

- Stage local import media before the session fence and commit schedule rows, mapping and durable exact-replay marker atomically. Reject repeated production input; preserve source containment.

## Unreleased — import settings admission

- Fence preview mapping persistence and atomically update import settings after source validation.

## Unreleased — safe media responses

- Serve only passive media types inline; force active/unknown types to download and confine admin diagnostic PNGs to the screenshot root.

## Unreleased — import resource limits

- Bound table reads, table rows/columns, XLSX expansion, production bulk staged media copies, and public ingress request size.

## Unreleased — administrative write admission

- Fence owner profile/account creation and browser settings writes; strengthen production direct-account password policy and record account creation without credentials.

## Unreleased — target mutation scope

- Fence target writes, enforce channel/profile match and atomically update name, value and topic.

## Unreleased — operator provider release gate

- Separately gate legacy operator connections/discovery and show their unavailable state in the closed pilot without enabling publication.

## Unreleased — multipart concurrency budget

- Bound concurrent production multipart requests before body parsing and report temporary overload without queueing or automatic retries.

## Unreleased — mandatory editor acceptance

- Restore actual admin/client browser suites in normal CI using local pinned assets and explicit capability fixtures; add closed-pilot client unknown UTC scheduling regression.
