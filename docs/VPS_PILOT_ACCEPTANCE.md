# Closed VPS pilot — deployment acceptance

Status: candidate only; no VPS access or deployment evidence recorded. The owner
has requested a closed pilot, not live publishing or production data migration.

## Gate A — exact revision acceptance

- Use the exact independently approved candidate SHA and reuse matching CI and
  Docker results (Python 3.11/3.13, Chromium tests, Docker TLS, isolated recovery).
- Targeted independent review of session revocation admission in #89: file-backed
  SQLite, both race orders, bound/keyed/legacy, old scope/proof isolation, no
  dispatch if revocation won, no resend of unknown effects. Verify ordinary
  re-login retains the draft revision and consumed state but invalidates stale
  admission scopes and recovery proofs. Review prior approved evidence instead
  of repeating unchanged checks.
- Review remaining privileged mutations, cross-tab state, target validation,
  network ingress/egress, SSRF, resource bounds, secret/log leakage. Record
  unresolved P0/P1 and do not deploy if any affect even a synthetic closed pilot.
- No live data, credentials, or platform sends.

## Gate B — VPS preflight (read-only until owner identifies the host)

- Owner/authorized operator identifies the exact VPS, SSH alias, intended pilot
  FQDN and access restriction. Do not copy SSH keys or passwords to chat/GitHub.
- Check clean checkout, Docker/Compose versions, disk/inodes, port listeners,
  existing projects/volumes, DNS and firewall. Never overwrite another service,
  change DNS/firewall or use an existing Crosspost runtime volume without explicit
  scope. Confirm the VPS and pilot domain are dedicated or safely isolated.
- Choose distinct Compose project name `crosspost-pilot` and separate checkout
  of exact approved SHA; use new named volumes. Set
`CROSSPOST_IMAGE=crosspost:pilot-<full-approved-sha>` in the private deployment
environment before the build; the local default tag is for development only.
Verify that the tag is absent before building a new candidate, or that its
recorded image ID already matches the approved build. Never overwrite an
existing release tag. Restrict ingress before starting
  publicly bound Caddy. Access by authorized testers only. If ACME cannot work
  with restrictions, use an approved private TLS ingress; do not make a public
  pilot to bypass this gate.
- Generate new pilot secrets in private server environment/secret manager,
  escrow outside Git; never reuse production credentials. Avoid printing
  interpolated compose config. Require `docker compose config --quiet`.

## Gate C — launch on synthetic data

Compose forces production auth and canonical HTTPS origin. Explicitly set
`CROSSPOST_LIVE_PUBLICATION_ENABLED=false`, `SCHEDULER_ENABLED=false`,
`HEALTH_CHECK_ENABLED=false`, `CLIENT_INVITATIONS_ENABLED=false`,
`CLIENT_API_CONNECTION_ENABLED=false`, `CLIENT_TELEGRAM_CONNECTION_ENABLED=false`,
`CROSSPOST_OPERATOR_CONNECTION_ENABLED=false`.
Enable PWA only in the synthetic pilot if required. The application gate is not
a network sandbox; do not use CLI publication, real tokens or real media.

After Gate A/B PASS, authorized operator builds exact checkout with
`docker compose -p crosspost-pilot up -d --build` using private server env.
Validate TLS and canonical hostname, restricted access, status and persistent
volumes. `GET /health/pilot` must return 200 with
`{"status":"ok","mode":"closed_pilot"}`; `/health` must return 503 because
publication readiness requires a running scheduler. The pilot probe checks
explicitly disabled release flags, startup background-task state and the
database; it is not proof of network isolation, credentials, or platform
readiness. Do not configure the live-publication monitor against this distinct
response contract. Use explicit closed-pilot mode below. Use actual trusted certificate for client testing, not insecure curl
flags. Bootstrap owner account and MFA through the private terminal only
(`docker compose -p crosspost-pilot exec app /app/.venv/bin/python -m crosspost user-add --login <owner-login> --role admin`,
then `user-mfa-enroll --login <owner-login>`); owner enters password and TOTP,
stores recovery codes offline. Never record the terminal or credentials.

Verify authenticated synthetic client, isolation, direct live publication gate,
draft/calendar/history, installable PWA and admin/client view. No real external
provider login until separate approval. Stop and retain pilot volumes on failure;
never use `down -v`. Confirm backup and restore with synthetic data before
adding real customers. Report exact SHA, CI evidence, URL, health/TLS/access
results, feature flags, and PASS/BLOCKED. No claim of production readiness.

