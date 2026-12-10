"""Shared appointment types and service interface for ClinicDesk.

    Chat (app.py) -> Dialogue (dialogue.py) -> AppointmentService (service.py)
                                                  |-> booking.py (Member 2)
                                                  |-> appointment_management.py (Member 3)

Rules every implementation of AppointmentService follows:

1. Every booking lookup or change takes the selected ``patient_id``. Another
   patient's booking is reported as NOT_FOUND, so a reply never reveals that
   it exists.
2. Expected failures are returned as an Outcome, not raised. Database errors
   become SERVICE_FAILURE.
3. SUCCESS is returned only after the write has been committed.
4. Times are naive local datetimes, stored as "YYYY-MM-DDTHH:MM".
5. "Now" comes from an injectable clock so tests can use a fixed date.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime, time
from enum import Enum
from typing import Callable, Optional, Protocol

Clock = Callable[[], datetime]

MAX_UPCOMING = 5

# Booking.status values. SQLite stores them in lower case.
CONFIRMED = "CONFIRMED"
CANCELLED = "CANCELLED"


class Outcome(str, Enum):
    """Every service call reports exactly one of these outcomes."""
    SUCCESS = "SUCCESS"
    SLOT_TAKEN = "SLOT_TAKEN"
    NOT_FOUND = "NOT_FOUND"
    SERVICE_FAILURE = "SERVICE_FAILURE"


@dataclass(frozen=True)
class Doctor:
    doctor_id: str
    name: str                 # e.g. "Dr. Rao"
    specialty: str = ""


@dataclass(frozen=True)
class Slot:
    slot_id: str
    doctor_id: str
    doctor_name: str
    start: datetime


@dataclass(frozen=True)
class Booking:
    booking_id: str           # unchanged by a reschedule
    patient_id: str
    slot_id: str
    doctor_id: str
    doctor_name: str
    start: datetime
    status: str = CONFIRMED


@dataclass
class ServiceResult:
    """Uniform return value: an outcome plus optional data."""
    outcome: Outcome
    booking: Optional[Booking] = None
    bookings: list[Booking] = field(default_factory=list)
    slots: list[Slot] = field(default_factory=list)
    message: str = ""

    @property
    def ok(self) -> bool:
        return self.outcome == Outcome.SUCCESS


class AppointmentService(Protocol):
    """The only interface the dialogue engine is allowed to use."""

    # Reference data
    def find_doctor(self, name: str) -> Optional[Doctor]: ...
    def list_doctors(self) -> list[Doctor]: ...

    # Availability and booking (Member 2)
    def find_slots(self, doctor_id: str, on_date: date,
                   time_preference: Optional[str] = None) -> ServiceResult: ...
    def create_booking(self, patient_id: str, slot_id: str) -> ServiceResult: ...

    # Retrieval and changes (Member 3)
    def get_booking(self, patient_id: str, booking_id: str) -> ServiceResult: ...
    def next_appointment(self, patient_id: str) -> ServiceResult: ...
    def upcoming_appointments(self, patient_id: str,
                              limit: int = MAX_UPCOMING) -> ServiceResult: ...
    def reschedule(self, patient_id: str, booking_id: str,
                   new_slot_id: str) -> ServiceResult: ...
    def cancel(self, patient_id: str, booking_id: str) -> ServiceResult: ...


# ---------------------------------------------------------------------------
# Shared helpers used by both the fake and the SQLite service
# ---------------------------------------------------------------------------

TIME_WINDOWS = {
    "morning": (time(8, 0), time(12, 0)),
    "afternoon": (time(12, 0), time(17, 0)),
    "evening": (time(17, 0), time(21, 0)),
}


def _parse_clock(text: str) -> Optional[time]:
    """'11 AM', '3:30 pm' -> time; anything else -> None."""
    m = re.fullmatch(r"\s*(\d{1,2})(?::(\d{2}))?\s*([ap]m)\s*", text.lower())
    if not m:
        return None
    hour = int(m.group(1)) % 12 + (12 if m.group(3) == "pm" else 0)
    return time(hour, int(m.group(2) or 0))


def matches_time_preference(start: datetime, preference: Optional[str]) -> bool:
    """True if the slot fits 'morning'/'afternoon'/'evening' or '11 AM'.

    An exact time keeps only the slot starting at that time.
    Unrecognised preferences are not filtered.
    """
    if not preference:
        return True
    window = TIME_WINDOWS.get(preference.strip().lower())
    if window is not None:
        return window[0] <= start.time() < window[1]
    exact = _parse_clock(preference)
    if exact is not None:
        return start.time() == exact
    return True
