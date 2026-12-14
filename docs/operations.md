# Operations (VPS, deployment, backups)

Production runs on one Ubuntu 24.04 VPS (Nube Cloud) as the `deploy` user,
from `/opt/alpaca-research`. Run commands as `deploy` unless marked admin.

| Path | Contents |
| --- | --- |
| `.env` (mode 600) | Paper keys and Telegram settings; never leaves the VPS |
| `backup.env` (mode 600) | R2 and restic settings; never in `.env` |
| `healthchecks.ping` (mode 600) | Healthchecks.io URL; never logged or sent to containers |
| `var/` (UID 10001) | SQLite database and Parquet data |
| `backups/` (UID 10001) | Local database copies |
| `cron.log`, `backup.log` | Job output; daily bounded rotation |

## Deployment

`.github/workflows/deploy.yml` runs on every push to `main`: **test** (ruff,
mypy, pytest) → **build** (`ghcr.io/<owner>/<repo>:sha-<full SHA>`, amd64) →
**deploy** (SSH to the VPS, run `deploy/deploy.sh`). Deploys are serialized
and only run from `main`. `deploy.sh`:

1. Checks the time zone is named `UTC`/`Etc/UTC` (not just a +0000 offset),
   `.env` exists with mode 600, and `var/`, `backups/` are owned by UID 10001.
2. Pulls the image with the job's short-lived token (throwaway Docker config).
3. Smoke-tests it with networking disabled and the production database mounted
   read-only. The check queries the existing `runs` table and loads the bundled
   NYSE calendar; it does not contact Alpaca or place orders.
4. Only then tags it `alpaca-research:current` (old one: `:previous`),
   activates the job scripts, installs the daily-run, backup and log-rotation
   cron entries, and keeps 3 images. A failed smoke test leaves `current`,
   active scripts and crontab unchanged.

Deploying never runs `run-daily`, so it never places orders. Deploy outside
22:30–23:30 UTC, and wait until the 23:15 UTC backup is finished as well.
The host must have `flock`, `curl`, `logrotate`, `logger` and `python3`.

The VPS-only file `healthchecks.ping` contains the Healthchecks.io ping URL
alone and must be mode 600. Create a daily check for `30 22 * * *` UTC, with a
30-minute grace period initially; tune it only after observing normal runtime.
The daily wrapper sends a check-in only after `completed`, `not_trading_day` or
`already_completed`. A missing run, failure, `before_close`, invalid output or
lock contention does not check in. Weekend and holiday skips are expected and
do check in. The URL is not passed to the container, logged, or included in
the request payload. A failed check-in is logged and reported through Telegram.
If `healthchecks.ping` is missing or invalid at run time, the daily run still
trades; only the check-in is skipped, and a Telegram alert asks you to fix the
file. Healthchecks.io then also reports the check as late. Deploys still
require a valid file.

The daily run and backup share a non-blocking host lock. If held, a job skips
instead of waiting and sends a Telegram alert. `cron.log` and `backup.log` are
rotated daily at 00:00 UTC with a 25 MiB per-log size threshold, 14 retained
archives, compression and delayed compression. Rotation creates fresh files
owned by `deploy`; rotation failures go to syslog and Telegram.

## Maintenance and reboot

Schedule maintenance outside the daily run and backup windows. The daily run
starts at 22:30 UTC and backup starts at 23:15 UTC; wait for both to finish
before deploying or rebooting. On the reboot drill, verify both services return
automatically before the next scheduled job:

```sh
sudo systemctl is-enabled cron docker
sudo systemctl is-active cron docker
sudo journalctl -u cron --since "1 hour ago" --no-pager
docker ps
crontab -l
```

Confirm the next daily invocation produces its Healthchecks.io check-in and the
backup completes. Record the reboot time and evidence in the
[observation log](observation-log.md).

**Rollback:** Actions → deploy → Run workflow with an earlier commit's full
SHA; test and build are skipped. Without GitHub:
`docker tag alpaca-research:previous alpaca-research:current`. Images older
than the `backup-db`/`notify` commands break the nightly backup.

## Schedule

```cron
30 22 * * * bash /opt/alpaca-research/run-daily.sh >> /opt/alpaca-research/cron.log 2>&1
15 23 * * * bash /opt/alpaca-research/backup.sh >> /opt/alpaca-research/backup.log 2>&1
0 0 * * * bash /opt/alpaca-research/rotate-logs.sh >/dev/null 2>&1
```

22:30 UTC (05:30 ICT) is after the US close all year. The job skips
weekends and holidays itself. One Telegram summary arrives per US trading
day. The Healthchecks.io check-in runs after every successful invocation,
including weekends and holidays; its alert is the independent signal for a
missed or failed invocation.

## Backups

Only the SQLite database cannot be rebuilt (market data is re-downloaded,
orders and positions also live at Alpaca). Losing it loses history but
cannot cause a duplicate order: the month's fixed client order ID is looked
up at Alpaca before any submission.

| Layer | What | Retention |
| --- | --- | --- |
| Local | `backup-db`: SQLite online backup, integrity-checked, into `backups/` (`latest.sqlite3` links to the newest) | 14 copies |
| Off-site | restic 0.20.0 → Cloudflare R2, encrypted; checks 10% of data nightly | 30 daily, 12 monthly |
| Server | Nube snapshot, manual, before OS upgrades or risky changes (snapshots are chained: deleting one deletes later ones) | Manual |

