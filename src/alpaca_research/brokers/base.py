from collections.abc import Sequence
from datetime import datetime
from typing import Protocol

from alpaca_research.data.bars import Adjustment, DailyBar
from alpaca_research.models import AccountInfo, Order, Position, Side


class BrokerError(RuntimeError):
    pass


class IdempotencyConflictError(BrokerError):
    pass


class Broker(Protocol):
    def get_account(self) -> AccountInfo: ...

    def get_positions(self) -> list[Position]: ...

    def submit_order(self, order: Order) -> Order: ...

    def cancel_order(self, order_id: str) -> None: ...

    def get_open_orders(self) -> list[Order]: ...

    def get_order(self, order_id: str) -> Order: ...


class MarketData(Protocol):
    def get_daily_bars(
        self, symbols: Sequence[str], start: datetime, end: datetime, adjustment: Adjustment
    ) -> dict[str, list[DailyBar]]: ...


def check_idempotency(existing: Order, requested: Order) -> None:
    if existing.client_order_id != requested.client_order_id:
        raise IdempotencyConflictError("Broker returned a different client order ID")
    if existing.request_identity() != requested.request_identity():
        raise IdempotencyConflictError("Client order ID is already used for a different request")


def validate_long_only_sell(
    order: Order, positions: list[Position], open_orders: list[Order]
) -> None:
    if order.side != Side.SELL:
        return
    held = sum(position.qty for position in positions if position.symbol == order.symbol)
    reserved = sum(
        pending.qty - pending.filled_qty
        for pending in open_orders
        if pending.symbol == order.symbol and pending.side == Side.SELL
    )
    if order.qty > held - reserved:
        raise BrokerError("Sell quantity exceeds unreserved long position")
