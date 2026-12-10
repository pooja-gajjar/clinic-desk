"""Appointment lookup, rescheduling and cancellation on SQLite (Member 3).

Every function is scoped to one patient and returns a ServiceResult.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime
from typing import Optional

from .contracts import (
    CANCELLED, CONFIRMED, MAX_UPCOMING, Booking, Clock, Outcome, ServiceResult)
from .database import DatabasePath, current_time, database_session

_SELECT_BOOKING = """
    SELECT a.booking_id, a.patient_id, a.slot_id, a.status,
           s.doctor_id, s.start_at, d.display_name AS doctor_name
      FROM appointments a
      JOIN slots s ON s.slot_id = a.slot_id
      JOIN doctors d ON d.doctor_id = s.doctor_id
"""


def _to_booking(row: sqlite3.Row) -> Booking:
    return Booking(
        booking_id=row["booking_id"],
        patient_id=row["patient_id"],
        slot_id=row["slot_id"],
        doctor_id=row["doctor_id"],
        doctor_name=row["doctor_name"],
        start=datetime.fromisoformat(row["start_at"]),
        status=row["status"].upper(),
    )


def _now_text(clock: Optional[Clock]) -> str:
    """Current time in the same text format as slots.start_at."""
    return current_time(clock).isoformat(timespec="minutes")


def _own_booking(connection: sqlite3.Connection, patient_id: str,
                 booking_id: str) -> Optional[Booking]:
    """The booking only if it belongs to this patient."""
    row = connection.execute(
        _SELECT_BOOKING + " WHERE a.booking_id = ? AND a.patient_id = ?",
        (booking_id.strip().upper(), patient_id),
    ).fetchone()
    return _to_booking(row) if row else None


def _is_active(booking: Optional[Booking], now: str) -> bool:
    """Only confirmed, future bookings can be changed."""
    return (booking is not None and booking.status == CONFIRMED
            and booking.start.isoformat(timespec="minutes") > now)


def _not_found(message: str) -> ServiceResult:
    return ServiceResult(Outcome.NOT_FOUND, message=message)


def _failure() -> ServiceResult:
    return ServiceResult(Outcome.SERVICE_FAILURE,
                         message="The appointment service is unavailable.")


def get_booking(path: DatabasePath, patient_id: str,
                booking_id: str) -> ServiceResult:
    """Look up one booking, confirmed or cancelled, by its ID."""
    try:
        with database_session(path) as connection:
            booking = _own_booking(connection, patient_id, booking_id)
    except (sqlite3.Error, OSError):
        return _failure()
    if booking is None:
        return _not_found(f"No booking {booking_id} found.")
    return ServiceResult(Outcome.SUCCESS, booking=booking)


def upcoming_appointments(path: DatabasePath, patient_id: str,
                          limit: int = MAX_UPCOMING,
                          clock: Optional[Clock] = None) -> ServiceResult:
    """Future confirmed bookings, earliest first, at most MAX_UPCOMING."""
    limit = max(1, min(limit, MAX_UPCOMING))
    try:
        with database_session(path) as connection:
            rows = connection.execute(
                _SELECT_BOOKING +
                """ WHERE a.patient_id = ? AND a.status = 'confirmed'
                      AND s.start_at > ?
                    ORDER BY s.start_at, a.booking_id
                    LIMIT ?""",
                (patient_id, _now_text(clock), limit),
            ).fetchall()
    except (sqlite3.Error, OSError):
        return _failure()
    if not rows:
        return _not_found("No upcoming appointments.")
    return ServiceResult(Outcome.SUCCESS,
                         bookings=[_to_booking(row) for row in rows])


def next_appointment(path: DatabasePath, patient_id: str,
                     clock: Optional[Clock] = None) -> ServiceResult:
    result = upcoming_appointments(path, patient_id, limit=1, clock=clock)
    if result.ok:
        result.booking = result.bookings[0]
    return result


def reschedule(path: DatabasePath, patient_id: str, booking_id: str,
               new_slot_id: str, clock: Optional[Clock] = None) -> ServiceResult:
    """Move a booking to another slot, keeping its ID.

    The checks and the update run in one transaction, so any failure leaves
    the original slot booked.
    """
    try:
        with database_session(path) as connection:
            # Take the write lock first so nothing changes between check and update.
            connection.execute("BEGIN IMMEDIATE")
            now = _now_text(clock)
            booking = _own_booking(connection, patient_id, booking_id)
            if not _is_active(booking, now):
                return _not_found(f"No active booking {booking_id}.")
            slot = connection.execute(
                "SELECT start_at FROM slots WHERE slot_id = ?", (new_slot_id,)
            ).fetchone()
            if slot is None or slot["start_at"] <= now:
                return _not_found("That slot is not available.")
            try:
                connection.execute(
                    """UPDATE appointments SET slot_id = ?, updated_at = ?
                        WHERE booking_id = ?""",
                    (new_slot_id, now, booking.booking_id),
                )
            except sqlite3.IntegrityError:
                # one_confirmed_appointment_per_slot rejected the update.
                return ServiceResult(Outcome.SLOT_TAKEN, booking=booking,
                                     message="That slot was just taken.")
            updated = _own_booking(connection, patient_id, booking.booking_id)
    except (sqlite3.Error, OSError):
        return _failure()
    # Reached only after the session has committed.
    return ServiceResult(Outcome.SUCCESS, booking=updated)


def cancel(path: DatabasePath, patient_id: str, booking_id: str,
           clock: Optional[Clock] = None) -> ServiceResult:
    """Mark a booking cancelled. The record stays and the slot becomes free."""
    try:
        with database_session(path) as connection:
            connection.execute("BEGIN IMMEDIATE")
            now = _now_text(clock)
            booking = _own_booking(connection, patient_id, booking_id)
            if not _is_active(booking, now):
                return _not_found(f"No active booking {booking_id}.")
            connection.execute(
                """UPDATE appointments SET status = ?, updated_at = ?
                    WHERE booking_id = ?""",
                (CANCELLED.lower(), now, booking.booking_id),
            )
            cancelled = _own_booking(connection, patient_id, booking.booking_id)
    except (sqlite3.Error, OSError):
        return _failure()
    return ServiceResult(Outcome.SUCCESS, booking=cancelled)
