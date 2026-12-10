"""Runtime settings for ClinicDesk."""

import os
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[2]


def database_path() -> Path:
    """Return the configured SQLite location, defaulting to ignored local data."""
    configured = os.environ.get("CLINICDESK_DB_PATH", "").strip()
    path = Path(configured).expanduser() if configured else PROJECT_ROOT / "data" / "clinicdesk.sqlite3"
    if not path.is_absolute():
        path = PROJECT_ROOT / path
    return path.resolve()
