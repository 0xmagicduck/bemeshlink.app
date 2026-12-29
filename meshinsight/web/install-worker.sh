#!/bin/sh
# Install (or update) a BeMeshLink compute worker on this machine, or on many over SSH.
#
#   One machine (Linux, Raspberry Pi, macOS with Docker Desktop, Windows through WSL):
#     curl -fsSL https://bemeshlink.app/worker-install | sh
#   Nothing to configure and no invitation: the domain, the Space host and the worker credential
#   all come from the coordinator (self-enrollment, open while the owner keeps community mode on).
#   The machine is sized automatically: one slot per core within its memory, a second worker for
#   an NVIDIA GPU that Docker can reach, the lowest CPU priority (it only takes idle time), and
#   an hourly check that rebuilds the worker when the coordinator moves to new code.
#   Raspberry Pi: 3, 4, 5 or Zero 2 W with a 64-bit OS (Raspberry Pi OS 64-bit, Ubuntu arm64).
#
#   Many machines (file lines: "user@host [auto|cpu|gpu]", each machine enrolls itself):
#     curl -fsSL https://bemeshlink.app/worker-install | sh -s -- --fleet workers.txt
#
#   Remove:  curl -fsSL https://bemeshlink.app/worker-install | sh -s -- --uninstall
#
# Re-running it updates the worker in place and keeps its credential.
# Needs curl and tar. On Linux, a missing Docker Engine is installed (get.docker.com, with sudo);
# elsewhere install Docker Desktop first. Compose is not needed. Nothing else is touched:
# everything lives in ${BEMESH_WORKER_HOME:-$HOME/.bemeshlink-worker}, the Docker objects named
# bemeshlink-worker* and, for updates, a systemd timer or a crontab line.
# Options (env): BEMESH_WORKER_ORIGIN, BEMESH_WORKER_SPACE_HOST, BEMESH_WORKER_RESOURCE
# (auto: CPU plus GPU when present | cpu | gpu), BEMESH_WORKER_CPUS and BEMESH_WORKER_MEMORY_MB (caps
# for the CPU worker), BEMESH_WORKER_GPU_CPUS and BEMESH_WORKER_GPU_MEMORY_MB (the GPU worker: 2 cores and
# 3072 MB; the training of a trusted worker asks for 4096 MB), BEMESH_WORKER_TOKEN, BEMESH_WORKER_UPDATES=0 (no hourly update check),
# BEMESH_WORKER_DEDICATED=1 (a server rented for this alone: all its memory but 1 GB, every core for a private job, an update
# check every 5 minutes: after a release, a trusted worker gets no private job before its own update),
# BEMESH_REF (git ref, default main), GITHUB_TOKEN (only if the repository is private).
# BEMESH_WORKER_PHOTOS=1 is for the owner of the site, on a machine of their own: it prepares the photos of the repeaters'
# scans, which no volunteer ever receives. x86-64 only, 0.5 GB more to download, a worker of 6 GB at least.
set -eu

REPO="${BEMESH_REPO:-0xmagicduck/bemeshlink.app}"
REF="${BEMESH_REF:-main}"
ORIGIN="${BEMESH_WORKER_ORIGIN:-https://workers.bemeshlink.app}"
SPACE_HOST="${BEMESH_WORKER_SPACE_HOST:-}"   # empty: read from $ORIGIN/api/compute/v1/bootstrap
# Installs made before 2026-12-25 saved a storage host that is gone (DigitalOcean, then the home server): read the current one.
case "$SPACE_HOST" in s3.bemeshlink.app|*.digitaloceanspaces.com) SPACE_HOST="" ;; esac
RESOURCE="${BEMESH_WORKER_RESOURCE:-auto}"
HOME_DIR="${BEMESH_WORKER_HOME:-$HOME/.bemeshlink-worker}"
INSTALL_URL="${BEMESH_INSTALL_URL:-https://bemeshlink.app/worker-install}"
DOCKER=docker
# Measured on the national map (compute/worker.py): base process and snapshot, then one slot.
BASE_MB=320
SLOT_MB=320

die() { echo "install-worker: $*" >&2; exit 1; }
sudo_cmd() { if [ "$(id -u)" -eq 0 ]; then "$@"; else sudo "$@"; fi; }

