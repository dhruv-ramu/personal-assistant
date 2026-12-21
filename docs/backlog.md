# Phased backlog

## Gate B (ordered)
- [ ] B1 `POST/DELETE /v1/devices/{id}/push-token`, encrypted token storage, `apns_environment`
- [ ] B2 APNs provider: ES256 JWT (Team ID, Key ID, .p8 from secrets file), HTTP/2, collapse IDs, 410 → invalidate
- [ ] B3 `notification_attempts.state = accepted_by_provider`; never "delivered"
- [ ] B4 iOS: register for remote notifications, categories, action handling, acknowledge/snooze endpoints
- [ ] B5 Local fallback horizon + `/v1/notifications/schedule` + client receipts
- [ ] B6 Priority reminder profiles + escalation + quiet hours (`reminder_rules`)
- [ ] B7 Anthropic adapter, `model_registry` config, `agent_runs`, budgets (60/80/95/100 %)
- [ ] B8 Evals corpus v0 (deadline extraction, DST, injection) run in CI with the mock + recorded fixtures
- [ ] B9 Voice capture + transcription; photo/PDF ingestion with artifacts
- [ ] B10 Refresh-rotation grace window (lost-response case) — see threat model
- [ ] B11 Device-key bound pairing (Secure Enclave) — ADR-0001
- [ ] B12 External monitor wiring + alert on stale `/health/worker`
- [ ] B13 Fault-injection tests: kill between lease and provider call; between provider accept and DB write

## Gate C
- [ ] Local cache ADR (GRDB vs SwiftData) and `/v1/sync/changes` with tombstones
- [ ] Memory retrieval (FTS + vector, RRF), citations, corrections that supersede
- [ ] Share Extension, widgets, App Intents; macOS menu bar
- [ ] Contacts with limited-access handling; identity merge review queue

## Gate D–F
See DELLA_02 §10 and §14; each connector gets its own ADR + feasibility check first.

## Known small items
- [ ] Tasks list sorts by deadline within a page only (pagination is by `created_at`)
- [ ] `Today` "Next up" card is a static not-connected state until Gate D
- [ ] Settings → Integrations rows are informational (no connect flow yet, by design)
