from decimal import Decimal

from alpaca_research.brokers.base import BrokerError
from alpaca_research.models import Order, Side


def top_up_client_order_id(month: str, symbol: str) -> str:
    # One ID per month and symbol, so a re-run or restart can never buy twice.
    return f"bh-{month}-{symbol}-buy"


def build_top_up_order(
    *, client_order_id: str, symbol: str, qty: Decimal, price: Decimal, cash: Decimal
) -> Order:
    if qty <= 0:
        raise ValueError("Top-up quantity must be positive")
    # Hard guard: never rely on margin buying power.
    if qty * price > cash:
        raise BrokerError("Cash guard: order cost at the last close exceeds available cash")
    return Order(client_order_id=client_order_id, symbol=symbol, qty=qty, side=Side.BUY)