fleet() {
  file="$1"; [ -r "$file" ] || die "cannot read $file"
  ok=0; ko=0
  while read -r target res _; do
    case "${target:-}" in ""|\#*) continue ;; esac
    case "${res:-auto}" in auto|cpu|gpu) ;; *) echo "skip $target: resource must be auto, cpu or gpu" >&2; ko=$((ko+1)); continue ;; esac
    echo "==> $target"
    # Each machine downloads the installer itself, sizes itself and enrolls on its own.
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
    $DOCKER rm -f bemeshlink-worker bemeshlink-worker-gpu bemeshlink-worker-egress >/dev/null 2>&1 || true
    $DOCKER volume rm bemeshlink-worker-cache bemeshlink-worker-gpu-cache >/dev/null 2>&1 || true
    $DOCKER network rm bemeshlink-worker-isolated bemeshlink-worker-outbound >/dev/null 2>&1 || true
    if [ -e /etc/systemd/system/bemeshlink-worker-update.timer ]; then
      sudo_cmd systemctl disable --now bemeshlink-worker-update.timer >/dev/null 2>&1 || true
      sudo_cmd rm -f /etc/systemd/system/bemeshlink-worker-update.timer /etc/systemd/system/bemeshlink-worker-update.service
    fi
    if command -v crontab >/dev/null 2>&1 && crontab -l 2>/dev/null | grep -q bemeshlink-worker-update; then
      crontab -l 2>/dev/null | grep -v bemeshlink-worker-update | crontab - || true
    fi
    rm -rf "$HOME_DIR"; echo "worker removed (revoke it in /admin to cut its credential)"; exit 0 ;;
  "") ;;
  *) die "unknown option $1" ;;
esac

case "$RESOURCE" in auto|cpu|gpu) ;; *) die "BEMESH_WORKER_RESOURCE must be auto, cpu or gpu" ;; esac
PHOTOS="${BEMESH_WORKER_PHOTOS:-0}"
photos_mb=0; tmp_mb=64; gpu_cores=2
# The photos stay in memory: /tmp grows to hold them, and run_worker forbids the swap and core dumps.
# 6 GB for them (compute/store.py: PHOTOS_MB), and 4 GB for a training beside them.
case "$PHOTOS" in 0) ;; 1) photos_mb=10240; tmp_mb=1024; gpu_cores=8 ;; *) die "BEMESH_WORKER_PHOTOS must be 0 or 1" ;; esac
DEDICATED="${BEMESH_WORKER_DEDICATED:-0}"
case "$DEDICATED" in 0|1) ;; *) die "BEMESH_WORKER_DEDICATED must be 0 or 1" ;; esac
[ "$DEDICATED$PHOTOS" != 11 ] || die "BEMESH_WORKER_PHOTOS=1 is for a machine of your own at home, never for a rented one"
[ "$DEDICATED$RESOURCE" != 1gpu ] || die "BEMESH_WORKER_DEDICATED=1 lends the processor: leave BEMESH_WORKER_RESOURCE out, a card is found by itself"
# Map tiles need NumPy, which has no wheels for 32-bit ARM: a Raspberry Pi needs a 64-bit OS.
arch="$(uname -m)"
case "$arch" in
  x86_64|amd64|aarch64|arm64) ;;
  armv6l|armv7l|armhf) die "32-bit OS ($arch): install a 64-bit system (Raspberry Pi OS 64-bit, Ubuntu arm64) to compute map tiles" ;;
  *) die "unsupported architecture $arch (amd64 or arm64 needed)" ;;
esac
case "$PHOTOS$arch" in 1aarch64|1arm64) die "BEMESH_WORKER_PHOTOS=1 needs an x86-64 machine (no COLMAP package for $arch)" ;; esac
model=""   # the shell reports a failed < before 2>/dev/null applies, hence the test
[ -r /proc/device-tree/model ] && model="$(tr -d '\000' </proc/device-tree/model 2>/dev/null || true)"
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

