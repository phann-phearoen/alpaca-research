from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Literal, Self

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class LiveTradingDisabledError(RuntimeError):
    pass


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="forbid",
        frozen=True,
        hide_input_in_errors=True,
    )

    trading_mode: Literal["paper", "live"] = "paper"
    allow_live_trading: bool = False
    broker: Literal["alpaca", "simulated"] = "alpaca"
    paper_api_key: SecretStr | None = Field(default=None, repr=False, exclude=True)
    paper_secret_key: SecretStr | None = Field(default=None, repr=False, exclude=True)
    live_api_key: SecretStr | None = Field(default=None, repr=False, exclude=True)
    live_secret_key: SecretStr | None = Field(default=None, repr=False, exclude=True)
    database_path: Path = Path("var/paper/trading.sqlite3")
    data_path: Path = Path("var/data")
    etf_symbols: tuple[str, ...] = ("SPY", "QQQ", "IWM")
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    traded_symbol: str = "SPY"
    cash_buffer_pct: Decimal = Field(default=Decimal("5"), ge=0, lt=100, allow_inf_nan=False)
    history_start: date = date(2016, 1, 1)
    telegram_bot_token: SecretStr | None = Field(default=None, repr=False, exclude=True)
    telegram_chat_id: str | None = Field(default=None, repr=False, exclude=True)

    @model_validator(mode="after")
    def validate_live_opt_in(self) -> Self:
        if self.trading_mode == "live" and not self.allow_live_trading:
            raise ValueError("Live mode requires ALLOW_LIVE_TRADING=true")
        if self.traded_symbol not in self.etf_symbols:
            raise ValueError("TRADED_SYMBOL must be one of ETF_SYMBOLS")
        return self

    def require_paper(self) -> None:
        if self.trading_mode != "paper":
            raise LiveTradingDisabledError("Live trading is not implemented and is always blocked")

    def paper_credentials(self) -> tuple[str, str]:
        self.require_paper()
        if (
            self.paper_api_key is None
            or not self.paper_api_key.get_secret_value().strip()
            or self.paper_secret_key is None
            or not self.paper_secret_key.get_secret_value().strip()
        ):
            raise ValueError(
                "PAPER_API_KEY and PAPER_SECRET_KEY are required for the Alpaca adapter"
            )
        return self.paper_api_key.get_secret_value(), self.paper_secret_key.get_secret_value()

    def telegram_credentials(self) -> tuple[str, str]:
        token = self.telegram_bot_token.get_secret_value() if self.telegram_bot_token else ""
        chat_id = self.telegram_chat_id or ""
        if not token.strip() or not chat_id.strip():
            raise ValueError("TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID are required for run-daily")
        return token, chat_id
