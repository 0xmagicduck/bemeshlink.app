#!/bin/sh
# Install (or update) a BeMeshLink compute worker on this machine, or on many over SSH.
#
#   One machine (Linux, macOS with Docker Desktop, Windows through WSL):
#     curl -fsSL https://bemeshlink.app/worker-install | sh
#   Nothing to configure and no invitation: the domain, the Space host and the worker credential
#   all come from the coordinator (self-enrollment, open while the owner keeps community mode on).
#   GPU: BEMESH_WORKER_RESOURCE=gpu. BEMESH_WORKER_TOKEN reuses an existing credential.
#
#   Many machines (file lines: "user@host [cpu|gpu]", each machine enrolls itself):
#     curl -fsSL https://bemeshlink.app/worker-install | sh -s -- --fleet workers.txt
#
#   Remove:  curl -fsSL https://bemeshlink.app/worker-install | sh -s -- --uninstall
#
# Re-running it updates the worker in place and keeps its credential.
# Needs curl and tar. On Linux, a missing Docker Engine is installed (get.docker.com, with sudo);
# elsewhere install Docker Desktop first. Compose is not needed. Nothing else is touched:
# everything lives in ${BEMESH_WORKER_HOME:-$HOME/.bemeshlink-worker}.
# Options (env): BEMESH_WORKER_ORIGIN, BEMESH_WORKER_SPACE_HOST, BEMESH_WORKER_RESOURCE (cpu|gpu),
# BEMESH_REF (git ref, default main), GITHUB_TOKEN (only if the repository is private).
set -eu

REPO="${BEMESH_REPO:-0xmagicduck/bemeshlink.app}"
REF="${BEMESH_REF:-main}"
ORIGIN="${BEMESH_WORKER_ORIGIN:-https://workers.bemeshlink.app}"
SPACE_HOST="${BEMESH_WORKER_SPACE_HOST:-}"   # empty: read from $ORIGIN/api/compute/v1/bootstrap
RESOURCE="${BEMESH_WORKER_RESOURCE:-cpu}"
HOME_DIR="${BEMESH_WORKER_HOME:-$HOME/.bemeshlink-worker}"
INSTALL_URL="${BEMESH_INSTALL_URL:-https://bemeshlink.app/worker-install}"
DOCKER=docker

die() { echo "install-worker: $*" >&2; exit 1; }

fleet() {
  file="$1"; [ -r "$file" ] || die "cannot read $file"
  ok=0; ko=0
  while read -r target res _; do
    case "${target:-}" in ""|\#*) continue ;; esac
    case "${res:-cpu}" in cpu|gpu) ;; *) echo "skip $target: resource must be cpu or gpu" >&2; ko=$((ko+1)); continue ;; esac
    echo "==> $target"
    # Each machine downloads the installer itself and enrolls on its own.
    if ssh -o BatchMode=yes -o ConnectTimeout=10 "$target" \
         "curl -fsSL '$INSTALL_URL' | BEMESH_WORKER_RESOURCE='${res:-$RESOURCE}' BEMESH_WORKER_ORIGIN='$ORIGIN' BEMESH_REF='$REF' sh" </dev/null
    then ok=$((ok+1)); else ko=$((ko+1)); echo "FAILED: $target" >&2; fi
  done < "$file"
  echo "fleet: $ok ok, $ko failed"; [ "$ko" -eq 0 ]
}

case "${1:-}" in
  --fleet) [ -n "${2:-}" ] || die "usage: --fleet FILE"; fleet "$2"; exit $? ;;
  --uninstall)
    [ -d "$HOME_DIR" ] || die "nothing installed in $HOME_DIR"
    docker info >/dev/null 2>&1 || DOCKER="sudo docker"
    $DOCKER rm -f bemeshlink-worker bemeshlink-worker-egress >/dev/null 2>&1 || true
    $DOCKER network rm bemeshlink-worker-isolated bemeshlink-worker-outbound >/dev/null 2>&1 || true
    rm -rf "$HOME_DIR"; echo "worker removed (revoke it in /admin to cut its credential)"; exit 0 ;;
  "") ;;
  *) die "unknown option $1" ;;
