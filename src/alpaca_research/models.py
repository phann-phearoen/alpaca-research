from datetime import UTC, date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

PositiveDecimal = Annotated[Decimal, Field(gt=0, allow_inf_nan=False)]
NonnegativeDecimal = Annotated[Decimal, Field(ge=0, allow_inf_nan=False)]
FiniteDecimal = Annotated[Decimal, Field(allow_inf_nan=False)]
Symbol = Annotated[str, Field(pattern=r"^[A-Z][A-Z0-9.-]{0,14}$")]


def utc_timestamp(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Timestamp must be timezone-aware")
    return value.astimezone(UTC)


class Model(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)


class Side(StrEnum):
    BUY = "buy"
    SELL = "sell"


class Order(Model):
    client_order_id: str = Field(min_length=1, max_length=48, pattern=r"^[A-Za-z0-9_-]+$")
    symbol: Symbol
    qty: PositiveDecimal
    side: Side
    order_type: str = "market"
    time_in_force: str = "day"
    id: str | None = None
    status: str = "new"
    filled_qty: NonnegativeDecimal = Decimal("0")
    filled_avg_price: NonnegativeDecimal | None = None
    submitted_at: datetime | None = None
    updated_at: datetime | None = None

    @field_validator("submitted_at", "updated_at")
    @classmethod
    def validate_timestamp(cls, value: datetime | None) -> datetime | None:
        return None if value is None else utc_timestamp(value)

    @model_validator(mode="after")
    def validate_fill_quantity(self) -> Self:
        if self.filled_qty > self.qty:
            raise ValueError("Filled quantity exceeds order quantity")
        if self.filled_qty > 0 and (self.filled_avg_price is None or self.filled_avg_price <= 0):
            raise ValueError("Filled orders require a positive average fill price")
        return self

    def request_identity(self) -> tuple[str, Decimal, Side, str, str]:
        return self.symbol, self.qty, self.side, self.order_type, self.time_in_force

    def validate_submission(self) -> None:
        if self.qty != self.qty.to_integral_value() or self.qty > Decimal("1000000000"):
            raise ValueError("Only whole-share orders up to 1,000,000,000 shares are supported")
        if self.order_type != "market" or self.time_in_force != "day":
            raise ValueError("Only market/day orders are supported")
        if (
            self.id is not None
            or self.status != "new"
            or self.filled_qty != 0
            or self.filled_avg_price is not None
            or self.submitted_at is not None
            or self.updated_at is not None
        ):
            raise ValueError("Submit a new, unfilled order without a broker ID or timestamp")


class Position(Model):
    symbol: Symbol
    qty: FiniteDecimal
    avg_entry_price: NonnegativeDecimal
    market_value: FiniteDecimal
    unrealized_pl: FiniteDecimal


class Fill(Model):
    id: str = Field(min_length=1)
    order_id: str = Field(min_length=1)
    symbol: Symbol
    side: Side
    qty: PositiveDecimal
    price: PositiveDecimal
    timestamp: datetime

    @field_validator("timestamp")
    @classmethod
    def validate_timestamp(cls, value: datetime) -> datetime:
        return utc_timestamp(value)


class AccountInfo(Model):
    id: str
    currency: str = "USD"
    cash: FiniteDecimal
    equity: FiniteDecimal
    buying_power: FiniteDecimal
    status: str


class MonthlyDecision(Model):
    month: str = Field(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")
    session_date: date
    symbol: Symbol
    price: PositiveDecimal
    equity: FiniteDecimal
    cash: FiniteDecimal
    held_qty: NonnegativeDecimal
    buy_qty: NonnegativeDecimal
    client_order_id: str | None

    @model_validator(mode="after")
    def validate_order_reference(self) -> Self:
        if self.month != f"{self.session_date:%Y-%m}":
            raise ValueError("Decision month does not match session date")
        if self.buy_qty != self.buy_qty.to_integral_value():
            raise ValueError("Decisions use whole shares")
        if (self.buy_qty > 0) != (self.client_order_id is not None):
            raise ValueError("Only decisions that buy shares reference an order")
        return self
