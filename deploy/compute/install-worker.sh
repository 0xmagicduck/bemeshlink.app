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
# Needs Docker Engine 28+ with Compose, curl and tar. Nothing else is touched:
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
    [ -f "$HOME_DIR/compose.yaml" ] || die "nothing installed in $HOME_DIR"
    (cd "$HOME_DIR" && docker compose -f compose.yaml $( [ -f compose.gpu.yaml ] && echo "-f compose.gpu.yaml" ) down) || true
    rm -rf "$HOME_DIR"; echo "worker removed"; exit 0 ;;
  "") ;;
  *) die "unknown option $1" ;;
esac

[ "$RESOURCE" = cpu ] || [ "$RESOURCE" = gpu ] || die "BEMESH_WORKER_RESOURCE must be cpu or gpu"
command -v docker >/dev/null || die "Docker is required: https://docs.docker.com/engine/install/"
docker compose version >/dev/null 2>&1 || die "Docker Compose plugin is required"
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


umask 077
printf '%s\n' "$TOKEN" > "$HOME_DIR/token"; chmod 0400 "$HOME_DIR/token"
tag="bemeshlink-worker:$RESOURCE"; target=cpu; files="-f $src/deploy/compute/compose.yaml"
if [ "$RESOURCE" = gpu ]; then
  target=gpu; tag="bemeshlink-worker-gpu:pilot"; files="$files -f $src/deploy/compute/compose.gpu.yaml"
fi
docker build --target "$target" -f "$src/deploy/compute/Dockerfile" -t "$tag" "$src" </dev/null

cat > "$HOME_DIR/env" <<EOF
BEMESH_WORKER_ORIGIN=$ORIGIN
BEMESH_WORKER_SPACE_HOST=$SPACE_HOST
BEMESH_WORKER_TOKEN_FILE=$HOME_DIR/token
BEMESH_WORKER_UID=$(id -u)
BEMESH_WORKER_GID=$(id -g)
BEMESH_WORKER_IMAGE=$tag
BEMESH_WORKER_GPU_IMAGE=$tag
COMPOSE_PROJECT_NAME=bemeshlink-worker
EOF
cp "$src/deploy/compute/compose.yaml" "$HOME_DIR/compose.yaml"
[ "$RESOURCE" = gpu ] && cp "$src/deploy/compute/compose.gpu.yaml" "$HOME_DIR/compose.gpu.yaml"

# shellcheck disable=SC2086
docker compose --env-file "$HOME_DIR/env" -f "$HOME_DIR/compose.yaml" \
  $( [ "$RESOURCE" = gpu ] && echo "-f $HOME_DIR/compose.gpu.yaml" ) up -d --remove-orphans </dev/null
echo "Worker ($RESOURCE) running. Logs: docker compose -p bemeshlink-worker logs -f worker"
