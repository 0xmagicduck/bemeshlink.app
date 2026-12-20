#!/bin/sh
# Raster map packs for the BeMeshLink T-Deck, drawn from the vector basemap (scripts/build_basemap.sh)
# in the device's Chirp dark style. Writes <basemap dir>/device/: Caddy already serves the basemap
# folder at /tiles/ (mesh.caddy), so the device finds its packs at /tiles/device/manifest.json and
# /tiles/device/chirp-dark/<z>/<bx>/<by>.bmt with no new route. Run it after build_basemap.sh.
#
#   scripts/build_device_tiles.sh ~/.local/share/brumesh-home/basemap                 # every region
#   scripts/build_device_tiles.sh ~/.local/share/brumesh-home/basemap --only bruxelles
#   scripts/build_device_tiles.sh <dir> --bbox 4.33,50.835,4.39,50.86 --zooms 10-16  # a small test box
#
# Needs podman or docker (tileserver-gl renders the PNG tiles with MapLibre Native) and python3.
# Bundles already on disk are kept, so a stopped run resumes where it was; --force renders again.
# All four regions: about 2 800 bundles, 1 to 1.5 GB, an hour or two on 8 cores.
# Map data © OpenStreetMap contributors (ODbL), tiles by Protomaps.
set -eu

base=$(cd "${1:?usage: build_device_tiles.sh <basemap dir> [build.py options]}" && pwd)
shift
here=$(cd "$(dirname "$0")" && pwd)
[ -f "$base/belgium.pmtiles" ] || { echo "no $base/belgium.pmtiles: run scripts/build_basemap.sh first" >&2; exit 1; }
engine=$(command -v podman || command -v docker) || { echo "podman or docker is needed" >&2; exit 1; }
image=${TILESERVER_IMAGE:-docker.io/maptiler/tileserver-gl:v5.8.0}
port=${TILESERVER_PORT:-8099}
name=bml-device-tiles-$$

# tileserver-gl reads its config, the style and the fonts from one folder
work=$(mktemp -d)
trap '"$engine" rm -f "$name" >/dev/null 2>&1 || true; rm -rf "$work"' EXIT INT TERM
mkdir -p "$work/styles" && chmod 755 "$work"   # the container runs as another user
cp "$here/device_tiles/config.json" "$work/"
cp "$here/device_tiles/chirp-dark.json" "$work/styles/"
"$engine" run -d --name "$name" -p "127.0.0.1:$port:8080" \
  -v "$work:/data" -v "$base:/data/base:ro" \
  "$image" --config /data/config.json >/dev/null || exit 1
i=0
until curl -fs "http://127.0.0.1:$port/styles.json" | grep -q chirp-dark; do
  i=$((i + 1)); [ $i -lt 60 ] || { "$engine" logs "$name" >&2; exit 1; }
  sleep 1
done

python3 "$here/device_tiles/build.py" --out "$base/device" \
  --renderer "http://127.0.0.1:$port/styles/chirp-dark/256/{z}/{x}/{y}.png" "$@"
echo "device packs ready: $base/device ($(du -sh "$base/device" | cut -f1))"
