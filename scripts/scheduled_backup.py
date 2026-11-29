"""One-shot private SQLite snapshot job for an explicitly scheduled operator timer.

Never stops the service, rotates archives, deletes media, or uploads data.
The full quiesced recovery bundle and encrypted offsite copies remain separate.
"""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import sqlite3
import sys
from pathlib import Path

import sqlite_backup
from storage_headroom import check_directory


def run_job(db: Path, destination: Path, reserve: int, min_inodes: int) -> dict:
    if reserve <= 0 or min_inodes <= 0:
        raise ValueError("invalid thresholds")
    if not db.is_file() or db.is_symlink():
        raise ValueError("invalid database")
    directory = sqlite_backup._private_dir(destination)
    if directory.resolve().is_relative_to(db.parent.resolve()):
        raise ValueError("backup destination must be separate from runtime")
    fd = os.open(directory / ".scheduled-backup.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "r+") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        # Conservative point-in-time floor, not a reservation. Include uncheckpointed WAL.
        required = db.stat().st_size
        wal = db.with_name(db.name + "-wal")
        if wal.exists():
            if wal.is_symlink() or not wal.is_file():
                raise ValueError("invalid WAL")
            required += wal.stat().st_size
        if not check_directory(directory, reserve + 2 * required, min_inodes)["ok"]:
            return {"status": "low_space"}
        snapshot = sqlite_backup.backup(db, directory, keep=0)
        metadata = sqlite_backup.verify(snapshot)
        return {
            "status": "verified",
            "created_at_utc": metadata["created_at_utc"],
            "size_bytes": metadata["size_bytes"],
        }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=Path("/app/runtime/db.sqlite3"))
    parser.add_argument("--dest", type=Path, default=Path("/app/backups/scheduled"))
    parser.add_argument("--reserve-bytes", type=int, default=2 * 1024**3)
    parser.add_argument("--min-inodes", type=int, default=10000)
    args = parser.parse_args(argv)
    try:
        result = run_job(args.db, args.dest, args.reserve_bytes, args.min_inodes)
    except BlockingIOError:
        print("BACKUP_BUSY", file=sys.stderr)
        return 2
    except (OSError, sqlite3.Error, ValueError, sqlite_backup.BackupError):
        print("BACKUP_JOB_ERROR", file=sys.stderr)
        return 2
    print(json.dumps(result))
    return 0 if result["status"] == "verified" else 1


if __name__ == "__main__":
    raise SystemExit(main())
