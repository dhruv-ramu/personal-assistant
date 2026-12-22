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
Also done (later the same day): Face ID app lock, device-key-bound refresh (B11), Mac folder
indexing + clipboard capture, eval corpus (B8). Open: embedding provider choice, contact identity
merge queue (contacts are on-device only so far).

## Gate D — connectors (policy-gated) — Google Calendar built (ADR-0005)
Google Calendar read-only is code complete and tested against a fake Google; owner creates an
OAuth client to enable it (docs/google_calendar_setup.md). Drive, Gmail, Canvas, Slack wait on the
gates in ADR-0005.

Original order:
Google Calendar (read-only, production OAuth) → Contacts/People → Drive `drive.file` →
Canvas (after access approval) → Gmail (after restricted-scope review) → Slack (workspace approval).

## Gate E — proactive chief of staff: rule-based suggestions built (reasons, cooldowns, cap);
Della writes first in the thread — morning brief, evening wrap-up, overdue nudges (ADR-0007).

## Messages-style app — one thread (ADR-0006) ✅ (2026-12-22)
One continuous conversation on iPhone and Mac, iMessage-style UI, reply banners with inline Reply,
unread badges; Mac app opens on the thread. Contacts duplicate review (on-device). Tasks sorted by
deadline across pages. Fault-injection tests (B13).
## Gate F — production operations: encrypted backups + restore drill and AI cost alarm built;
VPS, Caddy TLS in production, offsite copy and an external monitor need a server (owner).

See `backlog.md` for what is open (rewritten 2026-12-22).
