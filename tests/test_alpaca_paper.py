from datetime import UTC, datetime, timedelta
from decimal import Decimal
from unittest.mock import MagicMock, Mock, create_autospec
from uuid import UUID

import pytest
from alpaca.common.exceptions import APIError
from alpaca.data.enums import Adjustment as AlpacaAdjustment
from alpaca.data.enums import DataFeed
from alpaca.data.historical import StockHistoricalDataClient
from alpaca.data.models import BarSet
from alpaca.trading.client import TradingClient
from alpaca.trading.enums import OrderSide, QueryOrderStatus, TimeInForce
from alpaca.trading.models import Order as AlpacaOrder
from alpaca.trading.models import Position as AlpacaPosition
from alpaca.trading.models import TradeAccount
from pydantic import SecretStr
from requests import HTTPError, Response
from requests.exceptions import Timeout

from alpaca_research.brokers import alpaca_data, alpaca_paper
from alpaca_research.brokers.base import BrokerError, IdempotencyConflictError
from alpaca_research.config import LiveTradingDisabledError, Settings
from alpaca_research.data.bars import Adjustment, DailyBar
from alpaca_research.models import Order, Side
from alpaca_research.persistence import Store

ORDER_ID = UUID("00000000-0000-0000-0000-000000000001")
NOW = datetime(2026, 12, 1, tzinfo=UTC)


def sdk_order(**changes: object) -> AlpacaOrder:
    return AlpacaOrder.model_validate(
        {
            "id": ORDER_ID,
            "client_order_id": "buy-1",
            "created_at": NOW,
            "updated_at": NOW,
            "submitted_at": NOW,
            "symbol": "SPY",
            "qty": "10",
            "filled_qty": "0",
            "order_class": "simple",
            "type": "market",
            "side": "buy",
            "time_in_force": "day",
            "status": "accepted",
            "extended_hours": False,
            **changes,
        }
    )


def sdk_position(*, qty: str = "10", side: str = "long") -> AlpacaPosition:
    return AlpacaPosition.model_validate(
        {
            "asset_id": ORDER_ID,
            "symbol": "SPY",
            "exchange": "ARCA",
            "asset_class": "us_equity",
            "qty": qty,
            "side": side,
            "avg_entry_price": "100.50",
            "market_value": "1010" if side == "long" else "-1010",
            "cost_basis": "1005",
            "unrealized_pl": "5",
        }
    )


def api_error(status: int) -> APIError:
    response = Response()
    response.status_code = status
    # The pinned SDK does not annotate this constructor.
    return APIError(  # type: ignore[no-untyped-call]
        '{"code": 1, "message": "test broker error"}', HTTPError(response=response)
    )


def new_order() -> Order:
    return Order(client_order_id="buy-1", symbol="SPY", qty=Decimal("10"), side=Side.BUY)


@pytest.fixture
def adapter(
    monkeypatch: pytest.MonkeyPatch, store: Store
) -> tuple[alpaca_paper.AlpacaPaperBroker, MagicMock]:
    client = create_autospec(TradingClient, instance=True)
    constructor = Mock(return_value=client)
    monkeypatch.setattr(alpaca_paper, "TradingClient", constructor)
    settings = Settings(
        paper_api_key=SecretStr("test-paper-key"),
        paper_secret_key=SecretStr("test-paper-secret"),
    )
    broker = alpaca_paper.AlpacaPaperBroker(settings, store)
    constructor.assert_called_once_with(
        "test-paper-key", "test-paper-secret", paper=True, raw_data=False
    )
    client.get_all_positions.return_value = []
    client.get_orders.return_value = []
    client.get_order_by_client_id.side_effect = api_error(404)
    client.submit_order.return_value = sdk_order()
    return broker, client


def test_account_and_signed_position_normalization(
    adapter: tuple[alpaca_paper.AlpacaPaperBroker, MagicMock],
) -> None:
    broker, client = adapter
    client.get_account.return_value = TradeAccount.model_validate(
        {
            "id": ORDER_ID,
            "account_number": "test-account",
            "status": "ACTIVE",
            "currency": "USD",
            "cash": "1000.12",
            "equity": "2010.12",
            "buying_power": "1000.12",
        }
    )
    assert broker.get_account().cash == Decimal("1000.12")
    assert broker.get_account().equity == Decimal("2010.12")
    client.get_all_positions.return_value = [sdk_position(qty="2.5", side="short")]
    position = broker.get_positions()[0]
    assert position.qty == Decimal("-2.5")
    assert position.avg_entry_price == Decimal("100.50")
    assert position.market_value == Decimal("-1010")
    assert position.unrealized_pl == Decimal("5")


