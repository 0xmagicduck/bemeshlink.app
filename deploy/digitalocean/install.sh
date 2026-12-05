#!/bin/sh
# Run from the uploaded release directory as root on the dedicated Droplet.
set -eu
ROOT=/srv/brumesh
APP=/opt/brumesh
DEPLOY=deploy/digitalocean
DEV=/dev/disk/by-id/scsi-0DO_Volume_brumesh-insight-data
cloud-init status --wait
if ! /usr/bin/python3 -c 'import boto3' 2>/dev/null; then
    apt-get install -y --no-install-recommends python3-boto3
fi
id brumesh >/dev/null 2>&1 || useradd --system --gid caddy --no-create-home --shell /usr/sbin/nologin brumesh
mkdir -p "$ROOT"
if ! mountpoint -q "$ROOT"; then
    test "$(blkid -s TYPE -o value "$DEV")" = ext4
    if ! findmnt --fstab --target "$ROOT" >/dev/null; then
        printf '%s %s ext4 defaults,nofail,nodev,nosuid,noexec,x-systemd.device-timeout=30s 0 2\n' "$DEV" "$ROOT" >> /etc/fstab
    fi
    systemctl daemon-reload
    mount "$ROOT"
fi
install -d -o brumesh -g caddy -m 0700 "$ROOT/data"
install -d -o brumesh -g caddy -m 2750 "$ROOT/site"
install -d -m 0755 "$APP/releases" /etc/brumesh
if [ ! -r "$DEPLOY/config.json" ] && [ ! -r /etc/brumesh/config.json ]; then
    printf '%s\n' 'Provide a deployment config for the first installation.' >&2
    exit 1
fi
release=$(date -u +%Y%m%dT%H%M%S%N)
next="$APP/releases/$release"
install -d -m 0755 "$next"
cp -r meshinsight deploy "$next/"
chmod -R a+rX "$next"
if [ -r "$DEPLOY/config.json" ]; then
    install -m 0644 "$DEPLOY/config.json" /etc/brumesh/config.json
fi
install -m 0644 "$DEPLOY"/brumesh-*.service "$DEPLOY"/brumesh-*.timer /etc/systemd/system/
apis=$(PYTHONPATH="$next" /usr/bin/python3 "$next/$DEPLOY/regions.py" setup)
runuser -u brumesh -- env PYTHONPATH="$next" /usr/bin/python3 "$next/$DEPLOY/regions.py" directory
caddy validate --config "$DEPLOY/Caddyfile" --adapter caddyfile
install -m 0644 "$DEPLOY/Caddyfile" /etc/caddy/Caddyfile
ln -s "$next" "$APP/.current-$release"
mv -Tf "$APP/.current-$release" "$APP/current"
systemctl daemon-reload
systemctl enable brumesh-api.service
systemctl restart brumesh-api.service
# The generated list contains only systemd unit names.
systemctl enable $apis
systemctl restart $apis
systemctl enable --now brumesh-regions.timer
