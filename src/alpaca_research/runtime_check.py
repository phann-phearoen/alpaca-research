"""Offline checks for a candidate runtime image."""

import sqlite3
from contextlib import closing
from datetime import date
from pathlib import Path

from alpaca_research.data.calendar import session_close

SMOKE_TEST_SESSION = date(2026, 1, 2)


def verify_runtime(database_path: Path) -> None:
    """Verify the existing database and bundled market calendar without writing or networking."""
    database_uri = f"{database_path.resolve().as_uri()}?mode=ro"
    with closing(sqlite3.connect(database_uri, uri=True)) as connection:
        connection.execute("SELECT COUNT(*) FROM runs").fetchone()

    if session_close(SMOKE_TEST_SESSION) is None:
        raise ValueError("NYSE calendar did not resolve a known session")