def test_submission_uses_verified_request_and_persists(
    adapter: tuple[alpaca_paper.AlpacaPaperBroker, MagicMock], store: Store
) -> None:
    broker, client = adapter
    order = broker.submit_order(new_order())
    assert order.id == str(ORDER_ID)
    assert order.qty == Decimal("10")
    assert order.status == "accepted"
    assert order.submitted_at == NOW
    assert store.get_order("buy-1") == order
    client.get_order_by_client_id.assert_called_once_with("buy-1")
    client.submit_order.assert_called_once()
    payload = client.submit_order.call_args.kwargs["order_data"]
    assert payload.symbol == "SPY"
    assert payload.qty == 10.0
    assert payload.side == OrderSide.BUY
    assert payload.time_in_force == TimeInForce.DAY
    assert payload.client_order_id == "buy-1"
    assert payload.extended_hours is None


def test_remote_idempotency_and_conflicting_payload(
    adapter: tuple[alpaca_paper.AlpacaPaperBroker, MagicMock], store: Store
) -> None:
    broker, client = adapter
    client.get_order_by_client_id.side_effect = None
    client.get_order_by_client_id.return_value = sdk_order(
        status="filled", filled_qty="10", filled_avg_price="100.25"
    )
    assert broker.submit_order(new_order()).filled_avg_price == Decimal("100.25")
    client.submit_order.assert_not_called()
    assert len(store.get_orders()) == 1
    with pytest.raises(IdempotencyConflictError):
        broker.submit_order(
            Order(client_order_id="buy-1", symbol="SPY", qty=Decimal("11"), side=Side.BUY)
        )
    client.submit_order.assert_not_called()


def test_stored_order_missing_remotely_is_not_resubmitted(
    adapter: tuple[alpaca_paper.AlpacaPaperBroker, MagicMock], store: Store
) -> None:
    broker, client = adapter
    store.save_order(alpaca_paper.normalize_order(sdk_order()))
    with pytest.raises(BrokerError, match="refusing to resubmit"):
        broker.submit_order(new_order())
    client.submit_order.assert_not_called()


def test_remote_lookup_with_wrong_client_id_is_rejected(
    adapter: tuple[alpaca_paper.AlpacaPaperBroker, MagicMock], store: Store
) -> None:
    broker, client = adapter
    client.get_order_by_client_id.side_effect = None
    client.get_order_by_client_id.return_value = sdk_order(client_order_id="wrong-id")
    with pytest.raises(IdempotencyConflictError, match="different client"):
        broker.submit_order(new_order())
    client.submit_order.assert_not_called()
    assert store.get_orders() == []


@pytest.mark.parametrize("status", [401, 403, 429, 500])
def test_lookup_errors_are_not_treated_as_absent(
    status: int, adapter: tuple[alpaca_paper.AlpacaPaperBroker, MagicMock]
) -> None:
    broker, client = adapter
    client.get_order_by_client_id.side_effect = api_error(status)
    with pytest.raises(BrokerError, match=f"HTTP {status}"):
        broker.submit_order(new_order())
    client.submit_order.assert_not_called()


def test_timeout_never_retries_submission(
    adapter: tuple[alpaca_paper.AlpacaPaperBroker, MagicMock], store: Store
) -> None:
    broker, client = adapter
    client.submit_order.side_effect = Timeout("test-secret-must-not-be-exposed")
    with pytest.raises(BrokerError, match="transport") as error:
        broker.submit_order(new_order())
    assert "test-secret" not in str(error.value)
    assert client.submit_order.call_count == 1
    assert store.get_orders() == []


def test_sell_reservation_counts_only_remaining_quantity(
    adapter: tuple[alpaca_paper.AlpacaPaperBroker, MagicMock],
) -> None:
    broker, client = adapter
    client.get_all_positions.return_value = [sdk_position()]
    client.get_orders.return_value = [
        sdk_order(
            client_order_id="existing-sell",
            side="sell",
            qty="7",
            filled_qty="2",
            filled_avg_price="100",
            status="partially_filled",
        )
    ]
    with pytest.raises(BrokerError, match="unreserved"):
        broker.submit_order(
            Order(client_order_id="sell-1", symbol="SPY", qty=Decimal("6"), side=Side.SELL)
        )
    client.submit_order.assert_not_called()
    client.submit_order.return_value = sdk_order(client_order_id="sell-2", side="sell", qty="5")
    accepted = broker.submit_order(
        Order(client_order_id="sell-2", symbol="SPY", qty=Decimal("5"), side=Side.SELL)
    )
    assert accepted.qty == Decimal("5")
    assert accepted.side == Side.SELL


def test_open_orders_and_cancel_use_correct_sdk_methods(
    adapter: tuple[alpaca_paper.AlpacaPaperBroker, MagicMock],
) -> None:
    broker, client = adapter
    client.get_orders.return_value = [sdk_order()]
    assert broker.get_open_orders()[0].id == str(ORDER_ID)
    params = client.get_orders.call_args.kwargs["filter"]
    assert params.status == QueryOrderStatus.OPEN
    assert params.limit == 500
    broker.cancel_order(str(ORDER_ID))
    client.cancel_order_by_id.assert_called_once_with(str(ORDER_ID))


