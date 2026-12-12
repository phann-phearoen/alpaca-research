import sqlite3
from datetime import date, datetime
from pathlib import Path
from types import TracebackType
from typing import Self

from alpaca_research.brokers.base import IdempotencyConflictError, check_idempotency
from alpaca_research.models import Fill, MonthlyDecision, Order, utc_timestamp


class Store:
    def __init__(self, path: Path | str) -> None:
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._connection = sqlite3.connect(str(path))
        self._connection.execute("PRAGMA foreign_keys = ON")
        self._connection.executescript("""
            CREATE TABLE IF NOT EXISTS orders (
                client_order_id TEXT PRIMARY KEY,
                broker_order_id TEXT UNIQUE NOT NULL,
                payload TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS fills (
                fill_id TEXT PRIMARY KEY,
                broker_order_id TEXT NOT NULL REFERENCES orders(broker_order_id),
                timestamp TEXT NOT NULL,
                payload TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS decision_logs (
                id INTEGER PRIMARY KEY,
                timestamp TEXT NOT NULL,
                message TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS monthly_decisions (
                month TEXT PRIMARY KEY,
                payload TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS runs (
                session_date TEXT PRIMARY KEY,
                completed_at TEXT NOT NULL,
                summary TEXT NOT NULL
            );
        """)

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()

    def close(self) -> None:
        self._connection.close()

    def get_order(self, client_order_id: str) -> Order | None:
        row = self._connection.execute(
            "SELECT payload FROM orders WHERE client_order_id = ?", (client_order_id,)
        ).fetchone()
        return None if row is None else Order.model_validate_json(row[0])

    def get_orders(self) -> list[Order]:
        return [
            Order.model_validate_json(row[0])
            for row in self._connection.execute(
                "SELECT payload FROM orders ORDER BY client_order_id"
            ).fetchall()
        ]

    def _save_order(self, order: Order) -> None:
        if not order.id:
            raise ValueError("Cannot persist an order without a broker ID")
        existing = self.get_order(order.client_order_id)
        if existing is not None:
            check_idempotency(existing, order)
            if existing.id != order.id:
                raise IdempotencyConflictError("Client order ID has a different broker ID")
        self._connection.execute(
            """INSERT INTO orders VALUES (?, ?, ?)
               ON CONFLICT(client_order_id) DO UPDATE SET payload = excluded.payload""",
            (order.client_order_id, order.id, order.model_dump_json()),
        )

    def save_order(self, order: Order) -> None:
        with self._connection:
            self._save_order(order)

    def _save_fill(self, fill: Fill) -> None:
        row = self._connection.execute(
            "SELECT payload FROM fills WHERE fill_id = ?", (fill.id,)
        ).fetchone()
        if row is not None:
            if Fill.model_validate_json(row[0]) != fill:
                raise IdempotencyConflictError("Fill ID is already used for a different fill")
            return
        parent = self._connection.execute(
            "SELECT payload FROM orders WHERE broker_order_id = ?", (fill.order_id,)
        ).fetchone()
        if parent is not None:
            order = Order.model_validate_json(parent[0])
            if order.symbol != fill.symbol or order.side != fill.side:
                raise ValueError("Fill does not match order symbol or side")
            rows = self._connection.execute(
                "SELECT payload FROM fills WHERE broker_order_id = ?", (fill.order_id,)
            ).fetchall()
            filled_qty = sum(Fill.model_validate_json(row[0]).qty for row in rows)
            if filled_qty + fill.qty > order.qty:
                raise ValueError("Total fill quantity exceeds order quantity")
        self._connection.execute(
            "INSERT INTO fills VALUES (?, ?, ?, ?)",
            (fill.id, fill.order_id, fill.timestamp.isoformat(), fill.model_dump_json()),
        )

    def save_fill(self, fill: Fill) -> None:
        with self._connection:
            self._save_fill(fill)

    def record_execution(self, order: Order, fill: Fill) -> None:
        if order.id != fill.order_id or order.symbol != fill.symbol or order.side != fill.side:
            raise ValueError("Fill does not match order")
        with self._connection:
            self._save_order(order)
            self._save_fill(fill)

    def get_fills(self) -> list[Fill]:
        return [
            Fill.model_validate_json(row[0])
            for row in self._connection.execute(
                "SELECT payload FROM fills ORDER BY timestamp, fill_id"
            ).fetchall()
        ]

    def log_decision(self, message: str, timestamp: datetime) -> int:
        if not message.strip():
            raise ValueError("Decision message cannot be empty")
        with self._connection:
            cursor = self._connection.execute(
                "INSERT INTO decision_logs(timestamp, message) VALUES (?, ?)",
                (utc_timestamp(timestamp).isoformat(), message),
            )
        if cursor.lastrowid is None:
            raise RuntimeError("SQLite did not return a decision ID")
        return cursor.lastrowid

    def get_decisions(self) -> list[tuple[int, datetime, str]]:
        rows = self._connection.execute(
            "SELECT id, timestamp, message FROM decision_logs ORDER BY id"
        ).fetchall()
        return [(row[0], utc_timestamp(datetime.fromisoformat(row[1])), row[2]) for row in rows]

    def get_decision(self, month: str) -> MonthlyDecision | None:
        row = self._connection.execute(
            "SELECT payload FROM monthly_decisions WHERE month = ?", (month,)
        ).fetchone()
        return None if row is None else MonthlyDecision.model_validate_json(row[0])

    def save_decision(self, decision: MonthlyDecision) -> None:
        with self._connection:
            existing = self.get_decision(decision.month)
            if existing is not None:
                if existing != decision:
                    raise IdempotencyConflictError("A different decision exists for this month")
                return
            self._connection.execute(
                "INSERT INTO monthly_decisions VALUES (?, ?)",
                (decision.month, decision.model_dump_json()),
            )

    def has_completed_run(self, session_date: date) -> bool:
        row = self._connection.execute(
            "SELECT 1 FROM runs WHERE session_date = ?", (session_date.isoformat(),)
        ).fetchone()
        return row is not None

    def record_run(self, session_date: date, completed_at: datetime, summary: str) -> None:
        with self._connection:
            self._connection.execute(
                "INSERT INTO runs VALUES (?, ?, ?)",
                (session_date.isoformat(), utc_timestamp(completed_at).isoformat(), summary),
            )
