"""Deterministic development model. Every reply is visibly labelled as a mock.

Recognised inputs (case-insensitive):
  1. "Remind me to <thing> <today|tomorrow> at <h[:mm]> <am|pm>"  -> task proposal
  2. "Remember (that) the <item> is <in|on|at|under|inside> <place>" -> spatial memory proposal
  3. "Remind me to <thing>" without a full day+time                 -> clarification
  4. anything else                                                    -> plain chat reply
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Any

from della.core.errors import ValidationFailed
from della.domain.dates import resolve_local, zone
from della.llm.provider import ModelRequest

MOCK_LABEL = "Development mock model"

_TASK = re.compile(
    r"^remind me to (?P<what>.+?) (?P<day>today|tomorrow) at (?P<h>\d{1,2})(?::(?P<m>\d{2}))?"
    r"\s*(?P<ampm>am|pm|a\.m\.|p\.m\.)\s*\.?$",
    re.IGNORECASE,
)
_REMIND = re.compile(r"^remind me (?:to )?(?P<what>.+?)\.?$", re.IGNORECASE)
_MEMORY = re.compile(
    r"^remember(?: that)? (?:the |my )?(?P<item>.+?) is (?:now )?(?P<prep>in|on|at|under|inside)"
    r" (?P<place>.+?)\.?$",
    re.IGNORECASE,
)


class MockModel:
    name = "mock"
    is_mock = True

    def respond(self, request: ModelRequest) -> dict[str, Any]:
        text = " ".join(request.text.split())
        if m := _TASK.match(text):
            return self._task(m, request)
        if m := _MEMORY.match(text):
            item, place = m["item"].strip(), f"{m['prep'].lower()} {m['place'].strip()}"
            return {
                "type": "memory_proposal",
                "kind": "spatial",
                "subject": item,
                "predicate": "last_reported_location",
                "object": place,
                "text": f"{MOCK_LABEL}: Save that the {item} is {place}?",
            }
        if _REMIND.match(text):
            return {
                "type": "clarification",
                "missing": ["due_time"],
                "text": f"{MOCK_LABEL}: When should this be due? Give a day and a time, "
                "for example “tomorrow at 6 PM”.",
            }
        return {
            "type": "chat",
            "text": f"{MOCK_LABEL}: Your message is saved. Real AI replies appear once an AI "
            "provider is configured on your Della server; "
            "for now I can propose tasks (“Remind me to … tomorrow at 6 PM”) "
            "and locations (“Remember the adapter is in the drawer”).",
        }

    def _task(self, m: re.Match[str], request: ModelRequest) -> dict[str, Any]:
        hour, minute = int(m["h"]), int(m["m"] or 0)
        if not (1 <= hour <= 12 and 0 <= minute <= 59):
            return {
                "type": "clarification",
                "missing": ["due_time"],
                "text": f"{MOCK_LABEL}: That time looks invalid. What time did you mean?",
            }
        pm = m["ampm"].lower().startswith("p")
        hour24 = (hour % 12) + (12 if pm else 0)
        local_now = request.now.astimezone(zone(request.timezone))
        day = local_now.date() + timedelta(days=1 if m["day"].lower() == "tomorrow" else 0)
        naive = datetime(day.year, day.month, day.day, hour24, minute)
        try:
            instant = resolve_local(naive, request.timezone)
        except ValidationFailed:
            return {
                "type": "clarification",
                "missing": ["due_time"],
                "text": f"{MOCK_LABEL}: That time is ambiguous or skipped because of a "
                "daylight-saving change. Please choose another time.",
            }
        local = instant.astimezone(zone(request.timezone))
        what = m["what"].strip()
        title = what[0].upper() + what[1:]
        when = local.strftime("%a %d %b, %-I:%M %p %Z")
        return {
            "type": "task_proposal",
            "title": title,
            "priority": 2,
            "due": {"kind": "datetime", "at": local.isoformat(), "timezone": request.timezone},
            "text": f"{MOCK_LABEL}: Create task “{title}” due {when}?",
        }
