#!/bin/bash
# Operate the gateway of the telephone line on its machine (README.md, in French). Nothing here touches the site nor its data.
#   line.sh build TAG [SRC] | up [TAG] | down | status | logs
set -euo pipefail

home=${PHONE_HOME:-"$HOME/.local/share/bemeshlink-phone"}
name=bemeshlink-phone

down() {
    if docker inspect "$name" >/dev/null 2>&1; then
        # OVH keeps a line signed in for half an hour after a stop that does not say so
        docker exec "$name" asterisk -rx 'pjsip send unregister ovh' >/dev/null 2>&1 && sleep 1 || true
        docker stop -t 10 "$name" >/dev/null
        docker rm "$name" >/dev/null
        echo "stopped $name"
    fi
}

up() {
    tag=${1:-$(cat "$home/current.tag" 2>/dev/null || true)}
    [ -n "$tag" ] || { echo "no tag: line.sh up TAG" >&2; exit 2; }
    for file in phone.env keys/phone.key keys/line.password; do
        [ -s "$home/$file" ] || { echo "missing $home/$file" >&2; exit 2; }
    done
    docker image inspect "$name:$tag" >/dev/null
    down
    docker run --detach --name "$name" --restart unless-stopped --network host \
        --user "$(id -u):$(id -g)" --read-only --tmpfs "/run/asterisk:size=32m,mode=0700,uid=$(id -u),gid=$(id -g)" \
        --cap-drop ALL --security-opt no-new-privileges --pids-limit 128 --cpus 2 --memory 1g --memory-swap 1g \
        --log-driver json-file --log-opt max-size=5m --log-opt max-file=2 \
        --env-file "$home/phone.env" --mount "type=bind,src=$home/keys,dst=/run/keys,readonly" "$name:$tag" >/dev/null
    echo "$tag" > "$home/current.tag"
    echo "started $name:$tag"
}

case "${1:-}" in
    build) docker build --no-cache -t "$name:${2:?line.sh build TAG [SRC]}" "${3:-$(dirname "$0")}" ;;
    up) up "${2:-}" ;;
    down) down ;;
    status)
        docker ps -a --filter "name=^$name$" --format '{{.Names}} {{.Image}} {{.Status}}'
        docker exec "$name" asterisk -rx 'pjsip show registrations'
        docker exec "$name" asterisk -rx 'core show channels count' ;;
    logs) docker logs --tail 200 "$name" ;;
    *) sed -n '2,3p' "$0"; exit 2 ;;
esac
