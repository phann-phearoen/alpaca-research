#!/usr/bin/env bash
# Runs on the VPS, invoked by .github/workflows/deploy.yml.
# Usage: deploy.sh IMAGE_REF   (stdin: registry username line, then token line)
# Pulls IMAGE_REF, verifies its database and market calendar without network
# access, then tags it alpaca-research:current. Activates the staged job scripts
# and installs the daily run, backup, and log-rotation cron entries.
set -euo pipefail

APP_DIR="${APP_DIR:-/opt/alpaca-research}"
LOCAL_IMAGE="alpaca-research"
KEEP_IMAGES=3
RUN_UID=10001
CRON_LINE="30 22 * * * bash $APP_DIR/run-daily.sh >> $APP_DIR/cron.log 2>&1"
BACKUP_CRON_LINE="15 23 * * * bash $APP_DIR/backup.sh >> $APP_DIR/backup.log 2>&1"
ROTATE_CRON_LINE="0 0 * * * bash $APP_DIR/rotate-logs.sh >/dev/null 2>&1"

fail() {
    echo "deploy: $*" >&2
    exit 1
}

# Cron runs in the system zone (/etc/localtime), so check the configured zone name.
# An offset check would accept zones such as Europe/London, which is +0000 only in winter.
system_timezone() {
    local zone=""
    if command -v timedatectl >/dev/null 2>&1; then
        zone="$(timedatectl show --property=Timezone --value 2>/dev/null || true)"
    fi
    if [[ -z "$zone" && -L /etc/localtime ]]; then
        zone="$(readlink /etc/localtime)"
        zone="${zone##*/zoneinfo/}"
    fi
    printf '%s' "$zone"
}

image_ref="${1:-}"
[[ "$image_ref" =~ ^ghcr\.io/[a-z0-9._/-]+:sha-[0-9a-f]{40}$ ]] || fail "invalid image reference"
image_repo="${image_ref%:*}"

timezone="$(system_timezone)"
case "$timezone" in
    UTC | Etc/UTC) ;;
    *) fail "server time zone is '${timezone:-unknown}', must be UTC (sudo timedatectl set-timezone UTC, then restart cron)" ;;
esac
[[ -f "$APP_DIR/.env" ]] || fail "$APP_DIR/.env is missing; create it manually (see docs/operations.md)"
[[ "$(stat -c %a "$APP_DIR/.env")" == "600" ]] || fail "$APP_DIR/.env must have mode 600"
[[ -d "$APP_DIR/var" ]] || fail "$APP_DIR/var is missing"
[[ "$(stat -c %u "$APP_DIR/var")" == "$RUN_UID" ]] || fail "$APP_DIR/var must be owned by UID $RUN_UID"
[[ -d "$APP_DIR/backups" ]] || fail "$APP_DIR/backups is missing (see docs/operations.md)"
[[ "$(stat -c %u "$APP_DIR/backups")" == "$RUN_UID" ]] || fail "$APP_DIR/backups must be owned by UID $RUN_UID"
[[ -f "$APP_DIR/backup.sh.new" ]] || fail "$APP_DIR/backup.sh.new is missing; the workflow uploads it"
for script in run-daily.sh job-lock.sh rotate-logs.sh; do
    [[ -f "$APP_DIR/$script.new" ]] || fail "$APP_DIR/$script.new is missing; the workflow uploads it"
done
[[ -r "$APP_DIR/healthchecks.ping" ]] || fail "$APP_DIR/healthchecks.ping is missing or unreadable (see docs/operations.md)"
[[ "$(stat -c %a "$APP_DIR/healthchecks.ping")" == "600" ]] \
    || fail "$APP_DIR/healthchecks.ping must have mode 600"
IFS= read -r healthcheck_url < "$APP_DIR/healthchecks.ping" \
    || fail "$APP_DIR/healthchecks.ping must contain the Healthchecks.io ping URL"
