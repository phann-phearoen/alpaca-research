from unittest.mock import Mock

import pytest
from pydantic import SecretStr, ValidationError

from alpaca_research.brokers import alpaca_paper
from alpaca_research.cli import create_broker
from alpaca_research.config import LiveTradingDisabledError, Settings
from alpaca_research.persistence import Store


def test_paper_default_and_separate_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PAPER_API_KEY", "test-paper-key")
    monkeypatch.setenv("PAPER_SECRET_KEY", "test-paper-secret")
    monkeypatch.setenv("LIVE_API_KEY", "test-live-key")
    monkeypatch.setenv("LIVE_SECRET_KEY", "test-live-secret")
    settings = Settings()
    assert settings.trading_mode == "paper"
    assert settings.allow_live_trading is False
    assert settings.paper_credentials() == ("test-paper-key", "test-paper-secret")
    for secret in ("test-paper-key", "test-paper-secret", "test-live-key", "test-live-secret"):
        assert secret not in repr(settings)
        assert secret not in settings.model_dump_json()


def test_env_file_and_environment_precedence(monkeypatch: pytest.MonkeyPatch) -> None:
    from pathlib import Path

    Path(".env").write_text("BROKER=simulated\nPAPER_API_KEY=file-key\n", encoding="utf-8")
    monkeypatch.setenv("PAPER_API_KEY", "environment-key")
    settings = Settings()
    assert settings.broker == "simulated"
    assert settings.paper_api_key == SecretStr("environment-key")


def test_live_requires_opt_in() -> None:
    with pytest.raises(ValidationError, match="ALLOW_LIVE_TRADING"):
        Settings(trading_mode="live")


@pytest.mark.parametrize("broker_name", ["alpaca", "simulated"])
def test_live_blocked_even_with_opt_in_before_client_creation(
    broker_name: str, monkeypatch: pytest.MonkeyPatch, store: Store
) -> None:
    constructor = Mock()
    monkeypatch.setattr(alpaca_paper, "TradingClient", constructor)
    settings = Settings.model_validate(
        {
            "trading_mode": "live",
            "allow_live_trading": True,
            "broker": broker_name,
            "live_api_key": "test-live-key",
            "live_secret_key": "test-live-secret",
        }
    )
    with pytest.raises(LiveTradingDisabledError, match="always blocked"):
        create_broker(settings, store)
    with pytest.raises(LiveTradingDisabledError):
        alpaca_paper.AlpacaPaperBroker(settings, store)
    constructor.assert_not_called()


def test_live_credentials_cannot_substitute_for_paper_credentials() -> None:
    settings = Settings(
        live_api_key=SecretStr("test-live-key"), live_secret_key=SecretStr("test-live")
    )
    with pytest.raises(ValueError, match="PAPER_API_KEY"):
        settings.paper_credentials()


def test_traded_symbol_must_be_in_universe() -> None:
    with pytest.raises(ValidationError, match="TRADED_SYMBOL"):
        Settings(traded_symbol="AGG")


def test_telegram_credentials_required_and_hidden(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(ValueError, match="TELEGRAM_BOT_TOKEN"):
        Settings().telegram_credentials()
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "test-telegram-token")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "12345")
    settings = Settings()
    assert settings.telegram_credentials() == ("test-telegram-token", "12345")
    assert "test-telegram-token" not in repr(settings)
    assert "test-telegram-token" not in settings.model_dump_json()
