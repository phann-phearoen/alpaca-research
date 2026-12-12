from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Literal
from zoneinfo import ZoneInfo

from alpaca_research.alerts import AlertHook
from alpaca_research.brokers.base import Broker, BrokerError, MarketData
from alpaca_research.config import Settings
from alpaca_research.data.bars import Adjustment, BarStore
from alpaca_research.data.calendar import session_close
from alpaca_research.data.ingest import ingest_daily_bars
from alpaca_research.models import Model, MonthlyDecision, utc_timestamp
from alpaca_research.persistence import Store
from alpaca_research.rebalance import build_top_up_order, top_up_client_order_id
from alpaca_research.reconcile import reconcile_orders
from alpaca_research.strategy.baseline import top_up_qty

NEW_YORK = ZoneInfo("America/New_York")
# Daily bars are complete only after the close plus the free plan's 15-minute SIP delay.
DATA_DELAY = timedelta(minutes=20)


def plain(value: Decimal) -> str:
    """Format without storage padding or exponent, e.g. 705.2900 -> 705.29, 750.00 -> 750."""
    return f"{value.normalize():f}"


class RunResult(Model):
    status: Literal["not_trading_day", "before_close", "already_completed", "completed"]
    session_date: date
    summary: str = ""


def run_daily(
    *,
    settings: Settings,
    broker: Broker,
    market_data: MarketData,
    store: Store,
    alerts: AlertHook,
    now: datetime,
    dry_run: bool = False,
) -> RunResult:
    settings.require_paper()
    now = utc_timestamp(now)
    day = now.astimezone(NEW_YORK).date()
    close = session_close(day)
    if close is None:
        return RunResult(status="not_trading_day", session_date=day)
    if now < close + DATA_DELAY:
        return RunResult(status="before_close", session_date=day)
    if store.has_completed_run(day):
        return RunResult(status="already_completed", session_date=day)

    symbol = settings.traded_symbol
    bars = BarStore(settings.data_path, etf_symbols=settings.etf_symbols)
    ingest_daily_bars(
        market_data, bars, settings.etf_symbols, start=settings.history_start, end=now
    )
    last_bar = bars.read(symbol, adjustment=Adjustment.RAW)[-1]
    if last_bar.timestamp.date() != day:
        raise ValueError("Today's daily bar is not available yet")
    price = last_bar.close

    lines = reconcile_orders(broker, store, now)
    account = broker.get_account()
    month = f"{day:%Y-%m}"
    decision = store.get_decision(month)
    if decision is None:
        if any(order.symbol == symbol for order in broker.get_open_orders()):
            lines.append(f"ATTENTION: open {symbol} orders; monthly decision deferred")
        else:
            held = [position for position in broker.get_positions() if position.symbol == symbol]
            held_qty = held[0].qty if held else Decimal("0")
            if held_qty < 0:
                raise BrokerError("Unexpected short position in the traded symbol")
            qty = top_up_qty(
                equity=account.equity,
                cash=account.cash,
                held_qty=held_qty,
                price=price,
                cash_buffer_pct=settings.cash_buffer_pct,
            )
            decision = MonthlyDecision(
                month=month,
                session_date=day,
                symbol=symbol,
                price=price,
                equity=account.equity,
                cash=account.cash,
                held_qty=held_qty,
                buy_qty=qty,
                client_order_id=top_up_client_order_id(month, symbol) if qty > 0 else None,
            )
            if not dry_run:
                store.save_decision(decision)
                store.log_decision(decision.model_dump_json(), now)
            lines.append(f"Monthly decision {month}: buy {qty} {symbol} at close {plain(price)}")

    if (
        decision is not None
        and decision.client_order_id is not None
        and store.get_order(decision.client_order_id) is None
    ):
        order = build_top_up_order(
            client_order_id=decision.client_order_id,
            symbol=symbol,
            qty=decision.buy_qty,
            price=price,
            cash=account.cash,
        )
        if dry_run:
            lines.append(f"Would submit {order.client_order_id}: buy {order.qty} {symbol}")
        else:
            submitted = broker.submit_order(order)
            lines.append(f"Submitted {submitted.client_order_id}: {submitted.status}")

    if account.cash < 0:
        lines.insert(0, "ATTENTION: negative cash, margin is in use")
    prefix = "DRY RUN " if dry_run else ""
    summary = "\n".join(
        [
            f"{prefix}Paper run {day}: {symbol} close {plain(price)}, "
            f"equity {plain(account.equity)}, cash {plain(account.cash)}",
            *lines,
        ]
    )
    if not dry_run:
        store.record_run(day, now, summary)
    alerts.send(summary)
    return RunResult(status="completed", session_date=day, summary=summary)
