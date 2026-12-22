# Backlog (updated 2026-12-22)

Done items are listed in `docs/plan.md` and the ADRs; this file keeps only what is open.

## Needs the owner (accounts, approvals, hardware)
- [ ] APNs remote push (paid Apple Developer Program): lock-screen banners for Della's replies,
      proactive messages and server-side reminder escalation on iPhone. Design: ADR-0003, ADR-0006.
- [ ] Physical iPhone checklist: alerts while locked/backgrounded, notification taps, inline Reply.
- [ ] Google Calendar: create the OAuth client (docs/google_calendar_setup.md); code is complete.
- [ ] Drive / Gmail / Canvas / Slack: gated per ADR-0005 (scope reviews, workspace approval).
- [ ] Live transcription: choose a model and approve its price.
- [ ] Embedding provider for semantic memory search (new paid service).
- [ ] Production host: VPS, Caddy TLS, offsite backup copy, external uptime monitor (B12).
- [ ] Mac UI test needs Touch ID approval for UI automation when macOS asks.

## Buildable without new accounts (ideas, not commitments)
- [ ] Thread search and pinned messages
- [ ] Reactions that act (👍 confirm, ⏰ snooze) with owner confirmation
- [ ] Natural-language task edits in chat ("push it to Friday") as confirmable proposals
- [ ] Projects/subtasks; location reminders (on-device); habits
- [ ] Mac global hotkey "Ask Della"; Services menu; Live Activity; Apple Watch target
- [ ] Weekly review message

## Done this session (for traceability)
- [x] B13 fault-injection tests (tests/integration/test_fault_injection.py)
- [x] Tasks list sorted by deadline across pages (keyset cursor `d1|…`)
- [x] Contacts duplicate review (on-device, read-only; merge happens in the Contacts app)
- [x] Proactive messages in the thread (ADR-0007)
