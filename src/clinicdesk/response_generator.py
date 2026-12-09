"""
Response generator: turns a structured act into the reply text.

Design
------
Every reply has two parts:

    opening  one short sentence (may be reworded by Ollama)
    body     lists, IDs, times, the confirmation question
             (ALWAYS from templates, never touched by the model)

So the model can make the opening sound friendly, but it can never
change a booking ID, time, or slot number. As an extra guard, the
reworded opening must contain exactly the same "fact tokens"
(booking IDs, times, numbers, doctor names) as the template opening.
If Ollama is off, slow, or breaks a fact, the template is used.
"""

from __future__ import annotations

import json
import re
import urllib.request
from datetime import date, datetime

OLLAMA_URL = "http://localhost:11434/api/chat"
OLLAMA_MODEL = "qwen2.5:3b"
LLM_TIMEOUT_SECONDS = 8

# Acts whose opening may be reworded. CONFIRM is excluded on purpose:
# the confirmation question must be exact and predictable.
LLM_ELIGIBLE_ACTS = {"ASK", "OFFER_SLOTS", "NO_SLOTS", "RESULT", "SHOW",
                     "DECLINED", "HELP"}

FACT_RE = re.compile(r"[A-Z]\d{3}|\d{1,2}:\d{2}\s?[AP]M|Dr\. [A-Z][a-z]+|\d+")


# ---------------------------------------------------------------------------
# Formatting helpers
# ---------------------------------------------------------------------------

def fmt_date(value) -> str:
    d = value if isinstance(value, date) else date.fromisoformat(value[:10])
    return d.strftime("%a %d %b")                      # Thu 10 Dec


def fmt_time(value: str) -> str:
    return datetime.fromisoformat(value).strftime("%I:%M %p").lstrip("0")


def fmt_when(value: str) -> str:
    return f"{fmt_date(value)}, {fmt_time(value)}"     # Thu 10 Dec, 10:00 AM


def fmt_booking(b: dict) -> str:
    return f"{b['booking_id']}: {b['doctor_name']} on {fmt_when(b['start'])}"


def numbered(slots: list[dict]) -> str:
    return "\n".join(f"{i}. {fmt_time(s['start'])}"
                     for i, s in enumerate(slots, start=1))


# ---------------------------------------------------------------------------
# Templates: act -> (opening, body)
# ---------------------------------------------------------------------------

ASK_TEXT = {
    "doctor_name": "Which doctor would you like to see?",
    "date": "Which day would you like?",
    "slot_choice": "Which option would you like? Please reply with its number.",
    "booking_id": "Which appointment do you mean?",
}


def _ask(act: dict) -> tuple[str, str]:
    field, reason = act["field"], act.get("reason")
    body = ""
    if field == "doctor_name":
        opening = (f"I couldn't find {act['given']} at our clinic."
                   if reason == "unknown" else ASK_TEXT[field])
        body = "Available doctors: " + ", ".join(act.get("options", []))
    elif field == "date" and reason == "invalid":
        opening = f"I didn't understand the date \"{act['given']}\"."
        body = "Try e.g. \"tomorrow\", \"Friday\" or \"12/12\"."
    elif field == "date" and reason == "past":
        opening = "That date has already passed."
        body = "Which upcoming day would you like?"
    elif field == "slot_choice" and reason == "invalid":
        opening = "That option isn't in the list."
        count = act.get("count", 0)
        body = ("Please reply \"1\" to choose the only option." if count == 1
                else f"Please choose a number from 1 to {count}.")
    elif field == "booking_id" and act.get("options"):
        opening = "You have more than one upcoming appointment."
        body = "\n".join(fmt_booking(b) for b in act["options"]) + \
            "\nPlease tell me the booking ID."
    else:
        opening = ASK_TEXT.get(field, "Could you give me a bit more detail?")
    return opening, body


def _pref_text(act: dict) -> str:
    """' morning' or ' at 11 AM' (or '')."""
    pref = act.get("time_preference")
    if not pref:
        return ""
    return f" {pref}" if pref.lower() in ("morning", "afternoon", "evening") \
        else f" at {pref}"


def _offer(act: dict) -> tuple[str, str]:
    when = fmt_date(act["date"])
    part = _pref_text(act)
    opening = f"{act['doctor_name']} has these open slots on {when}{part}."
    if act.get("workflow") == "RESCHEDULE_APPOINTMENT" and act.get("booking"):
        opening = (f"Your booking {act['booking']['booking_id']} can move to "
                   f"one of these slots with {act['doctor_name']} on {when}.")
    hint = "reschedule" if act.get("workflow") == "RESCHEDULE_APPOINTMENT" else "book"
    body = numbered(act["slots"]) + \
        f"\nReply with a number (e.g. \"the first one\") to {hint}."
    return opening, body


def _no_slots(act: dict) -> tuple[str, str]:
    part = _pref_text(act)
    return (f"Sorry, {act['doctor_name']} has no open slots on "
            f"{fmt_date(act['date'])}{part}.",
            "Would you like to try another day?")


def _confirm(act: dict) -> tuple[str, str]:
    p = act["pending"]
    if p["type"] == "BOOK":
        s = p["slot"]
        text = f"Book {s['doctor_name']} on {fmt_when(s['start'])}?"
    elif p["type"] == "RESCHEDULE":
        b, s = p["booking"], p["slot"]
        text = (f"Move booking {b['booking_id']} from {fmt_when(b['start'])} "
                f"to {fmt_when(s['start'])} with {s['doctor_name']}?")
    else:
        text = f"Cancel booking {fmt_booking(p['booking'])}?"
    opening = ("Sorry, I need a clear yes or no before I change anything."
               if act.get("reask") else "Please confirm.")
    return opening, text + "\nReply \"yes\" to confirm or \"no\" to keep things as they are."


