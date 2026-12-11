"""
Dialogue manager: the policy layer of ClinicDesk.

Given the conversation state (already updated with the latest
understanding), it decides WHAT to do next:

    ASK          a required detail is missing or invalid -> focused question
    OFFER_SLOTS  open slots found -> numbered list stored in state
    NO_SLOTS     search worked but nothing is open
    CONFIRM      a write is ready -> wait for an explicit "yes"
    RESULT       a service call finished (success or failure outcome)
    SHOW         read-only booking details (view)
    DECLINED     user said "no" to a pending action
    HELP         intent unknown

It returns a plain dict ("act") with only verified facts. It never
writes user-facing sentences; response_generator.py does that.
All values in state and acts are JSON-friendly (str/int/dict/list),
so Streamlit can keep them in st.session_state.
"""

from __future__ import annotations

import re
from datetime import date, datetime
from typing import Optional

from clinicdesk.contracts import Booking, Outcome, ServiceResult, Slot
from clinicdesk.rule_nlu import resolve_date

# Act names (shared with response_generator.py)
ASK = "ASK"
OFFER_SLOTS = "OFFER_SLOTS"
NO_SLOTS = "NO_SLOTS"
CONFIRM = "CONFIRM"
RESULT = "RESULT"
SHOW = "SHOW"
DECLINED = "DECLINED"
HELP = "HELP"

ALTERNATE_DATE = "alternate_date"

# Pending action types
BOOK = "BOOK"
RESCHEDULE = "RESCHEDULE"
CANCEL = "CANCEL"

LIST_WORDS = re.compile(r"\b(upcoming|appointments|all)\b", re.IGNORECASE)


# ---------------------------------------------------------------------------
# Serialisation helpers (dataclass -> JSON-friendly dict)
# ---------------------------------------------------------------------------

def slot_to_dict(slot: Slot) -> dict:
    return {"slot_id": slot.slot_id, "doctor_id": slot.doctor_id,
            "doctor_name": slot.doctor_name, "start": slot.start.isoformat()}


def booking_to_dict(booking: Booking) -> dict:
    return {"booking_id": booking.booking_id, "patient_id": booking.patient_id,
            "slot_id": booking.slot_id, "doctor_id": booking.doctor_id,
            "doctor_name": booking.doctor_name,
            "start": booking.start.isoformat(), "status": booking.status}


def _result_act(result: ServiceResult, action: str, **extra) -> dict:
    act = {"act": RESULT, "action": action, "outcome": result.outcome.value,
           "message": result.message}
    if result.booking is not None:
        act["booking"] = booking_to_dict(result.booking)
    act.update(extra)
    return act


def _ask(state: dict, field: str, reason: str = "missing", **extra) -> dict:
    """Ask one focused question and remember what we asked."""
    state["last_question"] = field
    return {"act": ASK, "field": field, "reason": reason, **extra}


# ---------------------------------------------------------------------------
# Resolving references
# ---------------------------------------------------------------------------

def _resolve_doctor(state: dict, service, fallback_doctor_id: str = None):
    """Return (doctor, error_act). Falls back to e.g. the booking's doctor."""
    known = [d.name for d in service.list_doctors()]
    if not known:
        # The clinic always has doctors, so an empty list means the service
        # could not be read. Report it instead of "unknown doctor".
        return None, _result_act(
            ServiceResult(Outcome.SERVICE_FAILURE), "LOOKUP")
    name = state["entities"].get("doctor_name")
    if name:
        doctor = service.find_doctor(name)
        if doctor is None:
            state["entities"]["doctor_name"] = None
            return None, _ask(state, "doctor_name", "unknown", given=name,
                              options=known)
        return doctor, None
    if fallback_doctor_id:
        doctor = service.find_doctor(fallback_doctor_id)
        if doctor is not None:
            return doctor, None
    return None, _ask(state, "doctor_name", options=known)


def _resolve_date(state: dict, today: date):
    """Return (date, error_act)."""
    phrase = state["entities"].get("date")
    if not phrase:
        return None, _ask(state, "date")
    resolved = resolve_date(phrase, today)
    if resolved is None:
        state["entities"]["date"] = None
        return None, _ask(state, "date", "invalid", given=phrase)
    if resolved < today:
        state["entities"]["date"] = None
        return None, _ask(state, "date", "past", given=resolved.isoformat())
    return resolved, None


