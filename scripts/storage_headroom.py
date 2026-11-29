"""Operator-only read-only disk headroom check for Crosspost runtime and backups."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path


def check_directory(path: Path, min_bytes: int, min_inodes: int) -> dict:
    if min_bytes <= 0 or min_inodes <= 0:
        raise ValueError("thresholds must be positive")
    if path.is_symlink() or not path.is_dir():
        raise ValueError("expected existing directory, not symlink")
    stats = os.statvfs(path)
    available = stats.f_bavail * stats.f_frsize
    inodes = stats.f_favail
    return {
        "available_bytes": available,
        "available_inodes": inodes,
        "min_bytes": min_bytes,
        "min_inodes": min_inodes,
        "ok": available >= min_bytes and inodes >= min_inodes,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime", type=Path, default=Path("/app/runtime"))
    parser.add_argument("--backups", type=Path, default=Path("/app/backups"))
    parser.add_argument("--min-runtime-bytes", type=int, default=2 * 1024**3)
    parser.add_argument("--min-backup-bytes", type=int, default=2 * 1024**3)
    parser.add_argument("--min-inodes", type=int, default=10000)
    args = parser.parse_args(argv)
    try:
        runtime = check_directory(args.runtime, args.min_runtime_bytes, args.min_inodes)
        backups = check_directory(args.backups, args.min_backup_bytes, args.min_inodes)
    except (OSError, ValueError):
        print("STORAGE_CHECK_ERROR", file=sys.stderr)
        return 2
    ok = runtime["ok"] and backups["ok"]
    print(json.dumps({"status": "ok" if ok else "low", "runtime": runtime, "backups": backups}))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
