#!/bin/bash
# BeMeshLink community worker on a Vast.ai GPU instance (template: create-template.sh).
#
# A Vast instance is already a container, so worker-install (which drives Docker) cannot run here:
# this script installs the worker's Python stack in a virtualenv, downloads the code at BEMESH_REF,
# enrolls one GPU worker per card (one token each, kept in /workspace so a restarted instance keeps
# its ranking) and supervises them as an unprivileged user. Workers only make outbound HTTPS
# calls: no port is opened. When the coordinator moves to a newer kernel, the supervisor downloads
# the code again and restarts the workers.
#
# Options (env, all optional): BEMESH_REF (main), BEMESH_REPO, BEMESH_WORKER_ORIGIN,
# BEMESH_WORKER_SLOTS (per GPU; empty: the worker's default, 4 leases in flight sharing the card),
# BEMESH_VAST_CPU=1 (also a CPU worker on the cores the instance is granted).
set -euo pipefail

REPO="${BEMESH_REPO:-0xmagicduck/bemeshlink.app}"
REF="${BEMESH_REF:-main}"
ORIGIN="${BEMESH_WORKER_ORIGIN:-https://workers.bemeshlink.app}"
DATA="${BEMESH_VAST_DATA:-/workspace/bemeshlink}"
VENV=/opt/bemeshlink/venv
APP=/opt/bemeshlink/app
LOG="$DATA/supervisor.log"

mkdir -p "$DATA" /opt/bemeshlink
exec >>"$LOG" 2>&1
echo "$(date -u +%FT%TZ) onstart: $REPO@$REF -> $ORIGIN"

id bemesh >/dev/null 2>&1 || useradd --system --create-home --shell /usr/sbin/nologin bemesh

if [ ! -x "$VENV/bin/python" ]; then
  python3 -m venv "$VENV"
  "$VENV/bin/pip" install --no-cache-dir --upgrade pip
fi
install_deps() {  # at every start and code update, not only in a new venv: a release may add one
  # The same pins as deploy/compute/Dockerfile's gpu-deps stage; [ctk] brings NVRTC, so any CUDA image works.
  "$VENV/bin/pip" install --no-cache-dir -q 'numpy>=1.26,<3' 'numba>=0.61,<0.64' 'scipy>=1.11,<2' 'cupy-cuda12x[ctk]>=13,<15' 'xgboost-cpu>=2.0,<4' \
    || echo "$(date -u +%FT%TZ) dependency install failed: the workers keep the installed ones"
}
install_deps

fetch_code() {  # the running code stays in place until the new one is complete
  local tmp top
  tmp="$(mktemp -d)"
  if ! "$VENV/bin/python" - "$REPO" "$REF" "$tmp" <<'PY'
import io, sys, tarfile, urllib.request
repo, ref, dest = sys.argv[1:]
raw = urllib.request.urlopen(urllib.request.Request(f"https://codeload.github.com/{repo}/tar.gz/{ref}",
                             headers={"User-Agent": "BeMeshLink-worker (vast.ai)"}), timeout=60).read()
with tarfile.open(fileobj=io.BytesIO(raw)) as tar:
    members = [m for m in tar.getmembers() if "/meshinsight/" in m.name and (m.isfile() or m.isdir())]
    try:
        tar.extractall(dest, members=members, filter="data")
    except TypeError:                     # Python without extraction filters
        tar.extractall(dest, members=members)
PY
  then
    rm -rf "$tmp"; echo "$(date -u +%FT%TZ) code download failed"; return 1
  fi
  top="$(find "$tmp" -mindepth 1 -maxdepth 1 -type d | head -n 1)"
  if [ -z "$top" ] || [ ! -f "$top/meshinsight/compute/worker.py" ]; then
    rm -rf "$tmp"; echo "$(date -u +%FT%TZ) code archive incomplete"; return 1
  fi
  chmod -R a+rX "$top"
  rm -rf "$APP.old"
  [ -d "$APP" ] && mv "$APP" "$APP.old"
  mv "$top" "$APP"
  rm -rf "$tmp" "$APP.old"
}

