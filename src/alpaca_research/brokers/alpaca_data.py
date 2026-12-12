from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from alpaca.data.enums import Adjustment as AlpacaAdjustment
from alpaca.data.enums import DataFeed
from alpaca.data.historical import StockHistoricalDataClient
from alpaca.data.models import BarSet
from alpaca.data.requests import StockBarsRequest
from alpaca.data.timeframe import TimeFrame

from alpaca_research.brokers.alpaca_paper import api_errors
from alpaca_research.brokers.base import BrokerError
from alpaca_research.config import Settings
from alpaca_research.data.bars import Adjustment, DailyBar

ADJUSTMENTS = {
    Adjustment.RAW: AlpacaAdjustment.RAW,
    Adjustment.SPLIT_DIVIDEND: AlpacaAdjustment.ALL,
}
# The Basic (free) plan serves SIP history except for the latest 15 minutes.
SIP_DELAY = timedelta(minutes=16)


class AlpacaDailyBars:
    def __init__(self, settings: Settings) -> None:
        settings.require_paper()
        key, secret = settings.paper_credentials()
        self._client = StockHistoricalDataClient(key, secret, raw_data=False)

    def get_daily_bars(
        self, symbols: Sequence[str], start: datetime, end: datetime, adjustment: Adjustment
    ) -> dict[str, list[DailyBar]]:
        request = StockBarsRequest(
            symbol_or_symbols=list(symbols),
            timeframe=TimeFrame.Day,
            start=start,
            end=min(end, datetime.now(UTC) - SIP_DELAY),
            adjustment=ADJUSTMENTS[adjustment],
            feed=DataFeed.SIP,
        )
        with api_errors():
            bar_set = self._client.get_stock_bars(request)
        if not isinstance(bar_set, BarSet):
            raise BrokerError("Expected a typed Alpaca bar response")
        return {
            symbol: [
                DailyBar(
                    symbol=bar.symbol,
                    timestamp=bar.timestamp,
                    open=Decimal(str(bar.open)),
                    high=Decimal(str(bar.high)),
                    low=Decimal(str(bar.low)),
                    close=Decimal(str(bar.close)),
                    volume=Decimal(str(bar.volume)),
                )
                for bar in bar_set.data.get(symbol, [])
            ]
            for symbol in symbols
        }