[[ "$healthcheck_url" =~ ^https://hc-ping\.com/[A-Za-z0-9_-]+$ ]] \
    || fail "$APP_DIR/healthchecks.ping must contain a Healthchecks.io ping URL"
for command in flock curl python3 logrotate logger; do
    command -v "$command" >/dev/null 2>&1 || fail "$command is required on the VPS"
done

IFS= read -r registry_user || fail "registry username missing on stdin"
IFS= read -r registry_token || fail "registry token missing on stdin"

# Throwaway Docker config so registry credentials are never left on disk.
DOCKER_CONFIG="$(mktemp -d)"
export DOCKER_CONFIG
trap 'rm -rf "$DOCKER_CONFIG"' EXIT

printf '%s' "$registry_token" | docker login ghcr.io --username "$registry_user" --password-stdin >/dev/null
unset registry_token
docker pull --quiet "$image_ref"
docker logout ghcr.io >/dev/null

echo "deploy: smoke test (read-only database and offline market calendar)"
# Keep this probe independent of the new CLI command so older rollback images pass it.
docker run --rm --network none --env-file "$APP_DIR/.env" \
    -v "$APP_DIR/var:/app/var:ro" --entrypoint python "$image_ref" -c '
from datetime import date
import sqlite3
from alpaca_research.config import Settings
from alpaca_research.data.calendar import session_close

database = Settings().database_path.resolve()
with sqlite3.connect(f"{database.as_uri()}?mode=ro", uri=True) as connection:
    connection.execute("SELECT COUNT(*) FROM runs").fetchone()
if session_close(date(2026, 1, 2)) is None:
    raise SystemExit("NYSE calendar did not resolve a known session")
print("smoke test passed")
' \
    || fail "smoke test failed; $LOCAL_IMAGE:current left unchanged"

# Prepare host configuration only after the candidate passes its smoke test.
cat > "$APP_DIR/logrotate.conf.new" <<EOF
$APP_DIR/cron.log $APP_DIR/backup.log {
    daily
    maxsize 25M
    rotate 14
    compress
    delaycompress
    missingok
    notifempty
    create 0640 deploy deploy
}
EOF
logrotate --debug --state "$APP_DIR/logrotate.status" "$APP_DIR/logrotate.conf.new" >/dev/null \
    || fail "log rotation configuration check failed; active configuration left unchanged"
mv -f "$APP_DIR/logrotate.conf.new" "$APP_DIR/logrotate.conf"

if docker image inspect "$LOCAL_IMAGE:current" >/dev/null 2>&1; then
    docker tag "$LOCAL_IMAGE:current" "$LOCAL_IMAGE:previous"
fi
docker tag "$image_ref" "$LOCAL_IMAGE:current"

for script in job-lock.sh run-daily.sh backup.sh rotate-logs.sh; do
    chmod 755 "$APP_DIR/$script.new"
    mv -f "$APP_DIR/$script.new" "$APP_DIR/$script"
done

{
    crontab -l 2>/dev/null \
        | grep -vF -e "$LOCAL_IMAGE:current run-daily" -e "$APP_DIR/backup.sh" \
            -e "$APP_DIR/run-daily.sh" -e "$APP_DIR/rotate-logs.sh" || true
    echo "$CRON_LINE"
    echo "$BACKUP_CRON_LINE"
    echo "$ROTATE_CRON_LINE"
} | crontab -

if [[ ! -f "$APP_DIR/backup.env" ]]; then
    echo "deploy: WARNING: $APP_DIR/backup.env is missing; nightly off-site backups will fail and alert (see docs/operations.md)" >&2
fi

# `docker images` lists newest first; untag older pulls (current/previous tags keep theirs).
docker images --format '{{.Repository}}:{{.Tag}}' "$image_repo" \
    | tail -n +$((KEEP_IMAGES + 1)) \
    | xargs -r docker rmi >/dev/null || true
docker image prune --force >/dev/null

echo "deploy: $LOCAL_IMAGE:current -> $image_ref"
