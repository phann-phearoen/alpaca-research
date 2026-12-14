import os
import sqlite3
import stat
from datetime import UTC, datetime
from pathlib import Path

import pytest

from alpaca_research.backup import backup_database
from alpaca_research.persistence import Store

NOW = datetime(2026, 12, 14, 23, 15, tzinfo=UTC)


def make_database(path: Path) -> None:
    with Store(path) as store:
        store.log_decision("first decision", NOW)
        store.log_decision("second decision", NOW)


def decision_messages(path: Path) -> list[str]:
    with sqlite3.connect(path) as connection:
        rows = connection.execute("SELECT message FROM decision_logs ORDER BY id").fetchall()
    return [row[0] for row in rows]


def test_backup_copies_data_and_links_latest(tmp_path: Path) -> None:
    source = tmp_path / "var" / "trading.sqlite3"
    make_database(source)
    dest = tmp_path / "backups"

    path = backup_database(source, dest, now=NOW, keep=14)

    assert path == dest / "trading-20261214T231500Z.sqlite3"
    assert decision_messages(path) == ["first decision", "second decision"]
    assert os.path.samefile(dest / "latest.sqlite3", path)
    assert sorted(p.name for p in dest.iterdir()) == [
        "latest.sqlite3",
        "trading-20261214T231500Z.sqlite3",
    ]


def test_backup_reads_a_read_only_source(tmp_path: Path) -> None:
    source_dir = tmp_path / "var"
    source = source_dir / "trading.sqlite3"
    make_database(source)
    source.chmod(stat.S_IRUSR)
    source_dir.chmod(stat.S_IRUSR | stat.S_IXUSR)
    try:
        path = backup_database(source, tmp_path / "backups", now=NOW, keep=1)
    finally:
        source_dir.chmod(stat.S_IRWXU)
    assert decision_messages(path) == ["first decision", "second decision"]


def test_missing_source_fails_without_creating_files(tmp_path: Path) -> None:
    source = tmp_path / "var" / "trading.sqlite3"
    source.parent.mkdir()
    dest = tmp_path / "backups"

    with pytest.raises(sqlite3.OperationalError):
        backup_database(source, dest, now=NOW, keep=14)

    assert not source.exists()
    assert list(dest.iterdir()) == []


def test_rotation_keeps_newest_copies_and_ignores_other_files(tmp_path: Path) -> None:
    source = tmp_path / "trading.sqlite3"
    make_database(source)
    dest = tmp_path / "backups"
    dest.mkdir()
    (dest / "notes.txt").write_text("keep me", encoding="utf-8")

    for day in (12, 13, 14):
        newest = backup_database(source, dest, now=NOW.replace(day=day), keep=2)

    assert sorted(p.name for p in dest.iterdir()) == [
        "latest.sqlite3",
        "notes.txt",
        "trading-20261213T231500Z.sqlite3",
        "trading-20261214T231500Z.sqlite3",
    ]
    assert newest == dest / "trading-20261214T231500Z.sqlite3"
    assert os.path.samefile(dest / "latest.sqlite3", newest)


def test_keep_must_be_positive(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="keep must be at least 1"):
        backup_database(tmp_path / "trading.sqlite3", tmp_path / "backups", now=NOW, keep=0)
