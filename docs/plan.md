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

## Gate B2 — tasks, reminders, local iPhone notifications ✅ code complete (Prompt 3)
See docs/implementation/PROMPT_3_TEST_REPORT.md and ADR-0003. Verified with automated tests and the
iOS simulator; **physical iPhone checklist not run yet**; APNs not built (needs the paid Apple
Developer Program). Check-ins and recurrence show "Coming later".

## Gate B3 — go live + finish Prompt 3 leftovers ✅ mostly (2026-12-22)
Live Anthropic verified (11 cases, $0.046; docs/implementation/PROMPT_4_REPORT.md). Built:
recurrence, daily plan + review, opt-in check-ins, camera, background refresh, accessibility audit
(dark + largest text), refresh-token grace window. Still open: live transcription (needs model id +
price), iPhone hardware checklist with the owner, APNs (paid program).

## Gate C — memory, offline sync, Mac ✅ core built (2026-12-22, ADR-0004)
Done: memories with provenance/corrections, hybrid search (FTS + RRF; embeddings not configured),
chat grounding, read-sync feed + offline cache, widget, Share Extension, Siri/Shortcuts intents,
Apple Calendar "Next up" and Contacts birthdays (on-device), macOS menu-bar companion.
Open: embedding provider choice, Face ID app lock, device-key-bound pairing (B11), Mac folder
indexing, contact identity merge queue.

## Gate D — connectors (policy-gated)
Google Calendar (read-only, production OAuth) → Contacts/People → Drive `drive.file` →
Canvas (after access approval) → Gmail (after restricted-scope review) → Slack (workspace approval).

## Gate E — proactive chief of staff. Gate F — production operations (VPS, Caddy TLS, encrypted
offsite backups, restore drills, cost alarms, distribution).

See `backlog.md` for the itemised list.
