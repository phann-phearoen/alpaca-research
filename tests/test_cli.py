import ast
import json
import logging
from pathlib import Path
from unittest.mock import Mock

import pytest

from alpaca_research import cli
from alpaca_research.brokers.base import BrokerError
from alpaca_research.logging import configure_logging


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
    for path in root.rglob("*.py"):
        if path == root / "brokers" / "alpaca_paper.py":
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                assert all(alias.name.split(".")[0] != "alpaca" for alias in node.names), path
            elif isinstance(node, ast.ImportFrom):
                assert (node.module or "").split(".")[0] != "alpaca", path
