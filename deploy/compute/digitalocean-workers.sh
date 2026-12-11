#!/bin/sh
# Owner tool: create N trusted CPU workers on DigitalOcean Droplets.
#
#   sh deploy/compute/digitalocean-workers.sh 2
#
# For each worker it asks the coordinator for an individual invitation (POST /admin/invite),
# then creates an Ubuntu 24.04 Droplet whose first boot installs Docker, closes every inbound
# port but SSH and runs install-worker.sh with that invitation. Nothing is left on this machine.
#
# Needs curl and python3, and in the environment (never in the repository):
#   DIGITALOCEAN_ACCESS_TOKEN     write token of the DigitalOcean account
#   BEMESH_COMPUTE_ADMIN_SECRET   owner secret of the coordinator
# Options: BEMESH_SITE (https://bemeshlink.app), BEMESH_DO_REGION (ams3), BEMESH_DO_SIZE
# (s-1vcpu-1gb), BEMESH_REF (main), BEMESH_DO_PREFIX (bemeshlink-worker), BEMESH_WORKER_SPACE_HOST
# (default: read from the coordinator), BEMESH_DO_SSH_KEYS (comma-separated IDs; default all keys).
#
# The invitation travels in the Droplet user-data, which only the Droplet's metadata service and
# the account can read. Revoke a worker in /admin, then destroy its Droplet.
set -eu

count="${1:-}"
case "$count" in ''|*[!0-9]*) echo "usage: $0 COUNT" >&2; exit 2 ;; esac
: "${DIGITALOCEAN_ACCESS_TOKEN:?set DIGITALOCEAN_ACCESS_TOKEN}" "${BEMESH_COMPUTE_ADMIN_SECRET:?set BEMESH_COMPUTE_ADMIN_SECRET}"
SITE="${BEMESH_SITE:-https://bemeshlink.app}"
REGION="${BEMESH_DO_REGION:-ams3}"
SIZE="${BEMESH_DO_SIZE:-s-1vcpu-1gb}"
REF="${BEMESH_REF:-main}"
PREFIX="${BEMESH_DO_PREFIX:-bemeshlink-worker}"
REPO="${BEMESH_REPO:-0xmagicduck/bemeshlink.app}"
SPACE_HOST="${BEMESH_WORKER_SPACE_HOST:-}"
api=https://api.digitalocean.com/v2

do_api() {
  # The token goes through a here-document read by curl (-H @-), not on the command line.
  method="$1"; path="$2"; shift 2
  curl -fsS -X "$method" -H @- "$@" "$api$path" <<EOF
Authorization: Bearer $DIGITALOCEAN_ACCESS_TOKEN
Content-Type: application/json
EOF
}

admin_invite() {
  curl -fsS -X POST -K - -H 'Content-Type: application/json' -H 'X-BeMesh-Admin: 1' \
    -d '{"trust":"trusted","resource":"cpu","visible":true}' "$SITE/admin/invite" <<EOF
user = "owner:$BEMESH_COMPUTE_ADMIN_SECRET"
EOF
}

if [ -z "$SPACE_HOST" ]; then
  SPACE_HOST="$(curl -fsS --max-time 15 https://workers.bemeshlink.app/api/compute/v1/bootstrap \
    | python3 -c 'import json,sys; print(json.load(sys.stdin)["space_host"])')" \
    || { echo "set BEMESH_WORKER_SPACE_HOST (coordinator older than 2.46)" >&2; exit 1; }
fi
keys="${BEMESH_DO_SSH_KEYS:-$(do_api GET '/account/keys?per_page=200' \
  | python3 -c 'import json,sys; print(",".join(str(k["id"]) for k in json.load(sys.stdin)["ssh_keys"]))')}"

i=0
while [ "$i" -lt "$count" ]; do
  i=$((i + 1))
  name="$PREFIX-$(date +%Y%m%d)-$(python3 -c 'import secrets; print(secrets.token_hex(2))')"
  token="$(admin_invite | python3 -c 'import json,sys; print(json.load(sys.stdin)["token"])')"
  body="$(TOKEN="$token" NAME="$name" REGION="$REGION" SIZE="$SIZE" KEYS="$keys" REF="$REF" REPO="$REPO" \
          SPACE_HOST="$SPACE_HOST" python3 - <<'PY'
import json, os, shlex
e = os.environ
user_data = f"""#!/bin/sh
set -eu
export DEBIAN_FRONTEND=noninteractive
ufw default deny incoming && ufw default allow outgoing && ufw allow OpenSSH && ufw --force enable
command -v docker >/dev/null || curl -fsSL https://get.docker.com | sh
curl -fsSL https://raw.githubusercontent.com/{e['REPO']}/{e['REF']}/deploy/compute/install-worker.sh -o /root/install-worker.sh
HOME=/root BEMESH_REF={shlex.quote(e['REF'])} BEMESH_WORKER_SPACE_HOST={shlex.quote(e['SPACE_HOST'])} \\
  BEMESH_WORKER_TOKEN={shlex.quote(e['TOKEN'])} sh /root/install-worker.sh
"""
print(json.dumps({"name": e["NAME"], "region": e["REGION"], "size": e["SIZE"], "image": "ubuntu-24-04-x64",
                  "ssh_keys": [int(k) for k in e["KEYS"].split(",") if k], "monitoring": True,
                  "tags": ["bemeshlink-worker"], "user_data": user_data}))
PY
)"
  # The body holds the invitation: a private temporary file keeps it off the command line.
  request="$(mktemp)"; ( umask 077; printf '%s' "$body" > "$request" )
  id="$(do_api POST /droplets --data-binary "@$request" \
        | python3 -c 'import json,sys; print(json.load(sys.stdin)["droplet"]["id"])')" || true
  rm -f "$request"
  if [ -z "${id:-}" ]; then
    echo "Droplet creation failed for $name: revoke its invitation in /admin" >&2
    exit 1
  fi
  echo "$name: Droplet $id ($REGION, $SIZE), worker $(printf '%s' "$token" | cut -d. -f1)"
done
echo "Workers join in about 3 minutes; follow them in /admin."
