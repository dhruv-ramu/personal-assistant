# Prompt 2 — what is NOT done yet, and what unblocks it

Superseded by `PROMPT_4_CLAUDE_CODE.md` (repo root), which folds these rows together with the
Prompt 3 items that need keys, the iPhone or Docker. Kept deliberately short and actionable. When you have the item in the right column, ask Claude Code
to "finish the Prompt 2 deferred list" and it will do the matching row.

| # | Prompt 2 instruction | State now | Needs from you | Then Claude does |
|---|---|---|---|---|
| 1 | Live AI provider generates a response end-to-end (P0 DoD) | Anthropic adapter implemented with the official SDK and contract-tested against recorded streams; **never called live** | `ANTHROPIC_API_KEY` + lane model IDs in the server `.env` (docs/ai_provider_setup.md) and a provider-side spend limit | One capped live smoke test (text, stream, cancel), record real tokens/cost, compare with Console |
| 2 | Image Q&A with a vision-capable model (P1 DoD) | Upload, validation, downscaling and image blocks implemented and tested with the mock | Same key as #1 | Live image question; check usage |
| 3 | Model task proposals via tool use | `propose_task` tool + server validation done; mock exercises it | Same key as #1 | Verify the model calls the tool only for explicit requests; tune prompt if not |
| 4 | Voice-note transcription "when a working transcriber is configured" (P1 DoD) | OpenAI adapter (HTTPS multipart) implemented + contract-tested; mock works end-to-end | `OPENAI_API_KEY`, model ID and a verified per-minute price | Live transcription smoke test; reconcile per-minute cost |
| 5 | Step D4: "at most one short, owner-approved, capped live smoke test" | Not run (no keys) | Explicit approval when keys exist | Run it and report exact usage |
| 6 | Provider-reported cost reconciliation | Della estimates from tokens × versioned prices | Admin/usage access in provider consoles (optional) | Compare a week of ledger vs invoice; adjust prices |
| 7 | `docker compose up --build` with the new image | Blocked this session: Docker Desktop's VM couldn't reach Docker Hub/GHCR (host networking fine). Verified the same processes via `uv` | Restart Docker Desktop / check its proxy & DNS settings, then `make up` | Re-run `make demo` and `scripts/demo_gate_b1.sh` in Docker |
| 8 | Real-device test: chat, stop, relaunch, media, mic permission (B1-27, B1-32, Step D5) | App builds/installs on your iPhone 13 (Gate A); new build not installed | A private HTTPS route from phone to server (e.g. Tailscale `serve`) | Install the new build, run the manual plan in PROMPT_2_TEST_REPORT.md |
| 9 | Dark mode / largest Dynamic Type / VoiceOver review (B1-32) | Labels and semantic colours in code; light screenshots only | — (can be done in simulator) | Add appearance + accessibility UI test runs and screenshots |
| 10 | Take Photo with the camera | Not built (photo picker works; camera optional per prompt) | — | Add camera capture (UIImagePickerController) with permission handling |
| 11 | Video upload stub (P2, optional) | Not accepted by design | — | Optional: client-side preview only, clearly "not analyzed" |
| 12 | Second model provider (P2, optional) | Not built | An OpenAI chat key if wanted | Add a Responses API adapter behind `ChatProvider` |
| 13 | SSE through Caddy in production | `flush_interval -1` configured, untested | VPS (Gate F) | Verify streaming through the real proxy |
