from collections.abc import Iterator
from pathlib import Path

import pytest
import requests

from alpaca_research.persistence import Store


@pytest.fixture(autouse=True)
def isolated_environment(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.chdir(tmp_path)
    for name in (
        "TRADING_MODE",
        "ALLOW_LIVE_TRADING",
        "BROKER",
        "PAPER_API_KEY",
        "PAPER_SECRET_KEY",
        "LIVE_API_KEY",
        "LIVE_SECRET_KEY",
        "DATABASE_PATH",
        "DATA_PATH",
        "ETF_SYMBOLS",
        "LOG_LEVEL",
        "TRADED_SYMBOL",
        "CASH_BUFFER_PCT",
        "HISTORY_START",
        "TELEGRAM_BOT_TOKEN",
        "TELEGRAM_CHAT_ID",
    ):
        monkeypatch.delenv(name, raising=False)

    def no_http(*args: object, **kwargs: object) -> None:
        raise AssertionError("Tests must not make HTTP requests")

    monkeypatch.setattr(requests.sessions.Session, "request", no_http)


@pytest.fixture
def store(tmp_path: Path) -> Iterator[Store]:
    with Store(tmp_path / "trading.sqlite3") as database:
        yield database
