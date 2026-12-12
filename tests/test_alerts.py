from unittest.mock import Mock

import pytest
import requests

from alpaca_research.alerts import TelegramAlertHook
from alpaca_research.logging import configure_logging


def test_telegram_posts_message_to_configured_chat() -> None:
    session = Mock()
    session.post.return_value.json.return_value = {"ok": True}
    TelegramAlertHook("test-token", "12345", session=session).send("x" * 5000)
    session.post.assert_called_once_with(
        "https://api.telegram.org/bottest-token/sendMessage",
        json={"chat_id": "12345", "text": "x" * 4096},
        timeout=10,
    )


@pytest.mark.parametrize(
    "failure",
    [
        {"side_effect": requests.ConnectionError("https://api.telegram.org/bottest-token")},
        {"return_value.json.return_value": {"ok": False}},
    ],
)
def test_telegram_failures_are_logged_without_secrets_and_never_raise(
    failure: dict[str, object], capsys: pytest.CaptureFixture[str]
) -> None:
    configure_logging()
    session = Mock()
    session.post.configure_mock(**failure)
    TelegramAlertHook("test-token", "12345", session=session).send("hello")
    error = capsys.readouterr().err
    assert "alert_failed" in error
    assert "test-token" not in error
