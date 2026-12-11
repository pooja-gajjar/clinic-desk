"""
Rule-based fallback for language understanding, plus date resolution.

Why this file exists
--------------------
1. Fallback: if Ollama is down, slow or returns bad JSON, the bot still
   works. `rule_understand` returns the SAME shape as `understand_message`
   in dialogue.py, so the rest of the pipeline does not care which one ran.
2. Repeatable tests: unit tests use this parser, so they never depend
   on a model being installed.
3. Date resolution: the LLM only extracts words ("Friday", "tomorrow").
   Turning words into a real date is done in Python with an injectable
   `today`, so it is exact and testable.
"""

from __future__ import annotations

import re
from datetime import date, datetime, time, timedelta
from typing import Optional

WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday",
            "friday", "saturday", "sunday"]

ORDINALS = {
    "first": 1, "1st": 1, "second": 2, "2nd": 2, "third": 3, "3rd": 3,
    "fourth": 4, "4th": 4, "fifth": 5, "5th": 5, "last": -1,
}
NUMBER_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5}
DAY_AFTER_TOMORROW = "day after tomorrow"

# Order matters: the first matching rule wins. Specific actions
# (cancel, reschedule) are checked before general ones (book, view).
INTENT_PATTERNS = [
    ("CANCEL_APPOINTMENT", r"\b(cancel|call off|drop)\b"),
    ("RESCHEDULE_APPOINTMENT", r"\b(reschedul\w*|move|shift|postpone|change)\b"),
    ("VIEW_APPOINTMENT",
     r"\b(my (next|upcoming)|next appointment|upcoming|show my"
     + r"|when is my|what'?s my|view|details of)\b"),
    ("BOOK_APPOINTMENT", r"\b(book|reserve|schedule|take|i'?ll take"
     r"|(?:need|want|like|make|arrange) (?:an|a new) appointment"
     r"|arrange a (?:clinic )?visit)\b"),
    ("FIND_AVAILABILITY",
     r"\b(free|available|availability|slots?|openings?|open)\b"),
]

DOCTOR_RE = re.compile(r"\bdr\.?\s*([a-z]+)", re.IGNORECASE)
BOOKING_RE = re.compile(r"\b([a-z]\d{3,})\b", re.IGNORECASE)
TIME_RE = re.compile(r"\b(\d{1,2})(?::(\d{2}))?\s*(am|pm)\b", re.IGNORECASE)
SLOT_REPLY_RE = re.compile(
    rf"(?:at\s+)?{TIME_RE.pattern}(?:,?\s+please)?[.!?]?", re.IGNORECASE
)
DATE_ISO_RE = re.compile(r"\b(\d{4}-\d{2}-\d{2})\b")
# Day/month format, e.g. "12/12" or "5-1"
DATE_DM_RE = re.compile(r"\b(\d{1,2})[/-](\d{1,2})\b")

CONFIRM_YES = {"yes", "y", "yeah", "yep", "sure", "ok", "okay", "confirm",
               "confirmed", "go ahead", "please do", "do it", "correct"}
CONFIRM_NO = {"no", "n", "nope", "don't", "dont", "stop", "never mind",
              "nevermind", "cancel that", "abort", "not now"}


# ---------------------------------------------------------------------------
# Confirmation
# ---------------------------------------------------------------------------

# Polite words allowed after a clear yes/no ("yes please", "no thanks").
POLITE_TAIL = {"please", "thanks", "thank you", "thankyou", "sir", "maam"}


def classify_confirmation(message: str) -> Optional[bool]:
    """True for a clear yes, False for a clear no, None otherwise.

    Deliberately strict: only an exact yes/no word, optionally followed
    by a polite word, counts. "yes but at 11" returns None, because it
    also asks for a change; the caller then lets the LLM decide.
    """
    text = re.sub(r"[^\w\s']", "", message.lower()).strip()
    text = re.sub(r"\s+", " ", text)

    for words, answer in ((CONFIRM_YES, True), (CONFIRM_NO, False)):
        if text in words:
            return answer
        for word in words:
            if text.startswith(word + " ") and \
                    text[len(word) + 1:] in POLITE_TAIL:
                return answer
    return None


def has_new_request(message: str, pending_intent: Optional[str] = None) -> bool:
    """Offline check: does the message ask for something new?

    Used when Ollama is unavailable to tell "make it Friday instead"
    (a change) apart from "hmm" or "book it" (not a new request).
    Repeating the pending action's own intent ("book it" while a
    booking waits) is NOT a new request; it is an unclear answer,
    so the bot asks for a plain yes/no instead of guessing.
    """
    entities = extract_entities(message)
    if any(v is not None for v in entities.values()):
        return True
    intent = detect_intent(message, entities)
    return intent not in ("UNKNOWN", pending_intent)


# ---------------------------------------------------------------------------
# Entity extraction
# ---------------------------------------------------------------------------

def _extract_date_phrase(text: str) -> Optional[str]:
    if m := DATE_ISO_RE.search(text):
        return m.group(1)
    if DAY_AFTER_TOMORROW in text:
        return DAY_AFTER_TOMORROW
    if re.search(r"\btomorrow\b", text):
        return "tomorrow"
    if re.search(r"\btoday\b", text):
        return "today"
    for day in WEEKDAYS:
        if m := re.search(rf"\b(next\s+)?{day}\b", text):
            return m.group(0)
    if m := DATE_DM_RE.search(text):
        return m.group(0)
    return None


def extract_date_reply(message: str) -> Optional[str]:
    """Recognize a standalone day or date as an answer to a date question."""
    text = message.strip().lower().rstrip(".!?").strip()
    text = re.sub(r"^ok(?:ay)?(?:,\s*|\s+)", "", text)
    return text if _extract_date_phrase(text) == text else None


