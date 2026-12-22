# Della

A single-owner personal assistant: a native SwiftUI iPhone app, backed by a small always-on
FastAPI + PostgreSQL server with a durable reminder engine. You message Della like a person;
deterministic, tested code (not the language model) persists, schedules and audits everything.

**Status: Gate B2 code complete.** Tasks with date-only/timed deadlines and reminder templates,
real **local iPhone notifications** (Acknowledge / Snooze 15m / Open Task, offline-safe), a Today
dashboard, plus Gate B1 chat (streamed replies, photo/PDF/voice notes) and Gate A foundations.
Replies come from a clearly-labelled **mock model** until you add an AI key on the server
([`docs/ai_provider_setup.md`](docs/ai_provider_setup.md)); no live provider has been called yet.
Remote push (APNs) and integrations are not connected. Tested in the simulator; the physical
iPhone checklist is in [`docs/SETUP_HUMAN_ONLY_PROMPT_3.md`](docs/SETUP_HUMAN_ONLY_PROMPT_3.md).
What needs keys next: [`PROMPT_4_CLAUDE_CODE.md`](PROMPT_4_CLAUDE_CODE.md). See
[`docs/plan.md`](docs/plan.md) and [`docs/build_report.md`](docs/build_report.md).

| Document | Purpose |
|---|---|
| [`DELLA_01_HUMAN_BLUEPRINT.md`](DELLA_01_HUMAN_BLUEPRINT.md) | What Della is for, and why |
| [`DELLA_02_AI_ENGINEERING_SPEC.md`](DELLA_02_AI_ENGINEERING_SPEC.md) | Authoritative technical spec |
| [`PROMPT_1_CLAUDE_CODE.md`](PROMPT_1_CLAUDE_CODE.md) | Gate A build instructions |
| [`docs/`](docs/) | architecture, API, threat model, ADRs, setup, traceability |

## Requirements
macOS (Apple silicon), Docker Desktop, [uv](https://docs.astral.sh/uv/) (`brew install uv`),
XcodeGen (`brew install xcodegen`), Xcode for the iOS app. No accounts or API keys needed.

## Quick start
```sh
make setup              # backend deps (Python 3.13 via uv) + Swift packages
make up                 # db, migrate, api, worker, scheduler — bound to 127.0.0.1 only
curl -s localhost:8000/health/ready
# {"status":"ok","checks":{"database":"ok","migrations":"ok"}}

make bootstrap          # creates the single owner, prints a one-time code (10 min, single use)
make seed               # optional: synthetic [Sample] tasks
make demo               # Gate A demo (pair, task, chat, restart, mock reminder)
./scripts/demo_gate_b1.sh  # Gate B1 demo (streamed chat, PDF pages, uploads, transcription)
./scripts/demo_gate_b2.sh  # Gate B2 demo (reminders, device schedule/receipt, ack/snooze, complete)
```

### Run the iPhone app (simulator)
```sh
make ios-build          # regenerates apple/Della.xcodeproj and compiles (unsigned)
open apple/Della.xcodeproj
```
Choose an iPhone simulator and Run. On the pairing screen keep `http://localhost:8000`,
run `make pairing-code` and enter the code. (Install a simulator runtime first if Xcode has none:
`xcodebuild -downloadPlatform iOS`.) A physical iPhone needs signing and a secure route to your
server — see [`docs/SETUP_HUMAN_ONLY.md`](docs/SETUP_HUMAN_ONLY.md).

### Try it with curl
```sh
make pairing-code                                   # copy the code, e.g. ABCD-EFGH
CH=$(curl -s -XPOST localhost:8000/v1/auth/pair/start -H 'Content-Type: application/json' \
  -d '{"platform":"cli","device_name":"curl"}' | python3 -c 'import sys,json;print(json.load(sys.stdin)["data"]["challenge_id"])')
curl -s -XPOST localhost:8000/v1/auth/pair/complete -H 'Content-Type: application/json' \
  -d "{\"challenge_id\":\"$CH\",\"code\":\"ABCDEFGH\"}"          # → access_token, refresh_token
curl -s localhost:8000/v1/tasks -H "Authorization: Bearer $ACCESS"
```
Full endpoint list: [`docs/api.md`](docs/api.md).

## Tests and checks
```sh
make test        # backend pytest on an isolated della_test DB + Swift package tests
make lint typecheck
make ios-build   # iOS simulator + device compile
make backup-test # dump → restore → row-count comparison
```
Live Swift client ↔ local server test (opt-in):
`DELLA_E2E_CODE=<fresh code> make test-swift`.

## Layout
```
backend/            Python package `della` (api, worker, scheduler, admin CLI), Alembic migrations, tests
apple/DellaKit/     Swift package: DellaCore (API client, Keychain, outbox) + DellaUI (screens)
apple/iOS/App/      iOS app entry point; apple/project.yml generates the Xcode project
infra/              Docker Compose (base, dev, prod overlays), Caddyfiles
scripts/            demo and backup smoke test
docs/               architecture, api, threat model, decisions, plan, build report
```

## Troubleshooting
- **`/health/ready` 503 with `migrations: pending`** → `make migrate`.
- **`/health/worker` 503** → a component stopped ticking: `make logs`, then `docker compose -f infra/compose.yaml ps`.
- **Pairing says "Too many attempts"** → wait 15 minutes, then generate a new code (`make pairing-code`).
- **App shows "This device was signed out"** → the device was revoked or a refresh token was replayed; pair again.
- **`swift test` can't find `Testing`** → use `make test-swift` (it selects Xcode or the CLT paths).
- **Port 5433/8000 in use** → edit `infra/compose.dev.yaml` (keep the `127.0.0.1:` prefix).

## Ground rules
No secrets in Git or chat; the server runs only in the cloud or on loopback (never as a server on
UCSD ResNet); nothing claims "connected", "sent" or "delivered" without proof. See `CLAUDE.md`.
