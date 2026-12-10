"""Module 2 checks for availability and booking against SQLite."""

import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, time, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier

from clinicdesk.booking import create_booking, find_slots
from clinicdesk.contracts import CANCELLED, CONFIRMED, Outcome
from clinicdesk.service import SqliteAppointmentService


class BookingTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "appointments.sqlite3"
        self.now = datetime(2030, 1, 7, 8)
        self.service = SqliteAppointmentService(self.path, clock=self.clock)

    def clock(self):
        return self.now

    def first_slot(self):
        result = self.service.find_slots("D001", self.now.date(), "morning")
        self.assertEqual(result.outcome, Outcome.SUCCESS)
        return result.slots[0]

    def test_slots_filter_by_doctor_date_and_time(self):
        tomorrow = self.now.date() + timedelta(days=1)
        result = find_slots(self.path, "D002", tomorrow, "afternoon", self.clock)
        self.assertEqual(result.outcome, Outcome.SUCCESS)
        self.assertEqual(
            [(s.doctor_id, s.doctor_name, s.start) for s in result.slots],
            [
                ("D002", "Dr. Shah", datetime.combine(tomorrow, time(14))),
                ("D002", "Dr. Shah", datetime.combine(tomorrow, time(16))),
            ],
        )
        exact = find_slots(self.path, "D002", tomorrow, "4 PM", self.clock)
        self.assertEqual(exact.slots, result.slots[1:])

    def test_slots_at_or_before_the_clock_are_unavailable(self):
        first = self.first_slot()
        self.now = first.start.replace(hour=11)
        result = self.service.find_slots(first.doctor_id, self.now.date())
        self.assertEqual([s.start.time() for s in result.slots], [time(14), time(16)])
        self.assertEqual(
            create_booking(self.path, "P100", first.slot_id, self.clock).outcome,
            Outcome.NOT_FOUND,
        )

    def test_success_returns_the_booking_saved_to_disk(self):
        slot = self.first_slot()
        result = create_booking(self.path, "P100", slot.slot_id, self.clock)
        self.assertEqual(result.outcome, Outcome.SUCCESS)
        booking = result.booking
        self.assertEqual(booking.booking_id, "A001")
        self.assertEqual(booking.status, CONFIRMED)
        self.assertEqual(booking.start, slot.start)
        reopened = SqliteAppointmentService(self.path, clock=self.clock)
        self.assertEqual(reopened.get_booking("P100", booking.booking_id).booking, booking)
        self.assertEqual(reopened.get_booking("P200", booking.booking_id).outcome, Outcome.NOT_FOUND)
        self.assertNotIn(slot, reopened.find_slots(slot.doctor_id, slot.start.date()).slots)

    def test_cancel_reopens_slot_without_reusing_booking_id(self):
        slot = self.first_slot()
        first = self.service.create_booking("P100", slot.slot_id).booking
        taken = self.service.create_booking("P200", slot.slot_id)
        self.assertEqual(taken.outcome, Outcome.SLOT_TAKEN)
        self.assertEqual(self.service.cancel("P100", first.booking_id).outcome, Outcome.SUCCESS)
        self.assertIn(slot, self.service.find_slots(slot.doctor_id, slot.start.date()).slots)

        second = self.service.create_booking("P200", slot.slot_id).booking
        self.assertEqual(second.booking_id, "A002")
        self.assertEqual(
            self.service.get_booking("P100", first.booking_id).booking.status, CANCELLED
        )

    def test_concurrent_attempts_cannot_both_book_the_same_slot(self):
        slot = self.first_slot()
        start = Barrier(2, timeout=5)

        def attempt(patient_id):
            start.wait()
            return self.service.create_booking(patient_id, slot.slot_id)

        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(attempt, ("P100", "P200")))

        self.assertCountEqual(
            [result.outcome for result in results], [Outcome.SUCCESS, Outcome.SLOT_TAKEN]
        )
        winner = next(result.booking for result in results if result.ok)
        self.assertEqual(self.service.get_booking(winner.patient_id, winner.booking_id).booking,
                         winner)

    def test_missing_records_and_database_errors_return_outcomes(self):
        slot = self.first_slot()
        self.assertEqual(self.service.create_booking("P999", slot.slot_id).outcome, Outcome.NOT_FOUND)
        self.assertEqual(self.service.create_booking("P100", "missing").outcome, Outcome.NOT_FOUND)
        self.assertIn(slot, self.service.find_slots(slot.doctor_id, slot.start.date()).slots)

        unavailable = self.path.parent
        self.assertEqual(
            find_slots(unavailable, slot.doctor_id, slot.start.date(), clock=self.clock).outcome,
            Outcome.SERVICE_FAILURE,
        )
        self.assertEqual(
            create_booking(unavailable, "P100", slot.slot_id, self.clock).outcome,
            Outcome.SERVICE_FAILURE,
        )
