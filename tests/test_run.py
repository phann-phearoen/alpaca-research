from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from unittest.mock import Mock

import pytest

from alpaca_research.brokers.base import BrokerError
from alpaca_research.brokers.simulated import SimulatedBroker, StaticMarketData
from alpaca_research.config import LiveTradingDisabledError, Settings
from alpaca_research.data.bars import Adjustment, DailyBar
from alpaca_research.models import MonthlyDecision, Order, Side
from alpaca_research.persistence import Store
from alpaca_research.run import run_daily
from tests.helpers import adjusted, daily_bar

DEC_1 = datetime(2026, 12, 1, 22, 30, tzinfo=UTC)
DEC_2 = datetime(2026, 12, 2, 22, 30, tzinfo=UTC)
BARS = [
    daily_bar(date(2026, 11, 30), "740"),
    daily_bar(date(2026, 12, 1), "745.76"),
    daily_bar(date(2026, 12, 2), "750"),
]


class RecordingAlerts:
    def __init__(self) -> None:
        self.messages: list[str] = []

    def send(self, message: str) -> None:
        self.messages.append(message)


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        broker="simulated",
        etf_symbols=("SPY",),
        data_path=tmp_path / "data",
        history_start=date(2026, 11, 30),
    )


def market(bars: list[DailyBar] = BARS) -> StaticMarketData:
    return StaticMarketData(
        {Adjustment.RAW: bars, Adjustment.SPLIT_DIVIDEND: [adjusted(bar) for bar in bars]}
    )


def run(
    settings: Settings,
    broker: SimulatedBroker,
    store: Store,
    alerts: RecordingAlerts,
    now: datetime,
    *,
    dry_run: bool = False,
    bars: list[DailyBar] = BARS,
) -> str:
    result = run_daily(
        settings=settings,
        broker=broker,
        market_data=market(bars),
        store=store,
        alerts=alerts,
        now=now,
        dry_run=dry_run,
    )
    return result.status


def test_monthly_top_up_is_submitted_once_and_later_runs_only_report(
    settings: Settings, store: Store
) -> None:
    broker = SimulatedBroker(store)
    alerts = RecordingAlerts()
    assert run(settings, broker, store, alerts, DEC_1) == "completed"
    assert alerts.messages == [
        "Paper run 2026-12-01: SPY close 745.76, equity 100000, cash 100000\n"
        "Monthly decision 2026-12: buy 127 SPY at close 745.76\n"
        "Submitted bh-2026-12-SPY-buy: accepted"
    ]
    [order] = broker.get_open_orders()
    assert (order.client_order_id, order.qty, order.side) == (
        "bh-2026-12-SPY-buy",
        Decimal("127"),
        Side.BUY,
    )
    decision = store.get_decision("2026-12")
    assert decision is not None and decision.buy_qty == Decimal("127")
    assert len(store.get_decisions()) == 1

    assert run(settings, broker, store, alerts, DEC_1 + timedelta(hours=1)) == "already_completed"
    assert len(alerts.messages) == 1

    assert order.id is not None and order.submitted_at is not None
    broker.fill_order(
        order.id, price=Decimal("746"), timestamp=order.submitted_at + timedelta(minutes=1)
    )
    assert run(settings, broker, store, alerts, DEC_2) == "completed"
    # 127 x 746 = 94,742 spent; no second order in the same month.
    assert alerts.messages[-1] == "Paper run 2026-12-02: SPY close 750, equity 100000, cash 5258"
    assert [o.client_order_id for o in store.get_orders()] == ["bh-2026-12-SPY-buy"]


@pytest.mark.parametrize(
    ("now", "status"),
    [
        (datetime(2026, 12, 1, 21, 10, tzinfo=UTC), "before_close"),
        (datetime(2026, 12, 5, 22, 30, tzinfo=UTC), "not_trading_day"),
    ],
)
def test_gates_skip_before_touching_data_or_broker(
    now: datetime, status: str, settings: Settings, store: Store
) -> None:
    broker = Mock()
    result = run_daily(
        settings=settings,
        broker=broker,
        market_data=Mock(),
        store=store,
        alerts=RecordingAlerts(),
        now=now,
    )
    assert result.status == status
    assert broker.mock_calls == []
    assert not settings.data_path.exists()


def test_dry_run_plans_without_saving_or_submitting(settings: Settings, store: Store) -> None:
    broker = SimulatedBroker(store)
    alerts = RecordingAlerts()
    assert run(settings, broker, store, alerts, DEC_1, dry_run=True) == "completed"
    assert alerts.messages[0].startswith("DRY RUN Paper run 2026-12-01")
    assert alerts.messages[0].endswith("Would submit bh-2026-12-SPY-buy: buy 127 SPY")
    assert broker.get_open_orders() == []
    assert store.get_decision("2026-12") is None
    assert not store.has_completed_run(date(2026, 12, 1))


def test_missing_todays_bar_fails_before_any_order(settings: Settings, store: Store) -> None:
    broker = SimulatedBroker(store)
    alerts = RecordingAlerts()
    with pytest.raises(ValueError, match="not available yet"):
        run(settings, broker, store, alerts, DEC_1, bars=BARS[:1])
    assert store.get_orders() == []
    assert not store.has_completed_run(date(2026, 12, 1))


def test_open_orders_defer_the_monthly_decision(settings: Settings, store: Store) -> None:
    broker = SimulatedBroker(store)
    broker.submit_order(
        Order(client_order_id="manual-1", symbol="SPY", qty=Decimal("1"), side=Side.BUY)
    )
    alerts = RecordingAlerts()
    assert run(settings, broker, store, alerts, DEC_1) == "completed"
    assert "ATTENTION: open SPY orders; monthly decision deferred" in alerts.messages[0]
    assert store.get_decision("2026-12") is None


def test_saved_decision_is_resubmitted_after_restart_with_cash_guard(
    settings: Settings, store: Store
) -> None:
    decision = MonthlyDecision(
        month="2026-12",
        session_date=date(2026, 12, 1),
        symbol="SPY",
        price=Decimal("745.76"),
        equity=Decimal("100000"),
        cash=Decimal("100000"),
        held_qty=Decimal("0"),
        buy_qty=Decimal("127"),
        client_order_id="bh-2026-12-SPY-buy",
    )
    store.save_decision(decision)
    broker = SimulatedBroker(store, starting_cash=Decimal("90000"))
    # 127 x 750 = 95,250 exceeds the 90,000 cash now available: refuse rather than borrow.
    with pytest.raises(BrokerError, match="Cash guard"):
        run(settings, broker, store, RecordingAlerts(), DEC_2)
    assert store.get_orders() == []


def test_live_mode_is_blocked_before_any_work(store: Store) -> None:
    settings = Settings(trading_mode="live", allow_live_trading=True, broker="simulated")
    broker = Mock()
    with pytest.raises(LiveTradingDisabledError):
        run_daily(
            settings=settings,
            broker=broker,
            market_data=Mock(),
            store=store,
            alerts=RecordingAlerts(),
            now=DEC_1,
        )
    assert broker.mock_calls == []
