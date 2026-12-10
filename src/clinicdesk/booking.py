"""Slot search and booking creation on SQLite (Member 2)."""

from __future__ import annotations

import sqlite3
from datetime import date, datetime
from typing import Optional

from .contracts import Booking, Clock, Outcome, ServiceResult, Slot, matches_time_preference
from .database import DatabasePath, current_time, database_session


def _service_failure() -> ServiceResult:
    return ServiceResult(
        Outcome.SERVICE_FAILURE, message="The appointment service is unavailable."
    )


def find_slots(
    path: DatabasePath,
    doctor_id: str,
    on_date: date,
    time_preference: Optional[str] = None,
    clock: Optional[Clock] = None,
) -> ServiceResult:
    """List future, unbooked slots for a doctor on the requested date."""
    day = on_date.isoformat()
    try:
        with database_session(path) as connection:
            rows = connection.execute(
                """SELECT s.slot_id, s.doctor_id, s.start_at, d.display_name
                   FROM slots AS s
                   JOIN doctors AS d ON d.doctor_id = s.doctor_id
                   WHERE s.doctor_id = ? AND s.start_at BETWEEN ? AND ?
                     AND s.start_at > ?
                     AND NOT EXISTS (
                         SELECT 1 FROM appointments AS a
                         WHERE a.slot_id = s.slot_id AND a.status = 'confirmed'
                     )
                   ORDER BY s.start_at, s.slot_id""",
                (
                    doctor_id, f"{day}T00:00", f"{day}T23:59",
                    current_time(clock).isoformat(timespec="minutes"),
                ),
            ).fetchall()
        slots = [
            Slot(row["slot_id"], row["doctor_id"], row["display_name"],
                 datetime.fromisoformat(row["start_at"]))
            for row in rows
        ]
    except (sqlite3.Error, OSError, ValueError):
        return _service_failure()
    try:
        available = [
            slot for slot in slots if matches_time_preference(slot.start, time_preference)
        ]
    except ValueError:
        return ServiceResult(Outcome.NOT_FOUND, message="That time is not valid.")
    return ServiceResult(Outcome.SUCCESS, slots=available)


def create_booking(
    path: DatabasePath,
    patient_id: str,
    slot_id: str,
    clock: Optional[Clock] = None,
) -> ServiceResult:
    """Reserve a future slot and return the committed booking."""
    try:
        with database_session(path) as connection:
            # Serialize the availability check, ID allocation, and insert.
            connection.execute("BEGIN IMMEDIATE")
            now = current_time(clock)
            slot = connection.execute(
                """SELECT s.doctor_id, d.display_name, s.start_at
                   FROM slots AS s
                   JOIN doctors AS d ON d.doctor_id = s.doctor_id
                   WHERE s.slot_id = ? AND s.start_at > ?""",
                (slot_id, now.isoformat(timespec="minutes")),
            ).fetchone()
            if slot is None:
                return ServiceResult(Outcome.NOT_FOUND, message="That slot is not available.")
            if connection.execute(
                "SELECT 1 FROM patients WHERE patient_id = ?", (patient_id,)
            ).fetchone() is None:
                return ServiceResult(Outcome.NOT_FOUND, message="Patient not found.")
            if connection.execute(
                "SELECT 1 FROM appointments WHERE slot_id = ? AND status = 'confirmed'",
                (slot_id,),
            ).fetchone():
                return ServiceResult(Outcome.SLOT_TAKEN, message="That slot was just taken.")

            number = connection.execute(
                """SELECT COALESCE(MAX(CAST(SUBSTR(booking_id, 2) AS INTEGER)), 0) + 1
                   FROM appointments
                   WHERE booking_id GLOB 'A[0-9]*'
                     AND SUBSTR(booking_id, 2) NOT GLOB '*[^0-9]*'"""
            ).fetchone()[0]
            booking_id = f"A{number:03d}"
            start = datetime.fromisoformat(slot["start_at"])
            timestamp = now.isoformat(timespec="seconds")
            connection.execute(
                """INSERT INTO appointments
                       (booking_id, patient_id, slot_id, status, created_at, updated_at)
                   VALUES (?, ?, ?, 'confirmed', ?, ?)""",
                (booking_id, patient_id, slot_id, timestamp, timestamp),
            )
            booking = Booking(
                booking_id, patient_id, slot_id, slot["doctor_id"], slot["display_name"], start
            )
    except (sqlite3.Error, OSError, ValueError):
        return _service_failure()

    return ServiceResult(Outcome.SUCCESS, booking=booking)
