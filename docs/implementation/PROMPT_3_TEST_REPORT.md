# Prompt 3 (Gate B2) test report — 2026-12-21

**PASS** = automated test ran and passed this session · **PASS-sim** = verified in the iOS
simulator against the local API this session · **SKIP** = not run (reason given). Nothing here was
run on the physical iPhone, and no paid AI or APNs call was made.

## Commands (final run)
| Command | Result |
|---|---|
| `uv run ruff check src tests` + `ruff format --check` | clean |
| `uv run mypy` (strict) | no issues, 82 files |
| `uv run pytest` (isolated `della_test` DB) | **180 passed** (121 Gate A/B1 + 59 Gate B2) |
| `swift test` (DellaKit, Xcode 27.3) | **42 passed** (26 earlier + 16 Gate B2) |
| `xcodebuild -project Della.xcodeproj -scheme Della -destination 'generic/platform=iOS Simulator' CODE_SIGNING_ALLOWED=NO build` | BUILD SUCCEEDED, no compiler warnings |
| `xcodebuild … -destination 'platform=iOS Simulator,name=iPhone 17e' test` (Debug, simulator, no signing needed) | **TEST SUCCEEDED** `testPairAndTourEveryScreen` against the local API |
| `alembic upgrade head → downgrade 0003 → upgrade → check` (scratch DB) | OK, no drift |
| `scripts/demo_gate_b2.sh` (local API via `uv`, synthetic data) | completed (output below) |

Evidence: `backend/tests/unit/test_b2_planner.py`, `backend/tests/integration/test_b2_tasks_reminders.py`,
`backend/tests/integration/test_b2_briefing_chat.py`, `backend/tests/unit/test_config_and_redaction.py`,
`apple/DellaKit/Tests/DellaCoreTests/ReminderTests.swift`, `apple/iOS/UITests/DellaUITests.swift`,
screenshots `docs/screenshots/b2/`.

## A. Canonical tasks and time
| ID | Status | Evidence |
|---|---|---|
| T01 timed deadline, UTC + zone kept | PASS | `test_t01_timed_task_utc_and_zone_and_standard_reminders` |
| T02 date-only: `due_at` NULL, no midnight UTC | PASS | `test_t02_date_only_has_no_instant_and_no_surprise_reminder` |
| T03 date-only stable across LA/Kolkata | PASS | `test_t03_t13_date_only_keeps_calendar_date_across_zones` |
| T04 spring-forward gap rejected | PASS | `test_t04_…`, `test_invalid_inputs_are_typed` (API) |
| T05 fall-back overlap needs offset; Kolkata has neither | PASS | `test_t05_…`, `test_t05b_…` |
| T06 same instant from two offsets | PASS | `test_t06_…` |
| T07 unknown zone / naive input | PASS | `test_t07_…`; naive `remind_at` rejected (`naive_datetime`) |
| T08 complete keeps history, invalidates reminders | PASS | `test_t08_…` (also asserts response summary = 0, a bug found by the demo) |
| T09 reopen re-plans with current policy | PASS | `test_t09_…` |
| T10 stale update: 409, no side effects | PASS | `test_t10_…` (instance + revision counts unchanged) |
| T11 idempotent create incl. reminders | PASS | `test_t11_…` |
| T12 other device/domain can't list/read/act | PASS | `test_t12_…` (404 on task, reminders, action; empty schedule) |
| T13 overdue computed; date-only = next local day | PASS | `test_t13_…`, unit T03/T13 |
| T14 `remind_at` without due date | PASS | `test_t14_…` (API), unit `test_t14_…` |

## B. Reminder generation and concurrency
| ID | Status | Evidence |
|---|---|---|
| T15 standard offsets exact | PASS | unit `test_t15_…`, API `test_t01_…` |
| T16 past offsets skipped, no burst | PASS | `test_t16_…` |
| T17 date-only reminder separate from due date | PASS | `test_t17_…` |
| T18 reschedule supersedes atomically, revision++ | PASS | `test_t18_…` (only newest instances keep pending jobs) |
| T19 completion during claim → no-op | PASS | `test_t19_…` |
| T20 concurrent workers never share a job | PASS | `test_t20_t21_…` (3 threads, 6 jobs) + Gate A `test_two_workers_never_lease_the_same_job` |
| T21 crashed lease reclaimed | PASS | `test_t20_t21_…` |
| T22 repeated execution doesn't duplicate | PASS | `test_t22_…` |
| T23 backoff, retry cap, dead letter | PASS | `test_t23_…` |
| T24 no APNs → never "delivered/sent" | PASS | `test_t24_…`; production guard `test_t56_…` |
| T25 quiet hours cross midnight, zone, boundaries | PASS | `test_t25_…`, `test_t25b_…`, `test_t25c_…` |
| T26 escalation ≤1, stops on ack | PASS | unit `test_t26_…`, API `test_t26_…` |
| T27 per-task and per-owner daily caps | PASS | unit `test_t27_…`, API `test_t27_owner_daily_cap` |
| T28 scheduler/worker staleness detected separately | PASS | `test_t28_…` (API live still 200) |

