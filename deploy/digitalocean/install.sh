#!/bin/sh
# Run from the uploaded release directory as root on the origin server.
# BRUMESH_ROLE=droplet (default): public Droplet, data on the DigitalOcean volume.
# BRUMESH_ROLE=home: home server behind the WireGuard relay (relay.sh), data on the local disk.
set -eu
ROLE=${BRUMESH_ROLE:-droplet}
ROOT=/srv/brumesh
APP=/opt/brumesh
DEPLOY=deploy/digitalocean
DEV=/dev/disk/by-id/scsi-0DO_Volume_brumesh-insight-data
case $ROLE in
    droplet) CADDYFILE=Caddyfile; SETUP= ;;
    home) CADDYFILE=Caddyfile.home; SETUP=--plain-http
        if [ ! -r /etc/wireguard/wg0.conf ]; then
            printf '%s\n' 'Set up the relay first: sh deploy/digitalocean/relay.sh home ...' >&2
            exit 1
        fi ;;
    *) printf 'Unknown BRUMESH_ROLE: %s\n' "$ROLE" >&2; exit 1 ;;
esac
cloud-init status --wait || true
if ! /usr/bin/python3 -c 'import boto3' 2>/dev/null; then
    apt-get install -y --no-install-recommends python3-boto3
fi
id brumesh >/dev/null 2>&1 || useradd --system --gid caddy --no-create-home --shell /usr/sbin/nologin brumesh
mkdir -p "$ROOT"
if [ "$ROLE" = droplet ] && ! mountpoint -q "$ROOT"; then
    test "$(blkid -s TYPE -o value "$DEV")" = ext4
    if ! findmnt --fstab --target "$ROOT" >/dev/null; then
        printf '%s %s ext4 defaults,nofail,nodev,nosuid,noexec,x-systemd.device-timeout=30s 0 2\n' "$DEV" "$ROOT" >> /etc/fstab
    fi
    systemctl daemon-reload
    mount "$ROOT"
fi
install -d -o brumesh -g caddy -m 0700 "$ROOT/data"
install -d -o brumesh -g caddy -m 2750 "$ROOT/site"
# street scan pilot queue, shared by brumesh-api, the regional APIs and the worker (unused while off)
install -d -o brumesh -g caddy -m 0700 "$ROOT/scan"
install -d -o brumesh -g caddy -m 0700 "$ROOT/scan/cache" "$ROOT/scan/home"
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
# $SETUP is empty or a single flag.
# shellcheck disable=SC2086
apis=$(PYTHONPATH="$next" /usr/bin/python3 "$next/$DEPLOY/regions.py" setup $SETUP)
runuser -u brumesh -- env PYTHONPATH="$next" /usr/bin/python3 "$next/$DEPLOY/regions.py" directory
caddy validate --config "$DEPLOY/$CADDYFILE" --adapter caddyfile
install -m 0644 "$DEPLOY/mesh.caddy" /etc/caddy/mesh.caddy
install -m 0644 "$DEPLOY/$CADDYFILE" /etc/caddy/Caddyfile
if [ "$ROLE" = home ]; then
    # Caddy binds the relay address, so it starts only once the tunnel is up.
    install -d -m 0755 /etc/systemd/system/caddy.service.d
    printf '[Unit]\nRequires=wg-quick@wg0.service\nAfter=wg-quick@wg0.service\n' \
        > /etc/systemd/system/caddy.service.d/relay.conf
fi
# The analyses run on /opt/brumesh/python3: with an NVIDIA GPU on the home server, a venv holding
# the array extras (NumPy, SciPy, CuPy, XGBoost: coverage maps and the learned layer on the GPU,
# meshinsight/accel.py), elsewhere the system Python and the pure standard-library paths.
if [ "$ROLE" = home ] && command -v nvidia-smi >/dev/null 2>&1 && nvidia-smi -L >/dev/null 2>&1; then
    if [ ! -x "$APP/gpu-venv/bin/python" ]; then
        python3 -m venv --system-site-packages "$APP/gpu-venv"
    fi
    "$APP/gpu-venv/bin/pip" install -q --upgrade numpy scipy xgboost 'cupy-cuda12x[ctk]'
    python="$APP/gpu-venv/bin/python"
    # Remote training of the learned layer (meshinsight/remote.py, "learned": {"remote": "modal"}):
    # with a Modal token, the client and this release's function, which refuses jobs from another
    # version. A failed deploy only sends the training back to this machine.
    if [ -r /etc/brumesh/modal.env ]; then
        "$APP/gpu-venv/bin/pip" install -q --upgrade 'modal>=1.0'
        (set -a; . /etc/brumesh/modal.env; set +a
         cd "$next" && PYTHONPATH="$next" "$APP/gpu-venv/bin/modal" deploy deploy/digitalocean/modal_learned.py >/dev/null) \
            || printf '%s\n' 'Modal deploy failed: the learned layer trains locally.' >&2
        # Street scans reconstructed on a Modal card (recon.py --remote modal), when the pilot is set
        # up. The first deploy compiles gsplat into the image (about ten minutes); later ones reuse it.
        if [ -r /etc/brumesh/scan.env ]; then
            (set -a; . /etc/brumesh/modal.env; set +a
             cd "$next" && PYTHONPATH="$next" "$APP/gpu-venv/bin/modal" deploy deploy/digitalocean/modal_scan.py >/dev/null) \
                || printf '%s\n' 'Modal deploy failed: street scans are reconstructed locally.' >&2
        fi
    fi
else
    python=/usr/bin/python3
fi
# A wrapper, not a symlink: Python finds its venv (pyvenv.cfg) beside the path it was started from.
rm -f "$APP/python3.new"
printf '#!/bin/sh\nexec %s "$@"\n' "$python" > "$APP/python3.new"
chmod 0755 "$APP/python3.new"
mv -f "$APP/python3.new" "$APP/python3"
install -d -o brumesh -g caddy -m 0700 "$ROOT/data/cupy-cache"
ln -s "$next" "$APP/.current-$release"
mv -Tf "$APP/.current-$release" "$APP/current"
systemctl daemon-reload
systemctl enable brumesh-api.service
systemctl restart brumesh-api.service
# The generated list contains only systemd unit names.
systemctl enable $apis
systemctl restart $apis
systemctl enable --now brumesh-regions.timer
# Street scan pilot: never enabled here (see the README); a running worker picks up the new release.
systemctl try-restart brumesh-scan-worker.service
# Private observers pilot: never enabled here (private-broker.sh, see the README); a running ingest takes the new release.
systemctl try-restart brumesh-private-ingest.service
if [ "$ROLE" = home ]; then
    systemctl enable caddy
    systemctl reload-or-restart caddy
fi
