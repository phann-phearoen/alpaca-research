from datetime import UTC, datetime
from decimal import Decimal
from typing import cast

import pytest

from alpaca_research.brokers.base import Broker, BrokerError, IdempotencyConflictError
from alpaca_research.models import Fill, Order, Side
from alpaca_research.persistence import Store
from alpaca_research.reconcile import reconcile_orders

NOW = datetime(2026, 12, 2, 15, tzinfo=UTC)


def order(**changes: object) -> Order:
    return Order.model_validate(
        {
            "client_order_id": "bh-2026-12-SPY-buy",
            "symbol": "SPY",
            "qty": "10",
            "side": "buy",
            "id": "broker-1",
            "status": "accepted",
            **changes,
        }
    )


class FakeBroker:
    def __init__(self, store: Store) -> None:
        self.current = order()
        store.save_order(self.current)

    def get_order(self, order_id: str) -> Order:
        assert order_id == "broker-1"
        return self.current


def reconcile(broker: FakeBroker, store: Store) -> list[str]:
    return reconcile_orders(cast(Broker, broker), store, NOW)


def test_partial_then_full_fill_records_exact_increments(store: Store) -> None:
    broker = FakeBroker(store)
    assert reconcile(broker, store) == []
    broker.current = order(
        status="partially_filled",
        filled_qty="4",
        filled_avg_price="100",
        updated_at=datetime(2026, 12, 2, 14, 31, tzinfo=UTC),
    )
    assert reconcile(broker, store) == ["Filled 4 SPY buy at 100.000000 (bh-2026-12-SPY-buy)"]
    # Average 101.2 over 10 shares: (1012 - 4 x 100) / 6 = 102 for the second fill.
    broker.current = order(
        status="filled",
        filled_qty="10",
        filled_avg_price="101.2",
        updated_at=datetime(2026, 12, 2, 14, 32, tzinfo=UTC),
    )
    reconcile(broker, store)
    assert store.get_fills() == [
        Fill(
            id="broker-1:4",
            order_id="broker-1",
            symbol="SPY",
            side=Side.BUY,
            qty=Decimal("4"),
            price=Decimal("100"),
            timestamp=datetime(2026, 12, 2, 14, 31, tzinfo=UTC),
        ),
        Fill(
            id="broker-1:10",
            order_id="broker-1",
            symbol="SPY",
            side=Side.BUY,
            qty=Decimal("6"),
            price=Decimal("102"),
            timestamp=datetime(2026, 12, 2, 14, 32, tzinfo=UTC),
        ),
    ]
    assert store.get_order("bh-2026-12-SPY-buy") == broker.current
    # Filled orders are final: re-running neither queries the broker nor adds fills.
    broker.current = order(status="accepted")
    assert reconcile(broker, store) == []
    assert len(store.get_fills()) == 2


def test_rejected_order_is_flagged(store: Store) -> None:
    broker = FakeBroker(store)
    broker.current = order(status="rejected")
    assert reconcile(broker, store) == ["ATTENTION: order bh-2026-12-SPY-buy is rejected"]
    assert store.get_order("bh-2026-12-SPY-buy") == broker.current


def test_inconsistent_broker_reports_fail_without_changes(store: Store) -> None:
    broker = FakeBroker(store)
    broker.current = order(status="filled", filled_qty="10", filled_avg_price="100")
    reconcile(broker, store)
    store.save_order(order(status="accepted", filled_qty="10", filled_avg_price="100"))
    broker.current = order(status="partially_filled", filled_qty="3", filled_avg_price="100")
    with pytest.raises(BrokerError, match="less filled"):
        reconcile(broker, store)
    broker.current = order(qty="11", status="filled")
    with pytest.raises(IdempotencyConflictError):
        reconcile(broker, store)
    assert [fill.qty for fill in store.get_fills()] == [Decimal("10")]
