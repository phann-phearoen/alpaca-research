import sqlite3
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pytest

from alpaca_research.brokers.base import IdempotencyConflictError
from alpaca_research.models import Fill, Order, Side
from alpaca_research.persistence import Store


def accepted_order() -> Order:
    return Order(
        client_order_id="buy-1",
        id="order-1",
        symbol="SPY",
        qty=Decimal("10"),
        side=Side.BUY,
        status="accepted",
        submitted_at=datetime(2026, 1, 2, tzinfo=UTC),
    )


def execution() -> Fill:
    return Fill(
        id="fill-1",
        order_id="order-1",
        symbol="SPY",
        side=Side.BUY,
        qty=Decimal("10"),
        price=Decimal("100.25"),
        timestamp=datetime(2026, 1, 2, 7, tzinfo=timezone(timedelta(hours=7))),
    )


def test_orders_fills_decisions_persist_across_reopening(tmp_path: Path) -> None:
    path = tmp_path / "paper" / "trading.sqlite3"
    with Store(path) as store:
        store.save_order(accepted_order())
        store.save_fill(execution())
        store.save_fill(execution())
        decision_id = store.log_decision("Foundation check; no strategy", execution().timestamp)
        assert decision_id == 1
    with Store(path) as reopened:
        assert reopened.get_orders() == [accepted_order()]
        assert reopened.get_fills() == [execution()]
        assert reopened.get_fills()[0].timestamp == datetime(2026, 1, 2, tzinfo=UTC)
        assert reopened.get_decisions() == [
            (1, datetime(2026, 1, 2, tzinfo=UTC), "Foundation check; no strategy")
        ]
        assert reopened.get_order("missing") is None


def test_conflicts_and_foreign_keys_fail_without_overwriting(store: Store) -> None:
    original = accepted_order()
    store.save_order(original)
    store.save_fill(execution())
    changed_order = Order.model_validate({**original.model_dump(), "qty": "11"})
    with pytest.raises(IdempotencyConflictError):
        store.save_order(changed_order)
    changed_fill = Fill.model_validate({**execution().model_dump(), "price": "101"})
    with pytest.raises(IdempotencyConflictError):
        store.save_fill(changed_fill)
    orphan = Fill.model_validate(
        {**execution().model_dump(), "id": "orphan", "order_id": "missing"}
    )
    with pytest.raises(sqlite3.IntegrityError):
        store.save_fill(orphan)
    assert store.get_orders() == [original]
    assert store.get_fills() == [execution()]


def test_execution_update_rolls_back_if_fill_conflicts(store: Store) -> None:
    original = accepted_order()
    store.save_order(original)
    store.save_fill(execution())
    filled = Order.model_validate(
        {**original.model_dump(), "status": "filled", "filled_qty": "10", "filled_avg_price": "101"}
    )
    conflicting = Fill.model_validate({**execution().model_dump(), "price": "101"})
    with pytest.raises(IdempotencyConflictError):
        store.record_execution(filled, conflicting)
    assert store.get_order("buy-1") == original
    assert store.get_fills() == [execution()]


def test_mismatched_and_excess_fills_do_not_change_persistence(store: Store) -> None:
    store.save_order(accepted_order())
    for changes in ({"symbol": "QQQ"}, {"side": "sell"}, {"qty": "11"}):
        fill = Fill.model_validate({**execution().model_dump(), **changes})
        with pytest.raises(ValueError):
            store.save_fill(fill)
    assert store.get_fills() == []
    store.save_fill(execution())
    extra = Fill.model_validate({**execution().model_dump(), "id": "fill-2", "qty": "1"})
    with pytest.raises(ValueError, match="exceeds"):
        store.save_fill(extra)
    assert store.get_fills() == [execution()]


def test_naive_timestamps_and_empty_decisions_are_rejected(store: Store) -> None:
    with pytest.raises(ValueError, match="timezone-aware"):
        store.log_decision("check", datetime(2026, 1, 2))
    with pytest.raises(ValueError, match="empty"):
        store.log_decision(" ", datetime(2026, 1, 2, tzinfo=UTC))
    assert store.get_decisions() == []
