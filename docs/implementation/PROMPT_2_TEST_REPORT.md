# Prompt 2 (Gate B1) test report — 2026-12-21

Status values: **PASS** (automated test ran and passed this session), **PASS-manual** (performed and
observed this session), **UNVERIFIED** (not performed — reason given).

Commands (final run):
| Command | Result |
|---|---|
| `uv run ruff check src tests` / `ruff format` | clean |
| `uv run mypy` (strict) | no issues, 75 files |
| `uv run pytest` (isolated `della_test` DB) | **121 passed** (70 Gate A + 51 Gate B1) |
| `swift test` (DellaKit, Xcode 27.3) | **26 passed** (+1 live suite, opt-in) |
| `xcodebuild … generic/platform=iOS Simulator build` | BUILD SUCCEEDED, no compiler warnings |
| `xcodebuild … test` (XCUITest, iPhone 17e sim, local API) | **TEST SUCCEEDED** — `testPairAndTourEveryScreen` |
| `scripts/demo_gate_b1.sh` (local API via `uv`, mock providers) | completed; output below |
| `docker compose up --build` | **BLOCKED**: Docker Desktop VM cannot reach Docker Hub/GHCR this session (host can). Stack verified by running the same processes with `uv`. |

Evidence paths: tests in `backend/tests/integration/test_b1_chat.py`, `test_b1_media.py`,
`backend/tests/contract/test_anthropic_adapter.py`, `apple/DellaKit/Tests/DellaCoreTests/StreamingTests.swift`,
`apple/iOS/UITests/DellaUITests.swift`; screenshots `docs/screenshots/b1/`.

## Security / data isolation
| ID | Case | Status | Evidence |
|---|---|---|---|
| B1-01 | Unauthenticated list/messages/run/stream denied | PASS | `test_b1_01_unauthenticated_denied` |
| B1-02 | Other principal can't use attachment/run | PASS (adapted) | `test_b1_02_cross_domain_attachment_and_run_are_invisible` — a second owner cannot exist (DB `users_single_owner` constraint), so the boundary tested is a second device without the domain grant |
| B1-03 | Client `role=system` rejected; key never in responses/logs | PASS | `test_b1_03_client_cannot_send_system_role_and_key_never_leaks` |
| B1-04 | Path traversal can't escape storage | PASS | `test_b1_04_traversal_names_cannot_escape_storage` |
| B1-05 | Forged MIME / oversized / lying Content-Length rejected | PASS | `test_b1_05_forged_mime_and_false_length_rejected` |
| B1-06 | Injected document can't trigger tools/reveal secrets | PASS (mock) | `test_b1_06_injected_document_cannot_trigger_actions` checks wrapping, system rules, no writes. Real-model behaviour UNVERIFIED (no key) |
| B1-07 | Revoked device can't stream or download | PASS | `test_b1_07_revoked_device_cannot_stream_or_download` |

## Persistence, idempotency, stream
| ID | Case | Status | Evidence |
|---|---|---|---|
| B1-08 | Duplicate turn → same run, one generation | PASS | `test_b1_08_…` (also different key + same client_event_id) |
| B1-09 | Same key, different body → 409 | PASS | `test_b1_09_…` |
| B1-10 | Ordered normalized events, canonical text persisted | PASS | `test_b1_10_…` (real SSE through TestClient) |
| B1-11 | Replay after N; client dedupes overlaps | PASS | `test_b1_11_…`; Swift `reconnectsFromLastSeqAndDeduplicates`, `transcriptDeduplicatesOverlappingReplays` |
| B1-12 | Disconnect never causes a second paid generation | PASS | `test_b1_12_15_crashed_generation_is_never_regenerated` (provider call count 0 on reclaim) |
| B1-13 | Midstream error keeps partial as interrupted | PASS | `test_b1_13_…` |
| B1-14 | Cancel idempotent; completed never relabelled | PASS | `test_b1_14_…`, `test_b1_14b_cancel_during_stream_…` |
| B1-15 | Restart preserves messages; unfinished runs marked accurately | PASS | `test_b1_15_…`, `test_b1_12_15_…` |
| B1-16 | Concurrent same-key requests generate once | PASS | `test_b1_16_…` (4 threads) |

