#!/usr/bin/env bash
set -euo pipefail

APP_DIR="${APP_DIR:-/opt/alpaca-research}"
IMAGE="alpaca-research:current"
PING_FILE="$APP_DIR/healthchecks.ping"

source "$APP_DIR/job-lock.sh"
acquire_job_lock "daily paper run" "Daily paper run skipped: another scheduled job holds the lock." \
    || exit $?

# A broken heartbeat configuration must not block trading; it only skips the check-in.
ping_url=""
ping_problem=""
if [[ ! -r "$PING_FILE" ]] || ! IFS= read -r ping_url < "$PING_FILE"; then
    ping_problem="missing or unreadable"
elif [[ ! "$ping_url" =~ ^https://hc-ping\.com/[A-Za-z0-9_-]+$ ]]; then
    ping_problem="invalid"
fi
if [[ -n "$ping_problem" ]]; then
    echo "daily: Healthchecks.io ping file is $ping_problem; run continues without check-in" >&2
fi

if ! output=$(docker run --rm --env-file "$APP_DIR/.env" \
    -v "$APP_DIR/var:/app/var" "$IMAGE" run-daily 2>>"$APP_DIR/cron.log"); then
    printf '%s\n' "$output" >&2
    echo "daily: run-daily failed; no heartbeat sent" >&2
    exit 1
fi
printf '%s\n' "$output"

if ! status=$(printf '%s' "$output" | python3 -c \
    'import json, sys; print(json.load(sys.stdin)["status"])'); then
    echo "daily: could not read run status; no heartbeat sent" >&2
    docker run --rm --env-file "$APP_DIR/.env" "$IMAGE" \
        notify --message "Daily run status could not be verified. Check cron.log." >/dev/null \
        || echo "daily: unable to send status alert" >&2
    exit 1
fi

case "$status" in
    completed | not_trading_day | already_completed) ;;
    *)
        printf 'daily: unexpected run status %s; no heartbeat sent\n' "$status" >&2
        docker run --rm --env-file "$APP_DIR/.env" "$IMAGE" \
            notify --message "Daily run reported an unexpected status. Check cron.log." >/dev/null \
            || echo "daily: unable to send status alert" >&2
        exit 1
        ;;
esac

if [[ -n "$ping_problem" ]]; then
    echo "daily: run succeeded, but no heartbeat sent because the ping file is $ping_problem" >&2
    docker run --rm --env-file "$APP_DIR/.env" "$IMAGE" \
        notify --message "Daily run succeeded, but the Healthchecks.io ping file is $ping_problem. Fix healthchecks.ping." \
        >/dev/null || echo "daily: unable to send ping file alert" >&2
    exit 1
fi

if ! printf 'url = "%s"\n' "$ping_url" | curl --config - --silent --show-error \
    --fail --max-time 10 --output /dev/null 2>/dev/null; then
    echo "daily: Healthchecks.io check-in failed after a successful run" >&2
    docker run --rm --env-file "$APP_DIR/.env" "$IMAGE" \
        notify --message "Daily run succeeded, but its Healthchecks.io check-in failed. Check cron.log." \
        >/dev/null || echo "daily: unable to send heartbeat failure alert" >&2
    exit 1
fi

printf 'daily: Healthchecks.io check-in sent for status %s\n' "$status"
