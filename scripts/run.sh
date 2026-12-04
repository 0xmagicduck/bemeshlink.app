#!/bin/sh
# Cron / systemd entry point: incremental collect + analyse + render.
# Usage: scripts/run.sh [extra meshinsight args]   (e.g. --config config.json)
set -eu
cd "$(dirname "$0")/.."
mkdir -p data
CONFIG=""
[ -f config.json ] && CONFIG="--config config.json"
# a lock so a slow run is never overlapped by the next one
exec 9>data/.run.lock
if command -v flock >/dev/null 2>&1; then
    flock -n 9 || { echo "$(date -Is) previous run still active, skipping" >> data/run.log; exit 0; }
fi
{
    echo "=== $(date -Is)"
    python3 -m meshinsight $CONFIG --quiet "$@" run --out site
} >> data/run.log 2>&1
# keep the log bounded
tail -n 2000 data/run.log > data/run.log.tmp && mv data/run.log.tmp data/run.log
