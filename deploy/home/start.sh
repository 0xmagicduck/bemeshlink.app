#!/bin/sh
set -eu

config=${BRUMESH_HOME_CONFIG:-"$HOME/.local/share/brumesh-home"}
image=${BRUMESH_HOME_IMAGE:?set BRUMESH_HOME_IMAGE}
workers=${BRUMESH_HOME_WORKERS:-$(getconf _NPROCESSORS_ONLN)}
mode=${1:-production}

case "$mode" in
    production)
        # journald keeps the logs in the host journal across the container removal of each deploy:
        # journalctl CONTAINER_TAG=brumesh-origin
        set -- --detach --restart unless-stopped --log-driver journald --log-opt tag=brumesh-origin
        rehearsal=0
        ;;
    rehearsal)
        set -- --rm --log-driver none
        rehearsal=1
        ;;
    *)
        echo 'Usage: start.sh [production|rehearsal]' >&2
        exit 2
        ;;
esac

if [ "${BRUMESH_HOME_GPU:-1}" = 1 ]; then
    set -- "$@" --gpus all
fi

# Vector basemap (scripts/build_basemap.sh): Caddy serves it at /tiles/; without it the map uses OSM rasters
if [ -d "$config/basemap" ]; then
    set -- "$@" --mount "type=bind,src=$config/basemap,dst=/srv/basemap,readonly"
fi

# BeMeshLink T-Deck firmware releases (deploy/home/README.md): Caddy serves them at /firmware/; without the folder, 404
if [ -d "$config/firmware" ]; then
    set -- "$@" --mount "type=bind,src=$config/firmware,dst=/srv/firmware,readonly"
fi

# Anthropic API key of the assistant (docs/assistant.md), a file readable by the container's user only
if [ -f "$config/anthropic.key" ]; then
    set -- "$@" --mount "type=bind,src=$config/anthropic.key,dst=/etc/brumesh/anthropic.key,readonly"
fi

# Password of the support mailbox (deploy/home/README.md), readable by the container's user only. Not in a rehearsal: production reads that mailbox
if [ "$rehearsal" = 0 ] && [ -f "$config/mail.key" ]; then
    set -- "$@" --mount "type=bind,src=$config/mail.key,dst=/etc/brumesh/mail.key,readonly"
fi

# Secret of the support telephone line (deploy/phone/README.md), readable by the container's user only. Not in a rehearsal either: production has the line
if [ "$rehearsal" = 0 ] && [ -f "$config/phone.key" ]; then
    set -- "$@" --mount "type=bind,src=$config/phone.key,dst=/etc/brumesh/phone.key,readonly"
fi

# Access to the notes, the calendar and the register of the support team in Google Workspace (deploy/google/README.md), readable by the container's user only.
# Not in a rehearsal either: production writes them
if [ "$rehearsal" = 0 ] && [ -f "$config/google.key" ]; then
    set -- "$@" --mount "type=bind,src=$config/google.key,dst=/etc/brumesh/google.key,readonly"
fi

# Key of the owner's Telegram bot (deploy/home/README.md), readable by the container's user only. Not in a rehearsal either: one machine at a time reads the bot
if [ "$rehearsal" = 0 ] && [ -f "$config/telegram.key" ]; then
    set -- "$@" --mount "type=bind,src=$config/telegram.key,dst=/etc/brumesh/telegram.key,readonly"
fi

# Token of the Cloudflare Tunnel, readable by the container's user only: this container then opens the tunnel itself, which a second machine needs
# (deploy/home/lease.py). Not in a rehearsal: it would take production's visitors
if [ "$rehearsal" = 0 ] && [ -f "$config/tunnel.key" ]; then
    set -- "$@" --mount "type=bind,src=$config/tunnel.key,dst=/etc/brumesh/tunnel.key,readonly"
fi

exec docker run "$@" --name brumesh-origin --network host --read-only \
    --security-opt no-new-privileges --cap-drop ALL \
    --tmpfs /srv/brumesh:uid=10001,gid=10001,mode=0700,nosuid,nodev,size=8g \
    --tmpfs /generated:uid=10001,gid=10001,mode=0700,nosuid,nodev,size=4m \
    --tmpfs /tmp:uid=10001,gid=10001,mode=0700,nosuid,nodev,size=4g \
    --env-file "$config/runtime.env" \
    --env MESHINSIGHT_POSTGRES_ROOT=/srv/brumesh --env "MESHINSIGHT_WORKERS=$workers" \
    --env "BRUMESH_NATIONAL_WORKERS=$workers" \
    --env MESHINSIGHT_LOG_TIMINGS=1 \
    --env "MESHINSIGHT_PLANNER_REMOTE=${BRUMESH_HOME_PLANNER_REMOTE-worker}" \
    --env "MESHINSIGHT_STAGES_REMOTE=${BRUMESH_HOME_STAGES_REMOTE-worker}" \
    --env "BRUMESH_MODAL_APP=${BRUMESH_HOME_MODAL_APP:-bemeshlink-analysis-2-37-0}" \
    --env BRUMESH_REHEARSAL="$rehearsal" \
    --env XDG_DATA_HOME=/tmp/caddy --env XDG_CONFIG_HOME=/tmp/caddy \
    --mount "type=bind,src=$config/config.json,dst=/etc/brumesh/config.json,readonly" \
    --mount "type=bind,src=$config/broker,dst=/etc/brumesh-broker-auth,readonly" \
    --mount "type=bind,src=$config/vapid,dst=/etc/brumesh-vapid,readonly" \
    --mount "type=bind,src=$config/pg-ca.crt,dst=/etc/brumesh/pg-ca.crt,readonly" \
    --entrypoint /usr/bin/tini "$image" -g -- python deploy/home/run.py
