"""Append stdin to a log with a 5 MiB rollover threshold and three backups."""

import argparse
import fcntl
import logging
import os
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path


MAX_BYTES = 5 * 1024 * 1024
BACKUP_COUNT = 3


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("log_file", type=Path)
    log_file = parser.parse_args().log_file

    # New logs and the accompanying lock are private to the deploy account.
    os.umask(0o077)
    log_file.parent.mkdir(parents=True, exist_ok=True)
    with log_file.with_name(f"{log_file.name}.lock").open("a") as lock:
        # Let the previous reader drain its pipe before a restart can rotate
        # the same file. Keep the lock file so all readers lock the same inode.
        fcntl.flock(lock, fcntl.LOCK_EX)
        handler = RotatingFileHandler(
            log_file, maxBytes=MAX_BYTES, backupCount=BACKUP_COUNT, encoding="utf-8"
        )
        handler.terminator = ""  # Input already has its original line ending.
        logger = logging.Logger("clinicdesk.rotating_log", level=logging.INFO)
        logger.addHandler(handler)
        try:
            for line in sys.stdin.buffer:
                logger.info(line.decode("utf-8", errors="backslashreplace"))
        finally:
            handler.close()


if __name__ == "__main__":
    main()
