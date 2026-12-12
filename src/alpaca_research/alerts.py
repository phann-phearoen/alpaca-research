"""Reserved alert integration hook; no Telegram or email transport in milestone 1."""

from typing import Protocol


class AlertHook(Protocol):
    def send(self, message: str) -> None: ...
