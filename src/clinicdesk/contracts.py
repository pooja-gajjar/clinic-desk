"""Shared appointment types and service interface for ClinicDesk.

DRAFT for team agreement (Member 3). Every module that crosses a boundary
uses these types:

    Chat (app.py) -> Dialogue (dialogue.py) -> AppointmentService (service.py)
                                                  |-> booking.py (Member 2)
                                                  |-> appointment_management.py (Member 3)

Rules every implementation of AppointmentService must follow:

1. Every booking lookup or change takes the selected ``patient_id``. A booking
   that belongs to another patient is reported as ``Outcome.NOT_FOUND`` so the
   reply never reveals that someone else's booking exists.
2. Methods never raise for expected situations. They return a ``Result`` whose
   ``outcome`` says what happened. Database errors are caught and returned as
   ``Outcome.SERVICE_FAILURE``.
3. ``Outcome.SUCCESS`` is only returned after the SQLite write has been
   committed. The dialogue layer must not claim success for any other outcome.
4. Times are naive local ``datetime`` values for the clinic's time zone and are
   stored in SQLite as ISO-8601 text ("YYYY-MM-DDTHH:MM").
5. "Now" comes from an injectable clock so tests can use a fixed date.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from enum import Enum
from typing import Callable, Generic, Optional, Protocol, TypeVar

T = TypeVar("T")

# A clock returns the current time. Production uses datetime.now; tests pass
# a lambda that returns a fixed datetime.
Clock = Callable[[], datetime]

MAX_UPCOMING = 5


class Outcome(str, Enum):
    """Result of a service call. Values are stable strings for logs and tests."""

    SUCCESS = "success"
    SLOT_TAKEN = "slot_taken"            # slot already has a confirmed booking
    NOT_FOUND = "not_found"              # unknown ID, or it belongs to another patient
    INVALID_REQUEST = "invalid_request"  # e.g. past slot, already cancelled, same slot
    SERVICE_FAILURE = "service_failure"  # database or unexpected error; nothing changed


class BookingStatus(str, Enum):
    CONFIRMED = "confirmed"
    CANCELLED = "cancelled"


@dataclass(frozen=True)
class Doctor:
    doctor_id: str       # e.g. "D01"
    name: str            # e.g. "Dr. Rao"
    specialty: str


@dataclass(frozen=True)
class Patient:
    patient_id: str      # e.g. "P100"
    name: str


@dataclass(frozen=True)
class Slot:
    slot_id: str         # e.g. "S-D01-20261209-0900"
    doctor_id: str
    doctor_name: str
    start: datetime
    duration_minutes: int = 30


@dataclass(frozen=True)
class Booking:
    booking_id: str      # e.g. "A001"; never changes, including after a reschedule
    patient_id: str
    slot_id: str
    doctor_id: str
    doctor_name: str
    start: datetime
    status: BookingStatus


@dataclass(frozen=True)
class Result(Generic[T]):
    """Outcome of one service call, plus data on success.

    ``message`` is a short factual note for logs and the response template
    (for example "Slot S-D01-20261211-1000 is no longer available"). It is not
    meant to be shown verbatim to the user.
    """

    outcome: Outcome
    data: Optional[T] = None
    message: str = ""
    # Optional alternatives offered when a slot is taken during book/reschedule.
    alternatives: tuple[Slot, ...] = field(default_factory=tuple)

    @property
    def ok(self) -> bool:
        return self.outcome is Outcome.SUCCESS

    @classmethod
    def success(cls, data: T, message: str = "") -> "Result[T]":
        return cls(Outcome.SUCCESS, data, message)

    @classmethod
    def failure(
        cls,
        outcome: Outcome,
        message: str = "",
        alternatives: tuple[Slot, ...] = (),
    ) -> "Result[T]":
        if outcome is Outcome.SUCCESS:
            raise ValueError("Use Result.success for successful outcomes")
        return cls(outcome, None, message, tuple(alternatives))


class AppointmentService(Protocol):
    """Operations the dialogue engine may call.

    Implemented in service.py. Member 1's fake service for early development
    should implement the same methods.
    """

    # --- Reference data ---------------------------------------------------
    def list_doctors(self) -> Result[list[Doctor]]:
        """All doctors, for name matching in the dialogue engine."""
        ...

    # --- Availability and booking (Member 2, booking.py) ------------------
    def find_slots(self, doctor_id: str, on_date: date) -> Result[list[Slot]]:
        """Future open slots for one doctor on one date, sorted by start time.

        An empty list with SUCCESS means the doctor is fully booked that day.
        """
        ...

    def create_booking(self, patient_id: str, slot_id: str) -> Result[Booking]:
        """Confirm a booking. SLOT_TAKEN if another confirmed booking holds it."""
        ...

    # --- Retrieval and changes (Member 3, appointment_management.py) ------
    def get_booking(self, patient_id: str, booking_id: str) -> Result[Booking]:
        """One booking of this patient, confirmed or cancelled.

        NOT_FOUND for an unknown ID or a booking owned by another patient.
        """
        ...

    def next_appointment(self, patient_id: str) -> Result[Booking]:
        """Earliest future confirmed booking. NOT_FOUND if there is none."""
        ...

    def upcoming_appointments(
        self, patient_id: str, limit: int = MAX_UPCOMING
    ) -> Result[list[Booking]]:
        """Up to ``limit`` (max 5) future confirmed bookings, sorted by time.

        An empty list with SUCCESS means the patient has no upcoming bookings.
        """
        ...

    def reschedule(
        self, patient_id: str, booking_id: str, new_slot_id: str
    ) -> Result[Booking]:
        """Move a confirmed booking to another slot in one transaction.

        Keeps the booking ID. On SLOT_TAKEN, NOT_FOUND, INVALID_REQUEST or
        SERVICE_FAILURE the original booking and slot are left unchanged.
        """
        ...

    def cancel(self, patient_id: str, booking_id: str) -> Result[Booking]:
        """Set status to CANCELLED. The record stays; its slot becomes open.

        INVALID_REQUEST if the booking is already cancelled or in the past.
        """
        ...
