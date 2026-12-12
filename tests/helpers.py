from datetime import UTC, date, datetime, time
from decimal import Decimal

from alpaca_research.data.bars import DailyBar


def daily_bar(day: date, close: str, symbol: str = "SPY") -> DailyBar:
    # Alpaca stamps daily bars at midnight New York time, expressed in UTC.
    price = Decimal(close)
    return DailyBar(
        symbol=symbol,
        timestamp=datetime.combine(day, time(5), tzinfo=UTC),
        open=price,
        high=price + 1,
        low=price - 1,
        close=price,
        volume=Decimal("1000"),
    )


def adjusted(bar: DailyBar, factor: str = "0.99") -> DailyBar:
    scale = Decimal(factor)
    return bar.model_copy(
        update={name: getattr(bar, name) * scale for name in ("open", "high", "low", "close")}
    )