# What the containers can use: the host on Linux, the VM on Docker Desktop (macOS, Windows).
ncpu="$($DOCKER info --format '{{.NCPU}}' 2>/dev/null || true)"
case "$ncpu" in ''|*[!0-9]*) ncpu="$(getconf _NPROCESSORS_ONLN 2>/dev/null || echo 1)" ;; esac
mem_mb="$($DOCKER info --format '{{.MemTotal}}' 2>/dev/null || true)"
case "$mem_mb" in
  ''|*[!0-9]*) mem_mb="$(awk '/MemTotal/ {print int($2 / 1024)}' /proc/meminfo 2>/dev/null || echo 1024)" ;;
  *) mem_mb=$((mem_mb / 1048576)) ;;
esac
[ "$mem_mb" -ge 700 ] || die "not enough memory: ${mem_mb} MB (700 MB at least, 1 GB recommended)"

# One credential per worker class: given, else the one kept from a previous install (updates keep
# the worker's identity and its ranking), else the worker enrolls itself.
token_file() { if [ "$1" = gpu ]; then echo "$HOME_DIR/token-gpu"; else echo "$HOME_DIR/token"; fi; }
enroll() {
  t=""
  if [ "$1" = cpu ] && [ -n "${BEMESH_WORKER_TOKEN:-}" ]; then t="$BEMESH_WORKER_TOKEN"; fi
  f="$(token_file "$1")"      # root's when the hourly update ran as root: enrolling again would lose the ranking and the trust
  if [ -z "$t" ] && [ -e "$f" ]; then t="$(cat "$f" 2>/dev/null || sudo_cmd cat "$f")" || die "cannot read $f: run this as root"; fi
  if [ -z "$t" ]; then
    echo "Joining the community ($1)..." >&2
    t="$(curl -fsS --max-time 15 -X POST -H 'Content-Type: application/json' -d "{\"resource\":\"$1\"}" \
      "$ORIGIN/api/compute/v1/enroll" </dev/null | sed -n 's/.*"token": *"\([A-Za-z0-9._-]*\)".*/\1/p')" || true
    [ -n "$t" ] || die "enrollment refused: community mode is closed or the server is unreachable"
  fi
  echo "$t"
}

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
echo "Building the worker image (the first time takes a few minutes on a Raspberry Pi)..."
cpu_photos="$PHOTOS"; [ "$RESOURCE" = gpu ] && cpu_photos=0      # then this image only relays
$DOCKER build -q --target cpu --build-arg PHOTOS="$cpu_photos" -f "$src/deploy/compute/Dockerfile" -t bemeshlink-worker:cpu "$src" </dev/null >/dev/null \
  || die "image build failed"

# GPU: an NVIDIA card that Docker can pass through (NVIDIA Container Toolkit, or Docker Desktop on WSL).
gpu=0
if [ "$RESOURCE" != cpu ] && command -v nvidia-smi >/dev/null 2>&1 && nvidia-smi -L >/dev/null 2>&1; then
  if $DOCKER run --rm --gpus all --entrypoint /bin/true bemeshlink-worker:cpu </dev/null >/dev/null 2>&1; then
    gpu=1
  else
    echo "NVIDIA GPU found, but Docker cannot use it: install the NVIDIA Container Toolkit" \
         "(https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/) and re-run. CPU only for now." >&2
  fi
fi
[ "$RESOURCE" = gpu ] && [ "$gpu" = 0 ] && die "no NVIDIA GPU usable by Docker"
if [ "$gpu" = 1 ]; then
  echo "Building the GPU image..."
  $DOCKER build -q --target gpu --build-arg PHOTOS="$PHOTOS" -f "$src/deploy/compute/Dockerfile" -t bemeshlink-worker:gpu "$src" </dev/null >/dev/null \
    || die "GPU image build failed"
fi
rm -rf "$src"

[ "$gpu_cores" -le "$ncpu" ] || gpu_cores="$ncpu"
gpu_cpus="${BEMESH_WORKER_GPU_CPUS:-$gpu_cores}"
gpu_memory="${BEMESH_WORKER_GPU_MEMORY_MB:-$((3072 + photos_mb))}"
case "$gpu_cpus$gpu_memory" in *[!0-9]*) die "BEMESH_WORKER_GPU_CPUS and BEMESH_WORKER_GPU_MEMORY_MB must be whole numbers" ;; esac

