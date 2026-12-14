#!/usr/bin/env bash
# Runs on the VPS from cron (installed by deploy.sh), after the daily run.
#   1. Local: a consistent, integrity-checked SQLite copy in $APP_DIR/backups
#      (newest 14 kept; latest.sqlite3 links to the newest).
#   2. Off-site: restic uploads latest.sqlite3 to Cloudflare R2, applies
#      retention and checks part of the repository.
# Every failure exits non-zero and sends a Telegram alert.
set -euo pipefail

APP_DIR="${APP_DIR:-/opt/alpaca-research}"
IMAGE="alpaca-research:current"
RESTIC_IMAGE="restic/restic:0.20.0"
RUN_UID=10001
# Fixed restic host name: containers get random host names, which would break
# restic's per-host snapshot grouping and retention.
RESTIC_HOST="alpaca-research"

source "$APP_DIR/job-lock.sh"
acquire_job_lock "backup" "Backup skipped: another scheduled job holds the lock." || exit $?

fail() {
    echo "backup: $1" >&2
    docker run --rm --env-file "$APP_DIR/.env" "$IMAGE" notify --message "$1" >/dev/null || true
    exit 1
}

restic() {
    docker run --rm --user "$RUN_UID" --env-file "$APP_DIR/backup.env" \
        -v "$APP_DIR/backups:/backups:ro" "$RESTIC_IMAGE" --no-cache "$@"
}

echo "backup: $(date -u +%Y-%m-%dT%H:%M:%SZ) start"

# backup-db sends its own alert on failure. The live database is mounted read-only.
if ! docker run --rm --env-file "$APP_DIR/.env" \
    -v "$APP_DIR/var:/app/var:ro" -v "$APP_DIR/backups:/backups" \
    "$IMAGE" backup-db --dest /backups --keep 14; then
    echo "backup: local backup failed" >&2
    exit 1
fi

[[ -f "$APP_DIR/backup.env" ]] || fail "Off-site backup FAILED: backup.env is missing on the VPS (see docs/operations.md)."
[[ "$(stat -c %a "$APP_DIR/backup.env")" == "600" ]] || fail "Off-site backup FAILED: backup.env must have mode 600."

restic backup --host "$RESTIC_HOST" --tag sqlite /backups/latest.sqlite3 \
    || fail "Off-site backup FAILED: upload to R2. Check backup.log."
restic forget --host "$RESTIC_HOST" --tag sqlite --keep-daily 30 --keep-monthly 12 --prune \
    || fail "Off-site backup FAILED: retention. Check backup.log."
restic check --read-data-subset=10% \
    || fail "Off-site backup FAILED: repository check. Check backup.log."

echo "backup: $(date -u +%Y-%m-%dT%H:%M:%SZ) done"