## Gate D — separately authorized live rollout

Actual mobile browser onboarding for VK/Yandex, real Telegram/Instagram/Telegraph
permissions, physical device acceptance, encrypted offsite backup and real-data
isolated restore, production RPO/RTO, key escrow and per-channel live smoke are
still required. Explicit owner decision before live sending or switching data.


## Source containment

Production API temporarily accepts direct uploads only; remote sheet/image fetching and server-folder imports are disabled, including scheduled-post edits. Plain-text edits remain available. The prior DNS check did not pin the connection and redirect handling could bypass validation. No real or legacy queued content in the pilot. Restoring remote import requires a separate SSRF-safe transport, tenant-scoped file roots and independent tests. Do not bypass with development auth mode.

## Gate E — controlled update and rollback of the closed pilot

No unattended upgrades or automatic rollback. This runbook is for the isolated
pilot only, not a live publication worker or production database.

Before an update:

1. Verify exact approved candidate SHA and matching CI/QA; keep the prior clean
   checkout, private configuration and image ID. Do not copy secret values into
   the evidence report. Inspect both runtime and backup volume free space and
   host inodes; refuse an update without sufficient operator-confirmed headroom.
2. Confirm restricted ingress and all seven pilot flags are still false. Stop app
   writes and verify the app container is stopped. Keep the existing volumes,
   and take a verified quiesced full recovery bundle using the existing recovery
   script in a network-isolated container with the previous image and authorized
   VAULT_KEY. Record only the private bundle reference and verification result.
3. Build the candidate under its own SHA-specific image tag from the new clean
   checkout. Do not prune or overwrite the old image, volumes or checkout.
   Check the resulting image ID. Use the same Compose project and approved
   volume mapping; do not allow accidental creation of an unrelated project.
4. Start without rebuilding (`up -d --no-build`), confirm the running image
   ID matches the new recorded image, check trusted TLS and /health/pilot,
   authenticated synthetic workflows and persistence. /health remains 503.
   If a check fails, stop app, preserve both images and all data, and investigate.

Rollback requires a stopped application and an explicit schema-compatibility
decision. A previous image alone is not a database rollback: restore the verified
pre-update recovery bundle into NEW staging paths/volumes and test the previous
image against that restored copy in a separate no-egress environment before
switching. Keep the failed upgraded state intact. Never downgrade a migrated
database in place, run simultaneous workers on the same runtime, remove volumes,
or enable sending as part of rollback. No live publication rollback is
authorized by this procedure. Record elapsed backup/restore and verification
times; production RPO/RTO and encrypted offsite custody remain Gate D.

### Disk headroom check (T-213)

From the authorized isolated project, run
`docker compose -p crosspost-pilot exec -T app python scripts/storage_headroom.py`.
Exit 0 = both volumes meet configured minima; 1 = low bytes or inodes; 2 =
invalid configuration or unreadable/missing directory. Output contains only
aggregate capacity, no file names. Proposed initial thresholds: 2 GiB per
volume and 10,000 available inodes; adjust explicitly using
`--min-runtime-bytes`, `--min-backup-bytes`, `--min-inodes`. This is a
point-in-time warning, not a reservation or guarantee of backup/build capacity.
If volumes share a filesystem, their reported free space must not be added.
Separately check the host Docker storage filesystem and actual backup size,
WAL, upload concurrency and update headroom. Never delete media or backups
automatically to recover space. No host cron or external alert installed yet.

### Scheduled online SQLite backup (T-207)

The authorized operator can explicitly enable a once-daily host timer after
Gate A/B/C acceptance. From the exact approved checkout, the command is:

`docker compose -p crosspost-pilot exec -T app python scripts/scheduled_backup.py`

The job reads the existing DB and writes private authenticated snapshot pairs
to /app/backups/scheduled. Exit 0 = independently verified pair, 1 = insufficient
headroom, 2 = overlap or failure. Monitor missing successful runs separately;
a failed/busy run is not success. Do not retry rapidly or run different backup
jobs concurrently. The reserve defaults to 2 GiB plus twice the observed
DB/WAL size; this is a conservative floor, not a guaranteed reservation.
No rotation is enabled: monitor capacity and arrange explicit verified
retention/offsite custody before increasing frequency. Schedule and retention
are operator decisions; no cron/systemd timer is installed by this change.

