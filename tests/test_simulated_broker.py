from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from alpaca_research.brokers.base import BrokerError, IdempotencyConflictError
from alpaca_research.brokers.simulated import SimulatedBroker
from alpaca_research.models import Order, Position, Side
from alpaca_research.persistence import Store


def request(client_id: str, qty: str, side: Side = Side.BUY) -> Order:
    return Order(client_order_id=client_id, symbol="SPY", qty=Decimal(qty), side=side)


def execute(broker: SimulatedBroker, order: Order, price: str) -> None:
    accepted = broker.submit_order(order)
    assert accepted.id is not None
    assert accepted.submitted_at is not None
    broker.fill_order(
        accepted.id,
        price=Decimal(price),
        timestamp=accepted.submitted_at + timedelta(minutes=1),
    )


def test_orders_stay_open_and_duplicate_requests_do_not_change_positions(store: Store) -> None:
    broker = SimulatedBroker(store, starting_cash=Decimal("10000"))
    first = broker.submit_order(request("buy-1", "10"))
    second = broker.submit_order(request("buy-1", "10"))
    assert first == second
    assert first.status == "accepted"
    assert first.filled_qty == Decimal("0")
    assert broker.get_open_orders() == [first]
    assert broker.get_positions() == []
    assert broker.get_account().cash == Decimal("10000")
    assert store.get_orders() == [first]
    with pytest.raises(IdempotencyConflictError):
        broker.submit_order(request("buy-1", "11"))


def test_weighted_cost_cash_positions_and_full_close(store: Store) -> None:
    broker = SimulatedBroker(store, starting_cash=Decimal("10000"))
    execute(broker, request("buy-1", "10"), "100")
    execute(broker, request("buy-2", "10"), "120")
    assert broker.get_account().cash == Decimal("7800")
    assert broker.get_account().equity == Decimal("10200")
    assert broker.get_positions() == [
        Position(
            symbol="SPY",
            qty=Decimal("20"),
            avg_entry_price=Decimal("110"),
            market_value=Decimal("2400"),
            unrealized_pl=Decimal("200"),
        )
    ]
    execute(broker, request("sell-1", "5", Side.SELL), "130")
    assert broker.get_account().cash == Decimal("8450")
    assert broker.get_positions() == [
        Position(
            symbol="SPY",
            qty=Decimal("15"),
            avg_entry_price=Decimal("110"),
            market_value=Decimal("1950"),
            unrealized_pl=Decimal("300"),
        )
    ]
    execute(broker, request("sell-2", "15", Side.SELL), "130")
    assert broker.get_positions() == []
    assert broker.get_account().cash == Decimal("10400")
    assert broker.get_account().equity == Decimal("10400")
    assert broker.get_open_orders() == []
    assert [fill.qty for fill in store.get_fills()] == [
        Decimal("10"),
        Decimal("10"),
        Decimal("5"),
        Decimal("15"),
    ]
    assert broker.submit_order(request("buy-1", "10")).status == "filled"
    assert len(store.get_fills()) == 4


def test_sells_reserve_positions_and_cancel_releases_reservation(store: Store) -> None:
    broker = SimulatedBroker(store)
    with pytest.raises(BrokerError, match="unreserved"):
        broker.submit_order(request("short", "1", Side.SELL))
    execute(broker, request("buy", "10"), "100")
    sale = broker.submit_order(request("sell", "7", Side.SELL))
    with pytest.raises(BrokerError, match="unreserved"):
        broker.submit_order(request("oversell", "4", Side.SELL))
    assert sale.id is not None
    broker.cancel_order(sale.id)
    broker.cancel_order(sale.id)
    assert broker.submit_order(request("sell", "7", Side.SELL)).status == "canceled"
    replacement = broker.submit_order(request("replacement", "10", Side.SELL))
    assert broker.get_open_orders() == [replacement]
    assert broker.get_positions()[0].qty == Decimal("10")
    with pytest.raises(BrokerError, match="Only open"):
        broker.fill_order(sale.id, price=Decimal("100"), timestamp=datetime.now(UTC))
    with pytest.raises(BrokerError, match="not found"):
        broker.cancel_order("missing")


@pytest.mark.parametrize(
    "changes",
    [
        {"qty": "0"},
        {"qty": "-1"},
        {"qty": "NaN"},
        {"qty": "Infinity"},
        {"qty": "0.5"},
        {"qty": "1000000001"},
        {"symbol": "../SPY"},
        {"client_order_id": ""},
        {"order_type": "limit"},
        {"time_in_force": "gtc"},
        {"id": "already-submitted"},
        {"status": "filled"},
        {"filled_qty": "11", "filled_avg_price": "100"},
    ],
)
def test_invalid_orders_never_enter_store(changes: dict[str, str], store: Store) -> None:
    broker = SimulatedBroker(store)
    with pytest.raises(ValueError):
        order = Order.model_validate(
            {"client_order_id": "buy", "symbol": "SPY", "qty": "10", "side": "buy", **changes}
        )
        broker.submit_order(order)
    assert broker.get_open_orders() == []
    assert store.get_orders() == []
    assert broker.get_account().cash == Decimal("100000")


@pytest.mark.parametrize("price", ["0", "-1", "NaN", "Infinity", "1001"])
def test_invalid_or_unaffordable_fill_leaves_state_unchanged(price: str, store: Store) -> None:
    broker = SimulatedBroker(store, starting_cash=Decimal("1000"))
    order = broker.submit_order(request("buy", "1"))
    assert order.id is not None and order.submitted_at is not None
    with pytest.raises((ValueError, BrokerError)):
        broker.fill_order(
            order.id, price=Decimal(price), timestamp=order.submitted_at + timedelta(minutes=1)
        )
    assert broker.get_account().cash == Decimal("1000")
    assert broker.get_positions() == []
    assert broker.get_open_orders() == [order]
    assert store.get_fills() == []


def test_fill_timestamp_must_be_aware_and_not_precede_submission(store: Store) -> None:
    broker = SimulatedBroker(store)
    order = broker.submit_order(request("buy", "1"))
    assert order.id is not None and order.submitted_at is not None
    for timestamp in (datetime(2026, 1, 1), order.submitted_at - timedelta(seconds=1)):
        with pytest.raises(ValueError):
            broker.fill_order(order.id, price=Decimal("100"), timestamp=timestamp)
    assert store.get_fills() == []


def test_duplicate_fill_and_cancel_after_fill_fail(store: Store) -> None:
    broker = SimulatedBroker(store)
    execute(broker, request("buy", "1"), "100")
    order = store.get_order("buy")
    assert order is not None and order.id is not None
    with pytest.raises(BrokerError):
        broker.fill_order(order.id, price=Decimal("100"), timestamp=datetime.now(UTC))
    with pytest.raises(BrokerError):
        broker.cancel_order(order.id)
    assert len(store.get_fills()) == 1
    with pytest.raises(BrokerError, match="fresh store"):
        SimulatedBroker(store)
