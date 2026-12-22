"""Honest connector status. Nothing is connected in Gate A, and enabling a flag without a
working, verified connector yields `configured_unverified`, never `connected`."""

from __future__ import annotations

from typing import Any

from della.config import Settings

PROVIDERS: tuple[tuple[str, str, str, str], ...] = (
    ("google_calendar", "Google Calendar", "google_enabled", "Gate D"),
    ("gmail", "Gmail", "google_enabled", "Gate D (policy review required)"),
    ("google_drive", "Google Drive", "google_enabled", "Gate D"),
    ("canvas", "UCSD Canvas", "canvas_enabled", "Gate D (access approval required)"),
    ("slack", "Slack", "slack_enabled", "Gate D (workspace approval required)"),
    ("apple_contacts", "Apple Contacts", "", "Gate C (on-device permission)"),
    ("apns", "Push notifications (APNs)", "apns_enabled", "Gate B"),
)


def integration_statuses(
    settings: Settings, live: dict[str, dict[str, Any]] | None = None
) -> list[dict[str, Any]]:
    """`live` carries real per-owner connector state (e.g. Google Calendar) when available."""
    out = []
    for key, label, flag, gate in PROVIDERS:
        if live and key in live:
            st = live[key]
            out.append(
                {
                    "provider": key,
                    "label": label,
                    "status": st["status"],
                    "connected": st["connected"],
                    "last_successful_sync_at": st["last_successful_sync_at"],
                    "available_in": "now" if st["status"] != "not_configured" else gate,
                }
            )
            continue
        enabled = bool(flag) and bool(getattr(settings, flag))
        out.append(
            {
                "provider": key,
                "label": label,
                "status": "configured_unverified" if enabled else "not_configured",
                "connected": False,
                "last_successful_sync_at": None,
                "available_in": gate,
            }
        )
    return out
