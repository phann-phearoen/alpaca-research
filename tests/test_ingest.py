from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from alpaca_research.brokers.simulated import StaticMarketData
from alpaca_research.data.bars import Adjustment, BarStore, DailyBar
from alpaca_research.data.calendar import session_close
from alpaca_research.data.ingest import ingest_daily_bars
from tests.helpers import adjusted, daily_bar

RAW = [daily_bar(date(2026, 11, 30), "740"), daily_bar(date(2026, 12, 1), "745.76")]


def test_ingest_writes_separate_partitions_and_refreshes_adjusted_history(
    tmp_path: Path,
) -> None:
    store = BarStore(tmp_path, etf_symbols=("SPY",))
    end = datetime(2026, 12, 1, 22, 30, tzinfo=UTC)
    source = StaticMarketData(
        {Adjustment.RAW: RAW, Adjustment.SPLIT_DIVIDEND: [adjusted(bar) for bar in RAW]}
    )
    ingest_daily_bars(source, store, ("SPY",), start=date(2016, 1, 1), end=end)
    assert store.read("SPY", adjustment=Adjustment.RAW) == RAW
    assert [bar.close for bar in store.read("SPY", adjustment=Adjustment.SPLIT_DIVIDEND)] == [
        Decimal("732.60"),
        Decimal("738.3024"),
    ]
    # A later dividend changes the whole adjusted history; the refresh replaces it.
    source = StaticMarketData(
        {Adjustment.RAW: RAW, Adjustment.SPLIT_DIVIDEND: [adjusted(bar, "0.98") for bar in RAW]}
    )
    ingest_daily_bars(source, store, ("SPY",), start=date(2016, 1, 1), end=end)
    assert store.read("SPY", adjustment=Adjustment.SPLIT_DIVIDEND)[0].close == Decimal("725.20")
    assert store.read("SPY", adjustment=Adjustment.RAW) == RAW


@pytest.mark.parametrize("adjusted_bars", [[], [adjusted(RAW[0])]])
def test_mismatched_partitions_write_nothing(adjusted_bars: list[DailyBar], tmp_path: Path) -> None:
    store = BarStore(tmp_path, etf_symbols=("SPY",))
    source = StaticMarketData({Adjustment.RAW: RAW, Adjustment.SPLIT_DIVIDEND: adjusted_bars})
    with pytest.raises(ValueError, match="different sessions"):
        ingest_daily_bars(
            source,
            store,
            ("SPY",),
            start=date(2016, 1, 1),
            end=datetime(2026, 12, 1, 22, 30, tzinfo=UTC),
        )
    assert not tmp_path.joinpath("raw").exists()


def test_session_close_handles_early_close_and_holidays() -> None:
    assert session_close(date(2026, 12, 1)) == datetime(2026, 12, 1, 21, tzinfo=UTC)
    assert session_close(date(2026, 11, 27)) == datetime(2026, 11, 27, 18, tzinfo=UTC)
    assert session_close(date(2026, 11, 26)) is None
    assert session_close(date(2026, 12, 5)) is None
