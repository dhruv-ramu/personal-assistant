# ADR-0005: Connector order and feasibility gates (Gate D)

Status: accepted (2026-12-22).

| Connector | State | Why / what unblocks it |
|---|---|---|
| Google Calendar (read-only) | **Built**, tested against a fake Google; `not_configured` until the owner creates an OAuth client (docs/google_calendar_setup.md) | Testing-mode refresh tokens expire in ~7 days; Della shows "Reconnect needed" instead of stale data. Push channels need a public HTTPS webhook (Gate F); polling every 15 min meanwhile. |
| Apple Calendar / Contacts | **Built** on-device (EventKit/Contacts), never uploaded | iOS permission only. |
| Google Drive (`drive.file`) | Not built | Same OAuth client; per-file picker scope. Next after Calendar is live-verified. |
| Gmail | **Deferred by policy** (spec §10.3) | Restricted scopes need Google's security review unless a personal-use exception applies; metadata-only scope may be enough. Owner decision + current policy check first. |
| UCSD Canvas | **Policy-gated** (spec §10.7) | Must confirm UCSD's developer-key / token rules and course AI policies; Della will not use a manually generated token if that breaks policy. |
| Slack | **Workspace-gated** (spec §10.8) | Needs a Slack app installed by a workspace admin (or the owner's own workspace); posting stays approval-only. |

Reasoning: shipping code paths that can't be exercised against the real provider produces
unverified "connectors" the UI might over-trust. Calendar was worth building first because it is
read-only, low-risk, and the owner can enable it personally in ~10 minutes.
