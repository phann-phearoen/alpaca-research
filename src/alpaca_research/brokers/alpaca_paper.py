from collections.abc import Iterator
from contextlib import contextmanager
from decimal import Decimal

from alpaca.common.exceptions import APIError
from alpaca.trading.client import TradingClient
from alpaca.trading.enums import OrderClass, OrderSide, QueryOrderStatus, TimeInForce
from alpaca.trading.models import Order as AlpacaOrder
from alpaca.trading.models import Position as AlpacaPosition
from alpaca.trading.models import TradeAccount
from alpaca.trading.requests import GetOrdersRequest, MarketOrderRequest
from requests.exceptions import RequestException

from alpaca_research.brokers.base import (
    BrokerError,
    check_idempotency,
    validate_long_only_sell,
)
from alpaca_research.config import Settings
from alpaca_research.models import AccountInfo, Order, Position, Side
from alpaca_research.persistence import Store


@contextmanager
def api_errors() -> Iterator[None]:
    try:
        yield
    except APIError as error:
        raise BrokerError(f"Alpaca API operation failed (HTTP {error.status_code})") from None
    except RequestException:
        raise BrokerError("Alpaca transport operation failed") from None


def normalize_order(order: AlpacaOrder) -> Order:
    order_type = order.type
    if (
        order.qty is None
        or order.side is None
        or order.symbol is None
        or order.filled_qty is None
        or order_type is None
        or order.order_class != OrderClass.SIMPLE
    ):
        raise BrokerError("Unsupported broker order: missing required fields or compound order")
    return Order(
        id=str(order.id),
        client_order_id=order.client_order_id,
        symbol=order.symbol,
        qty=Decimal(str(order.qty)),
        side=Side(order.side.value),
        order_type=order_type.value,
        time_in_force=order.time_in_force.value,
        status=order.status.value,
        filled_qty=Decimal(str(order.filled_qty)),
        filled_avg_price=(
            None if order.filled_avg_price is None else Decimal(str(order.filled_avg_price))
        ),
        submitted_at=order.submitted_at,
        updated_at=order.updated_at,
    )


class AlpacaPaperBroker:
    def __init__(self, settings: Settings, store: Store) -> None:
        settings.require_paper()
        key, secret = settings.paper_credentials()
        self._settings = settings
        self._store = store
        # No endpoint override, live flag, or injected client is accepted.
        self._client = TradingClient(key, secret, paper=True, raw_data=False)

    def get_account(self) -> AccountInfo:
        self._settings.require_paper()
        with api_errors():
            account = self._client.get_account()
        if not isinstance(account, TradeAccount):
            raise BrokerError("Expected a typed Alpaca account response")
        if (
            account.currency is None
            or account.cash is None
            or account.equity is None
            or account.buying_power is None
        ):
            raise BrokerError("Account is missing currency or balance data")
        return AccountInfo(
            id=str(account.id),
            currency=account.currency,
            cash=Decimal(account.cash),
            equity=Decimal(account.equity),
            buying_power=Decimal(account.buying_power),
            status=account.status.value,
        )

    def get_positions(self) -> list[Position]:
        self._settings.require_paper()
        with api_errors():
            positions = self._client.get_all_positions()
        if not isinstance(positions, list):
            raise BrokerError("Expected typed Alpaca position responses")
        result = []
        for position in positions:
            if not isinstance(position, AlpacaPosition):
                raise BrokerError("Expected a typed Alpaca position response")
            if position.market_value is None or position.unrealized_pl is None:
                raise BrokerError("Position is missing valuation data")
            qty = abs(Decimal(position.qty))
            if position.side.value == "short":
                qty = -qty
            result.append(
                Position(
                    symbol=position.symbol,
                    qty=qty,
                    avg_entry_price=Decimal(position.avg_entry_price),
                    market_value=Decimal(position.market_value),
                    unrealized_pl=Decimal(position.unrealized_pl),
                )
            )
        return sorted(result, key=lambda position: position.symbol)

    def get_open_orders(self) -> list[Order]:
        self._settings.require_paper()
        with api_errors():
            orders = self._client.get_orders(
                filter=GetOrdersRequest(status=QueryOrderStatus.OPEN, limit=500)
            )
        if not isinstance(orders, list):
            raise BrokerError("Expected typed Alpaca order responses")
        if len(orders) >= 500:
            raise BrokerError(
                "Open-order limit reached; refusing a potentially incomplete snapshot"
            )
        result = []
        for order in orders:
            if not isinstance(order, AlpacaOrder):
                raise BrokerError("Expected a typed Alpaca order response")
            result.append(normalize_order(order))
        return result

    def submit_order(self, order: Order) -> Order:
        self._settings.require_paper()
        order.validate_submission()
        with api_errors():
            try:
                existing = self._client.get_order_by_client_id(order.client_order_id)
            except APIError as error:
                if error.status_code != 404:
                    raise
            else:
                if not isinstance(existing, AlpacaOrder):
                    raise BrokerError("Expected a typed Alpaca order response")
                normalized = normalize_order(existing)
                check_idempotency(normalized, order)
                self._store.save_order(normalized)
                return normalized
        local = self._store.get_order(order.client_order_id)
        if local is not None:
            check_idempotency(local, order)
            raise BrokerError("Stored order is absent at broker; refusing to resubmit")
        validate_long_only_sell(order, self.get_positions(), self.get_open_orders())
        with api_errors():
            response = self._client.submit_order(
                order_data=MarketOrderRequest(
                    symbol=order.symbol,
                    qty=float(order.qty),
                    side=OrderSide(order.side.value),
                    time_in_force=TimeInForce.DAY,
                    client_order_id=order.client_order_id,
                )
            )
        if not isinstance(response, AlpacaOrder):
            raise BrokerError(
                "Expected a typed Alpaca order response; submission outcome uncertain"
            )
        normalized = normalize_order(response)
        check_idempotency(normalized, order)
        self._store.save_order(normalized)
        return normalized

    def cancel_order(self, order_id: str) -> None:
        self._settings.require_paper()
        with api_errors():
            self._client.cancel_order_by_id(order_id)

    def get_order(self, order_id: str) -> Order:
        self._settings.require_paper()
        with api_errors():
            order = self._client.get_order_by_id(order_id)
        if not isinstance(order, AlpacaOrder):
            raise BrokerError("Expected a typed Alpaca order response")
        return normalize_order(order)
