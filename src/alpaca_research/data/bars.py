from datetime import datetime
from enum import StrEnum
from pathlib import Path
from typing import Self

import pandas as pd
from pydantic import TypeAdapter, field_validator, model_validator

from alpaca_research.data.calendar import trading_days
from alpaca_research.models import Model, NonnegativeDecimal, PositiveDecimal, Symbol, utc_timestamp


class Adjustment(StrEnum):
    RAW = "raw"
    SPLIT_DIVIDEND = "split_dividend_adjusted"


class DailyBar(Model):
    symbol: Symbol
    timestamp: datetime
    open: PositiveDecimal
    high: PositiveDecimal
    low: PositiveDecimal
    close: PositiveDecimal
    volume: NonnegativeDecimal

    @field_validator("timestamp")
    @classmethod
    def validate_timestamp(cls, value: datetime) -> datetime:
        return utc_timestamp(value)

    @model_validator(mode="after")
    def validate_prices(self) -> Self:
        if self.low > min(self.open, self.close) or self.high < max(self.open, self.close):
            raise ValueError("Open and close must be within low/high")
        if self.low > self.high:
            raise ValueError("Low exceeds high")
        return self


class BarStore:
    def __init__(self, root: Path, *, etf_symbols: tuple[str, ...]) -> None:
        if not etf_symbols:
            raise ValueError("Configure an explicit ETF universe")
        self._root = root
        self._etf_symbols = etf_symbols

    def _path(self, symbol: str, adjustment: Adjustment) -> Path:
        if symbol not in self._etf_symbols:
            raise ValueError("Symbol is outside the configured ETF universe")
        if not isinstance(adjustment, Adjustment):
            raise ValueError("Select an explicit raw or split/dividend-adjusted data partition")
        # Validate even configured symbols before constructing a path.
        TypeAdapter(Symbol).validate_python(symbol)
        return self._root / adjustment.value / "daily" / f"{symbol}.parquet"

    def _validate_bars(self, symbol: str, bars: list[DailyBar]) -> None:
        if not bars:
            raise ValueError("Daily bar collection cannot be empty")
        if any(bar.symbol != symbol for bar in bars):
            raise ValueError("Bar symbol does not match dataset symbol")
        dates = [bar.timestamp.date() for bar in bars]
        if dates != sorted(set(dates)):
            raise ValueError("Daily bars must be sorted with one bar per UTC date")
        sessions = set(trading_days(dates[0], dates[-1]))
        if any(day not in sessions for day in dates):
            raise ValueError("Daily bar date is not a NYSE trading session")

    def write(self, symbol: str, bars: list[DailyBar], *, adjustment: Adjustment) -> Path:
        path = self._path(symbol, adjustment)
        self._validate_bars(symbol, bars)
        frame = pd.DataFrame([bar.model_dump() for bar in bars])
        frame["timestamp"] = pd.to_datetime(frame["timestamp"], utc=True)
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(".parquet.tmp")
        try:
            frame.to_parquet(temporary, engine="pyarrow", index=False)
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)
        return path

    def read(self, symbol: str, *, adjustment: Adjustment) -> list[DailyBar]:
        frame = pd.read_parquet(self._path(symbol, adjustment), engine="pyarrow")
        bars = [DailyBar.model_validate(record) for record in frame.to_dict(orient="records")]
        self._validate_bars(symbol, bars)
        return bars
