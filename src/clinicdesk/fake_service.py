"""
Fake appointment service for building and testing the dialogue engine
before Member 2/3's SQLite service is ready.

Design idea
-----------
The dialogue engine only talks to an object that satisfies the
`AppointmentService` protocol below. Today that object is
`FakeAppointmentService` (in-memory). Later it becomes the real
`service.py` from Member 3. The dialogue code does not change.

NOTE: `Slot`, `Booking`, `Outcome`, `ServiceResult` and the protocol are a
draft of what should live in Member 3's `contracts.py`. Once that file
exists, import these names from there and delete the copies here.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import date, datetime, time, timedelta
from enum import Enum
from typing import Optional, Protocol


# ---------------------------------------------------------------------------
# Shared types (draft contract)
# ---------------------------------------------------------------------------

class Outcome(str, Enum):
    """Every service call reports exactly one of these outcomes."""
    SUCCESS = "SUCCESS"
    SLOT_TAKEN = "SLOT_TAKEN"
    NOT_FOUND = "NOT_FOUND"
    SERVICE_FAILURE = "SERVICE_FAILURE"


@dataclass(frozen=True)
class Doctor:
    doctor_id: str
    name: str            # e.g. "Dr. Rao"
    specialty: str


@dataclass(frozen=True)
class Slot:
    slot_id: str
    doctor_id: str
    doctor_name: str
    start: datetime


@dataclass(frozen=True)
class Booking:
    booking_id: str
    patient_id: str
    slot_id: str
    doctor_id: str
    doctor_name: str
    start: datetime
    status: str = "CONFIRMED"     # or "CANCELLED"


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
    """The only interface the dialogue engine is allowed to use.

    Every booking lookup or change takes `patient_id`, so one patient
    can never see or change another patient's booking.
    """

    def find_doctor(self, name: str) -> Optional[Doctor]: ...
    def list_doctors(self) -> list[Doctor]: ...
    def find_slots(self, doctor_id: str, on_date: date,
                   time_preference: Optional[str] = None) -> ServiceResult: ...
    def create_booking(self, patient_id: str, slot_id: str) -> ServiceResult: ...
    def get_booking(self, patient_id: str, booking_id: str) -> ServiceResult: ...
    def next_appointment(self, patient_id: str) -> ServiceResult: ...
    def upcoming_appointments(self, patient_id: str,
                              limit: int = 5) -> ServiceResult: ...
    def reschedule(self, patient_id: str, booking_id: str,
                   new_slot_id: str) -> ServiceResult: ...
    def cancel(self, patient_id: str, booking_id: str) -> ServiceResult: ...


# ---------------------------------------------------------------------------
# Time-of-day filtering (shared helper)
# ---------------------------------------------------------------------------

TIME_WINDOWS = {
    "morning": (time(8, 0), time(12, 0)),
    "afternoon": (time(12, 0), time(17, 0)),
    "evening": (time(17, 0), time(21, 0)),
}


def _parse_clock(text: str) -> Optional[time]:
    """'11 AM', '3:30 pm' -> time; anything else -> None."""
    import re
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


# ---------------------------------------------------------------------------
# In-memory fake
# ---------------------------------------------------------------------------

DEMO_DOCTORS = [
    Doctor("D1", "Dr. Rao", "General Medicine"),
    Doctor("D2", "Dr. Mehta", "Dermatology"),
    Doctor("D3", "Dr. Iyer", "Pediatrics"),
]
DEMO_PATIENTS = ["P100", "P200"]
SLOT_TIMES = [time(9), time(10), time(11), time(14), time(15), time(16)]


class FakeAppointmentService:
    """In-memory implementation with the same behaviour rules as the real one.

    Parameters
    ----------
    now:
        Injectable clock. Tests pass a fixed datetime so "tomorrow" and
        "Friday" always mean the same date.
    fail:
        If True, every call returns SERVICE_FAILURE (to test error replies).
    """

    def __init__(self, now: Optional[datetime] = None, days: int = 7,
                 fail: bool = False):
        self.now = now or datetime.now().replace(second=0, microsecond=0)
        self.fail = fail
        self.doctors = {d.doctor_id: d for d in DEMO_DOCTORS}
        self.slots: dict[str, Slot] = {}
        self.bookings: dict[str, Booking] = {}
        self._next_id = 1
        self._seed(days)

    # -- setup -------------------------------------------------------------

    def _seed(self, days: int) -> None:
        first_day = self.now.date() + timedelta(days=1)
        for offset in range(days):
            day = first_day + timedelta(days=offset)
            for doctor in DEMO_DOCTORS:
                for t in SLOT_TIMES:
                    start = datetime.combine(day, t)
                    slot_id = f"S-{doctor.doctor_id}-{start:%Y%m%d-%H%M}"
                    self.slots[slot_id] = Slot(
                        slot_id, doctor.doctor_id, doctor.name, start)

    def _new_booking_id(self) -> str:
        booking_id = f"A{self._next_id:03d}"
        self._next_id += 1
        return booking_id

    def _is_taken(self, slot_id: str, ignore_booking: str = "") -> bool:
        return any(
            b.slot_id == slot_id and b.status == "CONFIRMED"
            and b.booking_id != ignore_booking
            for b in self.bookings.values()
        )

    def _failure(self) -> ServiceResult:
        return ServiceResult(Outcome.SERVICE_FAILURE,
                             message="The appointment service is unavailable.")

    def _own_booking(self, patient_id: str, booking_id: str) -> Optional[Booking]:
        """Return the booking only if it belongs to this patient."""
        booking = self.bookings.get(booking_id.upper())
        if booking is None or booking.patient_id != patient_id:
            return None          # other patient's booking looks like "not found"
        return booking

    # -- doctors -----------------------------------------------------------

    def list_doctors(self) -> list[Doctor]:
        return list(self.doctors.values())

    def find_doctor(self, name: str) -> Optional[Doctor]:
        """Match 'Rao', 'Dr Rao', 'dr. rao' or 'D1'."""
        if not name:
            return None
        key = name.lower().replace("dr.", "").replace("dr ", "").strip()
        for doctor in self.doctors.values():
            surname = doctor.name.lower().replace("dr.", "").strip()
            if key in (surname, doctor.doctor_id.lower()):
                return doctor
        return None

    # -- availability & booking -------------------------------------------

    def find_slots(self, doctor_id: str, on_date: date,
                   time_preference: Optional[str] = None) -> ServiceResult:
        if self.fail:
            return self._failure()
        open_slots = sorted(
            (s for s in self.slots.values()
             if s.doctor_id == doctor_id
             and s.start.date() == on_date
             and s.start > self.now
             and matches_time_preference(s.start, time_preference)
             and not self._is_taken(s.slot_id)),
            key=lambda s: s.start,
        )
        return ServiceResult(Outcome.SUCCESS, slots=open_slots)

    def create_booking(self, patient_id: str, slot_id: str) -> ServiceResult:
        if self.fail:
            return self._failure()
        slot = self.slots.get(slot_id)
        if slot is None:
            return ServiceResult(Outcome.NOT_FOUND, message="Unknown slot.")
        if self._is_taken(slot_id):
            return ServiceResult(Outcome.SLOT_TAKEN,
                                 message="That slot was just taken.")
        booking = Booking(self._new_booking_id(), patient_id, slot.slot_id,
                          slot.doctor_id, slot.doctor_name, slot.start)
        self.bookings[booking.booking_id] = booking
        return ServiceResult(Outcome.SUCCESS, booking=booking)

    # -- lookups -----------------------------------------------------------

    def get_booking(self, patient_id: str, booking_id: str) -> ServiceResult:
        if self.fail:
            return self._failure()
        booking = self._own_booking(patient_id, booking_id)
        if booking is None:
            return ServiceResult(Outcome.NOT_FOUND,
                                 message=f"No booking {booking_id} found.")
        return ServiceResult(Outcome.SUCCESS, booking=booking)

    def upcoming_appointments(self, patient_id: str,
                              limit: int = 5) -> ServiceResult:
        if self.fail:
            return self._failure()
        upcoming = sorted(
            (b for b in self.bookings.values()
             if b.patient_id == patient_id and b.status == "CONFIRMED"
             and b.start > self.now),
            key=lambda b: b.start,
        )[:limit]
        if not upcoming:
            return ServiceResult(Outcome.NOT_FOUND,
                                 message="No upcoming appointments.")
        return ServiceResult(Outcome.SUCCESS, bookings=upcoming)

    def next_appointment(self, patient_id: str) -> ServiceResult:
        result = self.upcoming_appointments(patient_id, limit=1)
        if result.ok:
            result.booking = result.bookings[0]
        return result

    # -- changes -----------------------------------------------------------

    def reschedule(self, patient_id: str, booking_id: str,
                   new_slot_id: str) -> ServiceResult:
        if self.fail:
            return self._failure()
        booking = self._own_booking(patient_id, booking_id)
        if booking is None or booking.status != "CONFIRMED":
            return ServiceResult(Outcome.NOT_FOUND,
                                 message=f"No active booking {booking_id}.")
        slot = self.slots.get(new_slot_id)
        if slot is None:
            return ServiceResult(Outcome.NOT_FOUND, message="Unknown slot.")
        if self._is_taken(new_slot_id, ignore_booking=booking.booking_id):
            # Original booking is left untouched.
            return ServiceResult(Outcome.SLOT_TAKEN, booking=booking,
                                 message="That slot was just taken.")
        updated = replace(booking, slot_id=slot.slot_id,
                          doctor_id=slot.doctor_id,
                          doctor_name=slot.doctor_name, start=slot.start)
        self.bookings[booking.booking_id] = updated   # same booking ID
        return ServiceResult(Outcome.SUCCESS, booking=updated)

    def cancel(self, patient_id: str, booking_id: str) -> ServiceResult:
        if self.fail:
            return self._failure()
        booking = self._own_booking(patient_id, booking_id)
        if booking is None or booking.status != "CONFIRMED":
            return ServiceResult(Outcome.NOT_FOUND,
                                 message=f"No active booking {booking_id}.")
        cancelled = replace(booking, status="CANCELLED")   # record is kept
        self.bookings[booking.booking_id] = cancelled
        return ServiceResult(Outcome.SUCCESS, booking=cancelled)
