"""Deterministic development model. Every reply is visibly labelled as a mock.

Recognised inputs (case-insensitive):
  1. "Remind me to <thing> [on|next] <today|tomorrow|weekday> at <h[:mm]> <am|pm>"
                                                         -> timed task proposal (owner's zone)
  2. "Remind me to <thing> [on|next] <today|tomorrow|weekday>"   -> date-only task proposal
     ("<weekday>" and "next <weekday>" both mean the next such day after today)
  3. "... <day> <morning|afternoon|evening|tonight>"            -> clarification that names the
                                                                   interpretation it would use
  4. "Remind me to <thing> someday"                             -> task proposal without a due date
  5. "Remember (that) the <item> is <in|on|at|under|inside> <place>" -> spatial memory proposal
  6. "Remind me to <thing>" without a recognisable day           -> clarification
  7. anything else                                                -> plain chat reply
"""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from typing import Any

from della.core.errors import ValidationFailed
from della.domain.dates import resolve_local, zone
from della.llm.provider import ModelRequest

MOCK_LABEL = "Development mock model"

_DAYS = "monday|tuesday|wednesday|thursday|friday|saturday|sunday"
_DAY = rf"(?:on |next )?(?P<day>today|tomorrow|{_DAYS})"
_TASK = re.compile(
    rf"^remind me to (?P<what>.+?) {_DAY} at (?P<h>\d{{1,2}})(?::(?P<m>\d{{2}}))?"
    r"\s*(?P<ampm>am|pm|a\.m\.|p\.m\.)\s*\.?$",
    re.IGNORECASE,
)
_VAGUE = re.compile(
    rf"^remind me to (?P<what>.+?) {_DAY} (?P<part>morning|afternoon|evening|night)\.?$|"
    r"^remind me to (?P<what2>.+?) (?P<part2>tonight)\.?$",
    re.IGNORECASE,
)
_DATE_ONLY = re.compile(rf"^remind me to (?P<what>.+?) {_DAY}\.?$", re.IGNORECASE)
_SOMEDAY = re.compile(r"^remind me to (?P<what>.+?) (?:someday|sometime|eventually)\.?$", re.I)
# Suggested interpretations for vague parts of the day; always shown for confirmation.
_PART_DEFAULT = {
    "morning": "9:00 AM",
    "afternoon": "2:00 PM",
    "evening": "6:00 PM",
    "night": "8:00 PM",
    "tonight": "8:00 PM",
}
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
        if m := _VAGUE.match(text):
            part = (m["part"] or m["part2"]).lower()
            day = (m["day"] or "today").lower() if m["part"] else "today"
            return {
                "type": "clarification",
                "missing": ["due_time"],
                "text": f"{MOCK_LABEL}: “{part}” isn't a specific time. Did you mean "
                f"{day} at {_PART_DEFAULT[part]}? Reply with the exact time to create the task.",
            }
        if m := _SOMEDAY.match(text):
            title = self._title(m["what"])
            return {
                "type": "task_proposal",
                "title": title,
                "priority": 1,
                "due": {"kind": "none", "at": None, "on": None, "timezone": None},
                "due_source_text": "someday",
                "text": f"{MOCK_LABEL}: Capture “{title}” as a task with no due date "
                "and no reminder?",
            }
        if m := _DATE_ONLY.match(text):
            day = self._resolve_day(m["day"], request)
            title = self._title(m["what"])
            return {
                "type": "task_proposal",
                "title": title,
                "priority": 2,
                "due": {
                    "kind": "date",
                    "at": None,
                    "on": day.isoformat(),
                    "timezone": request.timezone,
                },
                "due_source_text": m["day"],
                "text": f"{MOCK_LABEL}: Create task “{title}” due {day:%a %d %b} (date only, "
                f"{request.timezone})?",
            }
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
        day = self._resolve_day(m["day"], request)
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
        title = self._title(m["what"])
        when = local.strftime("%a %d %b %Y, %-I:%M %p %Z (UTC%z)")
        return {
            "type": "task_proposal",
            "title": title,
            "priority": 2,
            "due": {"kind": "datetime", "at": local.isoformat(), "timezone": request.timezone},
            "due_source_text": f"{m['day']} at {m['h']}{':' + m['m'] if m['m'] else ''} "
            f"{m['ampm']}",
            "text": f"{MOCK_LABEL}: Create task “{title}” due {when} in {request.timezone}?",
        }

    @staticmethod
    def _title(what: str) -> str:
        what = what.strip()
        return what[0].upper() + what[1:]

    @staticmethod
    def _resolve_day(word: str, request: ModelRequest) -> date:
        today = request.now.astimezone(zone(request.timezone)).date()
        w = word.lower()
        if w == "today":
            return today
        if w == "tomorrow":
            return today + timedelta(days=1)
        target = _DAYS.split("|").index(w)
        ahead = (target - today.weekday()) % 7 or 7  # next such day, never today
        return today + timedelta(days=ahead)