esac

[ "$RESOURCE" = cpu ] || [ "$RESOURCE" = gpu ] || die "BEMESH_WORKER_RESOURCE must be cpu or gpu"
sudo_cmd() { if [ "$(id -u)" -eq 0 ]; then "$@"; else sudo "$@"; fi; }
if ! command -v docker >/dev/null; then
  [ "$(uname -s)" = Linux ] || die "install Docker Desktop first: https://docs.docker.com/get-docker/"
  echo "Installing Docker Engine (get.docker.com)..."
  curl -fsSL https://get.docker.com | sudo_cmd sh >/dev/null || die "Docker installation failed"
  sudo_cmd systemctl enable --now docker >/dev/null 2>&1 || true
fi
# A user outside the docker group goes through sudo rather than being added to it.
docker info >/dev/null 2>&1 || { sudo_cmd docker info >/dev/null 2>&1 && DOCKER="sudo docker"; } \
  || die "cannot reach the Docker daemon (is it running?)"
major="$($DOCKER version --format '{{.Server.Version}}' 2>/dev/null | cut -d. -f1)"
[ "${major:-0}" -ge 28 ] 2>/dev/null || die "Docker Engine 28+ is required (isolated gateway mode); found ${major:-none}"
command -v curl >/dev/null && command -v tar >/dev/null || die "curl and tar are required"

# Token: given, else the one kept from a previous install (updates keep the worker's identity and
# its ranking), else the worker enrolls itself (open to everyone while the owner allows it).
TOKEN="${BEMESH_WORKER_TOKEN:-}"
[ -n "$TOKEN" ] || { [ -r "$HOME_DIR/token" ] && TOKEN="$(cat "$HOME_DIR/token")"; } || true
if [ -z "$TOKEN" ]; then
  echo "Joining the community ($RESOURCE)..."
  TOKEN="$(curl -fsS --max-time 15 -X POST -H 'Content-Type: application/json' -d "{\"resource\":\"$RESOURCE\"}" \
    "$ORIGIN/api/compute/v1/enroll" </dev/null | sed -n 's/.*"token": *"\([A-Za-z0-9._-]*\)".*/\1/p')" || true
  [ -n "$TOKEN" ] || die "enrollment refused: community mode is closed or the server is unreachable"
fi

if [ -z "$SPACE_HOST" ]; then
  SPACE_HOST="$(curl -fsS --max-time 15 "$ORIGIN/api/compute/v1/bootstrap" </dev/null \
    | sed -n 's/.*"space_host": *"\([A-Za-z0-9.-]*\)".*/\1/p')" || true
  [ -n "$SPACE_HOST" ] || die "cannot read the configuration from $ORIGIN (coordinator not open yet?)"
fi
mkdir -p "$HOME_DIR"; chmod 700 "$HOME_DIR"
src="$HOME_DIR/src"; tmp="$(mktemp -d)"; trap 'rm -rf "$tmp"' EXIT

echo "Downloading $REPO@$REF"
curl -fsSL ${GITHUB_TOKEN:+-H "Authorization: Bearer $GITHUB_TOKEN"} \
  "https://api.github.com/repos/$REPO/tarball/$REF" -o "$tmp/src.tgz" || die "download failed (private repo? set GITHUB_TOKEN)"
rm -rf "$src"; mkdir -p "$src"; tar -xzf "$tmp/src.tgz" -C "$src" --strip-components=1 </dev/null