# Sizing. The CPU worker takes every core (a GPU keeps one to feed it) at the lowest priority,
# 65 % of the memory at most, and one slot per core within it.
cpus="${BEMESH_WORKER_CPUS:-$ncpu}"
case "$cpus" in ''|*[!0-9]*) die "BEMESH_WORKER_CPUS must be a whole number of cores" ;; esac
if [ "$gpu" = 1 ] && [ -z "${BEMESH_WORKER_CPUS:-}" ] && [ "$cpus" -gt 1 ]; then cpus=$((cpus - 1)); fi
if [ "$cpus" -lt 1 ] || [ "$cpus" -gt "$ncpu" ]; then cpus="$ncpu"; fi
memory="${BEMESH_WORKER_MEMORY_MB:-$((mem_mb * 65 / 100))}"
if [ "$DEDICATED" = 1 ] && [ -z "${BEMESH_WORKER_MEMORY_MB:-}" ]; then
  memory=$((mem_mb - 1024 - gpu * gpu_memory)); [ "$memory" -ge 0 ] || memory=0
fi
case "$memory" in ''|*[!0-9]*) die "BEMESH_WORKER_MEMORY_MB must be a number of MB" ;; esac
want=$((BASE_MB + SLOT_MB * cpus + 128 + photos_mb))
[ "$DEDICATED" = 0 ] && [ "$memory" -gt "$want" ] && memory="$want"
[ "$memory" -ge $((BASE_MB + SLOT_MB)) ] || memory=$((BASE_MB + SLOT_MB))
if [ "$DEDICATED" = 1 ] && { [ "$memory" -lt 5120 ] || [ "$cpus" -lt 4 ]; }; then
  echo "This server lends $memory MB and $cpus core(s), too few for the stages of the analysis:" \
    "they need 5120 MB and 4 cores (remote.py: STAGE_NEEDS), an 8 GB server." >&2
fi
slots=$(((memory - BASE_MB) / SLOT_MB))
[ "$slots" -gt "$cpus" ] && slots="$cpus"
[ "$slots" -ge 1 ] || slots=1

for m in $([ "$RESOURCE" = gpu ] || echo "$memory") $([ "$gpu" = 0 ] || echo "$gpu_memory"); do
  [ "$PHOTOS" = 0 ] || [ "$m" -ge 6144 ] || die "BEMESH_WORKER_PHOTOS=1 needs a worker of 6144 MB, this one has $m MB"
done

# The worker never runs as root: root installs (cloud-init, sudo) use the image's UID 10001.
uid="$(id -u)"; gid="$(id -g)"
[ "$uid" -eq 0 ] && { uid=10001; gid=10001; }
umask 077
classes="cpu"
[ "$gpu" = 1 ] && classes="cpu gpu"
[ "$RESOURCE" = gpu ] && classes="gpu"
for class in $classes; do
  t="$(enroll "$class")"
  f="$(token_file "$class")"
  rm -f "$f"; printf '%s\n' "$t" > "$f"
  [ "$(id -u)" -eq 0 ] && chown "$uid:$gid" "$f"
  chmod 0400 "$f"
done
{
  printf "BEMESH_WORKER_ORIGIN='%s'\nBEMESH_WORKER_SPACE_HOST='%s'\nBEMESH_WORKER_RESOURCE='%s'\n" "$ORIGIN" "$SPACE_HOST" "$RESOURCE"
  printf "BEMESH_WORKER_HOME='%s'\nBEMESH_REF='%s'\nBEMESH_REPO='%s'\nBEMESH_INSTALL_URL='%s'\n" "$HOME_DIR" "$REF" "$REPO" "$INSTALL_URL"
  [ -n "${BEMESH_WORKER_CPUS:-}" ] && printf "BEMESH_WORKER_CPUS='%s'\n" "$BEMESH_WORKER_CPUS"
  [ -n "${BEMESH_WORKER_MEMORY_MB:-}" ] && printf "BEMESH_WORKER_MEMORY_MB='%s'\n" "$BEMESH_WORKER_MEMORY_MB"
  [ -n "${BEMESH_WORKER_GPU_CPUS:-}" ] && printf "BEMESH_WORKER_GPU_CPUS='%s'\n" "$BEMESH_WORKER_GPU_CPUS"
  [ -n "${BEMESH_WORKER_GPU_MEMORY_MB:-}" ] && printf "BEMESH_WORKER_GPU_MEMORY_MB='%s'\n" "$BEMESH_WORKER_GPU_MEMORY_MB"
  [ "$PHOTOS" = 1 ] && printf "BEMESH_WORKER_PHOTOS='1'\n"
  [ "$DEDICATED" = 1 ] && printf "BEMESH_WORKER_DEDICATED='1'\n"
  true
} > "$HOME_DIR/install.env"

