from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pandas as pd
import pytest

from alpaca_research.data.bars import Adjustment, BarStore, DailyBar
from alpaca_research.data.calendar import trading_days


def bar(price: str = "100", **changes: object) -> DailyBar:
    return DailyBar.model_validate(
        {
            "symbol": "SPY",
            "timestamp": datetime(2026, 7, 2, 7, tzinfo=timezone(timedelta(hours=7))),
            "open": price,
            "high": price,
            "low": price,
            "close": price,
            "volume": "1234.5",
            **changes,
        }
    )


def test_real_parquet_separates_raw_and_adjusted_and_preserves_utc(tmp_path: Path) -> None:
    store = BarStore(tmp_path, etf_symbols=("SPY",))
    raw = store.write("SPY", [bar("100.25")], adjustment=Adjustment.RAW)
    adjusted = store.write("SPY", [bar("50.125")], adjustment=Adjustment.SPLIT_DIVIDEND)
    assert raw == tmp_path / "raw" / "daily" / "SPY.parquet"
    assert adjusted == tmp_path / "split_dividend_adjusted" / "daily" / "SPY.parquet"
    assert store.read("SPY", adjustment=Adjustment.RAW) == [bar("100.25")]
    assert store.read("SPY", adjustment=Adjustment.SPLIT_DIVIDEND) == [bar("50.125")]
    assert store.read("SPY", adjustment=Adjustment.RAW)[0].volume == Decimal("1234.5")
    assert str(pd.read_parquet(raw)["timestamp"].dt.tz) == "UTC"
    assert bar().timestamp == datetime(2026, 7, 2, tzinfo=UTC)
    assert not raw.with_suffix(".parquet.tmp").exists()


def test_market_calendar_excludes_holiday_and_weekend() -> None:
    assert trading_days(date(2026, 7, 2), date(2026, 7, 6)) == [date(2026, 7, 2), date(2026, 7, 6)]
    with pytest.raises(ValueError, match="precedes"):
        trading_days(date(2026, 7, 6), date(2026, 7, 2))


@pytest.mark.parametrize(
    "bars",
    [
        [],
        [bar(), bar()],
        [bar(timestamp=datetime(2026, 7, 3, tzinfo=UTC))],
        [bar(symbol="QQQ")],
        [bar(timestamp=datetime(2026, 7, 6, tzinfo=UTC)), bar()],
    ],
)
def test_invalid_daily_collections_do_not_create_datasets(
    bars: list[DailyBar], tmp_path: Path
) -> None:
    store = BarStore(tmp_path, etf_symbols=("SPY",))
    with pytest.raises(ValueError):
        store.write("SPY", bars, adjustment=Adjustment.RAW)
    assert not (tmp_path / "raw").exists()


def test_invalid_prices_naive_time_unknown_symbol_and_missing_data(tmp_path: Path) -> None:
    for changes in (
        {"low": "101"},
        {"high": "99"},
        {"close": "0"},
        {"volume": "-1"},
        {"open": "NaN"},
        {"timestamp": datetime(2026, 7, 2)},
    ):
        with pytest.raises(ValueError):
            bar(**changes)
    store = BarStore(tmp_path, etf_symbols=("SPY",))
    with pytest.raises(ValueError, match="universe"):
        store.write("../SPY", [bar()], adjustment=Adjustment.RAW)
    with pytest.raises(FileNotFoundError):
        store.read("SPY", adjustment=Adjustment.RAW)
