# Alpaca Research

Python 3.12 / uv paper-trading system. Milestone 2 runs a deliberately simple
baseline (buy and hold SPY with monthly top-ups) unattended on an Alpaca paper
account. **There is no live adapter and no manual order command.**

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

## Daily run (baseline strategy)

```sh
uv run alpaca-research run-daily --dry-run   # plan only; alerts go to the log
uv run alpaca-research run-daily             # requires Telegram settings
```

Each run, scheduled after the close:

1. Exits early on NYSE non-trading days and until 20 minutes after that day's
   actual close (early closes included). The 20 minutes covers the free
   plan's 15-minute SIP delay. Exits if the session already has a completed run.
2. Refreshes the full daily history (from `HISTORY_START`) for every symbol in
   `ETF_SYMBOLS` into the raw and split/dividend-adjusted Parquet stores. Fails
   if today's bar for `TRADED_SYMBOL` is not available yet.
3. Reconciles stored orders with the broker and records new fills.
4. Once per month (the first completed run in the month), decides a top-up:
   `floor(min(equity x (1 - CASH_BUFFER_PCT/100) - holdings value, cash) / close)`
   whole shares at the last **raw** close. It never sells. The decision is
   saved before submission, so a restart reuses it instead of recalculating.
   Open orders in the traded symbol defer the decision to a later run.
5. Submits the decision as a DAY market order with the fixed client ID
   `bh-YYYY-MM-SYMBOL-buy`. Submitted after the close, it is queued for the
   next session. A **cash guard** refuses any buy whose cost at the last close
   exceeds cash, so margin buying power is never relied on.
6. Records the run and sends a summary (close, equity, cash, decisions, fills,
   and `ATTENTION` lines for rejected/canceled/expired orders, deferred
   decisions or negative cash).

Any failure exits with status 1 and sends `Paper run FAILED: <ErrorType>`.
Exception text is never logged or sent. A failed alert is logged and never
stops the run. A missed month's decision is made on the next successful run.

`--dry-run` still refreshes market data and records fills, but does not save
the decision, submit orders, or mark the day complete. Its summary is logged.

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
- `TRADED_SYMBOL=SPY` must be in `ETF_SYMBOLS`. `CASH_BUFFER_PCT=5` keeps 5% of
  equity as cash to absorb the overnight move between deciding and filling.
  `HISTORY_START=2016-01-01` is the earliest year Alpaca serves.
- `TELEGRAM_BOT_TOKEN` (secret) and `TELEGRAM_CHAT_ID` are required for
  `run-daily`. Setup fails before any broker work if they are missing.
  `run-daily` only runs with `BROKER=alpaca`.
- Future live support requires a new adapter, deliberate opt-in, separate
  persistence, and a separate readiness review. It cannot be enabled merely
  by supplying credentials.

## Broker boundary and orders

Core types and the `Broker` and `MarketData` protocols do not import any broker
SDK. All `alpaca-py` imports are confined to `brokers/alpaca_paper.py` (trading)
and `brokers/alpaca_data.py` (daily bars); a test enforces this. An IBKR adapter
can later implement the same six `Broker` methods without changing core models.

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

`Store` creates minimal SQLite tables for orders, fills, decision logs, monthly
decisions and completed runs. Orders use a unique client ID; fills use a unique
fill ID and an order foreign key. Fills and order updates are committed in one
transaction. Monthly decisions are also written to the decision log as JSON.

Alpaca fills are reconciled by polling each unfinished order. `alpaca-py`
0.45.0 has no typed method for individual fill events, so one fill is recorded
per increase in `filled_qty`, priced so that totals match the broker's
`filled_avg_price`. Partial fills between two runs are merged into one record.

`BarStore` reads/writes validated daily bars as Parquet:

```text
var/data/raw/daily/SPY.parquet
var/data/split_dividend_adjusted/daily/SPY.parquet
```

An explicit `Adjustment` is required for every read/write. Bars come from
Alpaca's SIP feed: `raw` and `all` (split and dividend) adjustments. Each run
re-downloads the full history, because a new dividend changes every earlier
adjusted price, and refuses to write if raw and adjusted sessions differ.
Alpaca stamps daily bars at midnight New York time, so the UTC date is the
session date. Prices/volume retain
decimal values; timestamps are timezone-aware and normalized to UTC.
Bars must be sorted, unique by UTC session date, and fall on NYSE trading days
using `pandas-market-calendars` (holidays included). The timestamp's UTC date is
the session label; intraday/local-close timestamps must be converted by the
upstream ingestion layer. Writes replace a complete symbol dataset, not append.

`alerts.py` provides `TelegramAlertHook` (Bot API `sendMessage`, messages cut
to 4,096 characters) and `LogAlertHook` (used by `--dry-run`).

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
volume. Do not bake credentials into the image.

## Deployment (GitHub Actions → VPS)

`.github/workflows/deploy.yml` runs on every push to `main`:

1. **test**: ruff, format check, mypy, pytest.
2. **build**: builds a `linux/amd64` image and pushes it to
   `ghcr.io/<owner>/<repo>:sha-<full commit SHA>`.
