"""SQLite implementation of AppointmentService (Member 3).

The dialogue engine and UI use only this class:

    service = SqliteAppointmentService()

Slot search and booking creation belong to Member 2. This class expects
``clinicdesk/booking.py`` to provide:

    find_slots(path, doctor_id, on_date, time_preference=None, clock=None)
    create_booking(path, patient_id, slot_id, clock=None)

both returning a ServiceResult. Until that module exists, those two
operations report SERVICE_FAILURE.
"""

from __future__ import annotations

import sqlite3
from datetime import date, datetime
from typing import Optional

from . import appointment_management
from .contracts import MAX_UPCOMING, Clock, Doctor, Outcome, ServiceResult
from .database import (
    DatabasePath, current_time, database_session, initialize_database)

try:
    from . import booking as booking_module
except ImportError:
    booking_module = None


class SqliteAppointmentService:

    def __init__(self, path: Optional[DatabasePath] = None,
                 clock: Optional[Clock] = None):
        self.clock = clock
        # Creates and seeds the database; existing bookings are preserved.
        self.path = initialize_database(path, clock=clock)

    @property
    def now(self) -> datetime:
        """The dialogue engine reads this to resolve "today" and "Friday"."""
        return current_time(self.clock)

    # Reference data

    def list_doctors(self) -> list[Doctor]:
        try:
            with database_session(self.path) as connection:
                rows = connection.execute(
                    "SELECT doctor_id, display_name FROM doctors ORDER BY doctor_id"
                ).fetchall()
        except (sqlite3.Error, OSError):
            return []
        return [Doctor(row["doctor_id"], row["display_name"]) for row in rows]

    def find_doctor(self, name: str) -> Optional[Doctor]:
        """Match 'Rao', 'Dr Rao', 'dr. rao' or 'D001'."""
        if not name:
            return None
        key = name.lower().replace("dr.", "").replace("dr ", "").strip()
        for doctor in self.list_doctors():
            surname = doctor.name.lower().replace("dr.", "").strip()
            if key in (surname, doctor.doctor_id.lower()):
                return doctor
        return None

    # Availability and booking (delegated to Member 2's module)

    def find_slots(self, doctor_id: str, on_date: date,
                   time_preference: Optional[str] = None) -> ServiceResult:
        if booking_module is None:
            return self._not_ready()
        return booking_module.find_slots(
            self.path, doctor_id, on_date, time_preference, clock=self.clock)

    def create_booking(self, patient_id: str, slot_id: str) -> ServiceResult:
        if booking_module is None:
            return self._not_ready()
        return booking_module.create_booking(
            self.path, patient_id, slot_id, clock=self.clock)

    # Retrieval and changes

    def get_booking(self, patient_id: str, booking_id: str) -> ServiceResult:
        return appointment_management.get_booking(
            self.path, patient_id, booking_id)

    def next_appointment(self, patient_id: str) -> ServiceResult:
        return appointment_management.next_appointment(
            self.path, patient_id, clock=self.clock)

    def upcoming_appointments(self, patient_id: str,
                              limit: int = MAX_UPCOMING) -> ServiceResult:
        return appointment_management.upcoming_appointments(
            self.path, patient_id, limit, clock=self.clock)

    def reschedule(self, patient_id: str, booking_id: str,
                   new_slot_id: str) -> ServiceResult:
        return appointment_management.reschedule(
            self.path, patient_id, booking_id, new_slot_id, clock=self.clock)

    def cancel(self, patient_id: str, booking_id: str) -> ServiceResult:
        return appointment_management.cancel(
            self.path, patient_id, booking_id, clock=self.clock)

    @staticmethod
    def _not_ready() -> ServiceResult:
        return ServiceResult(Outcome.SERVICE_FAILURE,
                             message="Slot search and booking are not available yet.")
