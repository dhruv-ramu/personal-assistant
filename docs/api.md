# API v1 (Gate A)

All responses: `{"data": …, "meta": {"trace_id": "…", "next_cursor": …}}`.
Errors: `{"error": {"code", "message", "retryable", "details"}, "meta": {"trace_id"}}`.
`X-Request-ID` is accepted/echoed. Owner routes need `Authorization: Bearer <access_token>`.
OpenAPI at `/docs` in development (disabled in production).

| Method | Path | Notes |
|---|---|---|
| GET | `/health/live` | process only |
| GET | `/health/ready` | DB + migrations; 503 when not ready |
| GET | `/health/worker` | `X-Monitor-Token` or bearer; 503 when scheduler/worker stale |
| POST | `/v1/auth/pair/start` | `{platform, device_name}` → `{challenge_id, expires_at}` |
| POST | `/v1/auth/pair/complete` | `{challenge_id, code}` → 201 tokens; 401 `pairing_failed`; 429 |
| POST | `/v1/auth/refresh` | `{refresh_token}` → new pair; 401 `refresh_reuse` revokes family |
| POST | `/v1/auth/logout` | revokes the session family |
| GET | `/v1/me` | profile, home zone, authorised domains |
| GET | `/v1/devices` | enrolled devices |
| DELETE | `/v1/devices/{id}` | revoke device and all its sessions |
| POST | `/v1/tasks` | **Idempotency-Key required**; body below |
| GET | `/v1/tasks?view=today\|upcoming\|open\|all\|completed&domain=&limit=&cursor=` | |
| GET | `/v1/tasks/{id}` | + `history`, `reminders`; `ETag: "<version>"` |
| PATCH | `/v1/tasks/{id}` | **If-Match required** (428 if missing, 409 + current on stale) |
| POST | `/v1/tasks/{id}/complete` | If-Match; cancels pending reminders |
| POST | `/v1/tasks/{id}/reopen` | If-Match; `{reason}` |
| POST | `/v1/chat/messages` | `{client_message_id, body, security_domain}`; idempotent on client id |
| GET | `/v1/chat/messages?after_seq=&before_seq=&limit=` | `next_cursor` = last `seq` |
| POST | `/v1/chat/proposals/{message_id}/confirm` | runs the trusted tool |
| POST | `/v1/chat/proposals/{message_id}/dismiss` | |
| GET | `/v1/integrations` | always `connected: false` in Gate A |
| GET | `/v1/notifications/status` | `server_push: not_configured`, `delivery_sink: mock_sink` |

### Task body
```json
{"title": "Complete problem set", "priority": 3, "security_domain": "university",
 "due": {"kind": "datetime", "at": "2027-01-08T18:00:00-08:00", "timezone": "America/Los_Angeles"}}
```
`due.kind`: `none`; `date` with `on: "YYYY-MM-DD"` and optional `timezone` (omitted = floating);
`datetime` with `at` + IANA `timezone` (required). A wall-clock `at` without offset is resolved in
`timezone`; DST gaps → 422 `nonexistent_local_time`, overlaps → 422 `ambiguous_local_time`.

### Idempotency
Mutations accept `Idempotency-Key` (required on `POST /v1/tasks`; chat uses the client message id).
Same key + same body → original response with `Idempotent-Replayed: true`. Same key + different
body → 409 `idempotency_key_reused`. Keys are scoped per device and route.