3. **deploy**: copies `deploy/deploy.sh` (and `deploy/backup.sh`, staged as
   `backup.sh.new`) to the VPS over SSH and runs `deploy.sh`. The script:
   - checks the server's configured time zone is `UTC` or `Etc/UTC` (the zone
     name, not just today's offset: Europe/London is +0000 only in winter),
     that `.env` exists with mode 600, and that `var/` and `backups/` are
     owned by UID 10001;
   - pulls the image using the job's short-lived `GITHUB_TOKEN` (sent over
     stdin, kept in a throwaway Docker config);
   - runs the read-only `account` command as a smoke test;
   - only if that succeeds, tags the image `alpaca-research:current` (the old
     one becomes `alpaca-research:previous`) and activates `backup.sh`, so
     the backup script always matches the image it calls;
   - installs the daily run and backup cron entries (idempotent) and prunes
     all but the 3 newest pulled images.

Deploying never places orders: it never runs `run-daily`. The workflow never
sees `.env`; it lives only on the VPS. Runs are serialized (`concurrency:
deploy`).

**Rollback:** Actions → deploy → Run workflow, and enter the full 40-character
SHA of an earlier commit on `main`. Test and build are skipped and that
commit's existing image is redeployed. With the SHA empty, a manual run
tests, builds and deploys the head of `main`. Deploys only run from `main`.
The deploy scripts always come from the head of `main`, so rolling back to
an image older than the `backup-db` command makes the nightly backup fail.

If GitHub is unavailable, roll back on the VPS as `deploy`:
`docker tag alpaca-research:previous alpaca-research:current`.

### One-time VPS setup

As an admin user on the VPS (Ubuntu 24.04, Docker Engine installed):

```sh
sudo timedatectl set-timezone UTC
sudo systemctl restart cron      # cron reads the zone only at startup
sudo adduser --disabled-password deploy
sudo usermod -aG docker deploy   # docker group is root-equivalent; use a dedicated user
sudo install -d -o deploy -g deploy -m 750 /opt/alpaca-research
sudo install -d -o 10001 -g 10001 -m 750 /opt/alpaca-research/var
sudo install -d -o 10001 -g 10001 -m 750 /opt/alpaca-research/backups
```

