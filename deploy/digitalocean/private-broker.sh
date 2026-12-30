#!/bin/sh
# Private observers pilot (meshinsight/privobs.py, docs/observateurs-prives.md): the MQTT broker on the origin.
# Mosquitto listens on the loopback only. Observers reach it as wss://brumesh.bemeshlink.app/mqtt (TLS on the
# Droplet, WireGuard, then Caddy here: mesh.caddy, mesh-private-mqtt); the ingest uses 127.0.0.1:1883.
# Run as root:
#   sh private-broker.sh setup                    Mosquitto, its configuration and the ingest account
#                                                 (password generated into /etc/brumesh/private.env)
#   sh private-broker.sh add <account> <PUBKEY>   an observer account, allowed to publish under
#                                                 brumesh/private/<PUBKEY>/ only; its password on stdin
#   sh private-broker.sh remove <account>
set -eu
CONF=/etc/mosquitto/conf.d/brumesh-private.conf
PASSWD=/etc/mosquitto/brumesh-private.passwd
ACL=/etc/mosquitto/brumesh-private.acl
ENV=/etc/brumesh/private.env
INGEST=meshinsight-ingest
PREFIX=brumesh/private
umask 077

# The broker (2.0.22) wants to own them, as it re-reads them unprivileged on reload; mosquitto_passwd's
# warning that root should own them is the other side of the same transition and harmless.
own() {
    chown mosquitto:mosquitto "$PASSWD" "$ACL"
    chmod 0600 "$PASSWD" "$ACL"
}

# drop an account's block from the ACL (a block runs from its "user" line to the next one)
drop() {
    tmp=$(mktemp)
    awk -v a="user $1" '/^user /{skip=($0==a)} !skip' "$ACL" > "$tmp"
    mv "$tmp" "$ACL"
}

case ${1:-} in
setup)
    if ! command -v mosquitto_passwd >/dev/null 2>&1; then
        apt-get install -y --no-install-recommends mosquitto
    fi
    # the ingest runs on /opt/brumesh/python3, which sees the system packages (install.sh)
    /usr/bin/python3 -c 'import paho.mqtt.client' 2>/dev/null || apt-get install -y --no-install-recommends python3-paho-mqtt
    cat > "$CONF" <<'EOF'
# BeMeshLink private observers pilot (deploy/digitalocean/private-broker.sh). Loopback only: observers come
# through Caddy (wss://brumesh.bemeshlink.app/mqtt), the ingest through 1883.
per_listener_settings false
allow_anonymous false
password_file /etc/mosquitto/brumesh-private.passwd
acl_file /etc/mosquitto/brumesh-private.acl
# A firmware message is under 1 KB. The ingest's persistent session keeps what arrives while it restarts,
# QoS 0 packets included.
max_packet_size 16384
max_queued_messages 50000
queue_qos0_messages true
persistent_client_expiration 14d

listener 1883 127.0.0.1

listener 9001 127.0.0.1
protocol websockets
EOF
    chmod 0644 "$CONF"
    [ -f "$PASSWD" ] || : > "$PASSWD"
    [ -f "$ACL" ] || printf '# The ingest reads every private observer.\nuser %s\ntopic read %s/#\n' "$INGEST" "$PREFIX" > "$ACL"
    own
    if [ ! -s "$ENV" ]; then
        pw=$(head -c 48 /dev/urandom | base64 | tr -dc 'A-Za-z0-9' | cut -c1-40)
        printf 'MESHINSIGHT_PRIVATE_MQTT_PASSWORD=%s\n' "$pw" > "$ENV"
        chmod 0600 "$ENV"
        mosquitto_passwd -b "$PASSWD" "$INGEST" "$pw"
        own
    fi
    systemctl enable mosquitto
    systemctl restart mosquitto
    ;;
add)
    account=${2:?account}
    key=$(printf %s "${3:?public key}" | tr a-f A-F)
    if ! printf %s "$account" | grep -Eqx 'obs-[a-z0-9][a-z0-9.-]{1,46}'; then
        echo 'account: obs-<observer id>' >&2; exit 1
    fi
    if ! printf %s "$key" | grep -Eqx '[0-9A-F]{64}'; then
        echo 'public key: 64 hex characters' >&2; exit 1
    fi
    IFS= read -r pw || true
    if [ "${#pw}" -lt 20 ]; then
        echo 'password: at least 20 characters on stdin' >&2; exit 1
    fi
    mosquitto_passwd -b "$PASSWD" "$account" "$pw"
    drop "$account"
    # the firmware writes the key in upper case; the lower-case line covers other publishers
    printf '\nuser %s\ntopic write %s/%s/#\ntopic write %s/%s/#\n' "$account" "$PREFIX" "$key" "$PREFIX" \
        "$(printf %s "$key" | tr A-F a-f)" >> "$ACL"
    own
    systemctl reload mosquitto
    ;;
remove)
    account=${2:?account}
    mosquitto_passwd -D "$PASSWD" "$account"
    drop "$account"
    own
    systemctl reload mosquitto
    ;;
*)
    echo "usage: $0 setup | add <account> <PUBKEY> (password on stdin) | remove <account>" >&2
    exit 2
    ;;
esac
