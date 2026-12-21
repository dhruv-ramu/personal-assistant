# Threat model (Gate A baseline)

Scope: local/dev stack, single owner, no external integrations. Production hardening is Gate F.

| Threat | Gate A control | Residual / later |
|---|---|---|
| Anonymous access to owner data | Every `/v1` owner route depends on `Principal`; tests T1 | — |
| Rogue device pairing | Code made only by SSH-side CLI; 8 chars from 30-symbol alphabet (~6.6e11); HMAC-SHA256 with server secret at rest; 10 min TTL; single use (row lock); one live code; code invalidated after 5 wrong guesses; challenge limited to 5 tries/5 min; per-client 5 failures/15 min and global 20/h → 429 | Device-key binding (Secure Enclave proof-of-possession) deferred: ADR-0001 |
| Stolen refresh token | Hashed at rest; rotates on every use; reuse of a rotated token revokes the whole family; device revocation kills all sessions | A refresh whose response is lost on the network leaves the client with a rotated token → family revoked → re-pair. Grace window considered for Gate B |
| Stolen access token | Opaque, 15 min, hashed lookup, revoked immediately with session/device | — |
| Stolen iPhone | Refresh token in Keychain `ThisDeviceOnly`; revoke from another device or CLI | Face ID app lock: Gate C |
| Cleartext token exchange | Production config refuses non-HTTPS public URL; app refuses `http://` except loopback; ATS allows only local networking | Certificate pinning: evaluate Gate F |
| Cross-domain retrieval | SQL-level domain filter on every list/get; 404 for out-of-scope; tests T13 | Search/embeddings must filter before ranking (Gate C) |
| Prompt injection / model writes | Model output is schema-validated data; no DB session in providers; only owner-confirmed tools write; tests T12 | Real providers + untrusted documents: Gate B/C evals |
| Duplicate / replayed mutations | Idempotency keys (same body → replay, different → 409); If-Match versions | — |
| Secrets in logs | JSON logs redact bearer/token patterns and sensitive keys; no request bodies logged; validation errors don't echo input; tests T17 | Log shipping/retention policy: Gate F |
| Tampering with history | DB triggers make `task_events`, `audit_logs` append-only | DB superuser can still alter; offsite backups Gate F |
| SQL injection | SQLAlchemy parameterised queries only | — |
| Public database | Postgres has no published port in base compose; dev overlay binds 127.0.0.1 only | Firewall on VPS: Gate F |
| Default credentials in prod | `Settings` refuses production with dev secret, example DB password, bootstrap on, missing monitor token, wildcard CORS | Secrets file outside Git with mode 600 |
| Unlimited LLM bill | Only the mock provider exists; budget settings defined | Enforcement + accounting: Gate B |
| UCSD ResNet policy | Nothing listens on the campus network; dev binds loopback | Cloud VPS only |

## Gate B1 additions
| Threat | Control | Residual / later |
|---|---|---|
| Provider key exposure | Keys only in server env; `SecretStr`; never in responses/logs (B1-03); app never sees them | Secret manager in Gate F |
| Runaway AI spend | Conservative per-turn reservation under a per-owner lock; daily/monthly caps; 1 concurrent run; 12 turns/min; max output tokens; no automatic regeneration | Provider-side hard limit is the real cap — owner must set it |
| Duplicate paid generation | Idempotent turns; provider called once per run; reclaimed runs → `interrupted` | Network failure after provider acceptance may still bill once without a reply |
| Prompt injection via PDFs/images/transcripts | Wrapped as untrusted data, system rules forbid acting on it; only `propose_task` exists and it only proposes; owner confirms | Model compliance with real providers unverified until keys exist |
| Malicious uploads | Byte sniffing, executable/archive rejection, size caps on real bytes, Pillow pixel cap, pypdf with encryption refusal, mutagen/wave validation, generated storage keys, path containment | No AV scanning (low risk: files are never executed or served inline) |
| Attachment exfiltration | Bearer + domain check on every download; `attachment` disposition; no public URLs | — |
| Cross-domain context leakage | Context built only from the conversation's own domain + explicitly attached, same-domain artifacts (B1-22) | — |
| SSE stream after revocation | Session re-validated every 30 s; streams capped at 10 min | Up to 30 s of already-authorised events |
