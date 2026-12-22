# Build report — Gate A (2026-12-21)

## Environment (inspected, not assumed)
| Item | Found |
|---|---|
| Machine | Apple M3, macOS 26.6.2 (25G83) |
| Git | 2.50.1; working dir `/Users/dhruvramu/Della`, branch `main` |
| Docker / Compose | 28.1.1 / v2.35.1-desktop.1 (Docker Desktop started during session) |
| Python | system 3.12.8 (too old); **3.13.5 via uv** |
| uv | 0.14.0 — installed this session with `brew install uv` |
| Swift (CLT) | 6.3.3, Command Line Tools selected by `xcode-select` |
| Xcode | 27.3 (27C47) at `/Applications/Xcode.app` — appeared mid-session; used via `DEVELOPER_DIR`, `xcode-select` unchanged |
| iOS SDKs | iphoneos 27.3, iphonesimulator 27.3; **no simulator runtimes installed** |
| XcodeGen | 2.49.1 — installed this session with `brew install xcodegen` |
| PostgreSQL image | `pgvector/pgvector:pg17@sha256:5b07d56d…` → PostgreSQL 17.12, pgvector 1.0.0 |
| Key Python deps (uv.lock) | fastapi 0.168.3, pydantic 2.14.4, sqlalchemy 2.1.10, alembic 1.20.1, psycopg 3.3.10, uvicorn 0.58.0, pytest 9.2.0, ruff 0.17.8, mypy 2.5.0 |

## Commands run and results (final clean run)
The local stack was reset first (`docker compose … down -v`; dev data was synthetic only).

| Command | Exit | Result |
|---|---|---|
| `make up` | 0 | db, migrate (0001→0002), api, worker, scheduler started; `/health/ready` ok |
| `make lint` | 0 | ruff check + format check clean |
| `make typecheck` | 0 | mypy --strict: no issues in 55 source files |
| `make test-backend` | 0 | **70 passed** (1 third-party deprecation warning: starlette TestClient/httpx) |
| `make test-swift` | 0 | `swift build` + **17 passed**, 1 live suite skipped (no code supplied) |
| `DELLA_E2E_CODE=… make test-swift` | 0 | **18 passed**, including live Swift client ↔ Docker API |
| `make ios-build` | 0 | iOS app compiled for `generic/platform=iOS Simulator` and `generic/platform=iOS`, unsigned, Swift 6 + strict concurrency, no compiler warnings |
| `make demo` | 0 | see below |
| `make backup-test` | 0 | pg_dump → restore → identical row counts on 8 tables |
| Alembic `upgrade → downgrade base → upgrade → check` | 0 | no model/migration drift |

### Demo (`scripts/demo_gate_a.sh`, synthetic data)
1. `/health/live` ok; `/health/ready` ok (database, migrations).
2. Owner bootstrapped by CLI inside the container; code issued (not printed).
3. Simulated client paired; anonymous `GET /v1/tasks` → 401.
4. Task created with a date-only deadline (`2030-01-08`, stays a date), reminder `scheduled`.
5. Chat message → `receipt: persisted`; mock reply "Development mock model: Create task …".
6. Task completed; audit rows `task.create|ok`, `task.complete|ok`.
7. Due-soon reminder injected; `docker compose restart api worker scheduler`; task still present;
   reminder processed after restart → `notification_attempts: mock_sink | accepted_by_mock_sink`.
   **This is an internal record, not an iPhone notification.**
8. `/health/worker`: scheduler ok, worker ok, 0 dead jobs.

## Defects found and fixed during the session
- **Idempotency scope overflow** (found by the live Swift E2E test, HTTP 500): scopes for PATCH and
  proposal-confirm with an `Idempotency-Key` exceeded `varchar(80)`. Fixed with migration `0002`
  (`varchar(200)`) and regression tests on both routes.
- Pagination cursor was not URL-safe (`+` in timestamps) → now base64url.
- `#Preview` macros need Xcode's macro plugin → previews use `PreviewProvider`, so the package also
  builds with Command Line Tools alone.

## Follow-up session: Xcode, device and simulator
- Signing: free Personal Team via git-ignored `apple/Local.xcconfig`; bundle ID `com.dhruvramu.della.personal`
  (`com.dhruvramu.della` was taken). Signed build installed and **launched on the physical iPhone 13**
  after trusting the developer certificate on the phone. Pairing from the phone is not possible yet:
  it cannot reach `localhost` on the Mac.
- `make ios-uitest` (XCUITest, iPhone 17e simulator, iOS 27.3) **passed**: pair with a fresh code →
  Today → chat message → mock proposal → confirm → task in Upcoming → task detail → Memory → People →
  Settings (asserts nothing shows "Connected"). Screenshots: `docs/screenshots/`.
- Fixed along the way: reminder times were shown in the device's zone instead of the owner's home
  zone (new Swift test `reminderTimeUsesHomeZoneNotDeviceZone`); the keyboard now closes after sending
  a chat message so the proposal card and tab bar stay visible.

