"""Alert delivery. Sending never raises, so a broken alert channel cannot stop a run."""

from typing import Protocol

import requests
import structlog

TELEGRAM_MESSAGE_LIMIT = 4096


class AlertHook(Protocol):
    def send(self, message: str) -> None: ...


class LogAlertHook:
    def send(self, message: str) -> None:
        structlog.get_logger().info("alert", message=message)


class TelegramAlertHook:
    def __init__(
        self, token: str, chat_id: str, *, session: requests.Session | None = None
    ) -> None:
        self._url = f"https://api.telegram.org/bot{token}/sendMessage"
        self._chat_id = chat_id
        self._session = session or requests.Session()

    def send(self, message: str) -> None:
        try:
            response = self._session.post(
                self._url,
                json={"chat_id": self._chat_id, "text": message[:TELEGRAM_MESSAGE_LIMIT]},
                timeout=10,
            )
            response.raise_for_status()
            if response.json().get("ok") is not True:
                raise ValueError("Telegram did not accept the message")
        except Exception as error:
            # The request URL contains the bot token, so never log exception text.
            structlog.get_logger().error("alert_failed", error_type=type(error).__name__)