Failures alert on Telegram (`Database backup FAILED` / `Off-site backup
FAILED`); details in `backup.log`. Keep Nube Auto Top-Up on: stopped
instances are deleted after 7 days. Store `RESTIC_PASSWORD`, the R2 endpoint,
bucket and keys in a password manager; without the password, R2 backups
cannot be restored.

Weekly: `docker run --rm --env-file /opt/alpaca-research/backup.env restic/restic:0.20.0 --no-cache snapshots`
should show a new snapshot per day. Monthly: run the restore drill below
without the "replace" step.

## Restore

```sh
crontab -l > /tmp/crontab.bak && crontab -r      # pause the scheduled jobs
docker ps                                         # wait until no alpaca-research container runs
mkdir -p /tmp/restore && chmod 777 /tmp/restore

# Either the newest local copy:
cp /opt/alpaca-research/backups/latest.sqlite3 /tmp/restore/trading.sqlite3
# Or the newest R2 snapshot:
docker run --rm --user 10001 --env-file /opt/alpaca-research/backup.env -v /tmp/restore:/restore \
  restic/restic:0.20.0 --no-cache restore latest --target /restore
mv /tmp/restore/backups/latest.sqlite3 /tmp/restore/trading.sqlite3

# Verify: prints "ok" and the number of recorded runs.
docker run --rm -v /tmp/restore:/restore --entrypoint python alpaca-research:current -c \
  "import sqlite3; c = sqlite3.connect('file:/restore/trading.sqlite3?mode=ro', uri=True); print(c.execute('PRAGMA integrity_check').fetchone()[0], c.execute('SELECT count(*) FROM runs').fetchone()[0])"

# Replace the live database (skip this in a drill):
docker run --rm --user 10001 -v /tmp/restore:/restore -v /opt/alpaca-research/var:/app/var \
  --entrypoint sh alpaca-research:current -c \
  "mkdir -p /app/var/paper && rm -f /app/var/paper/trading.sqlite3-journal && cp /restore/trading.sqlite3 /app/var/paper/trading.sqlite3"

crontab /tmp/crontab.bak && rm -rf /tmp/restore /tmp/crontab.bak
docker run --rm --env-file /opt/alpaca-research/.env alpaca-research:current account
```

The next daily run reconciles stored orders with Alpaca.

## Checks

```sh
# Telegram (exit 0 even if delivery fails; look for "alert_failed"):
docker run --rm --env-file /opt/alpaca-research/.env alpaca-research:current notify --message "test"
# Account and positions (read-only):
docker run --rm --env-file /opt/alpaca-research/.env alpaca-research:current account
crontab -l                                   # run-daily and backup.sh lines
tail /opt/alpaca-research/cron.log /opt/alpaca-research/backup.log
```

`alert_failed` with `HTTPError` usually means a wrong token or chat ID, or the
bot was never started in that chat; `ConnectionError`/`Timeout` means the VPS
cannot reach `api.telegram.org`.

## Rebuilding the server

As an admin user, on a fresh Ubuntu 24.04 with Docker Engine:

```sh
sudo apt-get update && sudo apt-get install -y curl logrotate util-linux
sudo timedatectl set-timezone UTC && sudo systemctl restart cron
sudo adduser --disabled-password deploy
sudo usermod -aG docker deploy   # root-equivalent; keep this user single-purpose
sudo install -d -o deploy -g deploy -m 750 /opt/alpaca-research
sudo install -d -o 10001 -g 10001 -m 750 /opt/alpaca-research/var /opt/alpaca-research/backups
sudo install -d -o deploy -g deploy -m 700 /home/deploy/.ssh
```

Then:

1. Put `restrict <deploy public key>` in `/home/deploy/.ssh/authorized_keys`
   (mode 600, owned by `deploy`).
2. As `deploy`, create `.env` (from `.env.example`, `TRADING_MODE=paper`) and
   `backup.env` (from [backup.env.example](../deploy/backup.env.example)), each
   with `install -m 600 /dev/null <file>` before editing.
   Create a daily check in Healthchecks.io for `30 22 * * *` UTC with an
   initial 30-minute grace period. Store only its ping URL in
   `/opt/alpaca-research/healthchecks.ping`, owned by `deploy`, mode 600.
3. Update the GitHub `production` environment secrets if the host changed:

   | Secret | Value |
   | --- | --- |
   | `VPS_HOST` | Server IP |
   | `VPS_USER` | `deploy` |
   | `VPS_PORT` | Optional, default 22 |
   | `VPS_SSH_KEY` | Private half of the deploy-only key |
   | `VPS_KNOWN_HOSTS` | `ssh-keyscan -t ed25519 <host>`, fingerprint checked against `ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub` on the server |

4. Run the deploy workflow outside both scheduled jobs; wait until the 23:15
   UTC backup has finished.
5. If this replaces a lost server, restore the database from R2 (above)
   before the next 22:30 UTC run. Run `restic init` only for a brand-new,
   empty bucket.
6. Run the checks above.
7. On a test VPS/container first, hold `/opt/alpaca-research/jobs.lock` and
   invoke each wrapper to verify it skips, logs and alerts; force log rotation
   and confirm archive ownership/retention. Exercise smoke-test failures with
   a missing or invalid database and verify the current image and crontab stay
   unchanged. After the production deployment, schedule a reboot outside both
   jobs, verify Docker and cron are active, then confirm the next run checks in
   and the backup completes. Record the workflow SHA and drill results in the
   [observation log](observation-log.md).
