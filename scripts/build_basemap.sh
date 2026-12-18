#!/bin/sh
# Belgian vector basemap for the dashboard map: a PMTiles extract of the Protomaps daily build and
# the Noto Sans glyphs its place names use, written to <basemap dir>. Caddy serves /srv/basemap at
# /tiles/ (mesh.caddy); the home origin mounts $BRUMESH_HOME_CONFIG/basemap there (start.sh), so
# deploys keep it and one build lasts until the next one. Without it the map falls back to the
# OpenStreetMap raster tiles. Restart the origin after the first build so the folder gets mounted.
#
#   scripts/build_basemap.sh ~/.local/share/brumesh-home/basemap            # yesterday's build
#   scripts/build_basemap.sh ~/.local/share/brumesh-home/basemap 20261215   # a given day
#
# Needs the pmtiles CLI (https://github.com/protomaps/go-pmtiles/releases) and curl. About
# 100 to 200 MB at zoom 14. Map data © OpenStreetMap contributors (ODbL), tiles by Protomaps.
set -eu

tiles=${1:?usage: build_basemap.sh <basemap dir> [YYYYMMDD]}
day=${2:-$(date -u -d yesterday +%Y%m%d)}
command -v pmtiles >/dev/null || { echo "pmtiles CLI not found: https://github.com/protomaps/go-pmtiles/releases" >&2; exit 1; }

mkdir -p "$tiles"
# Belgium with a margin for the links that cross the border
pmtiles extract "https://build.protomaps.com/$day.pmtiles" "$tiles/belgium.pmtiles.part" \
  --bbox=2.3,49.3,6.6,51.7 --maxzoom=14
mv "$tiles/belgium.pmtiles.part" "$tiles/belgium.pmtiles"

# Latin, Latin Extended-A and general punctuation cover the Belgian place names
assets=https://protomaps.github.io/basemaps-assets/fonts
for font in "Noto Sans Regular" "Noto Sans Italic" "Noto Sans Medium"; do
  mkdir -p "$tiles/fonts/$font"
  for range in 0-255 256-511 8192-8447; do
    curl -fsSL "$assets/$(printf %s "$font" | sed 's/ /%20/g')/$range.pbf" -o "$tiles/fonts/$font/$range.pbf"
  done
done
echo "basemap ready: $tiles/belgium.pmtiles ($(du -h "$tiles/belgium.pmtiles" | cut -f1))"
