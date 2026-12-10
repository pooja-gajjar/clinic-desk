"""Module 2 checks for setting up and reopening the SQLite database."""

import os
import sqlite3
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from clinicdesk.database import database_session, initialize_database


class DatabaseSetupTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name).resolve() / "data" / "clinicdesk.sqlite3"
        self.now = datetime(2030, 1, 7, 8)

    def initialize(self):
        return initialize_database(self.path, clock=lambda: self.now)

    def insert_booking(self, connection, booking_id, patient_id, *, status="confirmed"):
        stamp = self.now.isoformat(timespec="seconds")
        connection.execute(
            """INSERT INTO appointments
               (booking_id, patient_id, slot_id, status, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (booking_id, patient_id, "D001-203001070900", status, stamp, stamp),
        )

    def test_configured_db_path_creates_missing_parent_directory(self):
        with patch.dict(os.environ, {"CLINICDESK_DB_PATH": str(self.path)}):
            self.assertEqual(initialize_database(clock=lambda: self.now), self.path)
            self.assertTrue(self.path.is_file())
            with database_session() as connection:
                self.assertEqual(connection.execute("SELECT COUNT(*) FROM patients").fetchone()[0], 2)

    def test_seed_creates_expected_demo_records_and_seven_day_schedule(self):
        self.initialize()
        with database_session(self.path) as connection:
            doctors = connection.execute(
                "SELECT doctor_id, display_name FROM doctors ORDER BY doctor_id"
            ).fetchall()
            patients = connection.execute("SELECT patient_id FROM patients ORDER BY patient_id")
            self.assertEqual(
                [tuple(doctor) for doctor in doctors],
                [("D001", "Dr. Rao"), ("D002", "Dr. Shah"), ("D003", "Dr. Mehta")],
            )
            self.assertEqual([row[0] for row in patients], ["P100", "P200"])
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM slots").fetchone()[0], 84)
            dates = connection.execute("SELECT DISTINCT substr(start_at, 1, 10) FROM slots ORDER BY 1")
            self.assertEqual(
                [row[0] for row in dates],
                [(self.now.date() + timedelta(days=day)).isoformat() for day in range(7)],
            )

    def test_seed_skips_slots_at_or_before_the_current_time(self):
        self.now = self.now.replace(hour=11)
        self.initialize()
        with database_session(self.path) as connection:
            earliest = connection.execute("SELECT MIN(start_at) FROM slots").fetchone()[0]
            self.assertEqual(earliest, "2030-01-07T14:00")

    def test_initializing_again_preserves_booking_and_does_not_duplicate_slots(self):
        self.initialize()
        with database_session(self.path) as connection:
            self.insert_booking(connection, "A001", "P100")

        self.initialize()
        with database_session(self.path) as connection:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM slots").fetchone()[0], 84)
            record = connection.execute(
                "SELECT booking_id, patient_id, slot_id, status FROM appointments"
            ).fetchone()
            self.assertEqual(tuple(record), ("A001", "P100", "D001-203001070900", "confirmed"))

    def test_schema_enforces_foreign_keys_and_confirmed_slot_uniqueness(self):
        self.initialize()
        with database_session(self.path) as connection:
            with self.assertRaisesRegex(sqlite3.IntegrityError, "FOREIGN KEY"):
                self.insert_booking(connection, "A000", "UNKNOWN")
            self.insert_booking(connection, "A001", "P100")
            with self.assertRaisesRegex(sqlite3.IntegrityError, "UNIQUE"):
                self.insert_booking(connection, "A002", "P200")

            connection.execute("UPDATE appointments SET status = 'cancelled' WHERE booking_id = 'A001'")
            self.insert_booking(connection, "A002", "P200")
            records = connection.execute("SELECT booking_id, status FROM appointments ORDER BY booking_id")
            self.assertEqual([tuple(record) for record in records], [("A001", "cancelled"), ("A002", "confirmed")])
