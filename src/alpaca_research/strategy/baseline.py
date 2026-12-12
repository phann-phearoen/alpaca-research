"""Buy and hold: top up to the target weight with whole shares, never sell."""

from decimal import Decimal


def top_up_qty(
    *, equity: Decimal, cash: Decimal, held_qty: Decimal, price: Decimal, cash_buffer_pct: Decimal
) -> Decimal:
    if price <= 0 or held_qty < 0 or not 0 <= cash_buffer_pct < 100:
        raise ValueError("Price must be positive, holdings long-only and the buffer below 100%")
    target_value = equity * (1 - cash_buffer_pct / 100)
    shortfall = target_value - held_qty * price
    if shortfall <= 0 or cash <= 0:
        return Decimal("0")
    return min(shortfall // price, cash // price)