## C. Local iOS notifications and sync
| ID | Status | Evidence |
|---|---|---|
| T29 permission granted → real local scheduling | PASS + PASS-sim | Swift `t29_…` (fake center); simulator: permission granted, test notification accepted, 7–9 Della requests registered from the real schedule |
| T30 denied → warning, no false success | PASS | Swift `t30_…`; API `test_t30_…` |
| T31 diff removes only stale Della ids | PASS | Swift `t31_…` (test + other ids untouched) |
| T32 older revision can't undo newer | PASS | Swift `t32_…` |
| T33 cap, reserve, deterministic order | PASS | Swift `t33_…`, Python `test_t33_…` |
| T34 alert persists while backgrounded | **SKIP** | Needs the physical iPhone (manual step 4 below) |
| T35 tap routes to task; missing task neutral | PARTIAL | routing data tested (`t35_…`); "Task no longer available" state implemented; a real notification tap was not exercised in the simulator |
| T36 acknowledge idempotent, not completion | PASS + PASS-sim | API `test_t36_…`, Swift `t36_t38_…`; simulator: Acknowledge → "Acknowledged", task still "Mark complete" |
| T37 snooze: one instance, due unchanged | PASS | API `test_t37_…`, Swift `t37_…`, concurrent duplicate test |
| T38 offline action persisted, synced once | PASS | Swift `t36_t38_…` (survives relaunch; sent once with same event id) |
| T39 conflicting offline action shown | PASS | API `test_t39_…`, Swift `t39_…` |
| T40 completion removes pending requests | PASS | Swift `t40_…`; demo shows 0 items after completion |
| T41 no tokens/sensitive data; redaction | PASS | Swift `t41_…`, API `test_schedule_is_bounded_redacted_and_versioned` |
| T42 provisional snooze can't multiply | PASS | Swift `t42_…` |
| T43 stale schedule → warning, no success | PASS | Swift `t43_…`, API receipts test (25 h → `stale`, coverage `none_verified`) |

## D. Chat, briefing, reliability, regression
| ID | Status | Evidence |
|---|---|---|
| T44 proposal validated, needs confirmation | PASS + PASS-sim | `test_t44_…`, `test_t44b_…`; simulator card shows date/time/zone and "Saved. 2 reminders are scheduled on this iPhone." only after a real receipt |
| T45 no AI key / AI disabled → tasks & reminders work | PASS | `test_t45_…` (budget-exhausted path shares the same independence: no task code touches the budget) |
| T46 vague time → explicit interpretation | PASS (mock) | `test_t46_…`; real-model behaviour UNVERIFIED (no key) |
| T47 injected text can't create a task | PASS (mock) | `test_t47_…`, B1 `test_b1_06_…`; real model UNVERIFIED |
| T48 briefing buckets and order (fixed clock) | PASS | `test_t48_…` |
| T49 unconnected sources labelled, nothing invented | PASS + PASS-sim | `test_t49_…`; Today shows "Only tasks saved in Della are included." |
| T50 permission UX without paid entitlement | PASS-sim | Personal Team build; Settings › Notifications › Allow → Enabled |
| T51 forged/foreign receipts rejected | PASS | `test_t51_…` |
| T52 fresh + upgrade-from-B1 migration preserves data | PASS | `test_t52_…` + alembic round trip |
| T53 rollback leaves no orphans | PASS | `test_t53_…` |
| T54 Prompt 2 regressions | PASS | all 121 earlier tests still pass; UI test still streams a chat reply |
| T55 simulator build + Today/Tasks/Settings | PASS-sim | xcodebuild + XCUITest |
| T56 production rejects mock delivery / APNs / mock AI | PASS | `test_t56_…` (3 cases) |

## Bugs found and fixed during this session
1. **`ON CONFLICT … WHERE` with a bound parameter** failed once psycopg switched to server-side
   prepared statements (after 5 runs on a connection) — receipts returned 500 in the simulator run.
   Fixed with a literal predicate; `test_repeated_receipts_survive_prepared_statements` fails
   without the fix and passes with it.
2. **Completion response showed a stale reminder count** (session without autoflush) — found by
   `demo_gate_b2.sh`; fixed by flushing after reconcile; asserted in T08.
3. **Crash after pairing** from `MainActor.assumeIsolated` evaluated off the main actor — found by
   the UI test; removed.
4. Gate A latent issue: a title-only edit bumped the task version and made that task's existing
   reminder jobs "obsolete". Supersession is now explicit, so edits that don't affect timing keep
   their reminders.

## Demo output (`scripts/demo_gate_b2.sh`, abridged)
```
reminders: [('deadline_offset',120,…), ('escalation',120,…), ('deadline_offset',30,…), ('escalation',30,…)]
date-only: {'kind': 'date', 'at': None, 'on': '2030-01-08', …} | reminders: none (no surprise alert)
revision 13 | counts {'pending_in_horizon': 17, …, 'omitted_by_cap': 0} | first title: Della reminder
{'recorded': 17, 'already_recorded': 0, 'rejected': 0, 'current_revision': 13, 'stale': False}
device: in_sync | coverage: local_iphone | remote push: not_configured
ack: applied | task state: planned
ack redelivered: replayed = True
snooze: applied | next: … | due changed: False
state: completed | upcoming reminders: 0
new revision 21 | items for this task: 0
reminders: ready [] | remote push: not_configured
```
The receipt in the demo is posted by the script standing in for the phone; the real device receipt
was exercised by the simulator UI test.

## Manual hardware checklist (owner, iPhone 13) — not yet run
See docs/SETUP_HUMAN_ONLY_PROMPT_3.md. Results to record here: permission prompt, 2-minute test
alert with app closed, locked-phone alert, Acknowledge/Snooze from the lock screen, airplane-mode
acknowledge then reconnect, timezone change LA → Kolkata, Focus mode behaviour.
