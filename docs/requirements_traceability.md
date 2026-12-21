# Requirements traceability (Gate A)

Paths: `B/` = `backend/`, `T/` = `backend/tests/`, `S/` = `apple/DellaKit/Tests/DellaCoreTests/`.

## Prompt 1 §G required tests
| # | Requirement | Code | Test(s) | Status |
|---|---|---|---|---|
| 1 | Anonymous cannot read chat/tasks | `auth/deps.py`, `api/deps.py:get_principal` | `T/integration/test_auth.py::test_anonymous_cannot_read_chat_or_tasks` | ✅ |
| 2 | Pairing: invalid, expired, reused, rate-limited | `auth/pairing.py`, `auth/ratelimit.py` | `test_invalid_code_fails`, `test_expired_code_fails`, `test_reused_code_fails`, `test_code_invalidated_after_repeated_wrong_guesses`, `test_pairing_rate_limited` | ✅ |
| 3 | Refresh rotation; reuse revokes family | `auth/sessions.py` | `test_refresh_rotation_invalidates_previous`, `test_refresh_reuse_revokes_family`; Swift `refreshesThenSendsBearerAndRotatesStoredToken` | ✅ |
| 4 | Revoked device can't refresh/access | `api/v1/devices.py`, `sessions.revoke_device_sessions` | `test_revoked_device_cannot_refresh_or_access`; Swift `revokedDeviceClearsCredentials` | ✅ |
| 5 | Task persists after API restart | `domain/tasks.py` | `T/integration/test_tasks.py::test_task_survives_api_restart`; demo step 7 (container restart) | ✅ |
| 6 | Idempotency replay / conflict | `domain/idempotency.py` | `test_idempotent_create_replays_and_conflicts`, `test_idempotent_patch_and_complete_with_keys`, `test_message_persisted_before_receipt_and_deduped` | ✅ |
| 7 | Stale version 409; audited update | `domain/tasks.py:_check_version` | `test_stale_version_conflicts_and_update_is_audited` | ✅ |
| 8 | Date-only stays date; datetime normalises | `domain/dates.py` | `T/unit/test_dates.py` (11 tests), `test_date_only_due_round_trips_as_date`, `test_datetime_due_normalizes`; Swift `dateOnlyLabelNeverShowsATime` | ✅ |
| 9 | Completion cancels reminders, keeps history | `domain/reminders.py:cancel_pending` | `test_completion_cancels_reminders_and_keeps_history`, `test_leased_reminder_for_completed_task_is_obsolete` | ✅ |
| 10 | Two workers never share a lease | `jobs/queue.py:lease` | `T/integration/test_jobs.py::test_two_workers_never_lease_the_same_job` | ✅ |
| 11 | Expired lease reclaimed; bounded retry → dead letter | `jobs/queue.py:reclaim_expired, fail` | `test_crash_reclaim_then_dead_letter_after_max_attempts`, `test_retry_backoff_is_bounded`, `test_terminal_error_dead_letters_immediately`, `test_lease_is_fenced` | ✅ |
| 12 | AI mock never writes; only validated tool | `llm/*`, `jobs/handlers.py:chat_respond` | `T/integration/test_chat.py::test_model_proposal_never_writes_until_confirmed`, `test_invalid_model_output_is_rejected_not_written` | ✅ |
| 13 | Domain-unauthorised fetch returns nothing | `domain/domains.py:DomainScope` | `test_domain_unauthorized_fetch_returns_nothing` | ✅ |
| 14 | Live healthy while worker/scheduler stalled | `api/v1/health.py`, `jobs/heartbeat.py` | `test_live_while_scheduler_stalled` | ✅ |
| 15 | Migrations apply to fresh DB; isolated test DB | `migrations/`, `tests/conftest.py` guards | `test_migrations_apply_to_fresh_database`; CI migration smoke | ✅ |
| 16 | SwiftUI states; compiles under Xcode | `DellaUI/*` | `make ios-build` (sim + device, unsigned) | ✅ compile · ⚠️ not run on simulator/device |
| 17 | No secrets in logs/snapshots | `logs.py`, `audit/redaction.py` | `T/security/test_secret_hygiene.py`, `T/unit/test_config_and_redaction.py`; Swift `errorMessagesNeverContainTokens` | ✅ |
| 18 | Unconfigured providers never claim success | `integrations/registry.py` | `test_integrations_are_honest`, `test_enabled_flag_without_connector_is_not_connected` | ✅ |

## Spec invariants
| Spec | Requirement | Where | Evidence |
|---|---|---|---|
| §5.1 / D1 | One deadline shape; date-only not midnight UTC | `tasks_due_shape` CHECK, `dates.py` | unit + integration tests |
| §6.2 | `overdue` computed, not a state | `dates.is_overdue` | `test_overdue_is_computed` |
| §6.4 | No transaction held across external call | `jobs/runner.py`, `handlers.chat_respond` | code review; handler structure |
| §6.5 | DST gap/overlap policy | `dates.resolve_local`, `local_time_on` | `test_dst_*` |
| §7.4 | Reschedule supersedes reminders by version | `reminders.reconcile` | `test_reschedule_supersedes_old_reminder` |
| §9.1 | CLI bootstrap, hashed code, ≤10 min, rotation | `pairing.py`, `sessions.py`, `config.pairing_code_ttl_seconds (le=600)` | auth tests |
| §9.2 | Owner + domain enforced at query level | `tasks._scoped`, `messages.list_messages` | T13 |
| §12.1 | Envelope, cursor pagination, Idempotency-Key, If-Match | `api/deps.py` | `test_views_and_pagination`, T6/T7 |
| §14.2 | Separate live/ready/worker health | `health.py` | T14 |
| §8.1 | Offline outbox with client ids | `DellaCore/Outbox.swift` | Swift `OutboxTests`, live E2E resend |
| I | Production refuses dev defaults | `config._production_guards` | `test_production_*` |

## Assumptions / unverified dependencies
- iPhone 13 runs iOS 18+ (owner to confirm device OS); app target is iOS 18.0.
- APNs, Google, Canvas, Slack: **not connected, not tested** (by design in Gate A).
- Visual design not verified on a simulator or device.
