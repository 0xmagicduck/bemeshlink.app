#!/bin/sh
# Install (or update) a BeMeshLink compute worker on this machine, or on many over SSH.
#
#   One machine:
#     curl -fsSL https://raw.githubusercontent.com/0xmagicduck/bemeshlink.app/main/deploy/compute/install-worker.sh \
#       | sh
#   Nothing to configure: the domain, the Space host and the worker credential all come from the
#   coordinator (community enrollment). A trusted/GPU worker passes BEMESH_WORKER_TOKEN (invitation).
#
#   Many machines (file lines: "user@host TOKEN [cpu|gpu]", one invitation token per worker):
#     sh install-worker.sh --fleet workers.txt
#
#   Remove:  sh install-worker.sh --uninstall
#
# Re-running it updates the worker in place and keeps its credential.
# Needs Docker Engine 28+ (Compose is not needed), curl and tar. Nothing else is touched:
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

die() { echo "install-worker: $*" >&2; exit 1; }

fleet() {
  [ -f "$0" ] || die "--fleet must run from a downloaded file, not a pipe"
  file="$1"; [ -r "$file" ] || die "cannot read $file"
  ok=0; ko=0
  while read -r target token res _; do
    case "${target:-}" in ""|\#*) continue ;; esac
    [ -n "${token:-}" ] || { echo "skip $target: no token" >&2; ko=$((ko+1)); continue; }
    echo "==> $target"
    # Script and token go over the SSH channel (stdin), never on a command line visible in `ps`.
    if { printf 'BEMESH_WORKER_TOKEN=%s; export BEMESH_WORKER_TOKEN\n' "$token"; cat "$0"; } | ssh -o BatchMode=yes -o ConnectTimeout=10 "$target" \
         "BEMESH_WORKER_RESOURCE='${res:-$RESOURCE}' BEMESH_WORKER_ORIGIN='$ORIGIN' BEMESH_WORKER_SPACE_HOST='$SPACE_HOST' \
          BEMESH_REF='$REF' GITHUB_TOKEN='${GITHUB_TOKEN:-}' sh -c 'f=\$(mktemp) && cat >\"\$f\" && sh \"\$f\"; rc=\$?; rm -f \"\$f\"; exit \$rc'"
    then ok=$((ok+1)); else ko=$((ko+1)); echo "FAILED: $target" >&2; fi
  done < "$file"
  echo "fleet: $ok ok, $ko failed"; [ "$ko" -eq 0 ]
}

case "${1:-}" in
  --fleet) [ -n "${2:-}" ] || die "usage: --fleet FILE"; fleet "$2"; exit $? ;;
  --uninstall)
    [ -d "$HOME_DIR" ] || die "nothing installed in $HOME_DIR"
    docker rm -f bemeshlink-worker bemeshlink-worker-egress >/dev/null 2>&1 || true
    docker network rm bemeshlink-worker-isolated bemeshlink-worker-outbound >/dev/null 2>&1 || true
    rm -rf "$HOME_DIR"; echo "worker removed (revoke it in /admin to cut its credential)"; exit 0 ;;
  "") ;;
  *) die "unknown option $1" ;;
esac

[ "$RESOURCE" = cpu ] || [ "$RESOURCE" = gpu ] || die "BEMESH_WORKER_RESOURCE must be cpu or gpu"
command -v docker >/dev/null || die "Docker is required: https://docs.docker.com/engine/install/"
major="$(docker version --format '{{.Server.Version}}' 2>/dev/null | cut -d. -f1)"
[ "${major:-0}" -ge 28 ] 2>/dev/null || die "Docker Engine 28+ is required (isolated gateway mode); found ${major:-none}"
command -v curl >/dev/null && command -v tar >/dev/null || die "curl and tar are required"