def _pick_offered_slot(state: dict):
    """Map slot_choice (1-based, -1 = last) to an offered slot."""
    choice = state["entities"].get("slot_choice")
    offered = state["offered_slots"]
    state["entities"]["slot_choice"] = None          # use a choice only once
    if choice == -1 and offered:
        return offered[-1], None
    if isinstance(choice, int) and 1 <= choice <= len(offered):
        return offered[choice - 1], None
    return None, _ask(state, "slot_choice", "invalid", given=choice,
                      count=len(offered))


def _resolve_booking(state: dict, patient_id: str, service):
    """Find the booking the user means.

    Priority: explicit ID > active booking ("it", "that appointment")
    > the patient's only upcoming booking. Otherwise ask.
    Returns (booking_dict, error_act).
    """
    booking_id = state["entities"].get("booking_id") or state["active_booking_id"]

    if not booking_id:
        upcoming = service.upcoming_appointments(patient_id)
        if upcoming.outcome == Outcome.SERVICE_FAILURE:
            return None, _result_act(upcoming, "LOOKUP")
        if upcoming.ok and len(upcoming.bookings) == 1:
            booking_id = upcoming.bookings[0].booking_id
        elif upcoming.ok:
            return None, _ask(
                state, "booking_id", "ambiguous",
                options=[booking_to_dict(b) for b in upcoming.bookings])
        else:
            return None, _result_act(upcoming, "LOOKUP")

    result = service.get_booking(patient_id, booking_id)
    if not result.ok:
        state["entities"]["booking_id"] = None
        if state["active_booking_id"] == booking_id:
            state["active_booking_id"] = None
        return None, _result_act(result, "LOOKUP", booking_id=booking_id)
    if result.booking.status != "CONFIRMED":
        return None, _result_act(
            ServiceResult(Outcome.NOT_FOUND,
                          message=f"Booking {booking_id} is already cancelled."),
            "LOOKUP", booking_id=booking_id)

    state["active_booking_id"] = result.booking.booking_id
    return booking_to_dict(result.booking), None


# ---------------------------------------------------------------------------
# Per-intent policies
# ---------------------------------------------------------------------------

def _search_and_offer(state: dict, service, today: date,
                      fallback_doctor_id: str = None,
                      exclude_slot_id: str = None) -> dict:
    doctor, err = _resolve_doctor(state, service, fallback_doctor_id)
    if err:
        return err
    state["entities"]["doctor_name"] = doctor.name
    on_date, err = _resolve_date(state, today)
    if err:
        return err

    result = service.find_slots(doctor.doctor_id, on_date,
                                state["entities"].get("time_preference"))
    if not result.ok:
        return _result_act(result, "SEARCH")

    slots = [slot_to_dict(s) for s in result.slots
             if s.slot_id != exclude_slot_id]
    state["offered_slots"] = slots
    state["entities"]["slot_choice"] = None

    common = {"doctor_name": doctor.name, "date": on_date.isoformat(),
              "time_preference": state["entities"].get("time_preference")}
    if not slots:
        # Keep the search date for a broader availability question, but let
        # the next request supply its own time preference.
        state["entities"]["time_preference"] = None
        state["last_question"] = ALTERNATE_DATE
        return {"act": NO_SLOTS, **common}

    state["last_question"] = "slot_choice"
    return {"act": OFFER_SLOTS, "slots": slots,
            "workflow": state["workflow_intent"], **common}


def _set_pending(state: dict, pending: dict) -> dict:
    state["pending_action"] = pending
    state["awaiting_confirmation"] = True
    state["last_question"] = "confirmation"
    return {"act": CONFIRM, "pending": pending}


def _find_availability(state, patient_id, service, today, message):
    # "the second one" after a search means "book the second one".
    if state["entities"].get("slot_choice") is not None and state["offered_slots"]:
        state["workflow_intent"] = "BOOK_APPOINTMENT"
        return _book(state, patient_id, service, today, message)
    return _search_and_offer(state, service, today)


def _book(state, patient_id, service, today, message):
    if state["entities"].get("slot_choice") is not None and state["offered_slots"]:
        slot, err = _pick_offered_slot(state)
        if err:
            return err
        return _set_pending(state, {"type": BOOK, "slot": slot})
    # No slots offered yet: search first, stay in the booking workflow.
    return _search_and_offer(state, service, today)


