#!/usr/bin/env bash

acquire_job_lock() {
    local job_name="$1"
    local alert_message="$2"
    local image="${IMAGE:-alpaca-research:current}"

    exec 9>"$APP_DIR/jobs.lock"
    if flock -n 9; then
        return 0
    fi

    printf 'job-lock: %s skipped; another scheduled job holds the lock\n' "$job_name" >&2
    if ! docker run --rm --env-file "$APP_DIR/.env" "$image" \
        notify --message "$alert_message" >/dev/null; then
        printf 'job-lock: unable to send contention alert for %s\n' "$job_name" >&2
    fi
    return 75
}
