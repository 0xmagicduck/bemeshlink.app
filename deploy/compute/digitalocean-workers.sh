#!/bin/sh
# Create N CPU workers on DigitalOcean Droplets.
#
#   sh deploy/compute/digitalocean-workers.sh 2
#
# Each Droplet (Ubuntu 24.04) closes every inbound port but SSH on first boot, installs Docker and
# runs the hosted installer (https://bemeshlink.app/worker-install), which enrolls it by itself: no invitation and no owner secret are needed,
# only community mode open in /admin.
#
# Needs curl and python3, and DIGITALOCEAN_ACCESS_TOKEN (write) in the environment.
# Options: BEMESH_DO_REGION (ams3), BEMESH_DO_SIZE
# (s-1vcpu-1gb), BEMESH_REF (main), BEMESH_DO_PREFIX (bemeshlink-worker),
# BEMESH_DO_SSH_KEYS (comma-separated IDs; default all keys of the account).
# To remove one: revoke it in /admin, then destroy its Droplet.
set -eu

count="${1:-}"
case "$count" in ''|*[!0-9]*) echo "usage: $0 COUNT" >&2; exit 2 ;; esac
: "${DIGITALOCEAN_ACCESS_TOKEN:?set DIGITALOCEAN_ACCESS_TOKEN}"
REGION="${BEMESH_DO_REGION:-ams3}"
SIZE="${BEMESH_DO_SIZE:-s-1vcpu-1gb}"
REF="${BEMESH_REF:-main}"
PREFIX="${BEMESH_DO_PREFIX:-bemeshlink-worker}"
api=https://api.digitalocean.com/v2

do_api() {
  # The token goes through a here-document read by curl (-H @-), not on the command line.
  method="$1"; path="$2"; shift 2
  curl -fsS -X "$method" -H @- "$@" "$api$path" <<EOF
Authorization: Bearer $DIGITALOCEAN_ACCESS_TOKEN
Content-Type: application/json
EOF
}

curl -fsS --max-time 15 https://workers.bemeshlink.app/api/compute/v1/bootstrap >/dev/null \
  || { echo "the coordinator is unreachable or older than 2.46" >&2; exit 1; }
keys="${BEMESH_DO_SSH_KEYS:-$(do_api GET '/account/keys?per_page=200' \
  | python3 -c 'import json,sys; print(",".join(str(k["id"]) for k in json.load(sys.stdin)["ssh_keys"]))')}"

i=0
while [ "$i" -lt "$count" ]; do
  i=$((i + 1))
  name="$PREFIX-$(date +%Y%m%d)-$(python3 -c 'import secrets; print(secrets.token_hex(2))')"
  body="$(NAME="$name" REGION="$REGION" SIZE="$SIZE" KEYS="$keys" REF="$REF" python3 - <<'PY'
import json, os, shlex
e = os.environ
user_data = f"""#!/bin/sh
set -eu
export DEBIAN_FRONTEND=noninteractive
ufw default deny incoming && ufw default allow outgoing && ufw allow OpenSSH && ufw --force enable
curl -fsSL https://bemeshlink.app/worker-install | HOME=/root BEMESH_REF={shlex.quote(e['REF'])} sh
"""
print(json.dumps({"name": e["NAME"], "region": e["REGION"], "size": e["SIZE"], "image": "ubuntu-24-04-x64",
                  "ssh_keys": [int(k) for k in e["KEYS"].split(",") if k], "monitoring": True,
                  "tags": ["bemeshlink-worker"], "user_data": user_data}))
PY
)"
  request="$(mktemp)"; printf '%s' "$body" > "$request"
  id="$(do_api POST /droplets --data-binary "@$request" \
        | python3 -c 'import json,sys; print(json.load(sys.stdin)["droplet"]["id"])')" || true
  rm -f "$request"
  if [ -z "${id:-}" ]; then
    echo "Droplet creation failed for $name" >&2
    exit 1
  fi
  echo "$name: Droplet $id ($REGION, $SIZE)"
done
echo "Each Droplet enrolls itself in about 3 minutes; follow them in /admin."