# The worker never runs as root: root installs (cloud-init, sudo) use the image's UID 10001.
uid="$(id -u)"; gid="$(id -g)"
[ "$uid" -eq 0 ] && { uid=10001; gid=10001; }
umask 077
rm -f "$HOME_DIR/token"
printf '%s\n' "$TOKEN" > "$HOME_DIR/token"
[ "$(id -u)" -eq 0 ] && chown "$uid:$gid" "$HOME_DIR/token"
chmod 0400 "$HOME_DIR/token"
tag="bemeshlink-worker:$RESOURCE"; target=cpu
[ "$RESOURCE" = gpu ] && { target=gpu; tag="bemeshlink-worker-gpu:pilot"; }
$DOCKER build -q --target "$target" -f "$src/deploy/compute/Dockerfile" -t "$tag" "$src" </dev/null >/dev/null
rm -rf "$src"

cpus="$(getconf _NPROCESSORS_ONLN 2>/dev/null || echo 1)"; [ "$cpus" -gt 2 ] && cpus=2
printf 'BEMESH_WORKER_ORIGIN=%s\nBEMESH_WORKER_SPACE_HOST=%s\nBEMESH_WORKER_RESOURCE=%s\nBEMESH_REF=%s\n' \
  "$ORIGIN" "$SPACE_HOST" "$RESOURCE" "$REF" > "$HOME_DIR/env"

# Same isolation as deploy/compute/compose.yaml, with plain Docker (no Compose needed): the worker
# sits on an internal network with an isolated gateway and reaches only the two allowed HTTPS
# hosts through the relay, which alone joins an outbound network.
$DOCKER network inspect bemeshlink-worker-isolated >/dev/null 2>&1 || $DOCKER network create --internal \
  -o com.docker.network.bridge.gateway_mode_ipv4=isolated bemeshlink-worker-isolated >/dev/null
$DOCKER network inspect bemeshlink-worker-outbound >/dev/null 2>&1 \
  || $DOCKER network create bemeshlink-worker-outbound >/dev/null
$DOCKER rm -f bemeshlink-worker bemeshlink-worker-egress >/dev/null 2>&1 || true
harden="--init --restart unless-stopped --read-only --cap-drop ALL --security-opt no-new-privileges:true"
harden="$harden --log-opt max-size=5m --log-opt max-file=2"
# shellcheck disable=SC2086
$DOCKER run -d --name bemeshlink-worker-egress $harden --user 10001:10001 --cpus 0.5 --memory 96m --pids-limit 48 \
  -e BEMESH_WORKER_ORIGIN="$ORIGIN" -e BEMESH_WORKER_SPACE_HOST="$SPACE_HOST" \
  --network bemeshlink-worker-isolated --network-alias egress \
  --entrypoint python "$tag" -m meshinsight.compute.egress </dev/null >/dev/null
$DOCKER network connect bemeshlink-worker-outbound bemeshlink-worker-egress
gpu=""; memory=512m
[ "$RESOURCE" = gpu ] && { gpu="--gpus all -e CUPY_CACHE_DIR=/tmp/cupy"; memory=2g; }
# shellcheck disable=SC2086
$DOCKER run -d --name bemeshlink-worker $harden $gpu --user "$uid:$gid" --stop-timeout 10 \
  --tmpfs /tmp:size=64m,noexec,nosuid,nodev --cpus "$cpus" --memory "$memory" --pids-limit 64 \
  --health-cmd "python -m meshinsight.compute.worker --healthcheck" --health-interval 60s --health-retries 3 \
  -e BEMESH_WORKER_ORIGIN="$ORIGIN" -e BEMESH_WORKER_RESOURCE="$RESOURCE" \
  -e BEMESH_WORKER_TOKEN_FILE=/run/secrets/worker_token -e HTTPS_PROXY=http://egress:3128 \
  --mount "type=bind,src=$HOME_DIR/token,dst=/run/secrets/worker_token,readonly" \
  --network bemeshlink-worker-isolated "$tag" </dev/null >/dev/null
echo "Worker ($RESOURCE, $cpus CPU) running and enrolled. Logs: $DOCKER logs -f bemeshlink-worker"
