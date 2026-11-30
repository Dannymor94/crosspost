# Closed pilot functional checkpoint — 2026-11-29

Review base: #99 candidate `ede7de91855e7cc41dc9dae9029cf23bd8cd21f6`. This is a scope and evidence ledger, not QA approval or deployment authorization.

| Workflow | Implemented candidate | Remaining acceptance |
|---|---|---|
| Account | Owner-issued invite/recovery, login/logout, MFA, client account creation; unknown response handling | Closed-pilot flags off; synthetic bootstrap, actual browser and independent security review |
| Role boundaries | Profile-scoped access, generation fence for draft/publication/calendar/moderation/support | Remaining privileged mutation matrix, concurrent requests, independent QA |
| Connection | Status, instructions, initial Telegram/Instagram/Telegraph opt-in | Flags off in pilot; real permissions, reconnect and VK/Yandex mobile browser onboarding gated |
| Editor | Draft, file selection, targets, preview, admin articles, schedule, live gate | Actual pages at all viewports; unknown operation receipt; client post-only; no per-platform variants |
| Calendar | List/day/week/month, create at time, time-only CAS move | Physical device/keyboard; concurrent changes; no required drag-drop |
| Moderation | Pending queue, approval/rejection, scoped reason in history | Audit both roles, partial failure, race, legacy ambiguous cancellations |
| History and attention | Scoped search/filter, observed outcomes, reuse text, recent 20 warnings | No external transport or persistent unread state; no full receipt inferred |
| Import | Local CSV/XLSX and file uploads, mapping and scheduling | Review mutation and idempotency; remote sources disabled in production |
| Diagnostics | Admin log summary and filtered pages; explicit refresh | Resource limits, retention, sensitive data and screenshot access review |
| PWA | Install manifest, public offline shell, opt-in | Actual trusted HTTPS, iOS/Android, no private caches |

## Next: UI/UX and release acceptance

- Test real / and /client pages at 360/390/768/1440 CSS px, light/dark, keyboard and touch, navigation, focus, overflow, loading/error/empty states. Use synthetic data, no actual provider calls.
- Critical bootstrap currently loads React/Preact/HTM via external CDN: verify exact versions, licenses, and move critical assets to a local pinned distribution before relying on restricted egress. Review all other external browser resources.
- Recheck operation recovery after session rotation; no replay of unknown or SUBMITTED. Review remaining import and privileged writes, body/upload limits, media isolation and logs before Gate A.
- Reuse exact-head CI and Docker evidence; latest candidate is not yet independently accepted. Do not equate projection tests with full-page or physical device acceptance.
- Infrastructure and VPS gates are in [VPS_PILOT_ACCEPTANCE.md](VPS_PILOT_ACCEPTANCE.md). No VPS access assumed. No live dispatch or real-data migration in closed pilot.

## Outside current closed-pilot scope

Full reusable media library, saved templates and deletion, external notification transport, new channels, automatic token renewal, Telegram Companion, per-platform text and live rollout are not represented as delivered. Remote sheet/media import, browser-provider self-service and real account onboarding remain separate security/provider gates. T-212 policy is not changed. This checkpoint does not waive any existing roadmap or owner decision.

Update: proposed T-410 production bulk-commit containment retains local preview
only; individual scheduling remains available. Owner scope decision and
independent QA required. Full bulk import is not accepted for deployment until
atomic replay-safe batch admission is implemented, or the limited pilot scope
is approved.

Successor proposal implements fenced atomic local bulk scheduling and exact-payload replay rejection. Do not treat #111 preview-only restriction or the successor as approved until exact-head review; no live deployment. No semantic dedup or recovered receipt API.
