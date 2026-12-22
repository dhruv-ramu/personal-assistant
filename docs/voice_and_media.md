# Voice notes and media (Gate B1)

| Type | Accepted as | Limit (configurable; provider limits may be lower) | Processing |
|---|---|---|---|
| Photos | JPEG, PNG, WebP (the app converts HEIC to JPEG on device) | 10 MB, 40 MP, 4 per message | Copy oriented + downscaled to ≤1568 px for the model; original kept unchanged |
| PDF | digital PDFs | 20 MB, 200 pages | Text extracted per page on the server (pypdf); **no OCR** — scanned PDFs are marked `requires_ocr` and their content is never invented |
| Text | UTF-8 plain text | 2 MB | Included as an untrusted document |
| Voice notes | M4A (AAC) recorded in the app, WAV | 25 MB, 15 min | Playable immediately; transcription only if configured |
| Video | — | not accepted | Not analyzed in Gate B1 |

Type is detected from the file's bytes, not its name or `Content-Type`. Executables, archives,
scripts, encrypted PDFs, corrupt media and image decompression bombs are rejected. Uploads are
streamed with the size cap enforced on actual bytes and checked against the client's SHA-256.

## Storage and deletion
- Files live in a private directory (`DELLA_BLOB_DIR`, a Docker volume), mode 600, under generated
  keys (`owner/sha-prefix/uuid`). Client filenames are display names only.
- Downloads require the device's bearer token and the file's security domain; responses are
  `attachment`, `nosniff`, `no-store`.
- Identical bytes in the same domain are stored once.
- `DELETE /v1/artifacts/{id}` works for files not yet sent in a message (the app deletes unsent
  uploads you remove). Files in sent messages are kept; a retention/deletion workflow is Gate F.
- Storage quota: `DELLA_STORAGE_QUOTA_MB` (default 2 GB).

## Permissions on iPhone
- Photos: the system photo picker — no library permission needed.
- Files: the Files picker; Della copies the chosen file immediately.
- Microphone: asked the first time you tap Record. If denied, Della says so and you can type instead.
  Recording stops safely on calls/Siri interruptions; there is no background recording.
- Camera capture: not in Gate B1 (use the photo picker).

## Transcription
`disabled` (default) → the voice note is saved and playable, and the app shows
“Transcription is not configured”. `mock` → clearly labelled fake text for testing. `openai` → see
ai_provider_setup.md. Transcripts are labelled, editable before use, and never treated as commands.
Requests for the same audio reuse the existing job (no double billing).