# Same isolation as deploy/compute/compose.yaml, with plain Docker (no Compose needed): the workers
# sit on an internal network with an isolated gateway and reach only the two allowed HTTPS hosts
# through the relay, which alone joins an outbound network.
$DOCKER network inspect bemeshlink-worker-isolated >/dev/null 2>&1 || $DOCKER network create --internal \
  -o com.docker.network.bridge.gateway_mode_ipv4=isolated bemeshlink-worker-isolated >/dev/null
$DOCKER network inspect bemeshlink-worker-outbound >/dev/null 2>&1 \
  || $DOCKER network create bemeshlink-worker-outbound >/dev/null
$DOCKER rm -f bemeshlink-worker bemeshlink-worker-gpu bemeshlink-worker-egress >/dev/null 2>&1 || true
harden="--init --restart unless-stopped --read-only --cap-drop ALL --security-opt no-new-privileges:true"
harden="$harden --log-opt max-size=5m --log-opt max-file=2"
# shellcheck disable=SC2086
$DOCKER run -d --name bemeshlink-worker-egress $harden --user 10001:10001 --cpus 0.5 --memory 96m --pids-limit 48 \
  -e BEMESH_WORKER_ORIGIN="$ORIGIN" -e BEMESH_WORKER_SPACE_HOST="$SPACE_HOST" \
  --network bemeshlink-worker-isolated --network-alias egress \
  --entrypoint python bemeshlink-worker:cpu -m meshinsight.compute.egress </dev/null >/dev/null
$DOCKER network connect bemeshlink-worker-outbound bemeshlink-worker-egress

run_worker() {  # name class image cpus memory_mb slots [docker options...]
  name="$1"; class="$2"; image="$3"; c="$4"; m="$5"; n="$6"; shift 6
  # The cache volume (terrain and model blobs, Numba code) survives updates and belongs to the worker's user.
  # volume-nocopy: Docker gives an empty volume the owner of the image's /cache again at every start, undoing the chown.
  $DOCKER volume create "$name-cache" >/dev/null
  [ "$PHOTOS" = 1 ] && set -- "$@" --memory-swap "${m}m" --ulimit core=0
  [ "$DEDICATED" = 1 ] && set -- "$@" -e MESHINSIGHT_WORKERS="$c"      # parallel.py stops at four by itself
  $DOCKER run --rm --user 0 --entrypoint chown --network none -v "$name-cache:/cache" "$image" -R "$uid:$gid" /cache \
    </dev/null >/dev/null
  # --cpu-shares 2 is the lowest weight: the worker yields to everything else (its process also runs SCHED_IDLE).
  # shellcheck disable=SC2086
  $DOCKER run -d --name "$name" $harden "$@" --user "$uid:$gid" --stop-timeout 10 \
    --tmpfs /tmp:size=${tmp_mb}m,noexec,nosuid,nodev --cpus "$c" --cpu-shares 2 --memory "${m}m" --pids-limit 128 \
    --mount "type=volume,src=$name-cache,dst=/cache,volume-nocopy" \
    --health-cmd "python -m meshinsight.compute.worker --healthcheck" --health-interval 60s --health-retries 3 \
    -e BEMESH_WORKER_ORIGIN="$ORIGIN" -e BEMESH_WORKER_RESOURCE="$class" -e BEMESH_WORKER_SLOTS="$n" \
    -e BEMESH_WORKER_TOKEN_FILE=/run/secrets/worker_token -e HTTPS_PROXY=http://egress:3128 \
    --mount "type=bind,src=$(token_file "$class"),dst=/run/secrets/worker_token,readonly" \
    --network bemeshlink-worker-isolated "$image" </dev/null >/dev/null
}
summary=""
if [ "$RESOURCE" != gpu ]; then
  run_worker bemeshlink-worker cpu bemeshlink-worker:cpu "$cpus" "$memory" "$slots"
  summary="CPU: $slots slot(s) on $cpus core(s), ${memory} MB"