This is a DB-only, local, unencrypted copy (authenticated, not encrypted).
The required quiesced full bundle still includes media, browser profiles and
settings; separate encrypted offsite custody and key escrow remain Gate D.
Never put the archives in a public directory or attach them to a report.

For freshness monitoring run the same command with `--check-freshness`.
The default maximum age is 36 hours (proposed daily backup plus 12h margin).
Exit 0 = newest named pair verified and fresh; 1 = missing or stale; 2 =
corrupt, busy, invalid or unreadable. Verify every expected run separately;
this check does not prove that earlier scheduled executions succeeded.
The job shares the scheduled writer's lock and does not silently choose an
older snapshot if the newest is corrupted. Run on a private operator timer,
not on a public endpoint; no timer has been enabled yet.

### External pilot availability monitor (T-304)

On an authorized independent host with permitted access to the restricted
pilot ingress, set `CROSSPOST_MONITOR_MODE=closed_pilot`,
`CROSSPOST_HEALTH_URL=https://<pilot-domain>/health/pilot` and private
monitor credentials/state path as in OPERATIONS.md. The one-shot
`scripts/health_watch.py` adds a .pilot suffix to the state filename;
configure a separate base path per service. Schedule every minute only
after explicit installation. A successful pilot response cannot be interpreted
as publication readiness. Production monitoring defaults to publication mode
and /health. Neither monitor checks backup freshness or disk capacity; those
remain private host-side checks. Before live use, test real alert delivery,
outage and recovery from the independent host. Do not relax ingress to allow
monitoring. No monitor or Telegram bot activated by this change.

### Proposed bulk-import pilot boundary (owner scope decision required)

The legacy import commit writes rows individually and has no durable batch
admission key. A lost response/replay or revocation race is not safe. This
candidate disables bulk commit in production, including direct-file imports;
preview remains available. Individual editor scheduling is unchanged.
Do not work around the gate using development authentication. Owner must
accept this limited pilot scope or require atomic, fenced, replay-safe batch
admission before deployment. This is not a permanent import policy.

### Alternative to bulk-import restriction (proposed successor)

Protected atomic local import is implemented in the successor candidate. Same exact table bytes/name, ordered media and request parameters are blocked per profile incarnation, including after logout or cancellation; intentionally different input is a separate operation. No semantic duplicate detection or recovery receipt API. Review the calendar before changing a plan after an uncertain response. Production requires configured explicit timezone; external sources remain disabled. Development remote inputs are not covered by the exact replay marker. Database transaction excludes file preparation; orphan staging is possible and must not be automatically removed. This supersedes the restriction only after independent acceptance and owner approval; resource limits and import preview/settings mutation fencing remain separate checks.

### Proposed pilot request/import budgets

Caddy public ingress body limit is 550 MiB including multipart overhead.
Local import tables: 5 MiB, 2000 physical data rows plus header, 128 columns;
XLSX archive: at most 256 entries and 32 MiB declared expanded data.
Production bulk commit: at most 200 uploaded files, 512 MiB estimated staged
copies (same upload counted for each referenced row). Exceeding these limits
requires smaller batches; do not bypass by exposing the loopback app port.
These are per-request bounds, not per-tenant quotas, disk reservations,
concurrency guarantees or full hostile-file sanitization. Review temporary
multipart storage and host headroom before opening ingress. No automatic
cleanup or deployment is introduced.

Legacy operator-side connection, validation, browser/Telegram login and Telegram discovery routes are independently disabled by CROSSPOST_OPERATOR_CONNECTION_ENABLED=false. This gate is not tied to enabling publication; owner-approved provider setup can later be authorized separately. Local target CRUD remains available. Do not change flags to work around pilot restrictions.

Proposed concurrent upload budget: at most two in-flight multipart requests
per single application worker, covering body parsing and handler completion.
Overload returns 503 with Retry-After; verify the operation result before a
manual retry. No automatic retry is authorized. This is a per-process ceiling,
not per-tenant fairness, bandwidth/time limits, actual disk reservation or
protection against repeated sequential requests. Caddy still enforces the
streamed byte cap; the loopback application port must remain private. Actual
host capacity, temp spool filesystem, ingress restrictions and load tests
remain Gate B/C. Keep the one-worker contract.
