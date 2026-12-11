#!/bin/sh
# Moved: the installer is served by the site. Kept so the 2.46 link keeps working.
#   curl -fsSL https://bemeshlink.app/worker-install | sh
set -eu
f="$(mktemp)"; trap 'rm -f "$f"' EXIT
curl -fsSL "${BEMESH_INSTALL_URL:-https://bemeshlink.app/worker-install}" -o "$f"
sh "$f" "$@"
