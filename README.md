# Alpaca Research

Python 3.12 / uv paper-trading system. It runs a deliberately simple baseline
(buy and hold SPY with monthly top-ups) unattended on an Alpaca paper account.
**There is no live adapter and no manual order command.**

## Quick start

Install [uv](https://docs.astral.sh/uv/getting-started/installation/), then:

```sh
uv sync --frozen
cp .env.example .env
uv run alpaca-research account --broker simulated   # no credentials; USD 100,000, no positions
uv run alpaca-research account                       # needs paper credentials in .env
```

Output is JSON (decimals as strings). Logs are structured JSON on stderr with
UTC timestamps and contain only event and error-type names: never exception
text, HTTP bodies, credentials or settings. Failures exit with status 1.

| Command | Purpose |
| --- | --- |
| `account` | Read-only account and positions |
| `run-daily [--dry-run]` | Daily baseline run (below) |
| `backup-db --dest DIR [--keep N]` | Consistent, integrity-checked SQLite copy |
| `notify --message TEXT` | Send a Telegram alert (used by `deploy/backup.sh`) |

## Daily run (baseline strategy)

Each run, scheduled after the close:

1. Exits on NYSE non-trading days, until 20 minutes after the actual close
   (early closes included; covers the free plan's 15-minute SIP delay), or if
   the session already has a completed run.
2. Re-downloads full daily history (from `HISTORY_START`) for `ETF_SYMBOLS`
   into raw and split/dividend-adjusted Parquet. Fails if today's
   `TRADED_SYMBOL` bar is missing.
3. Reconciles stored orders with the broker and records new fills.
4. Once per month, decides a top-up:
   `floor(min(equity x (1 - CASH_BUFFER_PCT/100) - holdings value, cash) / close)`
   whole shares at the last **raw** close. Never sells. The decision is saved
   before submission, so restarts reuse it. Open orders in the symbol defer it.
5. Submits a DAY market order with the fixed client ID
   `bh-YYYY-MM-SYMBOL-buy`, queued for the next session. A **cash guard**
   refuses any buy costing more than cash at the last close (no margin).
6. Records the run and sends a Telegram summary, with `ATTENTION` lines for
   rejected/canceled/expired orders, deferred decisions or negative cash.

Failures exit 1 and send `Paper run FAILED: <ErrorType>`. A failed alert is
logged and never stops a run. A missed month is decided on the next successful
run. `--dry-run` refreshes data and records fills, but saves no decision,
submits nothing, does not mark the day complete, and logs its summary instead
of sending it.

## Safety and configuration

- **Live trading is blocked.** `TRADING_MODE=paper` is the default. `live`
  also requires `ALLOW_LIVE_TRADING=true` **and still fails**: every live
  broker creation and operation is refused. Supplying credentials cannot
  enable it; live support needs a new adapter, separate persistence and a
  readiness review.
- Only paper credentials are read; the SDK client always uses `paper=True`,
  with no custom URL or client injection.
- `.env` and runtime files are git-ignored and excluded from Docker builds.
  Environment variables override `.env`. Secrets are `SecretStr` and excluded
  from serialization. Never put secrets in logs, messages or source control.

| Setting | Default | Notes |
| --- | --- | --- |
| `BROKER` | `alpaca` | or `simulated`; `--broker` overrides. `run-daily` needs `alpaca` |
| `DATABASE_PATH` | `var/paper/trading.sqlite3` | |
| `DATA_PATH` | `var/data` | |
| `ETF_SYMBOLS` | `["SPY","QQQ","IWM"]` | User-maintained US ETF universe |
| `TRADED_SYMBOL` | `SPY` | Must be in `ETF_SYMBOLS` |
| `CASH_BUFFER_PCT` | `5` | Absorbs the overnight move before the fill |
| `HISTORY_START` | `2016-01-01` | Earliest year Alpaca serves |
| `LOG_LEVEL` | `INFO` | SDK HTTP debug logging stays off |
| `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` | — | Required by `run-daily`, `backup-db`, `notify`; checked before broker work |

## Broker boundary and orders

Core code imports no broker SDK. `alpaca-py` is confined to
`brokers/alpaca_paper.py` and `brokers/alpaca_data.py` (a test enforces this),
so an IBKR adapter can implement the same six `Broker` methods later.

- New orders: long-only, whole-share, market/day, with a caller-supplied
  client ID (1–48 of letters, digits, `_`, `-`); quantity positive and at most
  1 billion. Fractional and compound orders are not supported.
- **Idempotency:** reusing a client ID with the same request returns the
  existing order (even if filled or canceled); a different request conflicts.
  Alpaca's lookup is authoritative; only HTTP 404 means absent. A stored order
  missing at Alpaca is never resubmitted. After an uncertain submission,
  reconcile under the same ID; never generate a new one blindly.
- Sells cannot exceed holdings minus outstanding sells. Assume **one order
  writer**. At 500 open orders the adapter fails closed. Unexpected SDK
  responses fail explicitly. A cancel request is not proof of cancellation.
- The simulator never fills by itself: tests call
  `fill_order(order_id, price=..., timestamp=...)` (full fill, no costs). It is
  a deterministic test adapter, **not a backtester**, and needs a fresh store.

## Persistence and data

SQLite (`Store`) holds orders (unique client ID), fills (unique fill ID, order
foreign key), decision logs, monthly decisions and completed runs. Fills and
order updates commit together. `alpaca-py` 0.45.0 has no typed fill-event
method, so fills are found by polling unfinished orders: one fill per increase
in `filled_qty`, priced to match `filled_avg_price`.

`BarStore` keeps daily bars as Parquet, raw and adjusted separately:

```text
var/data/raw/daily/SPY.parquet
var/data/split_dividend_adjusted/daily/SPY.parquet
```

Every read and write names its `Adjustment`. Bars come from Alpaca's SIP feed
(`raw` and `all`). Full history is re-downloaded each run, because a new
dividend changes every earlier adjusted price; raw and adjusted sessions must
match. Prices keep exact decimals, timestamps are UTC (Alpaca stamps bars at
midnight New York, so the UTC date is the session date), and bars must be
sorted, unique and on NYSE trading days (`pandas-market-calendars`). Writes
replace a symbol's whole dataset.

## Development

Dependencies are pinned in `pyproject.toml` and `uv.lock`.

```sh
uv run --frozen pytest
uv run --frozen ruff check .
uv run --frozen ruff format --check .
uv run --frozen mypy
uv run --frozen pre-commit install
uv run --frozen pre-commit run --all-files   # use --files <paths> for unstaged files
```

Tests use temporary files and mocked SDK responses: no network, credentials or
real orders.

## Docker

```sh
docker build -t alpaca-research .
docker run --rm alpaca-research account --broker simulated
docker run --rm --env-file .env alpaca-research account
```

The image runs as UID 10001. Mount a directory writable by that UID at
`/app/var` to persist data. Never bake credentials into the image.

## Operations

Production runs on a VPS, deployed by GitHub Actions on every push to `main`,
with nightly SQLite backups to Cloudflare R2. Deployment, schedule, backups,
restore, rollback and server rebuild are in [docs/operations.md](docs/operations.md).
Record paper-run evidence in the [observation log](docs/observation-log.md);
see [work during observation](docs/next-work.md) for reliability fixes and
Phase 3 research framework tasks that can proceed without changing the live run.

## Verified Alpaca API references

- [Paper client, account access and market orders](https://alpaca.markets/sdks/python/trading.html)
- [Order submission, listing and cancellation](https://alpaca.markets/sdks/python/api_reference/trading/orders.html)
- [Positions](https://alpaca.markets/sdks/python/api_reference/trading/positions.html)
- [Requests](https://alpaca.markets/sdks/python/api_reference/trading/requests.html)
- [SDK response models](https://alpaca.markets/sdks/python/api_reference/trading/models.html)
- [Historical stock bars](https://alpaca.markets/sdks/python/api_reference/data/stock/historical.html)
- [Market data plans (Basic: SIP history except the latest 15 minutes)](https://docs.alpaca.markets/docs/about-market-data-api)
- [Orders submitted after 4:00pm ET are queued for the next trading day](https://docs.alpaca.markets/docs/orders-at-alpaca)
- [Telegram Bot API `sendMessage`](https://core.telegram.org/bots/api#sendmessage)
- [Pinned client source, including `get_order_by_client_id`](https://github.com/alpacahq/alpaca-py/blob/v0.45.0/alpaca/trading/client.py)

The adapter's calls were checked against the installed `alpaca-py==0.45.0`
signatures and official documentation. See [the roadmap](docs/roadmap.md) for
later milestones.