# Token: given (invitation, or fleet mode), else the one kept from a previous install, else the
# worker enrolls itself as a community volunteer (open to everyone while the owner allows it).
TOKEN="${BEMESH_WORKER_TOKEN:-}"
[ -n "$TOKEN" ] || { [ -r "$HOME_DIR/token" ] && TOKEN="$(cat "$HOME_DIR/token")"; } || true
if [ -z "$TOKEN" ]; then
  [ "$RESOURCE" = cpu ] || die "a GPU worker needs an invitation token (BEMESH_WORKER_TOKEN)"
  echo "Joining the community..."
  TOKEN="$(curl -fsS --max-time 15 -X POST -H 'Content-Type: application/json' -d '{}' \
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
docker build -q --target "$target" -f "$src/deploy/compute/Dockerfile" -t "$tag" "$src" </dev/null >/dev/null
rm -rf "$src"

cpus="$(getconf _NPROCESSORS_ONLN 2>/dev/null || echo 1)"; [ "$cpus" -gt 2 ] && cpus=2
printf 'BEMESH_WORKER_ORIGIN=%s\nBEMESH_WORKER_SPACE_HOST=%s\nBEMESH_WORKER_RESOURCE=%s\nBEMESH_REF=%s\n' \
  "$ORIGIN" "$SPACE_HOST" "$RESOURCE" "$REF" > "$HOME_DIR/env"

# Same isolation as deploy/compute/compose.yaml, with plain Docker (no Compose needed): the worker
# sits on an internal network with an isolated gateway and reaches only the two allowed HTTPS
# hosts through the relay, which alone joins an outbound network.
docker network inspect bemeshlink-worker-isolated >/dev/null 2>&1 || docker network create --internal \
  -o com.docker.network.bridge.gateway_mode_ipv4=isolated bemeshlink-worker-isolated >/dev/null
docker network inspect bemeshlink-worker-outbound >/dev/null 2>&1 \
  || docker network create bemeshlink-worker-outbound >/dev/null
docker rm -f bemeshlink-worker bemeshlink-worker-egress >/dev/null 2>&1 || true
harden="--init --restart unless-stopped --read-only --cap-drop ALL --security-opt no-new-privileges:true"
harden="$harden --log-opt max-size=5m --log-opt max-file=2"
# shellcheck disable=SC2086
docker run -d --name bemeshlink-worker-egress $harden --user 10001:10001 --cpus 0.5 --memory 96m --pids-limit 48 \
  -e BEMESH_WORKER_ORIGIN="$ORIGIN" -e BEMESH_WORKER_SPACE_HOST="$SPACE_HOST" \
  --network bemeshlink-worker-isolated --network-alias egress \
  --entrypoint python "$tag" -m meshinsight.compute.egress </dev/null >/dev/null
docker network connect bemeshlink-worker-outbound bemeshlink-worker-egress
gpu=""; memory=512m
[ "$RESOURCE" = gpu ] && { gpu="--gpus all -e CUPY_CACHE_DIR=/tmp/cupy"; memory=2g; }
# shellcheck disable=SC2086
docker run -d --name bemeshlink-worker $harden $gpu --user "$uid:$gid" --stop-timeout 10 \
  --tmpfs /tmp:size=64m,noexec,nosuid,nodev --cpus "$cpus" --memory "$memory" --pids-limit 64 \
  --health-cmd "python -m meshinsight.compute.worker --healthcheck" --health-interval 60s --health-retries 3 \
  -e BEMESH_WORKER_ORIGIN="$ORIGIN" -e BEMESH_WORKER_RESOURCE="$RESOURCE" \
  -e BEMESH_WORKER_TOKEN_FILE=/run/secrets/worker_token -e HTTPS_PROXY=http://egress:3128 \
  --mount "type=bind,src=$HOME_DIR/token,dst=/run/secrets/worker_token,readonly" \
  --network bemeshlink-worker-isolated "$tag" </dev/null >/dev/null
echo "Worker ($RESOURCE, $cpus CPU) running. Logs: docker logs -f bemeshlink-worker"
