# Backend rules (backend/**)
- Owner data queries must filter by `owner_id` AND the principal's `DomainScope`; return 404 (not 403) for objects outside scope.
- Mutations go through `api.deps.mutate` so Idempotency-Key semantics apply; task writes require If-Match.
- Never hold a DB transaction open across a network/model call; lease jobs, then act, then record.
- Model output is untrusted: validate with `llm.contracts`; only `llm.tools` may write, after owner confirmation.
- New tables/columns: add an Alembic revision and run `alembic check` (CI fails on drift).
- Logs: no request bodies, tokens, pairing codes or private text; use `extra=` fields that pass redaction.