def _success(act: dict) -> tuple[str, str]:
    b, action = act["booking"], act["action"]
    if action == "BOOK":
        return ("Your appointment is booked.",
                f"Booking ID: {b['booking_id']}\n{b['doctor_name']} on "
                f"{fmt_when(b['start'])}\nPlease keep this ID for changes.")
    if action == "RESCHEDULE":
        return ("Your appointment has been moved.",
                f"Booking {b['booking_id']} is now with {b['doctor_name']} "
                f"on {fmt_when(b['start'])}.")
    return ("Your appointment has been cancelled.",
            f"Booking {b['booking_id']} ({b['doctor_name']}, "
            f"{fmt_when(b['start'])}) is cancelled and the slot is free.")


def _slot_taken(act: dict) -> tuple[str, str]:
    alts = act.get("alternatives") or []
    body = ""
    if act.get("original_booking"):
        ob = act["original_booking"]
        body = (f"Your booking {ob['booking_id']} is unchanged "
                f"({fmt_when(ob['start'])}).\n")
    if alts:
        body += ("Other open slots that day:\n" + numbered(alts)
                 + "\nReply with a number to choose one.")
    else:
        body += "There are no other open slots that day. Try another day?"
    return "Sorry, that slot was just taken by someone else.", body


def _not_found(act: dict) -> tuple[str, str]:
    if act.get("booking_id"):
        return (f"I couldn't find an active booking {act['booking_id']} for you.",
                "Please check the ID, or ask \"show my upcoming appointments\".")
    if act["action"] in ("VIEW", "LOOKUP"):
        return ("You have no upcoming appointments.",
                "Would you like to find a slot?")
    return "I couldn't find that.", act.get("message", "")


def _result(act: dict) -> tuple[str, str]:
    outcome = act["outcome"]
    if outcome == "SUCCESS" and act.get("booking"):
        return _success(act)
    if outcome == "SLOT_TAKEN":
        return _slot_taken(act)
    if outcome == "NOT_FOUND":
        return _not_found(act)
    return ("Sorry, something went wrong on our side.",
            "Nothing was changed. Please try again in a moment.")


def _show(act: dict) -> tuple[str, str]:
    bookings = act["bookings"]
    if act["mode"] == "list":
        return (f"You have {len(bookings)} upcoming appointment(s).",
                "\n".join(fmt_booking(b) for b in bookings))
    b = bookings[0]
    label = ("Here is your next appointment:" if act["mode"] == "next"
             else "Here is your booking:")
    return label, fmt_booking(b)


def _declined(act: dict) -> tuple[str, str]:
    return "Okay, I haven't changed anything.", \
        "You can choose another option or ask me something else."


def _help(act: dict) -> tuple[str, str]:
    return ("I can help with clinic appointments.",
            "Try: \"Is Dr. Rao free tomorrow morning?\", \"What's my next "
            "appointment?\", \"Move it to Friday\" or \"Cancel booking A001\".")


TEMPLATES = {"ASK": _ask, "OFFER_SLOTS": _offer, "NO_SLOTS": _no_slots,
             "CONFIRM": _confirm, "RESULT": _result, "SHOW": _show,
             "DECLINED": _declined, "HELP": _help}


def render_template(act: dict) -> tuple[str, str]:
    return TEMPLATES.get(act["act"], _help)(act)


# ---------------------------------------------------------------------------
# Optional Ollama rewording of the opening
# ---------------------------------------------------------------------------

def fact_tokens(text: str) -> list[str]:
    return sorted(FACT_RE.findall(text))


def is_safe_rewording(template: str, candidate: str) -> bool:
    """Same facts, single short line, nothing odd."""
    candidate = candidate.strip()
    return (
        0 < len(candidate) <= 200
        and "\n" not in candidate
        and fact_tokens(candidate) == fact_tokens(template)
    )


def _call_ollama(opening: str, act_name: str, timeout: float) -> str:
    system = (
        "You reword one sentence for a friendly clinic receptionist chatbot. "
        "Keep the exact meaning. Keep every doctor name, booking ID, time, "
        "date and number exactly as written. Do not add facts, questions, "
        "advice or greetings. Reply with the single reworded sentence only."
    )
    payload = {
        "model": OLLAMA_MODEL,
        "messages": [{"role": "system", "content": system},
                     {"role": "user",
                      "content": f"Situation: {act_name}\nSentence: {opening}"}],
        "stream": False,
        "options": {"temperature": 0.3},
    }
    request = urllib.request.Request(
        OLLAMA_URL, data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))["message"]["content"]


def generate_reply(act: dict, use_llm: bool = True,
                   llm=None, timeout: float = LLM_TIMEOUT_SECONDS
                   ) -> tuple[str, str]:
    """Return (reply_text, source) where source is "llm" or "template".

    `llm` lets tests inject a fake model: llm(opening, act_name, timeout) -> str.
    """
    opening, body = render_template(act)
    source = "template"

    if use_llm and act["act"] in LLM_ELIGIBLE_ACTS:
        call = llm or _call_ollama
        try:
            candidate = call(opening, act["act"], timeout).strip().strip('"')
            if is_safe_rewording(opening, candidate):
                opening, source = candidate, "llm"
        except (OSError, KeyError, ValueError):
            # URLError and socket timeouts are OSError subclasses.
            pass   # Ollama off / slow / bad JSON -> keep template

    reply = f"{opening}\n{body}".strip() if body else opening
    return reply, source
