# Della delivery plan

Gates follow DELLA_02 §16. Each gate ends with automated tests and an honest build report.

## Gate A — reproducible foundation ✅ (this session; see build_report.md)
Acceptance criteria and status:
- [x] `docker compose up -d --build` → `/health/ready` ok (migrations at head)
- [x] Migrations apply to a clean DB, downgrade, re-apply; `alembic check` shows no drift
- [x] Synthetic owner bootstrap + one-time pairing; outsiders get 401
- [x] Task and chat message survive API/worker/scheduler restart
- [x] Due reminder reaches the **mock sink** after restart (no device notification claimed)
- [x] Swift package builds + tests on macOS; iOS app compiles for simulator and device (unsigned)
- [x] Swift client end-to-end against the local API (pair, task, chat, confirm, complete, logout)
- [ ] App run on a simulator/physical iPhone 13 (no simulator runtime installed; owner step)

## Gate B1 — real AI chat, streaming, media ✅ code complete (Prompt 2)
See docs/implementation/PROMPT_2_TEST_REPORT.md. Live provider calls NOT VERIFIED (no keys); remaining
items in docs/implementation/PROMPT_2_DEFERRED.md.

## Gate B2 / Prompt 3 — reliable alerts (next)
Ordered by weakest verified critical capability:
1. **APNs**: device token registration endpoints, ES256 provider JWT, HTTP/2 sender, 410 handling,
   `accepted_by_provider` ≠ delivered; physical iPhone verification (needs Apple Developer Program).
2. **Local notification fallback**: `/v1/notifications/schedule`, bounded horizon, iOS reconciliation,
   categories ACK / SNOOZE_15 / OPEN_TASK; `/v1/reminders/{id}/acknowledge|snooze`.
3. **Reminder profiles** per priority (blueprint §5), escalation stages, quiet hours.
4. **Real model adapter** (Anthropic first) behind `ModelProvider`, model registry, structured
   outputs, `agent_runs` cost accounting, daily/monthly budget enforcement with deterministic fallback.
5. **Capture**: voice (tap-to-record, editable transcript), photo/PDF upload with size caps,
   SHA-256, MIME sniffing, artifacts storage.
6. External uptime monitor on `/health/ready` + `/health/worker`; fault-injection tests T01–T07, T18, T25.

## Gate C — memory, offline sync, Mac
SQLite/GRDB vs SwiftData ADR; `/v1/sync/changes`; memory search (FTS + pgvector, domain filter
before ranking); Share Extension; widgets; macOS menu-bar companion; Face ID lock.

## Gate D — connectors (policy-gated)
Google Calendar (read-only, production OAuth) → Contacts/People → Drive `drive.file` →
Canvas (after access approval) → Gmail (after restricted-scope review) → Slack (workspace approval).

## Gate E — proactive chief of staff. Gate F — production operations (VPS, Caddy TLS, encrypted
offsite backups, restore drills, cost alarms, distribution).

See `backlog.md` for the itemised list.
