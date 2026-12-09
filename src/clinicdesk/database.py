"""SQLite connection, schema initialization, and fictional demo data."""

import sqlite3
from contextlib import closing, contextmanager
from datetime import datetime, time, timedelta
from pathlib import Path
from typing import Callable, Iterator, Optional, Union

from .config import database_path

Clock = Callable[[], datetime]
DatabasePath = Union[str, Path]

DEMO_DOCTORS = (("D001", "Dr. Rao"), ("D002", "Dr. Shah"), ("D003", "Dr. Mehta"))
DEMO_PATIENTS = (("P100", "Demo Patient 100"), ("P200", "Demo Patient 200"))
DEMO_TIMES = (time(9), time(11), time(14), time(16))


def connect(path: Optional[DatabasePath] = None) -> sqlite3.Connection:
    db_path = Path(path) if path is not None else database_path()
    db_path = db_path.expanduser().resolve()
    db_path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(db_path, timeout=10, isolation_level=None)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA busy_timeout = 10000")
    return connection


@contextmanager
def database_session(path: Optional[DatabasePath] = None) -> Iterator[sqlite3.Connection]:
    """Roll back failed transactions and close the connection after each operation."""
    with closing(connect(path)) as connection, connection:
        yield connection


def initialize_database(
    path: Optional[DatabasePath] = None,
    *,
    clock: Optional[Clock] = None,
    days: int = 7,
) -> Path:
    """Create the schema and idempotently seed fictional records and future slots."""
    if days < 1 or days > 31:
        raise ValueError("days must be between 1 and 31")
    now = current_time(clock)
    db_path = Path(path) if path is not None else database_path()
    db_path = db_path.expanduser().resolve()
    schema = Path(__file__).with_name("schema.sql").read_text(encoding="utf-8")
    slot_rows = []
    for offset in range(days):
        slot_date = now.date() + timedelta(days=offset)
        for doctor_id, _ in DEMO_DOCTORS:
            for slot_time in DEMO_TIMES:
                start_at = datetime.combine(slot_date, slot_time)
                if start_at > now:
                    slot_id = f"{doctor_id}-{start_at:%Y%m%d%H%M}"
                    slot_rows.append((slot_id, doctor_id, start_at.isoformat(timespec="minutes")))

    with database_session(db_path) as connection:
        # executescript commits an existing transaction, so begin inside the script.
        connection.executescript("BEGIN IMMEDIATE;\n" + schema)
        connection.executemany(
            "INSERT OR IGNORE INTO doctors(doctor_id, display_name) VALUES (?, ?)",
            DEMO_DOCTORS,
        )
        connection.executemany(
            "INSERT OR IGNORE INTO patients(patient_id, display_name) VALUES (?, ?)",
            DEMO_PATIENTS,
        )
        connection.executemany(
            "INSERT OR IGNORE INTO slots(slot_id, doctor_id, start_at) VALUES (?, ?, ?)",
            slot_rows,
        )
    return db_path


def current_time(clock: Optional[Clock] = None) -> datetime:
    now = (clock or datetime.now)()
    return now.astimezone().replace(tzinfo=None) if now.tzinfo is not None else now
