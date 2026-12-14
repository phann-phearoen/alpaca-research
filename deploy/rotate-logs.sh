#!/usr/bin/env bash
set -euo pipefail

APP_DIR="${APP_DIR:-/opt/alpaca-research}"
IMAGE="alpaca-research:current"
LOGROTATE_BIN="${LOGROTATE_BIN:-/usr/sbin/logrotate}"

if ! "$LOGROTATE_BIN" --state "$APP_DIR/logrotate.status" "$APP_DIR/logrotate.conf"; then
    logger -t alpaca-research-logrotate "log rotation failed; check VPS configuration"
    docker run --rm --env-file "$APP_DIR/.env" "$IMAGE" \
        notify --message "Log rotation FAILED. Check VPS configuration." >/dev/null \
        || logger -t alpaca-research-logrotate "unable to send failure alert"
    exit 1
fi
