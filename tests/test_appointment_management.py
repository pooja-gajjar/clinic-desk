"""Appointment retrieval and change checks (Member 3).

Run from the project root:
    python3 -m unittest discover -s tests -v

Each test uses its own temporary database and a fixed clock
(Wed 9 Dec 2026, 08:00). Bookings are inserted directly, so these checks
do not depend on booking.py.
"""
import sys
import unittest
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from clinicdesk.contracts import CANCELLED, CONFIRMED, Outcome  # noqa: E402
from clinicdesk.database import database_session  # noqa: E402
from clinicdesk.dialogue import handle_message  # noqa: E402
from clinicdesk.service import SqliteAppointmentService  # noqa: E402

NOW = datetime(2026, 12, 9, 8, 0)
THU_9 = "D001-202612100900"
THU_11 = "D001-202612101100"
FRI_9 = "D001-202612110900"


class AppointmentTestCase(unittest.TestCase):

    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "clinic.sqlite3"
        self.now = NOW
        self.service = self.new_service()

    def new_service(self):
        return SqliteAppointmentService(self.path, clock=lambda: self.now)

    def book(self, booking_id, patient_id, slot_id):
        with database_session(self.path) as connection:
            connection.execute(
                "INSERT INTO appointments VALUES (?, ?, ?, 'confirmed', ?, ?)",
                (booking_id, patient_id, slot_id, "2026-12-09T08:00",
                 "2026-12-09T08:00"),
            )


class TestLookup(AppointmentTestCase):

    def test_get_by_id(self):
        self.book("A001", "P100", THU_9)
        booking = self.service.get_booking("P100", "a001").booking
        self.assertEqual(
            (booking.booking_id, booking.doctor_name, booking.start,
             booking.status),
            ("A001", "Dr. Rao", datetime(2026, 12, 10, 9), CONFIRMED))

    def test_unknown_id(self):
        result = self.service.get_booking("P100", "A999")
        self.assertEqual(result.outcome, Outcome.NOT_FOUND)

    def test_other_patient_cannot_see_booking(self):
        self.book("A001", "P100", THU_9)
        self.assertEqual(self.service.get_booking("P200", "A001").outcome,
                         Outcome.NOT_FOUND)
        self.assertEqual(self.service.next_appointment("P200").outcome,
                         Outcome.NOT_FOUND)

    def test_upcoming_is_sorted_and_limited_to_five(self):
        slots = [FRI_9, THU_11, THU_9, "D002-202612120900",
                 "D002-202612130900", "D002-202612140900"]
        for number, slot_id in enumerate(slots, start=1):
            self.book(f"A{number:03d}", "P100", slot_id)
        bookings = self.service.upcoming_appointments("P100", limit=20).bookings
        self.assertEqual([b.booking_id for b in bookings],
                         ["A003", "A002", "A001", "A004", "A005"])
        self.assertEqual(
            self.service.next_appointment("P100").booking.booking_id, "A003")

    def test_past_and_cancelled_are_not_upcoming(self):
        self.book("A001", "P100", THU_9)
        self.book("A002", "P100", FRI_9)
        self.service.cancel("P100", "A002")
        self.now = datetime(2026, 12, 10, 9, 0)
        self.assertEqual(self.service.upcoming_appointments("P100").outcome,
                         Outcome.NOT_FOUND)

    def test_booking_survives_restart(self):
        self.book("A001", "P100", THU_9)
        restarted = self.new_service()
        self.assertEqual(
            restarted.next_appointment("P100").booking.booking_id, "A001")


class TestReschedule(AppointmentTestCase):

    def setUp(self):
        super().setUp()
        self.book("A001", "P100", THU_9)

    def slot_of(self, booking_id):
        return self.service.get_booking("P100", booking_id).booking.slot_id

    def test_keeps_id_and_frees_old_slot(self):
        result = self.service.reschedule("P100", "A001", FRI_9)
        self.assertTrue(result.ok)
        self.assertEqual((result.booking.booking_id, result.booking.slot_id),
                         ("A001", FRI_9))
        self.book("A002", "P200", THU_9)   # raises if the slot is still held

    def test_conflict_keeps_original(self):
        self.book("A002", "P200", FRI_9)
        result = self.service.reschedule("P100", "A001", FRI_9)
        self.assertEqual(result.outcome, Outcome.SLOT_TAKEN)
        self.assertEqual(self.slot_of("A001"), THU_9)

    def test_unknown_slot_keeps_original(self):
        result = self.service.reschedule("P100", "A001", "NOPE")
        self.assertEqual(result.outcome, Outcome.NOT_FOUND)
        self.assertEqual(self.slot_of("A001"), THU_9)

    def test_other_patient_cannot_reschedule(self):
        result = self.service.reschedule("P200", "A001", FRI_9)
        self.assertEqual(result.outcome, Outcome.NOT_FOUND)
        self.assertEqual(self.slot_of("A001"), THU_9)


class TestCancel(AppointmentTestCase):

    def setUp(self):
        super().setUp()
        self.book("A001", "P100", THU_9)

    def test_keeps_record_and_frees_slot(self):
        result = self.service.cancel("P100", "A001")
        self.assertEqual(result.booking.status, CANCELLED)
        self.assertEqual(
            self.service.get_booking("P100", "A001").booking.status, CANCELLED)
        self.book("A002", "P200", THU_9)

    def test_cancel_twice(self):
        self.service.cancel("P100", "A001")
        self.assertEqual(self.service.cancel("P100", "A001").outcome,
                         Outcome.NOT_FOUND)

    def test_other_patient_cannot_cancel(self):
        self.assertEqual(self.service.cancel("P200", "A001").outcome,
                         Outcome.NOT_FOUND)
        self.assertEqual(
            self.service.get_booking("P100", "A001").booking.status, CONFIRMED)


class TestServiceFailure(AppointmentTestCase):

    def test_unreadable_database_is_reported(self):
        self.path.write_bytes(b"not a database" * 100)
        for result in (self.service.get_booking("P100", "A001"),
                       self.service.upcoming_appointments("P100"),
                       self.service.reschedule("P100", "A001", FRI_9),
                       self.service.cancel("P100", "A001")):
            self.assertEqual(result.outcome, Outcome.SERVICE_FAILURE)


class TestWithDialogue(AppointmentTestCase):
    """Returning patient: look up in a new chat, then cancel with confirmation."""

    def say(self, message, state=None):
        return handle_message(message, "P100", state, self.service,
                              use_llm=False)

    def test_lookup_then_cancel(self):
        self.book("A001", "P100", THU_9)
        shown = self.say("What's my next appointment?")
        self.assertIn("A001", shown["reply"])
        asked = self.say("Cancel booking A001", shown["state"])
        self.assertEqual(
            self.service.get_booking("P100", "A001").booking.status, CONFIRMED)
        done = self.say("yes", asked["state"])
        self.assertEqual(done["details"]["outcome"], "SUCCESS")
        self.assertEqual(
            self.service.get_booking("P100", "A001").booking.status, CANCELLED)


if __name__ == "__main__":
    unittest.main()
