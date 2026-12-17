#!/bin/bash
# Operate the BeMeshLink BBS container. Nothing here touches the BeMeshLink origin, its tunnel or its data.
#   bbs.sh build TAG SRC | up [TAG] | down | restart | status | logs
#   bbs.sh backup | restore FILE | radio on|off | setup-radio [NAME] | rollback [TAG]
set -euo pipefail

home=${BBS_HOME:-"$HOME/.local/share/bemeshlink-bbs"}
name=bemeshlink-bbs
envfile=$home/bbs.env
data=$home/data
image=bemeshlink-bbs

conf() { sed -n "s/^$1=//p" "$envfile" | tail -n 1; }  # non-secret settings only
running() { [ "$(docker inspect -f '{{.State.Running}}' "$name" 2>/dev/null)" = true ]; }
tag_of() { cat "$home/$1.tag" 2>/dev/null || true; }

common() {
    args=(--user "$(id -u):$(id -g)" --read-only --tmpfs /tmp:size=16m,mode=1777
          --cap-drop ALL --security-opt no-new-privileges --pids-limit 64
          --env-file "$envfile" --mount "type=bind,src=$data,dst=/data")
    if [ "$(conf BBS_RADIO)" = meshcore ]; then
        dev=$(conf BBS_RADIO_DEVICE)
        if [ -e "$dev" ]; then
            # Only this serial device, with the group that owns it: no privileged mode, no Docker socket.
            args+=(--device "$dev:/dev/meshcore" --group-add "$(stat -c %g "$(readlink -f "$dev")")")
        else
            echo "warning: $dev is absent, the BBS starts without its radio (restart it once plugged)" >&2
        fi
    fi
}

up() {
    tag=${1:-$(tag_of current)}
    [ -n "$tag" ] || { echo "no tag: bbs.sh up TAG" >&2; exit 2; }
    [ -f "$envfile" ] || { echo "missing $envfile" >&2; exit 2; }
    mkdir -p "$data/backups"
    common
    docker run --detach --name "$name" --restart unless-stopped \
        --cpus 0.5 --memory 256m --memory-swap 256m \
        --log-driver json-file --log-opt max-size=5m --log-opt max-file=3 \
        --publish 127.0.0.1:8790:8790 \
        "${args[@]}" "$image:$tag" serve >/dev/null
    current=$(tag_of current)
    if [ -n "$current" ] && [ "$current" != "$tag" ]; then echo "$current" > "$home/previous.tag"; fi
    echo "$tag" > "$home/current.tag"
    echo "started $image:$tag"
}

down() {
    if docker inspect "$name" >/dev/null 2>&1; then
        docker stop -t 20 "$name" >/dev/null
        docker rm "$name" >/dev/null
        echo "stopped $name"
    fi
}

once() {  # one-shot command in the BBS image with the service stopped
    common
    docker run --rm "${args[@]}" "$image:$(tag_of current)" "$@"
}

case "${1:-}" in
    build)
        docker build -f "$3/deploy/bbs/Dockerfile" -t "$image:$2" "$3" ;;
    up) up "${2:-}" ;;
    down) down ;;
    restart) down; up ;;
    status)
        docker ps -a --filter "name=^$name$" --format '{{.Names}} {{.Image}} {{.Status}}'
        curl -fsS http://127.0.0.1:8790/healthz && echo || echo "web: unreachable" ;;
    logs) docker logs --tail 200 "$name" ;;
    backup)
        if running; then docker exec "$name" python -m bbs backup; else once backup; fi ;;
    restore)
        file=$(basename "${2:?bbs.sh restore FILE (a file of $data/backups)}")
        [ -f "$data/backups/$file" ] || { echo "not found: $data/backups/$file" >&2; exit 2; }
        if running; then docker exec "$name" python -m bbs backup; fi
        down
        once restore "/data/backups/$file"
        up ;;
    radio)
        state=${2:?bbs.sh radio on|off}
        if running; then docker exec "$name" python -m bbs radio "$state"; else once radio "$state"; fi ;;
    setup-radio)
        down
        rc=0
        once setup-radio "${2:-BeMeshLink BBS}" || rc=$?
        up
        exit "$rc" ;;
    rollback)
        tag=${2:-$(tag_of previous)}
        [ -n "$tag" ] || { echo "no previous tag" >&2; exit 2; }
        if running; then docker exec "$name" python -m bbs backup; fi
        down
        up "$tag" ;;
    *)
        sed -n '2,4p' "$0"; exit 2 ;;
esac
