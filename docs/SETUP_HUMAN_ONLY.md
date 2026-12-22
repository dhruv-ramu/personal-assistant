# Owner-only setup checklist

Della's code never asks for these secrets in chat, and nothing here is marked done until you do it.

## Needed now (Gate A, local)
- [x] macOS, Docker Desktop, Homebrew, `uv`, XcodeGen (verified on this Mac, 2026-12-21)
- [x] Xcode 27.3 at `/Applications/Xcode.app`
- [ ] Optional: make Xcode the default toolchain: `sudo xcode-select -s /Applications/Xcode.app/Contents/Developer`
      (the Makefile already uses it via `DEVELOPER_DIR` without this)
- [ ] Install an iOS simulator runtime to run the app: `xcodebuild -downloadPlatform iOS` (several GB),
      then open `apple/Della.xcodeproj`, pick an iPhone simulator, Run.
- [x] Apple ID added to Xcode (free Personal Team).
- [x] Signing: `apple/Local.xcconfig` (git-ignored) sets `DEVELOPMENT_TEAM` and a unique
      `PRODUCT_BUNDLE_IDENTIFIER`; `apple/Signing.xcconfig` includes it. Copy the pattern on a new Mac.
- [ ] On the iPhone, trust the certificate once: Settings → General → VPN & Device Management →
      Apple Development → Trust. Developer Mode must be on (Settings → Privacy & Security).
      Free Personal Team builds expire after 7 days; reinstall from Xcode.
- [ ] Phone → local server: the phone cannot reach `localhost` on the Mac. For Gate A testing use a
      **temporary tunnel you control** (e.g. Tailscale between your own Mac and iPhone, with HTTPS via
      `tailscale serve`), not a public server on UCSD ResNet. Do not expose Postgres.

## Gate B1 (Prompt 2) — to turn on real AI
- [ ] Anthropic key + Console spend limit + lane model IDs in the server `.env` (docs/ai_provider_setup.md)
- [ ] Optional: OpenAI key + transcription model + verified per-minute price
- [ ] Restart Docker Desktop if `make up` hangs pulling images

## Gate B2 (Prompt 3)
- [ ] Apple Developer Program ($99/yr): App ID, Push Notifications capability, APNs `.p8` key + Key ID + Team ID.
      Store the `.p8` in a server secrets file (mode 600), never in Git or chat.
- [ ] Model provider account with a **hard monthly spending limit**; put the API key in the server secrets file.

## Gate D+ (each behind a policy check first)
- [ ] Google Cloud project, OAuth consent screen in *production* (Testing tokens expire after 7 days)
- [ ] UCSD Canvas: confirm developer-key / API access is permitted before any connector work
- [ ] Slack: written permission from each workspace owner
- [ ] Gmail restricted scopes: review verification/security-assessment requirements first

## Gate F (production)
- [ ] VPS (2 vCPU / 4 GB), domain, SSH keys only, firewall 22/80/443
- [ ] `/etc/della/della.env` (mode 600) with: `DELLA_ENV=production`, strong `POSTGRES_PASSWORD`,
      `DELLA_SECRET_KEY` (`openssl rand -base64 48`), `DELLA_MONITOR_TOKEN` (`openssl rand -base64 32`),
      `DELLA_PUBLIC_BASE_URL=https://…`, `DELLA_BOOTSTRAP_ALLOWED=false`, `DELLA_DOMAIN`
- [ ] Encrypted offsite backup bucket; recovery key stored off the VPS
- [ ] External uptime monitor on `/health/ready` and `/health/worker` (with `X-Monitor-Token`)
- [ ] Restore drill before trusting Della with important deadlines
