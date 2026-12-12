import argparse
import json
import sqlite3
import sys
from collections.abc import Sequence
from datetime import UTC, datetime

import structlog
from pydantic import ValidationError

from alpaca_research.alerts import AlertHook, LogAlertHook, TelegramAlertHook
from alpaca_research.brokers.base import Broker, BrokerError, MarketData
from alpaca_research.config import LiveTradingDisabledError, Settings
from alpaca_research.logging import configure_logging
from alpaca_research.persistence import Store
from alpaca_research.run import run_daily


def create_broker(settings: Settings, store: Store) -> Broker:
    settings.require_paper()
    if settings.broker == "simulated":
        from alpaca_research.brokers.simulated import SimulatedBroker

        return SimulatedBroker(store)
    from alpaca_research.brokers.alpaca_paper import AlpacaPaperBroker

    return AlpacaPaperBroker(settings, store)


def create_market_data(settings: Settings) -> MarketData:
    settings.require_paper()
    from alpaca_research.brokers.alpaca_data import AlpacaDailyBars

    return AlpacaDailyBars(settings)


def create_alert_hook(settings: Settings, *, dry_run: bool) -> AlertHook:
    if dry_run:
        return LogAlertHook()
    token, chat_id = settings.telegram_credentials()
    return TelegramAlertHook(token, chat_id)


def daily(settings: Settings, *, dry_run: bool) -> int:
    log = structlog.get_logger()
    settings.require_paper()
    if settings.broker != "alpaca":
        raise ValueError("run-daily requires BROKER=alpaca")
    alerts = create_alert_hook(settings, dry_run=dry_run)
    try:
        with Store(settings.database_path) as store:
            result = run_daily(
                settings=settings,
                broker=create_broker(settings, store),
                market_data=create_market_data(settings),
                store=store,
                alerts=alerts,
                now=datetime.now(UTC),
                dry_run=dry_run,
            )
    except Exception as err:
        # Unattended job: alert on any failure, but never include exception text.
        log.error("daily_run_failed", error_type=type(err).__name__)
        alerts.send(f"Paper run FAILED: {type(err).__name__}. Check the logs.")
        print("Daily run failed. See the logs.", file=sys.stderr)
        return 1
    print(json.dumps(result.model_dump(mode="json"), indent=2))
    log.info("daily_run", status=result.status, dry_run=dry_run)
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Paper-only trading commands")
    parser.add_argument("command", choices=["account", "run-daily"])
    parser.add_argument("--broker", choices=["alpaca", "simulated"])
    parser.add_argument(
        "--dry-run", action="store_true", help="run-daily: plan orders without submitting"
    )
    args = parser.parse_args(argv)
    if args.dry_run and args.command != "run-daily":
        parser.error("--dry-run only applies to run-daily")
    configure_logging()
    log = structlog.get_logger()
    try:
        overrides = {} if args.broker is None else {"broker": args.broker}
        settings = Settings(**overrides)
        configure_logging(settings.log_level)
        settings.require_paper()
        if args.command == "run-daily":
            return daily(settings, dry_run=args.dry_run)
        with Store(settings.database_path) as store:
            broker = create_broker(settings, store)
            account = broker.get_account()
            positions = broker.get_positions()
        print(
            json.dumps(
                {
                    "mode": settings.trading_mode,
                    "broker": settings.broker,
                    "account": account.model_dump(mode="json"),
                    "positions": [position.model_dump(mode="json") for position in positions],
                },
                indent=2,
            )
        )
        log.info("account_snapshot", broker=settings.broker, position_count=len(positions))
        return 0
    except (
        ValidationError,
        ValueError,
        LiveTradingDisabledError,
        BrokerError,
        OSError,
        sqlite3.Error,
    ) as err:
        # Exception text and tracebacks may contain credentials or raw broker responses.
        if args.command == "run-daily":
            log.error("daily_run_setup_failed", error_type=type(err).__name__)
            print(
                "Daily run setup failed. Check mode, broker, paper and Telegram credentials.",
                file=sys.stderr,
            )
            return 1
        log.error("account_snapshot_failed", error_type=type(err).__name__)
        print(
            "Account inspection failed. Check mode, paper credentials and connectivity.",
            file=sys.stderr,
        )
        return 1
