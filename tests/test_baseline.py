from decimal import Decimal

import pytest

from alpaca_research.brokers.base import BrokerError
from alpaca_research.rebalance import build_top_up_order, top_up_client_order_id
from alpaca_research.strategy.baseline import top_up_qty


@pytest.mark.parametrize(
    ("equity", "cash", "held", "price", "expected"),
    [
        # 95% of 100,000 = 95,000; 127 x 745.76 = 94,711.52 and 128 shares would exceed it.
        ("100000", "100000", "0", "745.76", "127"),
        # After a fall to 650: target 83,446.556 - held 82,550 = 896.556 -> 1 share.
        ("87838.48", "5288.48", "127", "650", "1"),
        # After a fall to 700: shortfall 579.056 is less than one share.
        ("94188.48", "5288.48", "127", "700", "0"),
        # Above target: never sell.
        ("106888.48", "5288.48", "127", "800", "0"),
        # Capped by cash, never by margin buying power: 1,000 // 100 = 10.
        ("100000", "1000", "0", "100", "10"),
        ("100000", "-50", "0", "100", "0"),
    ],
)
def test_top_up_quantity(equity: str, cash: str, held: str, price: str, expected: str) -> None:
    qty = top_up_qty(
        equity=Decimal(equity),
        cash=Decimal(cash),
        held_qty=Decimal(held),
        price=Decimal(price),
        cash_buffer_pct=Decimal("5"),
    )
    assert qty == Decimal(expected)


@pytest.mark.parametrize(
    "changes", [{"price": Decimal("0")}, {"held_qty": Decimal("-1")}, {"cash_buffer_pct": 100}]
)
def test_top_up_rejects_invalid_inputs(changes: dict[str, Decimal]) -> None:
    inputs = {
        "equity": Decimal("100000"),
        "cash": Decimal("100000"),
        "held_qty": Decimal("0"),
        "price": Decimal("100"),
        "cash_buffer_pct": Decimal("5"),
        **changes,
    }
    with pytest.raises(ValueError):
        top_up_qty(**inputs)


def test_top_up_order_uses_monthly_id_and_cash_guard() -> None:
    client_id = top_up_client_order_id("2026-12", "SPY")
    assert client_id == "bh-2026-12-SPY-buy"
    order = build_top_up_order(
        client_order_id=client_id,
        symbol="SPY",
        qty=Decimal("127"),
        price=Decimal("745.76"),
        cash=Decimal("94711.52"),
    )
    assert (order.client_order_id, order.symbol, order.qty, order.side) == (
        "bh-2026-12-SPY-buy",
        "SPY",
        Decimal("127"),
        "buy",
    )
    with pytest.raises(BrokerError, match="Cash guard"):
        build_top_up_order(
            client_order_id=client_id,
            symbol="SPY",
            qty=Decimal("127"),
            price=Decimal("745.76"),
            cash=Decimal("94711.51"),
        )
    with pytest.raises(ValueError):
        build_top_up_order(
            client_order_id=client_id,
            symbol="SPY",
            qty=Decimal("0"),
            price=Decimal("1"),
            cash=Decimal("1"),
        )
