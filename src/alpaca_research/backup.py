"""Consistent local SQLite backups, rotated in a single directory."""

import os
import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path

from alpaca_research.models import utc_timestamp

BACKUP_GLOB = "trading-*.sqlite3"
LATEST_NAME = "latest.sqlite3"


class BackupIntegrityError(RuntimeError):
    pass


def backup_database(source: Path, dest_dir: Path, *, now: datetime, keep: int) -> Path:
    """Copy `source` into `dest_dir`, verify the copy, and keep the newest `keep` copies.

    The source is opened read-only, so a wrong path fails instead of creating an
    empty database. `latest.sqlite3` is a hard link to the newest verified copy.
    """
    if keep < 1:
        raise ValueError("keep must be at least 1")
    dest_dir.mkdir(parents=True, exist_ok=True)
    target = dest_dir / f"trading-{utc_timestamp(now):%Y%m%dT%H%M%SZ}.sqlite3"
    partial = dest_dir / f".{target.name}.partial"
    try:
        source_uri = f"{source.resolve().as_uri()}?mode=ro"
        with (
            closing(sqlite3.connect(source_uri, uri=True)) as src,
            closing(sqlite3.connect(partial)) as dst,
        ):
            src.backup(dst)
            if dst.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                raise BackupIntegrityError("Backup copy failed the integrity check")
        partial.replace(target)
    finally:
        partial.unlink(missing_ok=True)

    latest_partial = dest_dir / f".{LATEST_NAME}.partial"
    latest_partial.unlink(missing_ok=True)
    os.link(target, latest_partial)
    latest_partial.replace(dest_dir / LATEST_NAME)

    for old in sorted(dest_dir.glob(BACKUP_GLOB))[:-keep]:
        old.unlink()
    return target
