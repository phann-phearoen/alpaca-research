import argparse
import json
import sqlite3
import sys
from collections.abc import Sequence

import structlog
from pydantic import ValidationError

from alpaca_research.brokers.base import Broker, BrokerError
from alpaca_research.config import LiveTradingDisabledError, Settings
from alpaca_research.logging import configure_logging
from alpaca_research.persistence import Store


def create_broker(settings: Settings, store: Store) -> Broker:
    settings.require_paper()
    if settings.broker == "simulated":
        from alpaca_research.brokers.simulated import SimulatedBroker

        return SimulatedBroker(store)
    from alpaca_research.brokers.alpaca_paper import AlpacaPaperBroker

    return AlpacaPaperBroker(settings, store)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Paper-only account and position inspection")
    parser.add_argument("command", choices=["account"])
    parser.add_argument("--broker", choices=["alpaca", "simulated"])
    args = parser.parse_args(argv)
    configure_logging()
    log = structlog.get_logger()
    try:
        overrides = {} if args.broker is None else {"broker": args.broker}
        settings = Settings(**overrides)
        configure_logging(settings.log_level)
        settings.require_paper()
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
        log.error("account_snapshot_failed", error_type=type(err).__name__)
        print(
            "Account inspection failed. Check mode, paper credentials and connectivity.",
            file=sys.stderr,
        )
        return 1
