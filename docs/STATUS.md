# STATUS.md — текущее состояние

**Единственный источник правды о состоянии проекта.** Меняется в том же PR, что и поведение.

- **Последняя сверка с кодом:** 2026-11-30, T-518 integration squash merge `401c89a1bc17ddf4c5b70d84f7ec6dfa99581bf1` (PR #120).
- **Текущий этап:** Gate A PASS — закрытый синтетический VPS-пилот, Gate B BLOCKED (SSH/host/FQDN/access scope не подтверждены).
- **Фокус:** проверка VPS и безопасное развёртывание без реальных данных, provider calls и публикаций. Live-production отдельно не разрешён.
- **Актуальная передача:** [CLOSED_PILOT_RELEASE_HANDOFF.md](CLOSED_PILOT_RELEASE_HANDOFF.md), [VPS_PILOT_ACCEPTANCE.md](VPS_PILOT_ACCEPTANCE.md). Нижние исторические draft/pending записи не отражают итоговую приёмку; применимость каналов в таблице не является подтверждением live readiness.

---

## 1. Каналы (веб-реестр `channels/validators.py`)

| Канал (ключ) | Тир | Типы контента | Статус | Примечание |
|---|---|---|---|---|
| `telegram` | API (Telethon) | post, article, reel, story; фото и видео | ✅ работает | квитанция = `message_id`; форум-топики; несколько целей |
| `instagram` | API (Graph, Instagram Login) | post, reel; видео обязательно | ✅ работает | нужен публичный URL медиа и выход не с российского IP; токен ~60 дней, автопродления нет |
| `telegraph` | API | article | ✅ работает | связка «статья + анонс в Telegram» |
| `yandex` | браузер | post | ✅ работает | квитанция-заглушка `submitted`; модерация площадки до 7 дней |
| `vk_wall` | браузер | post | ✅ работает | общая сессия ВК с `vk_channel` |
| `vk_channel` | браузер | post | ✅ работает | submitted; реальное подтверждение — T-502 |
| `vk` | API | — | ⛔ отключён в веб-реестре | API заблокирован площадкой (ошибки 27/214), ждёт user-токен |
| `youtube`, `dzen`, `whatsapp` | — | в матрице есть | не реализованы | файлы-заглушки |

Реестры: `channels/validators.py` (декларации), `content/capabilities.py` (типы контента),
`orchestrator/adapter_factory.py` (создание адаптеров).

CLI (`python -m crosspost post --to …`) использует свой набор: `telegram`, `vk_api`, `yandex`,
`vk_wall`, `vk_channel`; учётные данные берёт из env, а не из vault. Старый браузерный
канал `vk` удалён; CLI предлагает использовать `vk_wall`.

---

## 2. Что работает

- **Профили и роли.** `admin` видит все профили; `client` — только свой (`profile_id`).
  Вход по логину и паролю, HMAC-кука. Пользователи заводятся через CLI `user-add`.
- **Owner recovery (T-406, на ревью).** Админ выдаёт клиенту 15-минутный токен смены
  пароля; одно успешное погашение повышает `session_generation` и отзывает прежние cookie.
  Self-service registration, support UI, MFA и защита от перебора пока не реализованы:
  T-407/T-408/T-409/T-410. Полный аудит: [`T-406-SECURITY-AUDIT.md`](T-406-SECURITY-AUDIT.md).
- **T-402 (draft, in-app attention slice).** На главной клиента — недавние предупреждения из 20 сохранённых записей существующей истории, с явной неполнотой и без повторной отправки. Внешние/фоновые уведомления не реализованы; CI исходного пакета PASS.
- **T-515 (draft, client preparation/attention slice).** Подробные публичные инструкции из деклараций, фильтры подключений и предупреждения на главной клиента. Только существующие профильные GET; самостоятельный ввод секретов, удалённый браузерный вход и уведомления вне Web не добавлены. CI исходного пакета PASS; main не изменён.
- **Подключение каналов.** Пошаговый мастер; шаги и тексты задаются декларацией
  (`channels/guide.py`). Интерактивный вход в Telegram, браузерный вход для ВК и Яндекса.
- **Публикация.** Статусы по каждому каналу, повтор только упавшего, несколько целей на канал,
  видео, статьи (блоки), ссылка на статью с настраиваемой фразой.
- **Планировщик.** Отложенные посты; исполнитель в lifespan приложения публикует созревшие
  посты с пейсингом и потолком попыток; кулдаун браузерных сессий по группе аккаунтов.
- **Импорт контент-плана.** Google Sheets по ссылке, XLSX, CSV; сопоставление колонок;
  медиа из папки, по HTTP, с Google Drive и Яндекс.Диска; регулярный импорт по расписанию.
- **Клиентский режим.** Мобильный `/client` (`client.html`); модерация постов клиента
  (`PENDING_APPROVAL` → одобрить или отклонить с причиной).
- **Мониторинг T-304 (исходный PR QA PASS, совместный кандидат не допущен).** Добавлены открытые минимальные
  `/health/live` для жизни HTTP и `/health` для DB+прогресса планировщика.
  Ошибки публикации выше настраиваемого порога сигнализируются отдельно, без
  автоперезапуска или блокировки отправок. Внешний one-shot монитор с Telegram
  сообщает только переходы down/degraded/up; отсутствие секретов/потеря транспорта
  приводит к явному отказу. Реальный VPS/drill остаётся незавершённым.

- **Диагностика.** Консоль ошибок по всем клиентам, скриншот при сбое браузерного канала.
- **Health-check (T-202).** Фоновая проверка LIVE-подключений; подтверждённо мёртвая сессия переводится в `needs_relogin` через credential blob-CAS. Устаревший результат не меняет новое подключение; `banned` сохраняется. Dispatch закрыт для `needs_relogin` / `banned`.
- **Хранение медиа (T-209).** Автоматическое удаление отключено; безопасная чистка остаётся будущей T-214.
- **Аудит медиа (T-213).** CLI только для оператора: объём `MEDIA_DIR`, связи с запланированными и немедленными публикациями, кандидаты в orphan, крупнейшие каталоги. Только чтение; кандидат в orphan не означает разрешение удалить. Живой запуск на сервере ещё не подтверждён.
- **Безопасность.** Vault (Fernet) для учётных данных; подписанные истекающие ссылки
  `/public-media/{token}` вместо открытой раздачи медиа; редакция токенов в логах.
- **Прокси на канал.** `proxy_env_var` в декларации: `INSTAGRAM_PROXY_URL`, `VK_PROXY_URL`
  (общий для стены и канала), `YANDEX_PROXY_URL`. Браузерные publish, validate, UI/CLI-login
  получают прокси через общий `_get_proxy(channel)`; отсутствие обязательного прокси — ошибка.
- **Подтверждение доставки ВК (T-208).** После клика `vk_wall` и
  `vk_channel` возвращают `submitted`: «отправлено, подтверждение недоступно». Даже
  точный текст и новый относительно снимка ID остаются DOM-кандидатом, а не квитанцией.
  Таймаут/ошибка подтверждения после клика не приводят к failed. Submitted терминален
  и не повторяется автоматически. Ошибки до клика остаются ошибками. Реальные квитанции
  и возврат DONE — T-502 после живого smoke в фазе 3 (см. decisions.md).
- **Журнал T-210 (смержен в main).** Общий `submitted` не считается `done`, показан
  в «Требуют внимания» вместе с частичными/ошибочными отправками. После исчерпания
  ограниченной DOM-проверки двух VK-адаптеров сохраняется безопасный код `no_match`;
  произвольная ошибка проверки не классифицируется как сеть и не попадает в БД.
  Изменения не добавляют автоповтор или кнопку ручной переотправки SUBMITTED.
- **Сохранность медиа (T-209).** Финализация, retry, cancel, reject и PATCH не удаляют принятое медиа; автоматическая чистка T-214 остаётся выключенной.
- **Health-check (T-202).** Подтверждённая потеря авторизации демотирует только прежний credential; сеть не доказывает потерю сессии, BANNED не снимается автоматически.

- **Circuit breaker (T-203-R1, смержен в main).** Все три пути отправки используют guard подключения,
  затем persistent breaker и атомарную HALF_OPEN lease, затем попытку. OPEN/busy не создают
  адаптер и не меняют публикацию. Только DONE с квитанцией закрывает собственную пробу;
  SUBMITTED остаётся терминальным без подтверждения здоровья. Истёкшая зависшая проба
  уходит в карантин до ручной успешной проверки подключения. Таймер не снимает BANNED.
  R2 закрывает отсутствие Connection при подтверждённом бане и гонку демоции перед учётом
  попытки: условный SQL сохраняет credential fencing, статус/счётчик при отказе и освобождает lease.
  Интеграция #26 прошла независимый QA и PUSH CI после squash-merge всех PR.
  Матрица сигналов и CB-тестов: [`T-203-R1.md`](T-203-R1.md).

---

## 3. Здоровье кода (main после слияния T-210; T-406 на ревью)

| Проверка | Результат |
|---|---|
| `pytest -q` | integrated main `58dedfc`: PUSH CI [45012515794](https://github.com/Dannymor94/crosspost/actions/runs/45012515794) Python 3.11/3.13 ✅. T-406 требует нового exact-head CI и независимого QA после интеграции; живой бэкап/restore drill не выполнен, production-ready не заявляется |
| `ruff check` / `ruff format --check` | чисто |
| `mypy src` | чисто |
| CI (GitHub Actions) | зелёный: матрица 3.11 + 3.13, `.[dev,browser,infra,crypto]`, `make check` (T-101) |

---

## 4. Известные проблемы

| ID | Проблема | Задача |
|---|---|---|
| K-1 | ~~CI ставил неполные зависимости и использовал Python 3.11~~ — исправлено в T-101 | T-101 ✅ |
| K-2 | ~~`load_config()` не читала переменные вне `_KNOWN_KEYS` из окружения~~ — исправлено в T-102 | T-102 ✅ |
| K-3 | ~~3 теста падают без папки `runtime/`~~ — исправлено в T-103 | T-103 ✅ |
| K-4 | ~~`.env.example` не соответствует коду~~ — исправлено в T-104 | T-104 ✅ |
| K-5 | ~~`web/__main__.py` отсутствовал; `make run` без порта~~ — исправлено в T-105 | T-105 ✅ |
| K-6 | ~~Две системы миграций~~ — запуск и CLI используют Alembic; старые БД обновляются до `head`, включая сохранение `CASCADE` после старого ручного rebuild; схема всех таблиц сверяется с моделями | T-201 ✅ |
| K-7 | ~~T-203 persistent breaker на ревью~~ — смержен с CB-01…CB-18 после независимого QA и CI 3.11/3.13 | T-203 ✅ |
| K-8 | ~~Решение о российском прокси для ВК и Яндекса не реализовано для браузерного тира~~ — реализовано в T-204 | T-204 ✅ |
| K-9 | Мёртвые заглушки: `adapters/browser/instagram.py`, `sessions/vault.py`, `orchestrator/dispatcher.py`, `queue.py`, `media/lifecycle.py` | T-205 |
| K-10 | ~~`TG_API_ID` vs `TELEGRAM_API_ID`~~ — исправлено в T-106; `TG_API_ID` — deprecated alias с предупреждением | T-106 ✅ |
| K-11 | `index.html` ~4800 строк — горячая точка конфликтов | T-501 |
| K-12 | Комментарий TODO про кнопку публикации в `vk_wall.py` при работающем канале; проверить, устарел ли он | T-206 |

## T-207 — резервное копирование (ветка на ревью)

Код `scripts/sqlite_backup.py` и тесты добавлены в отдельном PR: online SQLite WAL snapshot,
проверка SHA256/HMAC и `VAULT_KEY`, восстановление только в новый файл, контролируемая
ротация. Боевой бэкап и операторское восстановление реальной копии ещё **не выполнялись**;
production-ready не заявляется. Подробности: [OPERATIONS.md §6](OPERATIONS.md).

## UX 2.0 — планирование (2026-11-24)

Аудит исходников на main 58dedfcb выявил задачи по модерации, request idempotency, timezone, черновикам, состояниям ошибок и истории. Владелец согласовал направление, включая будущего Telegram Companion. [UX_ROADMAP.md](UX_ROADMAP.md), [UX_CONTRACTS.md](UX_CONTRACTS.md), [UX_DESIGN_SYSTEM.md](UX_DESIGN_SYSTEM.md), [UX_ACCEPTANCE.md](UX_ACCEPTANCE.md). Это только план; код, интерактивный прототип, browser/device smoke и production readiness не подтверждены. Статусы исполнения — BACKLOG. Незавершённые PR и исходные production gates сохраняются.

## T-218 first slice (draft)
Client/admin target intersection, stale request fence and error/empty distinction; no auto-expansion of targets. Shared browser regression added. Draft persistence design only, no durable media or text storage yet. Integration with T-215/216/217 and independent QA pending.

### T-218 second slice (draft)
Private server-side draft API, scoped identity and revision CAS. No local text storage, no media bytes/URLs. UI autosave not yet wired. Migration integration and auth lifecycle review required. CI pending.

### T-218 third slice (draft)
Both editors load/autosave scoped drafts with acknowledged revisions, conflict handling, media reselection and navigation warning. Actual browser lifecycle and exact send/clear integration remain pending. CI/QA pending.

### T-218 fourth slice (draft)
Exact revision clearing on confirmed publication or scheduling receipt, preserve partial/unknown and changed snapshots. Regression tests added; formatter fix; CI, full browser lifecycle and T-216 integration pending.

### T-218 CI regression fix
1293 passed / 3 failed at d7482b67; pure feedback helper no longer depends on browser globals. Added empty/unknown/deferred regression cases. New CI pending.

## T-217 — первая безопасная часть (draft)
Create/PATCH use one offset-to-legacy-local helper, avoiding silent offset stripping on new writes. Existing naive rows unchanged. Added explicit UTC instant/DST primitives and read-only active-queue inventory on a backup. UTC storage cutover, profile zone, import, report and frontend still open; no production audit or migration executed. See [T-217.md](T-217.md). CI/QA pending.

### T-217 second slice (draft)
Opt-in UTC column and API contract, UTC due comparison and time-fenced claim. No rewrite of existing rows. Fixed audit type annotation. CI pending; T-216 migration graph reconciliation and legacy review required before activation.

### T-217 third slice (draft)
Profile IANA timezone setting (admin write, scoped read), server wall-time resolution, DST rejection and UTC editor create/PATCH. Read-only audit uses SQLAlchemy. Import, full mixed-list display and integration remain open. CI/QA pending.

### T-217 fourth slice (draft)
Explicit-zone import preview/commit with UTC resolution and row-level DST/past rejection. Fixed previous formatter findings. Legacy import remains compatible. No immutable preview binding or batch idempotency yet; CI/QA pending.

## T-215 — серверный guard (первая часть, PR draft)

Для клиента при включённой модерации запрещены прямой publish, retry, publish-now расписания, PATCH расписания и commit импорта. Поддерживаемый путь — создание scheduled с PENDING_APPROVAL. Администратор не может вручную запустить pending до approve. Это первая часть задачи, не полная приёмка: CAS отмены, границы гонок при смене настройки модерации, UI и проверка всех переходов остаются открыты. CI и независимый QA обязательны. Не изменяет retry SUBMITTED или retention медиа.

### T-215 follow-up (draft)
CAS отмены сохраняет CANCELLED и медиа; claim и отмена взаимоисключающие. Исполнитель перечитывает снимок после claim, publish-now возвращает 409 при проигранном claim. Клиент читает только scoped настройку модерации и скрывает запрещённые действия; неизвестная настройка блокирует отправку. Политика применяется к новым запросам при проверке на входе; изменение настройки не отзывает уже допущенную операцию. Ретроактивная модерация существующей очереди не реализована. CI и независимое QA pending.

## T-216 — persistent admission ledger (draft, first slice)

Added isolated reservation repository and additive Alembic migration; one winner, stable publication ID, scoped conflict, replay never reacquires after restart. No HTTP route or UI wired yet. No guarantee against current production duplicates until integration and QA. See [T-216.md](T-216.md). Retention policy, scope lifecycle, completion/reconciliation and atomic scheduled insertion require review before activation.

### T-216 second slice (draft)
Opt-in immediate HTTP admission via Idempotency-Key, with generic replay conflict and no redispatch. Legacy API without key, scheduled, and client UI not protected by this slice. Result recovery still open. CI and integration with T-215 pending.

### T-216 third slice (draft)
Read-only recovery with separate secret and bound scope; durable safe result summary, unknown if no recorded outcome. No resends, no changes to adapter retry policy. Requires CI/QA; scheduled and UI not integrated.

### T-216 fourth slice (draft)
Keyed scheduled creation: reservation, post and initial receipt commit together; pre-commit rollback of both rows. Read-only creation receipt recovery. Legacy calls unchanged; keyed external URL media not supported yet. Direct-upload staging may retain orphan media. CI/QA pending.

### T-216 fifth slice (draft)
Both editors use shared operation guard with local pending proof, browser lock and read-only recovery. No automatic resend. Unknown operation remains blocked; no admin resolution yet. Direct-upload-only keyed scheduling, import and legacy API not covered. CI/QA pending.

## UX-01 integration rehearsal — T-215 + T-216

Separate validation-only branch, not for merge. Inputs: PR #53 HEAD 917f38cd and PR #54 HEAD 31d98d2d, both CI green individually. Combined client guards and backend routes, retained cancellation CAS and operation ledger. Added keyed moderation integration regression. CI pending; owner-assisted recovery, import, mandatory rollout and independent QA remain open. Do not deploy or merge this rehearsal.

## UX-01 integration rehearsal — T-215 + T-216 + T-217
Validation only; migration chain t216_operation_result → t217_schedule_utc, canonical UTC inside keyed schedule transaction. CI and independent QA pending; legacy migration, batch import idempotency and unknown-operation resolution remain open. Do not merge or deploy this rehearsal.

## UX-01 browser acceptance rehearsal
Integration 40581ba2 passed CI (run 45781351710); T-218 3dba39f0 passed CI (45781133269). Added dedicated Chromium client-page scenario with pinned Preact/HTM assets and mocked HTTP, no real credentials or external publishes. Exercises actual client.html with draft CAS, reload, missing attachment, unknown send and pending guard. Separate workflow must pass; admin full browser and live owner smoke still pending. Validation branch only; do not deploy or merge.

### Client browser evidence
Dedicated mocked client browser acceptance passed at 4d2c629b (run 45790819952). General CI failed on formatting of the new test (45790819940); formatter fix and screenshot artifact added. Artifact `ux-client-preview` is generated only by the new run, with synthetic client data. Open Actions run → Artifacts → download ZIP → open PNGs. No hosted interactive preview or production deploy. Admin browser E2E and independent QA remain pending.

### Screenshot run recovery
Run 45812196139 failed before browser execution: stale Ubuntu package URLs returned HTTP 404. General CI 45812195771 also stopped on test formatting. Pin rehearsal runners to Ubuntu 24.04 and refresh apt indexes before Playwright dependency installation; simplify formatting-sensitive test statements and print formatter diff before checks. Screenshot archive still unverified until new run passes. No changes to main or production.

### Desktop browser rehearsal
Client browser run 45881474479 passed and artifact 15147880520 was reviewed by owner. General CI 45881474573 stopped on three formatter findings; applied exact diff. Static audit exposed missing admin recovery banner and content-switch selection reset in merged editor; restored them. Added desktop Chromium test of actual admin page, test-only dependency substitution to pinned React UMD, synthetic API, saved draft reload, UTC schedule lost response, recovery unknown and persistent block. No real platform access. New CI/browser runs pending; admin screenshots separate `ux-admin-preview`. Validation branch only, no merge/deploy. Independent QA and remaining UX-01 production gates still open.

### Desktop browser finding (UX-01)
General CI 45884359516 passed at 05600b97. Client browser passed, but desktop scenario 45884359462 failed because target loading never transitioned to ready: merged loadTargets retained the legacy success/error handler. Restore current-request fencing, eligibility intersection and ready/error transitions. Correct test expectation to actual admin selection key telegram plus separator (U+241F). Failure screenshots enabled. New CI and browser run pending; independent QA remains required; no main or deployment changes.

## UX-01 R3 — технический допуск исправлений, 2026-11-27

На validation-only HEAD `83912d1` exact-head CI зелёный, 1353 теста на каждой версии Python; synthetic Chromium client/admin 5/5 каждый; независимый targeted APPROVE и 3 adversarial API probes. Пять находок закрыты, а не весь UX-01. Подготовлен draft delivery-кандидат с сохранением проверенного кода; исходные PR не закрыты. [Матрица поставки и открытые gates](UX01_DELIVERY.md). Main не менялся, production deploy запрещён до отдельных допусков.

## UX-02 visual rehearsal — актуальная основа R3

Delivery UX-01 #59 HEAD `97358b6`: general and mocked editor CI PASS. На отдельной validation-only ветке использованы актуальные shared assets T-501 `087a0a6` и только presentation changes старой визуальной репетиции `ba3f3c2` (не её устаревшие редакторы). Обе действующие страницы используют токены и выбор темы; существующие операции, черновики, маршруты и роли сохранены. Все десять сценариев actual editor acceptance остаются. Новая CI/visual evidence pending. Это промежуточный skin, не полный UX-03 и не production release; исходные PR и main не изменены.

## UX-03 T-510 — первый пакет навигации (validation only)

UX-02 visual CI at `5c84a4e` passed. Shared navigation mounted for actual admin/client, desktop/mobile; profile/client creation, moderation, import, channel and diagnostic views remain reachable. Overview and client home only show real available actions; no fictitious counters or complete history/calendar. Default editor kept for compatibility; full browser history, navigation/device acceptance and rollout remain open. No publish handlers, backend, schema or production changes.

### T-510 navigation history (draft)

Browser scenario 45979009846 passed 6/6 for each role at `59edbce`. Shared history now uses per-mount/context epoch and screen ID only; back/forward runs draft guard, rejected pop restores original entry, old profile/account entries do not restore context. Admin profile selector resets on refusal and profile-list responses fenced on auth lifecycle. New mocked checks cover history and profile refusal/acceptance; CI pending. No changes to backend auth revocation, draft admission, or deployment gates.

### T-510 overview data (draft)

Both role home screens now read scoped active schedule + timezone, display actual scheduled/pending counts and first three server-ordered rows. Explicit loading, empty and error/retry; scope/attempt fencing and abort prevent stale profile data. Legacy wall time labelled, not reinterpreted. No history or global metric invented. Existing default editor and API unchanged. CI pending.

## UX-04 T-511 — shared approximate preview (draft)

First presentation-only slice on T-510 candidate `79bcd63`. Both editors use the same local preview of text/title/selected targets and attachment state. No URL fetch, no HTML injection, no permission or submission logic changes; preview is optional and approximate. Full common editor, upload and target UX are open. Stacked draft; no merge/deploy. CI pending.

## UX-05 T-512 — calendar read model (draft)

Shared pure calendar model for explicit profile IANA zone, day/week/month/list periods and scheduled/pending filter. Canonical times require an explicit offset and valid zone; legacy rows remain separate, not placed on a guessed calendar day. No reschedule/write, UI route or API changes yet. Stacked on first T-511 candidate, CI pending.

### T-512 calendar UI (draft)

Read-only shared calendar mounted in both actual hosts, with day/week/month/list, profile zone, status filter, explicit unplaced records, retry and links to existing editor/management. Admin mobile calendar is primary; moderation remains in More. No new mutation or date prefill. Existing client schedule management retained separately. CI pending.

## UX-06 T-513 — history read model (draft)

New profile-scoped GET history combines persisted scheduled rows and observed immediate publication groups, stable creation-time/source/key cursor, no raw error/external ID/media path or proof. Existing scheduled lifecycle + observed channel outcomes, never infer complete receipt from observed rows. Immediate text absent in current data; ledger-only admissions deliberately excluded pending profile-incarnation fencing and retention policy. No schema or mutation changes. API tests pending; UI, search, complete durable immediate metadata and final acceptance remain open.

### T-513 history UI (draft)

Shared read-only History screen for both roles; source filter, explicitly loaded-only search, cursor pages, error/retry and per-target observed status. No retry controls. Client via More, admin via sidebar/More. Existing incomplete-history limits shown. CI pending.

## UX-08 T-515 — status and preparation (draft)

Client can read own profile's channel statuses and declared preparation steps; no new credential/connection mutations or secret collection. Admin distinguishes banned/unknown from not_connected and does not offer normal reconnect/reset/validate for blocked/unknown state. Existing wizard remains for allowed states. Status is a saved snapshot, not live verification; transient health contract stays server-side. Self-service connection, role/security gates, real login and device acceptance remain open. CI pending.

## 2026-11-27 — последовательный цикл, checkpoint

- #62 T-512 exact code HEAD `0f361c4`: CI PASS, mock Chromium 7/7 client + 7/7 admin (46011491333/46011491349). Исправлена доступная подпись фильтра, сетка по дням недели. Direct create/reschedule ещё открыты.
- #64 T-513 code HEAD `a760e02`: Chromium 8/8 + 8/8 (46012148346), Python 3.13 general CI 1360 passed, 16 skipped, 2 warnings (46012148441); 3.11 на момент записи ещё выполняется. API scope/tie-pagination regression included. История не полная: immediate metadata/ledger-only и server search open.
- #65 T-515 code HEAD `78b2e2a`: клиентский status/preparation screen и admin blocked/unknown guard, тесты обеих ролей добавлены. Exact-head проверки выполняются (46012482227/46012482268). T-514 не дублировать до согласования #33/#36; self-service flow требует auth/role gates.
- #63 правило последовательного автономного цикла: CI PASS, ещё не смержено. Ветки stacked draft; независимый QA и delivery gates не отменены. Работа через GitHub connector, полного локального DoD не заявляем.

## T-512 calendar actions (draft)

Dedicated canonical-only move endpoint with expected instant and profile-zone validation, status=SCHEDULED only, SQLite immediate transaction fences executor and settings changes. No FAILED rewind, no publication effects or media changes. New tests and browser wiring pending. Stacked isolated candidate on #65.

### T-512 calendar actions UI (draft)

Both role calendars now offer explicit canonical scheduled move (client only when moderation false), no automatic retry; conflict/unknown refresh and notice. Day+time intent transfers to the existing editor as a scoped ephemeral suggestion; client explicitly applies it to draft, admin opens existing scheduling modal with verified zone. Never submit automatically, never overwrite saved draft on navigation. CI pending.

## T-511 common target selection controls (draft)

Shared selection toolbar uses confirmed eligible targets only; explicit select-all/clear, count, unavailable count, admin excluded target notice. Client hides stale options during revalidation; existing draft/operation guards and media revalidation unchanged. New helper regression, actual-form test pending. Stacked isolated candidate on #66; not full editor or release.

## T-513 server history search (draft)

Read-only POST search across persisted scheduled text and observed channel names, literal case-sensitive substring, source filter before pagination. Cursor bound to scope/query/source, no plaintext query in URL/cursor, no filtered-away observed outcomes. API regression covers pagination, filter mismatch, literal wildcard and tenant scope. UI wiring pending; immediate text remains unavailable.

### T-513 server search UI (draft)

Both role history screens now search persisted pages using explicit submit and source filter. Search query stays in POST body, previous result hidden on filter change, stale requests aborted. Exact case-sensitive text/channel search and immediate missing text explained. Existing unfiltered GET and paging preserved. Actual-page tests updated; CI pending.

## T-516 text reuse preparation (draft)

Existing scoped history text may be offered to an empty editor through an explicit in-memory intent. No automatic application, target/media/date copy, new persistence, overwrite of nonempty draft or publish. Existing draft CAS remains authoritative. Media library and stored templates blocked by T-405 retention/product policy; no deletion. Browser tests for explicit insert, persisted empty targets and refusing overwrite. CI pending.

## T-401 client help UI (draft)

Client-facing complement to the operator runbook #49: in-app step-by-step help with live navigation to connections, editor, calendar and history; explicit moderation, unknown-result and recovery cautions. Login accessible labels and current admin-created account instructions. No registration/recovery endpoint or external notification invented. T-406/T-410 and owner onboarding gate remain open. CI pending.


## UX + security validation candidate (2026-11-28)

- **T-409 (draft, first slice).** SQLite admission per trusted ASGI peer, pseudonymous subject and global family budget; login/recovery/registration/owner step-up. Production mode requires HTTPS and Secure/HttpOnly/Strict cookie; validation no longer echoes sensitive input. Signed browser/session-bound CSRF draft covers all unsafe methods, including login and logout. Logout now CAS-revokes all devices of the same account, including outstanding recovery tokens. Local owner MFA enrollment, encrypted state, atomic TOTP/backup consumption and production fail-closed login are drafted. Invitation/recovery issue and rotation require fresh owner factor in the same writer transaction; enrollment/replacement events persist atomically. In-flight operation fences on other routes, remaining sensitive settings, GET side-effect audit, new UX integration and deploy wiring remain open.
- **T-408 (draft, read-only first slice).** Карточка выбранного профиля владельца, логины, сохранённые подключения, модерация, счётчики расписания и 10 результатов. Явное открытие записывается с actor/profile; никакого impersonation. Аудит изменений и защищённые support-мутации остаются открытыми.
- **T-407 (draft).** Владелец создаёт новый профиль с одноразовым приглашением; клиент задаёт логин и пароль. Ветка поверх T-304, включение только в изолированных тестах. Не допущено к production; существующие профили не переиспользуются.

Combined draft preserves UX and security chains. CI pending, no merge or deployment. Main remains 29fcc94 (T-406 merged). New migration merge marker is validation-only. Live browser, real device, external platforms, independent QA and owner approval remain gates.


## T-515 client API onboarding (draft)

Opt-in first connection for Telegraph/Instagram in the client panel. Existing API validators check credentials before atomic encrypted insertion, with actor generation/profile fence and no overwrite. No automatic retries. Telegram interactive and browser login, replacement/recovery, target selection and real provider acceptance remain open. Flag off by default.


## T-517 PWA first slice (draft)

Root-scoped manifest, PNG icons, browser-native install and manual iOS/Android instructions. Worker only caches a public offline document; app navigation is network-first/no-store, APIs, media, account links, static JS and mutations are not intercepted. No offline publication queue. Disabled by default; real-device installation, offline browser acceptance and HTTPS rollout remain gates.


## T-515 initial client Telegram login (draft)

Opt-in initial login with short-lived opaque flow, one per profile, bounded global slots, per-step admission limits and actor/cookie/generation binding. Existing legacy Telegram UI remains operator-only in production. Encrypted final session stored only through initial-connection fence; no overwrite. Target publishing rights, actual Telegram acceptance, independent review and replacement flow remain gates. No real account used.


## T-515 browser operator boundary (draft)

Production legacy connection mutations are operator-only, including direct token save, Telegraph creation, validation/disconnect and browser login. Browser confirmation rejects foreign probe origins and lookalike cookie domains. Mobile self-service VK/Yandex remains blocked on provider/device evidence; see `docs/T-515-BROWSER-ONBOARDING.md`. No shared remote desktop exposed.


**T-301 (PR #41, исходный QA PASS):** Docker/Compose для одного FastAPI/SQLite процесса, постоянные runtime/backups, loopback-порт, внешний ввод секретов. Исходные Docker smoke и CI успешны на eb277a0; интеграция с main 29fcc94 требует CI и проверки изменённой границы. VPS/HTTPS/живой браузерный вход и восстановление реальных данных ещё не подтверждены.

**T-302 (PR #45, исходный QA PASS):** Caddy 2.11.9, HTTPS, фиксированная граница доверия proxy headers, безопасный public-media origin и санитизация логов. Исходные Docker/Caddy smoke и CI успешны на 31c372b. Стек актуализирован после T-301, но не объединён с main. DNS/ACME/Meta fetch, Secure-cookie T-409 и live smoke ожидаются.



## Integrated VPS pilot candidate

Docker/HTTPS source #45 integrated into latest UX/onboarding branch. Production auth forced in Compose; publication gate and scheduler off by default. No real deployment. CI pending, inherited Telegram/browser checks pending. Standalone source Docker/HTTPS PASS does not establish combined PASS.


## VPS pilot recovery integration (draft)

Original independently reviewed recovery script/tests from #47 retained byte-for-byte; Docker smoke stops the synthetic app and tests backup/verify/restore under `--network none`. Live data restore, encrypted offsite custody, key escrow and RPO/RTO not established. CI pending.


## T-410 session admission fence (draft)

Draft scope and operation recovery proof v2 include session generation. SQLite writer fence checks account incarnation, role, binding, generation and profile incarnation before draft CAS or new publication/schedule admission. A committed admission can finish after revocation; no blind retry. The public admission scope and recovery proofs rotate on logout; the private account/profile draft retains its original revision and consumed state after re-login. Password rotation and identity replacement still isolate old drafts. Unknown results cannot be cleared or replayed; inspect publication history before sending again. Existing rows retained. Other mutation endpoints and independent QA remain gates. No deployment.


## T-410 external source pilot containment (draft)

Production API disallows user-selected server filesystem folders and remote media/table fetch; direct file uploads and plain-text previews remain available. Article URL media is blocked before scheduling or immediate admission; scheduled edits cannot fetch replacement media or introduce article image URLs. This is containment, not complete SSRF remediation: DNS pinning, redirect checks, tenant file namespace and older scheduled content need separately reviewed restoration. Synthetic pilot must use new volumes and no live dispatch. CI pending.

## T-410 calendar and moderation mutation fence (draft)

Calendar move, scheduled edit/cancel, approve/reject and profile timezone/moderation writes now share the session/profile-incarnation writer fence. Scheduled edit rechecks moderation under the writer lock. No change to scheduling policy, retry semantics or live dispatch. File-backed synthetic regression covers revocation before each write; CI/independent QA pending. Other mutation families still require separate review.

## T-515 client connection recovery UX (draft)

Client refresh now reloads both saved channel states and self-service capabilities, distinguishes unavailable capabilities from request errors, and keeps unsupported/unknown modes fail-closed. API initial connection with unknown/conflicting result disables resubmission until explicit refresh; Telegram cancellation only reports success after confirmed response. No new provider rights, browser self-service or enabled flags. Synthetic projection regression added; CI/independent QA pending.

## T-407/T-406 account completion UX (draft)

Registration/recovery success requires an explicit ok receipt. Lost/malformed response or invalid/used capability removes the submit form and directs the client to try the new password, not replay the capability. Known correctable errors remain retryable. Duplicate fragment keys rejected, client help corrected. No new auth rights or enabled flags. Synthetic browser tests added; CI/independent QA pending.

## T-511 source capability UX (draft)

Admin composer, scheduled editor and import screen read a non-secret no-store external-source capability derived from the same server gate. Default on loading/failure is direct uploads only. Hide unavailable link/folder controls, keep file/table upload and ordinary edits. Development retains prior source controls. Article hint reflects the restriction; backend remains authoritative. CI and actual-form acceptance pending.

## T-408 support and moderation visibility (draft)

Owner support inspection uses the session/profile writer fence before its audited snapshot; includes configured scheduling zone and pending count. Moderation queue distinguishes partial failure from empty, refreshes on uncertain mutation, guards profile changes and displays structured target summaries. Global pending badge is unknown on failed reads instead of fabricating zero. No new support mutation or moderation policy. CI/independent QA pending.

## T-513 moderation history (draft)

New moderation rejection stores an explicit non-null reason marker even if the owner leaves the reason blank. Scoped history exposes the reason and distinguishes new rejections from cancellations; old NULL rows remain ambiguous and are not rewritten. Limit new rejection reason to 1000 characters. No publication or retry policy change. CI/independent QA pending.

## T-402 shared attention center (draft)

Admin and client home now share a scoped recent-publication attention panel, explicit refresh, expandable warning list, moderation reason and links to history/owner diagnostics. Read-only projection of last 20 saved history entries, not persistent unread state or external delivery. No new mutation or notification transport. CI and actual-page acceptance pending.

## T-402 diagnostics console state (draft)

Admin log console explicitly distinguishes loading, errors and empty results; scope/attempt fences reject late filter responses, pagination serializes and deduplicates rows. Replace unreliable incremental polling (which could skip bursts larger than a page) with explicit refresh to first page. Global summary labelled separately from filtered log list. No backend/log retention changes. CI/actual-form QA pending.

## T-511 live publication capability UX (draft)

Both editors read the same no-store server capability; immediate send and manual retry/send-now are unavailable when release gate is closed or config unavailable. Direct scheduling/drafts remain available; client schedule receipts no longer promise delivery. No release flag or server mutation changed. CI/actual-page acceptance pending.

## T-518 functional checkpoint (draft)

Client editor rejects empty content before admission. Admin outcome labels now distinguish queued/new/attempting, unknown, submitted and actual failure; moderation state is labelled in Russian. See `docs/PILOT_FUNCTIONAL_CHECKPOINT.md` for current implementation vs remaining acceptance. CI and independent QA pending.

## T-501 local frontend assets (draft)

React/ReactDOM 18.3.1, Preact 10.24.3 and HTM 3.1.1 use fixed SHA-512 npm tarball integrity and selected local UMD files with upstream license notices. Preparation runs in CI, Docker build and make run; browser uses only local scripts and system fonts. No runtime registry requests. Actual login pages tested with blocked external network at four widths and two themes in CI; results pending. Local download unavailable in coordinator environment.

## T-501 dialog accessibility (draft)

Admin shared modal traps keyboard focus in the topmost dialog, handles Escape once, restores opener focus, and allows tall content to scroll within the viewport. Close button is 44px. Synthetic Chromium regression covers keyboard traversal, nested dialog and cleanup; actual-page/device acceptance pending.

## T-518 authenticated responsive pages (draft)

Full-page synthetic authenticated client/admin browser checks cover editor, overview and calendar at 360/390/768/1440 in both themes, local-only requests, no platform effects. Long account/target names wrap, client file picker uses a native keyboard-accessible button without forced camera capture, visible editor heading and labelled inputs. CI and physical-device acceptance pending.

## T-511 editor action guidance (draft)

Client starts with text, optional media follows. Both editors explain the next missing prerequisite beside the action; client scheduling also requires a nonempty date before submit. Date mode exposes pressed state. Existing server admission and release guards remain authoritative. Actual-page CI and independent QA pending.

## T-304 closed-pilot readiness (draft)

Separate /health/pilot checks production auth configuration, six explicitly disabled pilot flags, actual startup scheduler/connection-check state and bounded DB read. Existing /health still requires a running scheduler; no publication readiness inferred. Docker smoke exercises both responses; CI/independent QA pending. External monitoring and deployment not activated.

## T-301 release image isolation (draft)

Compose accepts a release-specific image tag; CI builds, starts and restores the exact CI SHA tag and checks image ID. Closed-pilot runbook records the prior image, quiesced verified backup, unique candidate tag and staged schema-aware rollback. No automated destructive rollback, actual VPS update, external custody or deployment. CI and independent QA pending.

## T-213 storage headroom (draft)

Operator-only read-only filesystem probe for runtime and backup mounts checks available bytes and inodes, returns JSON and distinct exit codes. Defaults 2 GiB and 10,000 inodes are proposed pilot minima, not a capacity estimate. No deletion or public endpoint. Docker smoke uses tiny deterministic thresholds. CI/independent QA pending.

## T-207 verified scheduled backup job (draft)

One-shot SQLite job for explicit external scheduling: private directory, nonblocking per-destination file lock, reserve plus two times database/WAL capacity floor, existing online snapshot and independent verification of generated pair, no rotation, sanitized status. Docker smoke exercises job before quiesced full restore. No timer installed; proposed daily cadence and unencrypted local-only scope documented. CI/independent QA pending.

## T-207 backup freshness check (draft)

Operator-only read-only freshness mode verifies newest timestamp-named SQLite snapshot under shared nonblocking scheduled-job lock, uses authenticated timestamp, fails on corruption/future date, and distinguishes missing/stale from fresh. Proposed maximum age 36h for daily backups. Does not verify older archives, reserve space, or install a timer. CI/independent QA pending.

## T-304 closed-pilot external monitor (draft)

Explicit monitor mode selects /health/pilot and its distinct JSON contract, separates durable pilot transition state from publication monitor, and sends mode-specific alerts without claiming publication readiness. Existing publication mode remains default. No bot credentials, host access, installation, or delivery drill. CI/independent QA pending.

## T-410 bulk import pilot boundary (proposed draft)

Coordinator review found per-row commits and no durable batch admission key. Lost responses or replay can duplicate scheduled rows, and revocation may race writes. Proposed production containment denies bulk commit before its handler, exposes a separate fail-closed UI capability, retains direct-file preview and single-post scheduling. Development import remains unchanged. Scope restriction requires owner decision; does not implement atomic replay-safe bulk import. CI and independent QA pending.

## T-410 protected atomic bulk import (proposed draft)

Replaces #111 temporary production denial with a protected local-file batch. Profile-incarnation/exact-request fingerprint yields a durable replay tombstone across re-login. Stage media before writer fence; recheck identity, moderation, target and timezone/mapping; write eligible rows, mapping and receipt in one transaction. No schema migration. Legacy development remote sources retain compatibility (atomic rows, no exact replay guarantee). Identical payload after cancellation is intentionally not re-admitted; edited payload is a new operation, not semantic dedup. Failed/pre-admission staging can leave orphan media (no deletion). Independent QA and owner release decision required; test actual rollback/replay before enabling deployment.

## T-410 import settings mutation fence (draft)

Explicit preview mapping persistence and import settings PUT now check actor/profile incarnation under writer fence. PUT writes both settings atomically after source-policy check. Denied-fence regression covers preview and PUT; actual concurrent revocation remains independent QA. CI pending.

## T-410 safe media responses (draft)

Coordinator review identified active MIME types served on the application origin and unconstrained diagnostic screenshot path. Both media response routes now use an explicit passive MIME allowlist; other types download as octet-stream, with no-store/nosniff/sandbox headers. Admin screenshot reads resolve inside configured screenshot root and require PNG suffix. Tests cover HTML/SVG/XML/PDF, escape and symlink; CI and independent QA pending. This does not certify file contents, add antivirus, change upload eligibility or delete media.

## T-410 import resource bounds (draft)

Bound public Caddy request body to 550 MiB, local table read to 5 MiB, physical table rows to 2000 plus header and columns to 128, XLSX member count to 256 and declared expansion to 32 MiB. Production bulk imports allow 200 uploads and 512 MiB estimated staged copies (including repeated source files). Invalid XLSX returns controlled table error. These are proposed pilot limits, not disk reservations or global quotas; direct loopback ingress, concurrent requests, media metadata, zip parser worst-case and real host headroom require review. No media deletion. CI/independent QA pending.

## T-409 administrative write admission (draft)

AUD-01: legacy direct client creation requires 12–256 password characters in production, hashes off the writer path, fences owner/profile before atomic account and audit commit. Global profile creation and browser visibility changes recheck owner incarnation under SQLite writer fence. Browser visibility file write is serialized, not a SQLite transaction. Existing development account password minimum remains compatible. UI masks password during entry and recommends invitation. Denied-fence tests, CI and independent file-backed race review pending. No VPS actions.

## T-410 target mutation fence (draft)

AUD-02: target CRUD and legacy single-target writes now check actor/profile under writer lock; create includes topic in one commit, PATCH validates all fields before atomic update, PATCH/DELETE require matching channel as well as profile. No schema migration. Legacy read-triggered seeding and Telegram discovery are separate review boundaries. Denied-fence and wrong-channel regressions; CI/independent QA pending.

## T-409 operator connection release gate (draft)

AUD-01/03: legacy operator provider routes, Telegram login and discovery independently require explicit operator-connection release in production (default false). Health pilot requires the seventh disabled flag; admin UI hides external provider actions when policy unknown/off. Local target CRUD and synthetic scheduling remain available. No network sandbox or proof of actual egress denial; explicit owner approval for real provider interactions. CI/independent QA pending.

## T-213 multipart admission budget (draft)

AUD-03: production single-worker app admits at most two concurrent multipart requests before parsing; rejects excess with 503 and Retry-After, and releases on completion/error/cancellation. CSRF remains outside the gate. This is a conservative proposed pilot concurrency ceiling, not per-tenant fairness, global disk reservation, upload timeout or network sandbox. Public byte cap remains Caddy's streaming gate; loopback must remain private. Synthetic concurrency regression; CI and independent QA pending.

## AUD-05 — mandatory actual editor acceptance (review 6107929891)

Remove legacy asset-dependent skips in both actual-editor suites; use verified local vendor assets prepared by the normal CI workflow, without rewriting HTML. Explicit synthetic capability responses distinguish immediate-operation tests from closed-pilot UTC unknown scheduling for both roles. Existing recovery/consumed/stale assertions retained. Manual screenshot workflow reuses pinned asset preparation; normal PR CI now collects all original 19 cases plus client pilot case. CI and independent re-review pending; no runtime behavior or live provider changes.


## 2026-11-30 — T-518 merged / AUD-06 APPROVE

Gate A закрыт независимым [APPROVE](https://github.com/Dannymor94/crosspost/pull/120#pullrequestreview-6108226943) для exact HEAD `b92ac6b7bbe784baa35b600da1d6bd464434e7c4`. 20 editor cases; CI 1607 passed / 0 skipped на обеих версиях Python; Docker PASS. AUD-04 P1 закрыт. Владелец утвердил squash merge #120, resulting main `401c89a1bc17ddf4c5b70d84f7ec6dfa99581bf1`. Доступный diff совпал, полная сверка blob-хэшей и post-merge workflows требуют подтверждения перед VPS build. Gate B ждёт SSH-алиас, домен и ограничение доступа; Gate C/D не начаты. Существующие исходные stacked PR не мержить повторно. Детали, evidence, residual limits и чек-лист — в [handoff](CLOSED_PILOT_RELEASE_HANDOFF.md).