def _reschedule(state, patient_id, service, today, message):
    booking, err = _resolve_booking(state, patient_id, service)
    if err:
        return err

    if state["entities"].get("slot_choice") is not None and state["offered_slots"]:
        slot, err = _pick_offered_slot(state)
        if err:
            return err
        return _set_pending(state, {"type": RESCHEDULE, "booking": booking,
                                    "slot": slot})

    # "same doctor" or no doctor given -> keep the booking's doctor.
    act = _search_and_offer(state, service, today,
                            fallback_doctor_id=booking["doctor_id"],
                            exclude_slot_id=booking["slot_id"])
    act.setdefault("booking", booking)
    return act


def _cancel(state, patient_id, service, today, message):
    booking, err = _resolve_booking(state, patient_id, service)
    if err:
        return err
    return _set_pending(state, {"type": CANCEL, "booking": booking})


def _view(state, patient_id, service, today, message):
    if state["entities"].get("booking_id"):
        booking, err = _resolve_booking(state, patient_id, service)
        if err:
            return err
        return {"act": SHOW, "mode": "single", "bookings": [booking]}

    wants_list = bool(LIST_WORDS.search(message or ""))
    result = (service.upcoming_appointments(patient_id) if wants_list
              else service.next_appointment(patient_id))
    if not result.ok:
        return _result_act(result, "VIEW")

    bookings = [booking_to_dict(b) for b in result.bookings]
    # Remember the first one so "move it" / "cancel it" works next turn.
    state["active_booking_id"] = bookings[0]["booking_id"]
    return {"act": SHOW, "mode": "list" if wants_list else "next",
            "bookings": bookings}


POLICIES = {
    "FIND_AVAILABILITY": _find_availability,
    "BOOK_APPOINTMENT": _book,
    "RESCHEDULE_APPOINTMENT": _reschedule,
    "CANCEL_APPOINTMENT": _cancel,
    "VIEW_APPOINTMENT": _view,
}


def next_step(state: dict, patient_id: str, service,
              today: Optional[date] = None, message: str = "") -> dict:
    """Decide the next act for the current workflow."""
    today = today or getattr(service, "now", datetime.now()).date()
    policy = POLICIES.get(state.get("workflow_intent"))
    if policy is None:
        return {"act": HELP}
    return policy(state, patient_id, service, today, message)


# ---------------------------------------------------------------------------
# Confirmation handling
# ---------------------------------------------------------------------------

def clear_pending(state: dict) -> None:
    state["pending_action"] = None
    state["awaiting_confirmation"] = False
    if state.get("last_question") == "confirmation":
        state["last_question"] = None


def _finish_workflow(state: dict, booking_id: Optional[str]) -> None:
    """After a successful write: keep the booking reference, reset the rest."""
    from clinicdesk.dialogue import create_initial_state   # avoid import cycle
    fresh = create_initial_state()
    fresh["active_booking_id"] = booking_id
    state.clear()
    state.update(fresh)


def confirm_pending(state: dict, answer: bool, patient_id: str,
                    service) -> dict:
    """Run (answer=True) or drop (answer=False) the pending action."""
    pending = state.get("pending_action")
    if not pending:
        return {"act": HELP}

    if not answer:
        clear_pending(state)
        # Keep offered_slots so the user can pick another option.
        return {"act": DECLINED, "pending": pending}

    kind = pending["type"]
    if kind == BOOK:
        result = service.create_booking(patient_id, pending["slot"]["slot_id"])
    elif kind == RESCHEDULE:
        result = service.reschedule(patient_id,
                                    pending["booking"]["booking_id"],
                                    pending["slot"]["slot_id"])
    else:
        result = service.cancel(patient_id, pending["booking"]["booking_id"])

    clear_pending(state)

    if result.ok:
        booking_id = result.booking.booking_id
        _finish_workflow(state, None if kind == CANCEL else booking_id)
        return _result_act(result, kind)

    if result.outcome == Outcome.SLOT_TAKEN:
        # Offer alternatives for the same doctor and date.
        slot = pending["slot"]
        start = datetime.fromisoformat(slot["start"])
        again = service.find_slots(slot["doctor_id"], start.date(),
                                   state["entities"].get("time_preference"))
        alternatives = [slot_to_dict(s) for s in again.slots] if again.ok else []
        state["offered_slots"] = alternatives
        state["last_question"] = "slot_choice" if alternatives else None
        return _result_act(result, kind, alternatives=alternatives,
                           original_booking=pending.get("booking"))

    return _result_act(result, kind)