enroll() {  # token file, resource
  [ -s "$1" ] && return 0
  "$VENV/bin/python" - "$ORIGIN" "$2" "$1" <<'PY'
import json, os, sys, urllib.request
origin, resource, path = sys.argv[1:]
request = urllib.request.Request(f"{origin}/api/compute/v1/enroll", method="POST",
                                 data=json.dumps({"resource": resource}).encode(),
                                 headers={"Content-Type": "application/json",
                                          # Cloudflare can refuse Python's default User-Agent (403)
                                          "User-Agent": "BeMeshLink-worker (vast.ai)"})
token = json.load(urllib.request.urlopen(request, timeout=15))["token"]
fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
os.write(fd, token.encode()); os.close(fd)
PY
  chown bemesh "$1"
  echo "$(date -u +%FT%TZ) enrolled $(basename "$1")"
}

fetch_code || [ -d "$APP" ] || exit 1
gpus="$(nvidia-smi -L 2>/dev/null | grep -c '^GPU ' || true)"
[ "${gpus:-0}" -ge 1 ] || { echo "no GPU visible: rent an instance with a GPU"; exit 1; }
workers=()
for ((g = 0; g < gpus; g++)); do
  enroll "$DATA/token-gpu-$g" gpu
  workers+=("gpu:$g")
done
if [ "${BEMESH_VAST_CPU:-0}" = 1 ]; then
  enroll "$DATA/token-cpu" cpu
  workers+=("cpu:-")
fi
mkdir -p "$DATA/cache"
chown -R bemesh "$DATA/cache"

start() {  # kind:gpu-index; sets $started to the worker's pid
  local kind="${1%%:*}" gpu="${1##*:}" token cores slots
  if [ "$kind" = gpu ]; then
    token="$DATA/token-gpu-$gpu"; slots="${BEMESH_WORKER_SLOTS:-}"
  else
    # The cores Vast grants (cgroup quota), not nproc: the host's 56 cores are not all ours.
    token="$DATA/token-cpu"
    cores="$(PYTHONPATH="$APP" "$VENV/bin/python" -c 'from meshinsight.parallel import worker_count; print(worker_count())' 2>/dev/null || nproc)"
    slots=$(( cores > gpus ? cores - gpus : 1 ))     # one core stays with each GPU worker
  fi
  (cd "$APP" && exec setpriv --reuid bemesh --regid bemesh --init-groups env -i \
     PATH="$VENV/bin:/usr/bin:/bin" HOME=/home/bemesh PYTHONPATH="$APP" PYTHONUNBUFFERED=1 \
     CUDA_VISIBLE_DEVICES="${gpu/-/}" \
     BEMESH_WORKER_ORIGIN="$ORIGIN" BEMESH_WORKER_TOKEN_FILE="$token" BEMESH_WORKER_RESOURCE="$kind" \
     BEMESH_WORKER_SLOTS="$slots" BEMESH_WORKER_CACHE="$DATA/cache" \
     BEMESH_WORKER_UPDATE_FILE="$DATA/update" NUMBA_CACHE_DIR="$DATA/cache/numba" \
     CUPY_CACHE_DIR="$DATA/cache/cupy" \
     "$VENV/bin/python" -m meshinsight.compute.worker) >>"$DATA/worker-$kind-${gpu/-/0}.log" 2>&1 </dev/null &
  started=$!
}

supervise() {
  declare -A pids=()
  rm -f "$DATA/update"
  while true; do
    if [ -e "$DATA/update" ]; then                 # the coordinator runs newer code: follow it
      echo "$(date -u +%FT%TZ) kernel changed: updating the code"
      for w in "${!pids[@]}"; do kill "${pids[$w]}" 2>/dev/null || true; done
      wait || true
      pids=()
      fetch_code && install_deps && rm -f "$DATA/update"
    fi
    for w in "${workers[@]}"; do
      if [ -z "${pids[$w]:-}" ] || ! kill -0 "${pids[$w]}" 2>/dev/null; then
        start "$w"
        pids[$w]="$started"
        echo "$(date -u +%FT%TZ) started $w (pid ${pids[$w]})"
      fi
    done
    sleep 60
  done
}

chown bemesh "$DATA"
supervise </dev/null >>"$LOG" 2>&1 &
disown
echo "$(date -u +%FT%TZ) supervisor running: ${workers[*]}"
