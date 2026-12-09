#!/bin/sh
# WireGuard relay between the public Droplet (edge, 10.77.0.1) and the home origin (10.77.0.2).
# Run as root from the release directory.
#   relay.sh edge                      create the Droplet key, print its public key
#   relay.sh home                      create the home key, print its public key
#   relay.sh edge HOME_PUBKEY          bring the tunnel up on the Droplet (UDP 51820)
#   relay.sh home EDGE_PUBKEY EDGE_IP  bring the tunnel up at home, which dials out to the Droplet
#   relay.sh cutover                   on the Droplet: stop serving locally, relay every host home
set -eu
usage() {
    sed -n '2,9s/^# \{0,1\}//p' "$0" >&2
    exit 2
}
ROLE=${1:-}
PEER=${2:-}
ENDPOINT=${3:-}
PORT=51820
DEPLOY=deploy/digitalocean

if [ "$ROLE" = cutover ]; then
    caddy validate --config "$DEPLOY/Caddyfile.edge" --adapter caddyfile
    # Refuse to switch while the home origin does not answer through the tunnel.
    curl -fsS -o /dev/null --max-time 10 -H 'Host: brumesh.bemeshlink.app' http://10.77.0.2/index.html
    systemctl disable --now brumesh-collect.timer brumesh-regions.timer brumesh-archive.timer brumesh-check.timer
    for unit in brumesh-collect brumesh-regions brumesh-archive brumesh-check; do
        while [ "$(systemctl is-active "$unit.service")" = activating ]; do sleep 5; done
    done
    apis=$(systemctl list-units --all --plain --no-legend 'brumesh-region-api@*.service' | awk '{print $1}')
    # The list contains only systemd unit names.
    # shellcheck disable=SC2086
    systemctl disable --now brumesh-api.service $apis
    install -m 0644 "$DEPLOY/Caddyfile.edge" /etc/caddy/Caddyfile
    systemctl reload caddy
    exit 0
fi

case $ROLE in
    edge) addr=10.77.0.1; peer_ip=10.77.0.2 ;;
    home) addr=10.77.0.2; peer_ip=10.77.0.1 ;;
    *) usage ;;
esac
if ! command -v wg >/dev/null; then
    DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends wireguard-tools
fi
umask 077
install -d -m 0700 /etc/wireguard
[ -s /etc/wireguard/wg0.key ] || wg genkey > /etc/wireguard/wg0.key
if [ -z "$PEER" ]; then
    wg pubkey < /etc/wireguard/wg0.key
    exit 0
fi
{
    printf '[Interface]\nAddress = %s/24\n' "$addr"
    printf 'PostUp = wg set %%i private-key /etc/wireguard/wg0.key\n'
    if [ "$ROLE" = edge ]; then
        printf 'ListenPort = %s\n' "$PORT"
    fi
    printf '\n[Peer]\nPublicKey = %s\nAllowedIPs = %s/32\n' "$PEER" "$peer_ip"
    if [ "$ROLE" = home ]; then
        [ -n "$ENDPOINT" ] || usage
        # Home has no public address: it dials out and keeps the NAT mapping open.
        printf 'Endpoint = %s:%s\nPersistentKeepalive = 25\n' "$ENDPOINT" "$PORT"
    fi
} > /etc/wireguard/wg0.conf
systemctl enable wg-quick@wg0
systemctl restart wg-quick@wg0
wg show wg0