def test_truncated_or_incomplete_responses_fail_explicitly(
    adapter: tuple[alpaca_paper.AlpacaPaperBroker, MagicMock],
) -> None:
    broker, client = adapter
    client.get_orders.return_value = [sdk_order()] * 500
    with pytest.raises(BrokerError, match="incomplete"):
        broker.get_open_orders()
    client.get_account.return_value = TradeAccount.model_validate(
        {"id": ORDER_ID, "account_number": "test-account", "status": "ACTIVE"}
    )
    with pytest.raises(BrokerError, match="missing"):
        broker.get_account()
    with pytest.raises(BrokerError, match="required fields"):
        alpaca_paper.normalize_order(sdk_order(filled_qty=None))
    assert alpaca_paper.normalize_order(sdk_order(filled_avg_price="0")).filled_avg_price == 0


def test_invalid_submission_does_not_call_sdk(
    adapter: tuple[alpaca_paper.AlpacaPaperBroker, MagicMock],
) -> None:
    broker, client = adapter
    with pytest.raises(ValueError, match="whole-share"):
        broker.submit_order(
            Order(client_order_id="fractional", symbol="SPY", qty=Decimal("0.5"), side=Side.BUY)
        )
    client.get_order_by_client_id.assert_not_called()
    client.submit_order.assert_not_called()


def test_operation_guard_runs_before_order_sdk_call(
    adapter: tuple[alpaca_paper.AlpacaPaperBroker, MagicMock],
) -> None:
    broker, client = adapter
    # Simulate future wiring accidentally replacing settings after construction.
    broker._settings = Settings(trading_mode="live", allow_live_trading=True)
    with pytest.raises(LiveTradingDisabledError):
        broker.submit_order(new_order())
    with pytest.raises(LiveTradingDisabledError):
        broker.cancel_order(str(ORDER_ID))
    client.submit_order.assert_not_called()
    client.cancel_order_by_id.assert_not_called()


def test_get_order_uses_order_id_lookup(
    adapter: tuple[alpaca_paper.AlpacaPaperBroker, MagicMock],
) -> None:
    broker, client = adapter
    client.get_order_by_id.return_value = sdk_order(
        status="filled", filled_qty="10", filled_avg_price="745.80"
    )
    order = broker.get_order(str(ORDER_ID))
    client.get_order_by_id.assert_called_once_with(str(ORDER_ID))
    assert (order.status, order.filled_qty, order.filled_avg_price, order.updated_at) == (
        "filled",
        Decimal("10"),
        Decimal("745.80"),
        NOW,
    )


def test_daily_bars_request_and_normalization(monkeypatch: pytest.MonkeyPatch) -> None:
    client = create_autospec(StockHistoricalDataClient, instance=True)
    client.get_stock_bars.return_value = BarSet(
        {
            "SPY": [
                {
                    "t": "2026-12-01T05:00:00Z",
                    "o": 745.0,
                    "h": 747.5,
                    "l": 744.1,
                    "c": 745.76,
                    "v": 50768534.0,
                    "n": 1,
                    "vw": 745.5,
                }
            ]
        }
    )
    constructor = Mock(return_value=client)
    monkeypatch.setattr(alpaca_data, "StockHistoricalDataClient", constructor)
    settings = Settings(
        paper_api_key=SecretStr("test-paper-key"), paper_secret_key=SecretStr("test-paper-secret")
    )
    source = alpaca_data.AlpacaDailyBars(settings)
    constructor.assert_called_once_with("test-paper-key", "test-paper-secret", raw_data=False)
    start = datetime(2016, 1, 1, tzinfo=UTC)
    future = datetime.now(UTC) + timedelta(days=1)
    bars = source.get_daily_bars(["SPY", "QQQ"], start, future, Adjustment.SPLIT_DIVIDEND)
    request = client.get_stock_bars.call_args.args[0]
    assert request.symbol_or_symbols == ["SPY", "QQQ"]
    assert request.adjustment == AlpacaAdjustment.ALL
    assert request.feed == DataFeed.SIP
    assert str(request.timeframe) == "1Day"
    # The SDK stores request times as naive UTC.
    assert request.end.replace(tzinfo=UTC) <= datetime.now(UTC) - timedelta(minutes=16)
    assert bars == {
        "SPY": [
            DailyBar(
                symbol="SPY",
                timestamp=datetime(2026, 12, 1, 5, tzinfo=UTC),
                open=Decimal("745.0"),
                high=Decimal("747.5"),
                low=Decimal("744.1"),
                close=Decimal("745.76"),
                volume=Decimal("50768534.0"),
            )
        ],
        "QQQ": [],
    }


def test_data_adapter_is_blocked_in_live_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    constructor = Mock()
    monkeypatch.setattr(alpaca_data, "StockHistoricalDataClient", constructor)
    settings = Settings(trading_mode="live", allow_live_trading=True)
    with pytest.raises(LiveTradingDisabledError):
        alpaca_data.AlpacaDailyBars(settings)
    constructor.assert_not_called()