Then, as `deploy`, create `/opt/alpaca-research/.env` from `.env.example`
(paper keys and Telegram credentials; leave `TRADING_MODE=paper`) and run
`chmod 600 /opt/alpaca-research/.env`. Add the public half of a new,
deploy-only SSH key to `~deploy/.ssh/authorized_keys`. Then set up
[backups](#backups).

### GitHub configuration

In the repository, go to Settings → Environments, create `production`, and
add these secrets (repository-level secrets also work):

| Secret | Value |
| --- | --- |
| `VPS_HOST` | Server IP or hostname |
| `VPS_USER` | `deploy` |
| `VPS_PORT` | SSH port (optional, default 22) |
| `VPS_SSH_KEY` | Private key of the deploy-only key pair |
| `VPS_KNOWN_HOSTS` | Output of `ssh-keyscan -p <port> <host>`, checked against the server's fingerprint (`ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub` on the VPS) |

The environment can also require a manual approval before each deploy. If
the repository is private, the GHCR package stays private. The deploy job's
token can pull it because the package is linked to the repository that
pushed it.

### Schedule

The cron entries the script installs (in the `deploy` user's crontab):

```cron
30 22 * * * docker run --rm --env-file /opt/alpaca-research/.env -v /opt/alpaca-research/var:/app/var alpaca-research:current run-daily >> /opt/alpaca-research/cron.log 2>&1
15 23 * * * bash /opt/alpaca-research/backup.sh >> /opt/alpaca-research/backup.log 2>&1
```

22:30 UTC is after the close in both winter (21:00 UTC) and summer (20:00 UTC).
The job itself skips weekends, holidays and early runs, so a daily schedule
is enough. If the daily Telegram summary stops arriving, the job did not run.
Check `cron.log`.

## Backups

The SQLite database (`var/paper/trading.sqlite3`) is the only state that
cannot be rebuilt: market data is re-downloaded on every run, and orders and
positions also live at Alpaca. Losing it does not cause duplicate orders,
because the broker adapter looks up this month's fixed client order ID at
Alpaca before submitting. The run, decision and fill history would still be
lost.

`deploy/backup.sh` runs every day at 23:15 UTC, after the daily run, in three
layers:

1. **Local:** `alpaca-research backup-db` makes a consistent copy with
   SQLite's online backup API into `/opt/alpaca-research/backups/`. The live
   database is opened read-only, and the copy must pass `PRAGMA
   integrity_check`. The newest 14 copies are kept. `latest.sqlite3` links to
   the newest one.
2. **Off-site:** [restic](https://restic.readthedocs.io/) (`restic/restic:0.20.0`)
   uploads `latest.sqlite3` to a Cloudflare R2 bucket, encrypted. It keeps 30
   daily and 12 monthly snapshots and checks 10% of the stored data each night.
3. **Whole-server:** take a Nube snapshot (Console → Storage → Snapshot)
   manually before OS upgrades or other risky changes. Nube snapshots are
   manual and chained: deleting an older one also deletes later ones.

Any failure sends a Telegram alert (`Database backup FAILED` or `Off-site
backup FAILED`); details are in `/opt/alpaca-research/backup.log`. A missing
alert proves nothing if cron itself stopped, so check `restic snapshots` in the
weekly review.

Enable Nube **Auto Top-Up** (Billing → Payment Settings). Nube permanently
deletes instances that stay stopped for more than 7 days, for example after
unpaid charges.

### One-time R2 setup

Steps 1–4 need only the restic image, so they can be done before or after
deploying. Step 5 needs a deploy of this version: the deploy installs
`backup.sh`, the `backup-db` and `notify` commands, and the backup cron entry.
A server set up before backups existed must first get the `backups`
directory (see [One-time VPS setup](#one-time-vps-setup)); until then every
deploy stops at that check and changes nothing. Deploy outside 22:30–23:30
UTC so the deploy does not overlap a scheduled job.

1. In Cloudflare, create an R2 bucket (for example `alpaca-research-backup`).
2. Create an R2 API token with **Object Read & Write**, restricted to that
   bucket. restic needs delete access to prune, so the token can also delete
   backups. Keep it only on the VPS.
3. On the VPS, as `deploy`, create `/opt/alpaca-research/backup.env` from
   [backup.env.example](deploy/backup.env.example) with mode 600:

   ```sh
   install -m 600 /dev/null /opt/alpaca-research/backup.env
   nano /opt/alpaca-research/backup.env
   ```

   Generate `RESTIC_PASSWORD` with `openssl rand -base64 32` and store it in
   your password manager. **Without it, the backups cannot be restored.** Keep
   these variables out of `.env`, so the trading container never holds the R2
   credentials.
4. Initialize the repository once:

   ```sh
   docker run --rm --env-file /opt/alpaca-research/backup.env restic/restic:0.20.0 init
   ```

5. After the deploy succeeds, confirm `crontab -l` lists both the
   `run-daily` and the `backup.sh` entries. The database must already exist
   (`ls -l /opt/alpaca-research/var/paper/trading.sqlite3`); any scheduled
   `run-daily`, including a skipped one, creates it. Then run the backup once
   by hand and check the result:

   ```sh
   bash /opt/alpaca-research/backup.sh
   docker run --rm --env-file /opt/alpaca-research/backup.env restic/restic:0.20.0 --no-cache snapshots
   ```

6. Check that failure alerts reach Telegram: temporarily rename `backup.env`,
   run `bash /opt/alpaca-research/backup.sh`, expect an `Off-site backup
   FAILED` message, then rename it back.

Until `backup.env` exists, local backups still run, and the off-site step
alerts every night.

### Restore

Restore into a temporary directory, verify the copy, then swap it in while no
job is running. As `deploy`:

```sh
crontab -l > /tmp/crontab.bak && crontab -r      # pause the scheduled jobs
docker ps                                         # wait until no alpaca-research container runs
mkdir -p /tmp/restore && chmod 777 /tmp/restore

# From the newest local copy:
cp /opt/alpaca-research/backups/latest.sqlite3 /tmp/restore/trading.sqlite3
# Or from R2 (lists snapshots, then restores the newest):
docker run --rm --env-file /opt/alpaca-research/backup.env restic/restic:0.20.0 --no-cache snapshots
docker run --rm --user 10001 --env-file /opt/alpaca-research/backup.env -v /tmp/restore:/restore \
  restic/restic:0.20.0 --no-cache restore latest --target /restore
mv /tmp/restore/backups/latest.sqlite3 /tmp/restore/trading.sqlite3

# Verify the copy (prints "ok" and the number of recorded runs):
docker run --rm -v /tmp/restore:/restore --entrypoint python alpaca-research:current -c \
  "import sqlite3; c = sqlite3.connect('file:/restore/trading.sqlite3?mode=ro', uri=True); print(c.execute('PRAGMA integrity_check').fetchone()[0], c.execute('SELECT count(*) FROM runs').fetchone()[0])"
# Replace the live database (owned by UID 10001); drop any stale journal first:
docker run --rm --user 10001 -v /tmp/restore:/restore -v /opt/alpaca-research/var:/app/var \
  --entrypoint sh alpaca-research:current -c \
  "mkdir -p /app/var/paper && rm -f /app/var/paper/trading.sqlite3-journal && cp /restore/trading.sqlite3 /app/var/paper/trading.sqlite3"

crontab /tmp/crontab.bak && rm -rf /tmp/restore /tmp/crontab.bak
docker run --rm --env-file /opt/alpaca-research/.env alpaca-research:current account
```

The verify step must print `ok` and a plausible run count. The next daily run
reconciles stored orders with Alpaca. Test this restore once and record it in
the [observation log](docs/observation-log.md).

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
later milestones, and use the [Phase 2 observation log](docs/observation-log.md)
to record paper-run evidence and review the gate.
