#!/bin/sh
# Continuous collection for the live feed. Usage: scripts/live.sh [extra meshinsight args]
set -eu
cd "$(dirname "$0")/.."
mkdir -p data
CONFIG=""
[ -f config.json ] && CONFIG="--config config.json"
exec python3 -m meshinsight $CONFIG live "$@"
