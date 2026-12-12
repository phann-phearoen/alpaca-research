from collections.abc import Sequence
from datetime import UTC, date, datetime, time

from alpaca_research.brokers.base import MarketData
from alpaca_research.data.bars import Adjustment, BarStore, DailyBar


def ingest_daily_bars(
    source: MarketData, store: BarStore, symbols: Sequence[str], *, start: date, end: datetime
) -> None:
    """Refresh the full history so adjusted prices reflect every later split and dividend."""
    first = datetime.combine(start, time(), tzinfo=UTC)
    fetched: dict[Adjustment, dict[str, list[DailyBar]]] = {
        adjustment: source.get_daily_bars(symbols, first, end, adjustment)
        for adjustment in Adjustment
    }
    # Check everything before writing so a bad response never leaves partitions out of step.
    for symbol in symbols:
        raw = fetched[Adjustment.RAW].get(symbol, [])
        adjusted = fetched[Adjustment.SPLIT_DIVIDEND].get(symbol, [])
        if [bar.timestamp for bar in raw] != [bar.timestamp for bar in adjusted]:
            raise ValueError("Raw and adjusted bars cover different sessions")
    for adjustment, bars in fetched.items():
        for symbol in symbols:
            store.write(symbol, bars.get(symbol, []), adjustment=adjustment)
