import ast
import json
import logging
from datetime import date
from pathlib import Path
from unittest.mock import Mock

import pytest

from alpaca_research import cli
from alpaca_research.alerts import LogAlertHook
from alpaca_research.brokers.base import BrokerError
from alpaca_research.logging import configure_logging
from alpaca_research.persistence import Store
from alpaca_research.run import RunResult


def test_simulated_cli_prints_explicit_account_and_positions(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert cli.main(["account", "--broker", "simulated"]) == 0
    output = capsys.readouterr()
    assert json.loads(output.out) == {
        "mode": "paper",
        "broker": "simulated",
        "account": {
            "id": "simulated",
            "currency": "USD",
            "cash": "100000",
            "equity": "100000",
            "buying_power": "100000",
            "status": "ACTIVE",
        },
        "positions": [],
    }
    event = json.loads(output.err.strip())
    assert event["event"] == "account_snapshot"
    assert event["position_count"] == 0
    assert event["timestamp"].endswith("Z")


def test_smoke_test_opens_configured_database_offline(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    database = tmp_path / "trading.sqlite3"
    Store(database).close()
    monkeypatch.setenv("DATABASE_PATH", str(database))

    assert cli.main(["smoke-test"]) == 0

    output = capsys.readouterr()
    assert output.out.strip() == "smoke test passed"
    assert '"event": "smoke_test_passed"' in output.err


def test_missing_credentials_fail_without_success_output(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert cli.main(["account"]) == 1
    output = capsys.readouterr()
    assert output.out == ""
    assert "Account inspection failed" in output.err
    assert '"event": "account_snapshot_failed"' in output.err


def test_live_cli_fails_before_factory_even_with_opt_in(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("TRADING_MODE", "live")
    monkeypatch.setenv("ALLOW_LIVE_TRADING", "true")
    factory = Mock()
    monkeypatch.setattr(cli, "create_broker", factory)
    assert cli.main(["account", "--broker", "simulated"]) == 1
    factory.assert_not_called()
    output = capsys.readouterr()
    assert output.out == ""
    assert "LiveTradingDisabledError" in output.err


def test_error_logs_never_include_secret_exception_text(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("PAPER_API_KEY", "test-secret-key")
    monkeypatch.setenv("PAPER_SECRET_KEY", "test-secret-value")
    factory = Mock(side_effect=BrokerError("test-secret-key test-secret-value"))
    monkeypatch.setattr(cli, "create_broker", factory)
    assert cli.main(["account"]) == 1
    output = capsys.readouterr()
    assert output.out == ""
    assert "test-secret" not in output.err
    assert "BrokerError" in output.err


def test_no_order_commands(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as error:
        cli.main(["submit-order"])
    assert error.value.code == 2
    assert capsys.readouterr().out == ""


def test_http_debug_logging_is_disabled(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging("DEBUG")
    for name in ("alpaca", "urllib3", "requests"):
        logging.getLogger(name).debug("test-secret-auth-header")
    assert "test-secret" not in capsys.readouterr().err


def test_broker_sdk_imports_stay_inside_adapter() -> None:
    root = Path(cli.__file__).parent
    adapters = {root / "brokers" / "alpaca_paper.py", root / "brokers" / "alpaca_data.py"}
    for path in root.rglob("*.py"):
        if path in adapters:
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                assert all(alias.name.split(".")[0] != "alpaca" for alias in node.names), path
            elif isinstance(node, ast.ImportFrom):
                assert (node.module or "").split(".")[0] != "alpaca", path


def paper_and_telegram_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PAPER_API_KEY", "test-paper-key")
    monkeypatch.setenv("PAPER_SECRET_KEY", "test-paper-secret")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "test-telegram-token")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "12345")


@pytest.mark.parametrize(
    "env",
    [
        {"BROKER": "simulated", "TELEGRAM_BOT_TOKEN": "t", "TELEGRAM_CHAT_ID": "1"},
        {"PAPER_API_KEY": "k", "PAPER_SECRET_KEY": "s"},
    ],
)
def test_run_daily_setup_requires_alpaca_and_telegram(
    env: dict[str, str], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    factory = Mock()
    monkeypatch.setattr(cli, "create_broker", factory)
    assert cli.main(["run-daily"]) == 1
    factory.assert_not_called()
    output = capsys.readouterr()
    assert output.out == ""
    assert "Daily run setup failed" in output.err


def test_run_daily_failure_sends_alert_without_exception_text(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    paper_and_telegram_env(monkeypatch)
    hook = Mock()
    telegram = Mock(return_value=hook)
    monkeypatch.setattr(cli, "TelegramAlertHook", telegram)
    monkeypatch.setattr(cli, "create_broker", Mock())
    monkeypatch.setattr(cli, "create_market_data", Mock())
    monkeypatch.setattr(cli, "run_daily", Mock(side_effect=BrokerError("test-paper-secret")))
    assert cli.main(["run-daily"]) == 1
    hook.send.assert_called_once_with("Paper run FAILED: BrokerError. Check the logs.")
    telegram.assert_called_once_with("test-telegram-token", "12345")
    assert "test-paper-secret" not in capsys.readouterr().err


def test_run_daily_dry_run_logs_alerts_instead_of_telegram(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("PAPER_API_KEY", "test-paper-key")
    monkeypatch.setenv("PAPER_SECRET_KEY", "test-paper-secret")
    monkeypatch.setattr(cli, "create_broker", Mock())
    monkeypatch.setattr(cli, "create_market_data", Mock())
    run = Mock(return_value=RunResult(status="not_trading_day", session_date=date(2026, 12, 5)))
    monkeypatch.setattr(cli, "run_daily", run)
    assert cli.main(["run-daily", "--dry-run"]) == 0
    assert isinstance(run.call_args.kwargs["alerts"], LogAlertHook)
    assert run.call_args.kwargs["dry_run"] is True
    assert json.loads(capsys.readouterr().out) == {
        "status": "not_trading_day",
        "session_date": "2026-12-05",
        "summary": "",
    }


def test_dry_run_flag_only_applies_to_run_daily() -> None:
    with pytest.raises(SystemExit) as error:
        cli.main(["account", "--dry-run"])
    assert error.value.code == 2


def telegram_mock(monkeypatch: pytest.MonkeyPatch) -> Mock:
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "test-telegram-token")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "12345")
    hook = Mock()
    monkeypatch.setattr(cli, "TelegramAlertHook", Mock(return_value=hook))
    return hook


def test_backup_db_writes_copy_without_alert(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    hook = telegram_mock(monkeypatch)
    database = tmp_path / "var" / "trading.sqlite3"
    Store(database).close()
    monkeypatch.setenv("DATABASE_PATH", str(database))

    assert cli.main(["backup-db", "--dest", str(tmp_path / "backups")]) == 0

    backup = Path(json.loads(capsys.readouterr().out)["backup"])
    assert backup.parent == tmp_path / "backups"
    assert backup.exists()
    hook.send.assert_not_called()


def test_backup_db_failure_alerts_and_never_creates_database(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    hook = telegram_mock(monkeypatch)
    database = tmp_path / "missing.sqlite3"
    monkeypatch.setenv("DATABASE_PATH", str(database))

    assert cli.main(["backup-db", "--dest", str(tmp_path / "backups")]) == 1

    hook.send.assert_called_once_with("Database backup FAILED: OperationalError. Check the logs.")
    assert not database.exists()
    output = capsys.readouterr()
    assert output.out == ""
    assert "Database backup failed" in output.err


def test_backup_db_requires_telegram(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["backup-db", "--dest", str(tmp_path / "backups")]) == 1
    output = capsys.readouterr()
    assert output.out == ""
    assert "backup-db setup failed" in output.err


def test_notify_sends_message(monkeypatch: pytest.MonkeyPatch) -> None:
    hook = telegram_mock(monkeypatch)
    assert cli.main(["notify", "--message", "Off-site backup FAILED"]) == 0
    hook.send.assert_called_once_with("Off-site backup FAILED")


@pytest.mark.parametrize(
    "argv",
    [
        ["backup-db"],
        ["account", "--dest", "backups"],
        ["backup-db", "--dest", "backups", "--keep", "0"],
        ["notify"],
        ["account", "--message", "hello"],
    ],
)
def test_backup_and_notify_arguments_are_validated(argv: list[str]) -> None:
    with pytest.raises(SystemExit) as error:
        cli.main(argv)
    assert error.value.code == 2
