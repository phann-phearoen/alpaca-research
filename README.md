# Alpaca Research

Python 3.12 / uv foundation for paper trading. **No strategy, scheduler, live
adapter, data downloader, or order CLI is implemented.**

## Quick start

Install [uv](https://docs.astral.sh/uv/getting-started/installation/), then:

```sh
uv sync --frozen
cp .env.example .env
uv run alpaca-research account --broker simulated
```

The simulator needs no credentials and starts with USD 100,000 and no positions.
For Alpaca, put **paper account** credentials in `.env`, then run:

```sh
uv run alpaca-research account
# Equivalent:
uv run python -m alpaca_research account
```

Output is JSON with account balances and current positions; decimals are strings.
Structured JSON logs go to stderr, with UTC timestamps. Failure exits with status
1; check configuration and connectivity. Logs report safe event/error types,
not exception text, HTTP bodies, credentials, or settings dumps. SDK HTTP debug
logging is disabled, including at application DEBUG level.

## Safety and configuration

- `TRADING_MODE=paper` is the default. Selecting `live` first requires explicit
  `ALLOW_LIVE_TRADING=true`, **but still fails**: milestone 1 blocks every live
  broker creation and operation, even with opt-in.
- Paper and live credentials have separate variables. Only paper credentials
  are read by the Alpaca adapter; its SDK client always uses `paper=True`.
  No custom URL or client injection is exposed.
- `.env` and runtime files are git-ignored and excluded from Docker builds.
  Environment variables override `.env`. Secrets use Pydantic `SecretStr` and
  are excluded from settings serialization. Do not put secrets in decision
  messages, application logs, or source control.
- `BROKER` is `alpaca` (default) or `simulated`; `--broker` overrides it.
- `DATABASE_PATH=var/paper/trading.sqlite3`, `DATA_PATH=var/data`,
  `ETF_SYMBOLS=["SPY","QQQ","IWM"]`, and `LOG_LEVEL=INFO` are defaults.
  ETF symbols are an explicit, user-maintained US ETF universe; storage does
  not independently classify securities.
- Future live support requires a new adapter, deliberate opt-in, separate
  persistence, and a separate readiness review. It cannot be enabled merely
  by supplying credentials.

## Broker boundary and orders

Core types and the `Broker` protocol do not import any broker SDK. All
`alpaca-py` imports are confined to `brokers/alpaca_paper.py`. An IBKR adapter can
later implement the same five methods without changing core models.

New orders are long-only, whole-share, market/day orders with caller-supplied
client IDs (1-48 letters, digits, underscores or hyphens). Quantity is positive
and capped at 1 billion to preserve exact conversion to the SDK's float input.
Fractional existing positions/orders can be inspected, but fractional new
orders and compound orders are not supported.

Reusing a client ID with the same request returns the existing order, including
after cancellation/fill. A different request under that ID raises a conflict.
Alpaca lookup is authoritative across restarts; only HTTP 404 means absent.
A locally stored order missing remotely is not automatically resubmitted.
Submission errors may mean an uncertain outcome: retain the same client ID and
reconcile with the broker before retrying. Never generate a new ID blindly.

Sells cannot exceed holdings after reserving outstanding sell quantities.
Operate with **one order writer**: account/position/order snapshots are not
atomic across external writers. At 500 open orders the adapter fails closed
rather than silently using a truncated snapshot. Unsupported or incomplete SDK
responses fail explicitly. Cancellation requests are not proof of cancellation;
query open orders again.

The simulator accepts orders without filling them. Tests explicitly call
`fill_order(order_id, price=Decimal(...), timestamp=aware_datetime)`. A fill is
full, with no fees, spread or slippage; insufficient cash or short-selling fails.
Holdings are valued at the last supplied fill price, not live market prices.
It is a deterministic test adapter, **not a backtester**. It requires a fresh
store and does not replay portfolio state after restart.

## Persistence and data

`Store` creates minimal SQLite tables for orders, fills, and decision logs.
Orders use a unique client ID; fills use a unique fill ID and an order foreign
key. Simulator fills and order updates are committed in one transaction.
Alpaca order submissions are recorded; fill streaming/reconciliation comes
later. No decision engine runs yet.

`BarStore` reads/writes validated daily bars as Parquet:

```text
var/data/raw/daily/SPY.parquet
var/data/split_dividend_adjusted/daily/SPY.parquet
```

An explicit `Adjustment` is required for every read/write. Adjusted data must
already include split **and** dividend adjustments from a documented source;
this milestone neither computes nor downloads adjustments. Prices/volume retain
decimal values; timestamps are timezone-aware and normalized to UTC.
Bars must be sorted, unique by UTC session date, and fall on NYSE trading days
using `pandas-market-calendars` (holidays included). The timestamp's UTC date is
the session label; intraday/local-close timestamps must be converted by the
upstream ingestion layer. Writes replace a complete symbol dataset, not append.

`alerts.py` reserves a typed hook; there is no alert transport or silent no-op
implementation.

## Development

Direct and transitive dependencies are pinned by `pyproject.toml` and `uv.lock`.

```sh
uv run --frozen pytest
uv run --frozen ruff check .
uv run --frozen ruff format --check .
uv run --frozen mypy
uv run --frozen pre-commit install
uv run --frozen pre-commit run --all-files
```

Tests use temporary SQLite/Parquet files and mocked SDK responses: no network,
credentials, or real orders. When files are not staged yet, run pre-commit with
`--files` and the desired paths instead of `--all-files`.

## Docker

```sh
docker build -t alpaca-research .
docker run --rm alpaca-research account --broker simulated
docker run --rm --env-file .env alpaca-research account
```

The image runs as non-root. To persist SQLite/Parquet across containers, mount a
directory at `/app/var` writable by UID 10001, or supply a suitably owned named
volume. Do not bake credentials into the image. Scheduling is deferred.

## Verified Alpaca API references

- [Paper client, account access and market orders](https://alpaca.markets/sdks/python/trading.html)
- [Order submission, listing and cancellation](https://alpaca.markets/sdks/python/api_reference/trading/orders.html)
- [Positions](https://alpaca.markets/sdks/python/api_reference/trading/positions.html)
- [Requests](https://alpaca.markets/sdks/python/api_reference/trading/requests.html)
- [SDK response models](https://alpaca.markets/sdks/python/api_reference/trading/models.html)
- [Pinned client source, including `get_order_by_client_id`](https://github.com/alpacahq/alpaca-py/blob/v0.45.0/alpaca/trading/client.py)

The adapter's calls were checked against the installed `alpaca-py==0.45.0`
signatures and official documentation. See [the roadmap](docs/roadmap.md) for
later milestones.