fi
if [ "$gpu" = 1 ]; then
  run_worker bemeshlink-worker-gpu gpu bemeshlink-worker:gpu "$gpu_cpus" "$gpu_memory" 4 --gpus all -e CUPY_CACHE_DIR=/cache/cupy
  summary="${summary:+$summary; }GPU: $(nvidia-smi -L 2>/dev/null | head -n 1 | cut -d'(' -f1)"
fi

# Hourly, every 5 minutes on a dedicated server: rebuild when a worker reports that the coordinator moved to new code, or stopped.
updater="$HOME_DIR/update.sh"
{
  echo '#!/bin/sh'
  echo '# Installed by worker-install (bemeshlink-worker-update): re-runs it only when needed.'
  echo "set -a; . '$HOME_DIR/install.env'; set +a"
  echo 'd=docker; docker info >/dev/null 2>&1 || d="sudo -n docker"'
  echo 'need=1'
  echo 'for c in bemeshlink-worker bemeshlink-worker-gpu; do'
  echo '  $d inspect "$c" >/dev/null 2>&1 || continue'
  echo '  need=0'
  echo '  [ "$($d inspect -f "{{.State.Running}}" "$c" 2>/dev/null)" = true ] || { need=1; break; }'
  echo '  if $d exec "$c" python -m meshinsight.compute.worker --needs-update >/dev/null 2>&1; then need=1; break; fi'
  echo 'done'
  echo '[ "$need" = 1 ] || exit 0'
  echo 'curl -fsSL "$BEMESH_INSTALL_URL" -o "$BEMESH_WORKER_HOME/install.sh" && sh "$BEMESH_WORKER_HOME/install.sh"'
} > "$updater"
chmod 0700 "$updater"
updates="off"
every="hourly"; timer="OnUnitActiveSec=1h\nRandomizedDelaySec=15min"
[ "$DEDICATED" = 1 ] && { every="every 5 minutes"; timer="OnUnitActiveSec=5min"; }
if [ "${BEMESH_WORKER_UPDATES:-1}" != 0 ]; then
  if [ -d /run/systemd/system ] && { [ "$(id -u)" -eq 0 ] || sudo -n true 2>/dev/null; }; then
    printf '[Unit]\nDescription=BeMeshLink worker update check\nAfter=docker.service\n\n[Service]\nType=oneshot\nExecStart=/bin/sh %s\n' \
      "$updater" | sudo_cmd tee /etc/systemd/system/bemeshlink-worker-update.service >/dev/null
    printf '[Unit]\nDescription=BeMeshLink worker update timer\n\n[Timer]\nOnBootSec=10min\n'"$timer"'\n\n[Install]\nWantedBy=timers.target\n' \
      | sudo_cmd tee /etc/systemd/system/bemeshlink-worker-update.timer >/dev/null
    if sudo_cmd systemctl daemon-reload && sudo_cmd systemctl enable --now bemeshlink-worker-update.timer >/dev/null 2>&1; then
      updates="$every (systemd)"
    fi
  elif command -v crontab >/dev/null 2>&1; then
    minute=$(( $(od -An -N1 -tu1 /dev/urandom | tr -d ' ') % 60 ))
    [ "$DEDICATED" = 1 ] && minute="*/5"
    if { crontab -l 2>/dev/null | grep -v bemeshlink-worker-update || true
         echo "$minute * * * * /bin/sh $updater # bemeshlink-worker-update"; } | crontab -; then
      updates="$every (cron)"
    fi
  fi
fi
echo "Worker running and enrolled on ${model:-$arch} ($ncpu cores, $mem_mb MB). $summary."
echo "Automatic updates: $updates. Logs: $DOCKER logs -f bemeshlink-worker"
