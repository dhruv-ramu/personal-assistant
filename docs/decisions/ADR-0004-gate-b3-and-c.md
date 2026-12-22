# ADR-0004: Gate B3/C decisions — recurrence, plans, memory search, sync cache, extensions

Status: accepted (2026-12-22). Each item is reversible unless noted.

## 1. Recurrence subset
Daily / weekly (optional weekdays, every N weeks anchored on the first occurrence's week) /
monthly-by-day, interval 1-12, end by count or date. Day-of-month that a month lacks: `last_day`
(default) or `skip`, chosen per series and shown in the editor. **Only the next occurrence is
materialized, when the current one is completed**; a partial unique index on
`(series_id, occurrence_on)` makes that idempotent across retries, concurrent completions and
reopen→complete. Completing one never completes others. A DST-invalid wall time on a later
occurrence shifts forward rather than failing the series (deadlines entered by hand are still
rejected). Not supported: arbitrary RRULE, "last Friday of the month".

## 2. Daily plan and check-ins
A plan is an owner-confirmed list of existing task ids for one local day; suggestions use the
briefing ranking and nothing changes until the owner confirms. Check-ins are opt-in, delivered as
finite dated local notifications (next 7 days) in the device schedule, never infinite repeats.

## 3. Memory search
Lexical: Postgres FTS (`websearch_to_tsquery`, generated `tsvector` + GIN) over memories and
extracted document segments, filtered by owner + device domains *before* ranking. Semantic: a
`SemanticRetriever` protocol; **no embedding provider is configured** (would be a new paid service
— owner decision). Fusion: RRF (k=60), then source-confidence and gentle recency weights. No LLM
relevance scores. Corrections supersede; delete redacts text and keeps the provenance row.
Chat gets up to 5 lexically relevant memories from the conversation's domain in the user turn.

## 4. Device read-sync and offline cache
Postgres triggers write `change_log` for tasks/memories/plans (no app path can skip it).
`GET /v1/sync/changes` returns the latest state per entity, tombstones for deletes **and for
anything the device can no longer see** (revoked domain), with an HMAC cursor bound to
owner + device. The iPhone keeps a file-protected JSON snapshot (no GRDB/SwiftData yet: volume is
small and the server is authoritative); writes keep using the existing idempotent action queue.
Revisit with SQLite if the cache exceeds ~10k entities.

## 5. Widgets and Share Extension on the free Personal Team
Verified: the Personal Team can sign the `application-groups` entitlement (built and signed for
the owner's iPhone). Extensions hold **no credentials**: the widget reads a counts-only snapshot
(titles omitted when lock-screen details are hidden); the Share Extension writes to an App Group
inbox that the app files as captured tasks with item-id idempotency keys.

## 6. Siri / Shortcuts
App Intents run in the app process and share the single `AppModel`/`SessionManager`, so two
session managers never rotate the same refresh token.

## 7. On-device sources
Apple Calendar (EventKit, full access requested on tap) and Contacts (limited access respected)
are read on the iPhone only and never uploaded. Server-side calendar sync (Google) remains Gate D.

## 8. Refresh grace window (threat-model B10)
A rotated refresh token may be replayed **once within 30 s** while its successor is unused; the
unused successor is revoked so one session survives. Any other replay revokes the family.
Trade-off: an attacker holding a stolen token within that window could win the race once; the
legitimate device then sees `session_revoked` and the event is audited (`retry_within_grace`).

## 9. macOS companion
Menu-bar app (sandboxed, network-client only), ad-hoc signed to run locally, pairs as its own
revocable `macos` device. No local file indexing yet (spec §10.9 needs an explicit folder grant).
