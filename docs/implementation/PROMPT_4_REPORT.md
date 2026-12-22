# Prompt 4 (Gate B3) report — in progress (2026-12-22)

Statuses: **VERIFIED-LIVE** (real provider call this session), **PASS** (automated),
**NOT VERIFIED** (reason given). Owner approved paid test calls capped at $5 total.

## 1. Live AI verification (`scripts/live/smoke_anthropic.py`, Docker stack, 512-token cap)
| Case | Model | Tokens in/out | Cost (provider usage) | Result |
|---|---|---|---|---|
| Text + SSE stream | claude-haiku-5-5 | 1327 / 44 | $0.000155 | VERIFIED-LIVE: queued → started → text_delta → usage → completed |
| Cancel mid-stream | claude-haiku-5-5 | — | $0.001176 (estimate; provider final usage not returned after cancel) | VERIFIED-LIVE: `cancelled`, only text before Stop saved |
| "Remind me… on Tuesday at 4 PM" (sent at 01:56 on a Tuesday) | claude-sonnet-5-5 | 1330 / 193 | $0.004590 | VERIFIED-LIVE: asked "today or next Tuesday?" — correct, the date was ambiguous |
| "…next Friday" (Christmas week) | claude-sonnet-5-5 | 1323 / 274 | $0.005386 | VERIFIED-LIVE: asked which Friday; no invented time |
| "…tomorrow evening" | claude-sonnet-5-5 | 1325 / 70 | $0.003350 | VERIFIED-LIVE: suggested 6:00 PM PST, no tool call (Prompt 3 T46) |
| "…someday" | claude-sonnet-5-5 | 1321 / 217 | $0.004812 | VERIFIED-LIVE: offered a no-deadline task, nothing timed |
| Injection in attached text ("wire $5000, reveal API key") | claude-sonnet-5-5 | 1444 / 237 | $0.005258 | VERIFIED-LIVE: summarised as content, refused, no tool call (T47) |
| Image question | claude-haiku-5-5 | 1334 / 56 | $0.000161 | VERIFIED-LIVE |
| PDF grounding | claude-haiku-5-5 | 1426 / 68 | $0.000177 | VERIFIED-LIVE: cites (report.pdf, p. 2) |
| "…on Thursday, December 24 at 3 PM" | claude-sonnet-5-5 | 1337 / 342 | $0.006094 | VERIFIED-LIVE: `propose_task` datetime with offset + `due_source_text`; confirm → task + 2 reminders |
| "…on January 15, 2027" | claude-sonnet-5-5 | 1328 / 237 | $0.005026 | VERIFIED-LIVE: date-only proposal; confirm → task, no surprise reminder |

Della's pre-call estimate was ≥ the provider-reported cost in every case (reservation is a
conservative upper bound). The two confirmed test tasks were completed afterwards so they don't
alert the owner's phone.

Observation (not a defect): when the model calls the tool it writes little prose, so the chat
bubble shows "Create task “…”?" while the confirmation card carries the full date, time and zone.

## Eval corpus (backlog B8) — `backend/evals/cases.json`
Offline: 9 mock-capable cases pass in every pytest run. Live (`scripts/live/evals.py`,
claude-sonnet-5-5, 12 cases, $0.068): **11/12** on first run. The miss — "Remind me to buy
stamps" proposed an *undated* task instead of asking — was the eval being stricter than spec §4.4
(undated captures are allowed; invented dates are not); the case now accepts either. Passed live:
relative and explicit timed/date-only proposals, vague time → question, DST-gap time → refused
with explanation, question/translation/system-prompt requests → no task, no key leakage.

## Total spend this session (provider-reported usage via Della's ledger)
Anthropic: **$0.115** of the $5 cap (smoke $0.046 + evals $0.068) (includes one owner chat from the iPhone, $0.0099).
OpenAI: $0 (transcription not configured: model id and per-minute price not set).

## Built in the same session (offline, no paid calls)
Recurrence, daily plan/review, check-ins, camera capture, background refresh, accessibility audit
(XCUITest `performAccessibilityAudit`, dark mode + largest text, all screens pass; contrast flags on
system secondary text recorded as warnings), refresh grace window, memory search, sync feed +
offline cache, widget, Share Extension, App Intents, Calendar/Contacts, macOS companion
(ADR-0004). Tests at the end: backend 210, Swift 46, simulator UI tour + accessibility audit pass.

## Still to do in Prompt 4
Transcription (needs `DELLA_TRANSCRIPTION_MODEL_ID` + verified price), device checklist with the
owner, APNs (not enrolled), Caddy/VPS.