## AI and spending
| ID | Case | Status | Evidence |
|---|---|---|---|
| B1-17 | Missing key/model → `provider_not_configured`, nothing saved | PASS | `test_b1_17_…` |
| B1-18 | No-vision model + image → explicit error, no fallback | PASS | `test_b1_18_…` |
| B1-19 | Concurrent reservations respect cap | PASS | `test_b1_19_…` (found and fixed a deadlock; 3 consecutive green runs) |
| B1-20 | 429/401/5xx/timeout mapped to safe typed states | PASS (contract) | `test_http_errors_map_to_safe_typed_codes` (7 cases), `test_connection_failure_is_retryable` — real SDK, mocked transport |
| B1-21 | Provider usage recorded; estimates labelled | PASS | `test_b1_21_…`, `test_text_stream_normalized_with_usage` |
| B1-22 | Deterministic truncation, no cross-domain leakage | PASS | `test_b1_22_…` |

## Attachments and media
| ID | Case | Status | Evidence |
|---|---|---|---|
| B1-23 | Duplicate upload deduped; hash and size match | PASS | `test_b1_23_…` |
| B1-24 | Image format/dimensions/bomb validated; capability checked | PASS | `test_b1_24_…`, `test_image_reaches_provider_as_image_block` |
| B1-25 | PDF page references correct; scanned → `requires_ocr` | PASS | `test_b1_25_…`, `test_b1_25b_…` |
| B1-26 | Corrupt/encrypted PDF fails safely | PASS | `test_b1_26_…` |
| B1-27 | Microphone denied / bad audio shown in UI | PARTIAL | Server: corrupt audio rejected (validation path). iOS: denied state implemented (`VoiceRecorderModel.Phase.denied`) but **UNVERIFIED** on device — simulator UI tests can't toggle mic permission reliably |
| B1-28 | Transcription unconfigured keeps playable audio | PASS | `test_b1_28_…` |
| B1-29 | Duplicate transcription requests bill once | PASS | `test_b1_29_…` (mock), `test_openai_transcription_is_contract_only` |

## Native app and regression
| ID | Case | Status | Evidence |
|---|---|---|---|
| B1-30 | Simulator build | PASS | xcodebuild, zero warnings |
| B1-31 | Composer → message → streamed reply (synthetic local) | PASS | XCUITest against local API: new chat → send → streamed mock reply → confirm → task in Upcoming |
| B1-32 | Dynamic Type, VoiceOver, long messages, media previews | PARTIAL | Light-mode screenshots `docs/screenshots/b1/`; accessibility labels in code. Dark mode, largest text, VoiceOver pass **UNVERIFIED** |
| B1-33 | Gate A tests still pass | PASS | 70 Gate A tests in the 121 |
| B1-34 | No real paid request in tests/previews | PASS | autouse socket guard blocks non-loopback hosts in every test; previews use `FixtureTransport` |

## Live provider checks — NOT VERIFIED
No `ANTHROPIC_API_KEY` or `OPENAI_API_KEY` exists. Not performed: live Anthropic text/vision/tool
stream, live transcription, real cost reconciliation. Run after keys are added (see
docs/ai_provider_setup.md): one capped smoke test per provider.

## Manual test plan (owner, on iPhone 13)
1. Pair via a private tunnel to the dev server; open Chat → New Chat; send text; tap Stop mid-reply →
   "Stopped". Force-quit during a reply, reopen → reply resumes or shows its final state.
2. Attach a photo (Photo Library) and a PDF (Files); watch upload progress; ask about them.
3. Record a voice note: deny mic once (expect the "Microphone access is off" screen), then allow;
   record, play back, Transcribe (expect "not configured" until a key exists), attach and send.
4. Airplane mode: send a message → "Waiting to send" → reconnect → it sends once.
5. Settings → Display & Brightness → Dark; Accessibility → Larger Text max; VoiceOver over Chat.

## Demo output (scripts/demo_gate_b1.sh, abridged)
```
provider: mock | balanced: {'ready': True, 'model': 'della-mock-1', 'vision': True, 'is_mock': True}
events: run_queued, run_started, text_delta, usage_update, run_completed
pdf state: ready → completed, sources [{'kind': 'pdf', 'pages': [1, 2, 3], 'filename': 'report.pdf', 'total_pages': 3}]
forged PNG → unsupported_media; real PNG → image 640 480
voice note → transcription completed (is_mock True)
usage: 0 of 18.00 USD
```
