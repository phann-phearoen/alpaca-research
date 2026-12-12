from collections.abc import Sequence
from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

from alpaca_research.brokers.base import (
    BrokerError,
    check_idempotency,
    validate_long_only_sell,
)
from alpaca_research.data.bars import Adjustment, DailyBar
from alpaca_research.models import AccountInfo, Fill, Order, Position, Side
from alpaca_research.persistence import Store


class SimulatedBroker:
    def __init__(self, store: Store, *, starting_cash: Decimal = Decimal("100000")) -> None:
        if not starting_cash.is_finite() or starting_cash < 0:
            raise ValueError("Starting cash must be finite and nonnegative")
        if store.get_orders():
            raise BrokerError(
                "Simulator requires a fresh store; portfolio replay is not implemented"
            )
        self._store = store
        self._cash = starting_cash
        self._orders: dict[str, Order] = {}
        self._positions: dict[str, Position] = {}

    def get_account(self) -> AccountInfo:
        return AccountInfo(
            id="simulated",
            cash=self._cash,
            equity=self._cash + sum(p.market_value for p in self._positions.values()),
            buying_power=self._cash,
            status="ACTIVE",
        )

    def get_positions(self) -> list[Position]:
        return sorted(self._positions.values(), key=lambda position: position.symbol)

    def submit_order(self, order: Order) -> Order:
        order.validate_submission()
        existing = self._orders.get(order.client_order_id)
        if existing is not None:
            check_idempotency(existing, order)
            return existing
        validate_long_only_sell(order, self.get_positions(), self.get_open_orders())
        accepted = Order.model_validate(
            {
                **order.model_dump(),
                "id": str(uuid4()),
                "status": "accepted",
                "submitted_at": datetime.now(UTC),
            }
        )
        self._store.save_order(accepted)
        self._orders[order.client_order_id] = accepted
        return accepted

    def _find_order(self, order_id: str) -> Order:
        for order in self._orders.values():
            if order.id == order_id:
                return order
        raise BrokerError("Order not found")

    def cancel_order(self, order_id: str) -> None:
        order = self._find_order(order_id)
        if order.status == "canceled":
            return
        if order.status != "accepted":
            raise BrokerError("Only open orders can be canceled")
        canceled = Order.model_validate({**order.model_dump(), "status": "canceled"})
        self._store.save_order(canceled)
        self._orders[order.client_order_id] = canceled

    def get_order(self, order_id: str) -> Order:
        return self._find_order(order_id)

    def get_open_orders(self) -> list[Order]:
        return [order for order in self._orders.values() if order.status == "accepted"]

    def fill_order(self, order_id: str, *, price: Decimal, timestamp: datetime) -> Fill:
        order = self._find_order(order_id)
        if order.status != "accepted":
            raise BrokerError("Only open orders can be filled")
        fill = Fill(
            id=str(uuid4()),
            order_id=order_id,
            symbol=order.symbol,
            side=order.side,
            qty=order.qty,
            price=price,
            timestamp=timestamp,
        )
        if order.submitted_at is not None and fill.timestamp < order.submitted_at:
            raise ValueError("Fill timestamp precedes submission")
        old = self._positions.get(order.symbol)
        held = Decimal("0") if old is None else old.qty
        average = Decimal("0") if old is None else old.avg_entry_price
        cost = fill.qty * fill.price
        if order.side == Side.BUY:
            if cost > self._cash:
                raise BrokerError("Insufficient simulated cash")
            qty = held + fill.qty
            average = (held * average + cost) / qty
            cash = self._cash - cost
        else:
            if fill.qty > held:
                raise BrokerError("Sell quantity exceeds long position")
            qty = held - fill.qty
            cash = self._cash + cost
        position = Position(
            symbol=order.symbol,
            qty=qty,
            avg_entry_price=average,
            market_value=qty * fill.price,
            unrealized_pl=qty * (fill.price - average),
        )
        filled = Order.model_validate(
            {
                **order.model_dump(),
                "status": "filled",
                "filled_qty": order.qty,
                "filled_avg_price": fill.price,
            }
        )
        self._store.record_execution(filled, fill)
        self._orders[order.client_order_id] = filled
        self._cash = cash
        if qty == 0:
            self._positions.pop(order.symbol)
        else:
            self._positions[order.symbol] = position
        return fill


class StaticMarketData:
    """Serves canned daily bars, filtered to the requested window, for tests and dry runs."""

    def __init__(self, bars: dict[Adjustment, list[DailyBar]]) -> None:
        self._bars = bars

    def get_daily_bars(
        self, symbols: Sequence[str], start: datetime, end: datetime, adjustment: Adjustment
    ) -> dict[str, list[DailyBar]]:
        return {
            symbol: [
                bar
                for bar in self._bars.get(adjustment, [])
                if bar.symbol == symbol and start <= bar.timestamp <= end
            ]
            for symbol in symbols
        }
