from datetime import datetime
from decimal import Decimal

from alpaca_research.brokers.base import Broker, BrokerError, check_idempotency
from alpaca_research.models import Fill
from alpaca_research.persistence import Store

TERMINAL_STATUSES = frozenset({"filled", "canceled", "expired", "rejected", "replaced"})
PROBLEM_STATUSES = frozenset({"canceled", "expired", "rejected"})
PRICE_STEP = Decimal("0.000001")


def reconcile_orders(broker: Broker, store: Store, now: datetime) -> list[str]:
    """Refresh unfinished orders and record one aggregated fill per increase in filled quantity."""
    messages = []
    for stored in store.get_orders():
        if stored.status in TERMINAL_STATUSES or stored.id is None:
            continue
        fresh = broker.get_order(stored.id)
        check_idempotency(fresh, stored)
        if fresh.id != stored.id:
            raise BrokerError("Broker returned a different order")
        recorded = [fill for fill in store.get_fills() if fill.order_id == stored.id]
        recorded_qty = sum((fill.qty for fill in recorded), Decimal("0"))
        delta = fresh.filled_qty - recorded_qty
        if delta < 0:
            raise BrokerError("Broker reports less filled quantity than already recorded")
        if delta == 0:
            store.save_order(fresh)
        else:
            if fresh.filled_avg_price is None:
                raise BrokerError("Filled order is missing its average price")
            recorded_cost = sum((fill.qty * fill.price for fill in recorded), Decimal("0"))
            total_cost = fresh.filled_qty * fresh.filled_avg_price
            fill = Fill(
                id=f"{stored.id}:{fresh.filled_qty}",
                order_id=stored.id,
                symbol=fresh.symbol,
                side=fresh.side,
                qty=delta,
                price=((total_cost - recorded_cost) / delta).quantize(PRICE_STEP),
                timestamp=fresh.updated_at or now,
            )
            store.record_execution(fresh, fill)
            messages.append(
                f"Filled {fill.qty} {fill.symbol} {fill.side} at {fill.price} "
                f"({fresh.client_order_id})"
            )
        if fresh.status in PROBLEM_STATUSES:
            messages.append(f"ATTENTION: order {fresh.client_order_id} is {fresh.status}")
    return messages