## Unverified (honest list)
- Dark mode, largest Dynamic Type and VoiceOver not yet reviewed at runtime (light-mode screenshots only).
- Pairing from the physical iPhone (needs a private tunnel to the Mac, e.g. Tailscale).
- Keychain storage is compiled but not exercised by tests (tests use the in-memory store).
- APNs, local notifications, Google, Canvas, Slack, model providers: not implemented and not connected (Gate B+).
- Production deployment (VPS, Caddy TLS) — config written, never run.
- CI workflow written but **not executed** (no remote push this session).
- Phone → Mac connectivity over LAN/tunnel not tested.

## Blockers
None for Gate A. To run the app: install an iOS simulator runtime (`xcodebuild -downloadPlatform iOS`)
or set up signing for the physical iPhone (see SETUP_HUMAN_ONLY.md).

## Gate B1 (Prompt 2) session — 2026-12-21
See docs/implementation/PROMPT_2_TEST_REPORT.md for the full matrix. Summary: 121 backend tests,
26 Swift tests, iOS simulator build (no warnings), XCUITest against the local API, and
`scripts/demo_gate_b1.sh` all passed. New dependency versions: anthropic 2.23.0 (httpx2 2.18.1),
pypdf 7.4.2, pillow 13.0.0, mutagen 1.48.1. **Not verified:** live Anthropic/OpenAI calls (no keys),
Docker image rebuild (Docker Desktop VM could not reach registries; processes verified via `uv`),
new build on the physical iPhone.

## Gate B2 (Prompt 3) session — 2026-12-21
See docs/implementation/PROMPT_3_TEST_REPORT.md. Summary: migration 0004 (upgrade/downgrade/check
OK, upgrade over B1 data tested), 180 backend tests, 42 Swift tests, iOS simulator build with no
warnings, XCUITest (real notification permission, real local test notification accepted by iOS,
chat proposal → "2 reminders are scheduled on this iPhone" backed by a device receipt) and
`scripts/demo_gate_b2.sh` all passed. Bugs found and fixed: prepared-statement `ON CONFLICT`
predicate (receipts 500), stale reminder count in the completion response, an off-main-actor crash
after pairing, and the repo-root `.env` not reaching Docker Compose (Makefile now passes
`--env-file .env`). **Not verified:** physical iPhone (alerts while locked/backgrounded, real
notification taps), APNs (not implemented), Docker image rebuild (Docker Desktop networking), live AI.

## Gate B3/C session — 2026-12-22
Docker Desktop recovered (force restart) and `make up` now builds and runs the full stack; the
Tailscale route serves the API to the owner's iPhone (tailnet only). Live Anthropic smoke test:
11 cases, $0.046 total. Built and tested: migrations 0005-0008, 210 backend tests, 46 Swift tests,
simulator UI tour and accessibility audit, signed device builds with widget + share extensions,
macOS companion launch. Bugs found and fixed: first settings save for a new owner conflicted;
lost refresh responses signed devices out (grace window). Not verified: the owner's physical
iPhone checklist, live transcription, APNs.

## "Build everything else" session — 2026-12-22 (later)
Added: device-bound refresh (Secure Enclave, CryptoKit↔Python verified), proactive suggestions,
eval corpus (live 11/12 → corpus fix documented), Mac folder indexing + clipboard capture, Google
Calendar connector (fake-Google tests), Face ID lock, encrypted backups + restore drill (ran: 9
tables match), AI cost alarm. Migrations 0009-0011. Final: 231 backend tests, 47 Swift tests,
simulator UI tour and accessibility audit pass (fixed a clipped chat title at the largest text
size), signed iPhone build installed, Docker rebuilt with the new dependency. Live AI spend to date
$0.115.

## Mac app, one thread, "Della writes first" — 2026-12-22 (evening)
Built: full Mac app (sidebar, task table + inspector, Today, Quick Capture, icon), one continuous
iMessage-style thread (migration 0012, ADR-0006) with reply banners, inline Reply and badges,
proactive brief/wrap-up/nudges (migration 0013, ADR-0007), on-device contacts duplicate review,
deadline-ordered task paging, fault-injection tests, CI fixes (Swift 6 data-race errors on the
runner's older compiler; newest Xcode; timeouts). Results: 247 backend tests, 55 Swift tests,
ruff + mypy clean, iOS simulator tour and accessibility audit pass, Mac UI test passed earlier in
the session (later runs blocked on a Touch ID automation prompt only the owner can approve).
GitHub CI: backend passes; the Swift job could not get a macOS runner (GitHub capacity), so the
compile fix is not yet confirmed on CI. Live AI spend to date $0.16.

## Chat / tasks / Mac / iPhone batch — 2026-12-22 (night)
Built per ADR-0009 (migration 0014). Results: 263 backend tests (13 new), 57 Swift tests, ruff +
mypy clean, Mac and iOS builds without warnings, iOS simulator tour (now includes thread search)
and accessibility audit pass. Mac UI test not re-run (needs the owner's Touch ID approval).
Bugs found and fixed: tapback confirm reverted by a refresh (duplicate-task risk); UI-test reset
race. Not verified on hardware: Live Activity, location reminders, Siri phrases, global hotkey,
Services menu (all compile and are wired; need the owner's devices).
