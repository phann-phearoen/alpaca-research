import sqlite3
from pathlib import Path

import pytest

from alpaca_research.runtime_check import verify_runtime


def test_verify_runtime_reads_existing_database_without_changes(tmp_path: Path) -> None:
    database = tmp_path / "trading.sqlite3"
    with sqlite3.connect(database) as connection:
        connection.execute("CREATE TABLE runs (session_date TEXT)")

    before = database.read_bytes()
    verify_runtime(database)

    assert database.read_bytes() == before


def test_verify_runtime_fails_for_missing_database_without_creating_it(tmp_path: Path) -> None:
    database = tmp_path / "missing.sqlite3"

    with pytest.raises(sqlite3.OperationalError):
        verify_runtime(database)

    assert not database.exists()


def test_verify_runtime_requires_run_table(tmp_path: Path) -> None:
    database = tmp_path / "uninitialized.sqlite3"
    sqlite3.connect(database).close()

    with pytest.raises(sqlite3.OperationalError, match="no such table: runs"):
        verify_runtime(database)
