# Crosspost — итог интеграции и передача в закрытый VPS-пилот

Дата: 30.11.2026. Статус: **Gate A PASS; интеграционный код объединён; Gate B BLOCKED (не подтверждён VPS); Gate C/D не начаты.** Это не разрешение на live-production.

## 1. Контрольные ревизии и решения

| Событие | Результат |
|---|---|
| AUD-04, исходный кандидат | `2af0c6506a79910ff15f3b7f62fc651511225c2d` — REQUEST_CHANGES |
| AUD-05, исправление | `b92ac6b7bbe784baa35b600da1d6bd464434e7c4` |
| AUD-06, независимая приёмка | APPROVE для точного HEAD выше |
| Решение владельца | 30.11.2026, утверждён merge PR #120 |
| T-518, squash merge | `401c89a1bc17ddf4c5b70d84f7ec6dfa99581bf1`, main |
| Сервер | Не изменён; SSH, домен и границы доступа не подтверждены |

[Интеграционный PR #120](https://github.com/Dannymor94/crosspost/pull/120) агрегирует стек изменений. Не мержить исходные stacked PR повторно; их закрытие/архивация отдельно после сверки, не выполнены в этом цикле.

## 2. Итог аудита и доказательства

- [AUD-04](https://github.com/Dannymor94/crosspost/pull/120#pullrequestreview-6107929891): P1 — 19 browser acceptance scenarios пропускались, 9 admin и client unknown падали при явном запуске. Прежний CI: 1587 passed, 19 skipped. Это дефект проверки релиза, не доказанный backend-эксплойт.
- [AUD-05](https://github.com/Dannymor94/crosspost/pull/120#issuecomment-7271313987): исправлены обе suites, убраны skipif и переписывание HTML, используются pinned local assets; явные mocked capabilities; добавлен client pilot_unknown. Runtime-код не изменён.
- [AUD-06, проверка координатора](https://github.com/Dannymor94/crosspost/pull/120#pullrequestreview-6108183051): технический PASS, не подменяет независимую QA.
- [AUD-06, независимый APPROVE](https://github.com/Dannymor94/crosspost/pull/120#pullrequestreview-6108226943): все 20 cases без skips (9 admin + 11 client), прежние safety assertions сохранены, lost-response recovery сохраняет черновик и не допускает resend; P1 закрыт. В пределах проверенного scope открытых blocker/major нет.
- [CI 46370798128](https://github.com/Dannymor94/crosspost/actions/runs/46370798128): Python 3.11 и 3.13, ruff/format/mypy PASS, 1607 passed / 0 skipped / 3 warnings на каждой версии.
- [Docker 46370798188](https://github.com/Dannymor94/crosspost/actions/runs/46370798188): PASS, TLS/auth/CSRF, disabled live publication, pilot readiness, SQLite/volumes, storage headroom, backup/freshness, proxy log redaction, isolated restore. Условная диагностика при ошибке не выполнялась.
- CI checkout `a678409d17e2812481bb6969c9361528caedb661`: GitHub compare от approved HEAD даёт 0 изменённых файлов. После squash список 194 файлов и доступный unified diff совпали с этим merge-кандидатом. Полная независимая сверка всех blob-хэшей не завершена из-за лимита connector; перед VPS build проверить git tree equality локально. Отдельный post-merge CI на main здесь не подтверждён; проверять фактический статус, не заявлять PASS заранее.

## 3. Реализованные и проверенные границы

Консолидированный аудит включает tenant/role/target isolation; CSRF, MFA и revocation; durable admission, запрет повторной отправки UNKNOWN/SUBMITTED; UTC scheduling; draft recovery; ограничение внешних источников; защищённый атомарный local bulk import; passive media MIME и ограничение путей; signed media/log redaction; резервное копирование, миграции и изолированное восстановление. AUD-04 дополнительно подтвердил 12 независимых проверок на файловой SQLite: оба порядка revocation/admission, 19 HTTP routes под выключенными release dependencies возвращают 503. В отчёте AUD-04 отдельно указаны 263 passed/1 skipped целевых API tests и 9 Linux-only recovery tests, которые на macOS не прошли из-за отсутствия renameat2; Linux recovery подтверждён Docker.

Ограничения: exact-payload replay protection не является семантической дедупликацией; возможны orphan staging files, автоматическое удаление запрещено. Прежнее предложение preview-only import в runbook является историческим; atomic local import — принятый в коде successor, операционный scope пилота следует runbook и решению владельца. Remote sources в production отключены, пока не реализован SSRF-safe transport. Web release gates не являются сетевым sandbox; CLI отправки запрещены. Реальные credentials, receipts, physical devices, host load и offsite custody не проверены.

## 4. Gate B — VPS preflight (BLOCKED)

Не начинать изменения хоста до подтверждения SSH-алиаса/целевого VPS, FQDN и способа ограничения доступа. Не публиковать секреты, приватные ключи, IP/алиасы частного хоста в публичном репозитории. Проверка read-only: точный approved release tree и чистый checkout, Docker/Compose, CPU/RAM, disk/inodes, volumes, listeners, DNS/firewall и конфликты с другими сервисами. Проверить post-merge workflows и выполнить `git diff --exit-code b92ac6b7bbe784baa35b600da1d6bd464434e7c4 401c89a1bc17ddf4c5b70d84f7ec6dfa99581bf1` и сравнение tree hashes в авторизованном checkout (полный SHA обеих ревизий).

Предлагаемая изоляция уже определена в [VPS_PILOT_ACCEPTANCE.md](VPS_PILOT_ACCEPTANCE.md): отдельный checkout, Compose project crosspost-pilot, новые volumes, immutable image tag с полным проверенным SHA, restricted ingress до запуска публичного Caddy, доверенный TLS, новые приватные pilot secrets. Не перезаписывать рабочие сервисы/volumes и не менять DNS/firewall без согласованной границы. `docker compose config --quiet`; не выводить interpolated secrets. Начальные storage thresholds — 2 GiB на volume и 10 000 свободных inode, но это не резервирование; отдельно учитывать Docker storage, temp spool, WAL, backup и нагрузку.

## 5. Gate C — закрытый синтетический пилот (NOT STARTED)

Только после Gate B PASS. Production auth и канонический HTTPS origin. Явно выключить все семь флагов:

- CROSSPOST_LIVE_PUBLICATION_ENABLED=false
- SCHEDULER_ENABLED=false
- HEALTH_CHECK_ENABLED=false
- CLIENT_INVITATIONS_ENABLED=false
- CLIENT_API_CONNECTION_ENABLED=false
- CLIENT_TELEGRAM_CONNECTION_ENABLED=false
- CROSSPOST_OPERATOR_CONNECTION_ENABLED=false

Синтетические аккаунты и данные; owner password/MFA bootstrap в приватном терминале, recovery codes offline. Проверить trusted HTTPS, ограниченный доступ, /health/pilot = 200 (closed_pilot), /health = 503 (ожидаемо). Проверить admin/client login, роли и изоляцию, черновики, календарь, историю, адаптивность 360/390/768/1440 px, физическое устройство, PWA если разрешено, запрет live отправок. Проверить фактический ingress/streamed body, upload overload и реальные ресурсы VPS: Caddy 550 MiB, таблица 5 MiB / 2000 строк / 128 колонок, XLSX 256 members / 32 MiB expansion, 200 uploads / 512 MiB estimated copies, два одновременных multipart на single worker. Не обходить Caddy через публичный app-port.

Проверить перезапуск с сохранением volumes, synthetic backup + isolated restore; при сбое остановить сервис и сохранить данные, не использовать down -v. Обновление/rollback только по Gate E: quiesced bundle, отдельный image tag, новый staging restore, не downgrade мигрированной БД in-place. Никакой автоматической очистки и unattended upgrades. Таймеры backup/monitor не установлены; включаются отдельно по runbook после приёмки.

## 6. Gate D — live-production (NOT AUTHORIZED)

Отдельное решение владельца: реальные per-channel permissions/credentials/receipts и smoke, physical browser onboarding, SSRF-safe remote sources, encrypted offsite backup/key escrow, реальные данные и isolated restore, RPO/RTO/retention, timers/alerts и реальная доставка уведомлений, решение о переключении. До этого никакой live публикации, переноса production данных или запросов к провайдерам.

## 7. Передача следующему агенту

Начать с AGENTS.md, STATUS.md, BACKLOG.md, этого handoff, VPS_PILOT_ACCEPTANCE.md и [Issue #57](https://github.com/Dannymor94/crosspost/issues/57). Не повторять уже принятый полный аудит и успешные workflow без изменения scope или SHA. После подтверждения владельцем хоста выполнить Gate B read-only, отчитаться PASS/BLOCKED с evidence (без секретов). Gate C/D не считать выполненными по одному лишь CI. Для дальнейших задач соблюдать последовательный порядок; отчёт после завершённого пакета, целевые проверки по риску.