def _extract_time_preference(text: str) -> Optional[str]:
    for part in ("morning", "afternoon", "evening"):
        if part in text:
            return part
    if m := TIME_RE.search(text):
        return m.group(0).upper()
    return None


def _extract_slot_choice(text: str) -> Optional[int]:
    # "the second one", "option 2", "slot 3", "number 1", or just "2"
    if m := re.search(r"\b(?:option|slot|number|no\.?|#)\s*(\d)\b", text):
        return int(m.group(1))
    if m := re.fullmatch(r"\s*(\d)\s*", text):
        return int(m.group(1))
    # Ordinal words ("second", "3rd", "last") count anywhere.
    for word, value in ORDINALS.items():
        if re.search(rf"\b{word}\b", text):
            return value
    # Number words ("two") only after option/slot/number, so that
    # "I need one appointment" is not read as a choice.
    for word, value in NUMBER_WORDS.items():
        if re.search(rf"\b(option|slot|number)\s+{word}\b", text):
            return value
    return None


def offered_time_choice(message: str, context: Optional[dict]) -> Optional[int]:
    """Return the position of a uniquely matching time in the current offer."""
    if not context or context.get("last_question") != "slot_choice":
        return None
    match = SLOT_REPLY_RE.fullmatch(message.strip())
    if match is None:
        return None

    hour_text, minute_text, period = match.groups()
    hour, minute = int(hour_text), int(minute_text or 0)
    if not 1 <= hour <= 12 or minute >= 60:
        return None

    requested_time = time(hour % 12 + (12 if period.lower() == "pm" else 0), minute)
    matches = [
        index for index, slot in enumerate(context.get("offered_slots", []), start=1)
        if datetime.fromisoformat(slot["start"]).time() == requested_time
    ]
    return matches[0] if len(matches) == 1 else None


def extract_booking_id(message: str) -> Optional[str]:
    """Return a booking ID only when the user includes one in the message."""
    match = BOOKING_RE.search(message)
    return match.group(1).upper() if match else None


def extract_entities(message: str) -> dict:
    text = message.lower()

    doctor = None
    if m := DOCTOR_RE.search(message):
        doctor = f"Dr. {m.group(1).capitalize()}"

    return {
        "doctor_name": doctor,
        "date": _extract_date_phrase(text),
        "time_preference": _extract_time_preference(text),
        "booking_id": extract_booking_id(message),
        "slot_choice": _extract_slot_choice(text),
    }


# ---------------------------------------------------------------------------
# Intent + full understanding
# ---------------------------------------------------------------------------

def detect_intent(message: str, entities: dict,
                  context: Optional[dict] = None) -> str:
    text = message.lower()
    context = context or {}

    for intent, pattern in INTENT_PATTERNS:
        if re.search(pattern, text):
            return intent

    # Context-based follow-ups: "the second one" after slots were offered
    # continues the current workflow (book or reschedule).
    if entities["slot_choice"] is not None and context.get("offered_slots"):
        return context.get("workflow_intent") or "BOOK_APPOINTMENT"

    # A bare detail ("tomorrow", "Dr. Rao") answers the last question;
    # keep the current workflow instead of starting a new one.
    if any(v is not None for v in entities.values()) and \
            context.get("workflow_intent"):
        return context["workflow_intent"]

    if entities["doctor_name"] or entities["date"]:
        return "FIND_AVAILABILITY"
    return "UNKNOWN"


def rule_understand(
    message: str,
    conversation_context: Optional[dict] = None,
    *,
    slot_choice: Optional[int] = None,
) -> dict:
    """Drop-in replacement for `understand_message` (same output schema)."""
    entities = extract_entities(message)
    if slot_choice is not None:
        entities.update(slot_choice=slot_choice, time_preference=None)
    intent = detect_intent(message, entities, conversation_context)
    found = sum(v is not None for v in entities.values())
    confidence = 0.0 if intent == "UNKNOWN" else min(0.6 + 0.1 * found, 0.9)
    return {"intent": intent, "entities": entities, "confidence": confidence}


# ---------------------------------------------------------------------------
# Date resolution (words -> real date)
# ---------------------------------------------------------------------------

def resolve_date(phrase: Optional[str], today: date) -> Optional[date]:
    """Convert 'tomorrow', 'Friday', 'next Monday', '2026-12-12', '12/12'.

    Weekday rule: 'Friday' means the next Friday strictly after today
    (a clinic cannot book for a day that has already started being
    planned). 'next Friday' means the same here, which keeps it simple
    and predictable; document this choice in the report.
    Returns None if the phrase cannot be understood.
    """
    if not phrase:
        return None
    text = phrase.strip().lower()

    if text == "today":
        return today
    if text == "tomorrow":
        return today + timedelta(days=1)
    if text == DAY_AFTER_TOMORROW:
        return today + timedelta(days=2)

    if m := DATE_ISO_RE.fullmatch(text):
        try:
            return date.fromisoformat(m.group(1))
        except ValueError:
            return None

    if m := DATE_DM_RE.fullmatch(text):
        day, month = int(m.group(1)), int(m.group(2))
        try:
            candidate = date(today.year, month, day)
        except ValueError:
            return None
        if candidate < today:                 # e.g. 05/01 in December
            candidate = date(today.year + 1, month, day)
        return candidate

    text = text.removeprefix("next ").removeprefix("this ").strip()
    if text in WEEKDAYS:
        days_ahead = (WEEKDAYS.index(text) - today.weekday()) % 7
        return today + timedelta(days=days_ahead or 7)

    return None
