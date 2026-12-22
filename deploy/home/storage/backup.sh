#!/bin/sh
# Nightly BeMeshLink backup: PostgreSQL dump and a file mirror of the Garage buckets on the
# local backup disk (/srv/backup), then a copy to the NAS (/srv/nas). Runs as root.
set -eu
storage=${BEMESHLINK_STORAGE:-/home/ops/.local/share/bemeshlink-storage}
local=${BEMESHLINK_BACKUP:-/srv/backup}
nas=${BEMESHLINK_NAS:-/srv/nas}
keep_local=${BEMESHLINK_KEEP_LOCAL_DAYS:-14}
keep_nas=${BEMESHLINK_KEEP_NAS_DAYS:-60}
day=$(date +%Y%m%d)

mountpoint -q "$local" || { echo "$local is not mounted" >&2; exit 1; }
mkdir -p "$local/postgres" "$local/garage/.deleted"

docker compose -f "$storage/compose.yml" exec -T postgres \
    pg_dump -U postgres -d brumesh -Fc -Z 6 > "$local/postgres/brumesh-$day.dump.part"
docker compose -f "$storage/compose.yml" exec -T postgres pg_restore --list < "$local/postgres/brumesh-$day.dump.part" >/dev/null
mv "$local/postgres/brumesh-$day.dump.part" "$local/postgres/brumesh-$day.dump"
chmod 600 "$local/postgres/"brumesh-*.dump  # private data; rsync -a carries the mode to the NAS
find "$local/postgres" -name 'brumesh-*.dump' -mtime +"$keep_local" -delete
# The hidden node keys, latest list only: after restoring an older dump, `node block --from` puts them back.
if docker compose -f "$storage/compose.yml" exec -T postgres psql -U postgres -d brumesh -AtX -v ON_ERROR_STOP=1 \
    -c 'SELECT pubkey FROM mesh.blocked ORDER BY since' > "$local/postgres/blocked-nodes.txt.part"; then
    chmod 600 "$local/postgres/blocked-nodes.txt.part"
    mv "$local/postgres/blocked-nodes.txt.part" "$local/postgres/blocked-nodes.txt"
else  # no such table before the first run of the release that brings it: the dump above still counts
    rm -f "$local/postgres/blocked-nodes.txt.part"; echo "hidden node list not saved" >&2
fi

env=$(mktemp); trap 'rm -f "$env"' EXIT
{
    echo RCLONE_CONFIG_G_TYPE=s3; echo RCLONE_CONFIG_G_PROVIDER=Other
    echo RCLONE_CONFIG_G_ENDPOINT=http://127.0.0.1:3900; echo RCLONE_CONFIG_G_REGION=us-east-1
    echo RCLONE_CONFIG_G_FORCE_PATH_STYLE=true
    sed -n 's/^Key ID: */RCLONE_CONFIG_G_ACCESS_KEY_ID=/p; s/^Secret key: */RCLONE_CONFIG_G_SECRET_ACCESS_KEY=/p' "$storage/key-backup.txt"
} > "$env"
for bucket in brumesh-arborisis-history bemeshlink-compute-ams3 brumesh-arborisis-street-scan; do
    docker run --rm --network host --env-file "$env" -v "$local/garage:/backup" rclone/rclone:1 \
        sync "g:$bucket" "/backup/$bucket" --checksum --transfers 8 -q \
        --backup-dir "/backup/.deleted/$day/$bucket"
done
# Moved files keep their old mtime, so history is pruned by day folder.
find "$local/garage/.deleted" -mindepth 1 -maxdepth 1 -type d -mtime +"$keep_local" -exec rm -rf {} +
date +%s > "$local/last-success"

# Listing the folder triggers the NFS automount; a real mount shows a different device from its parent.
if ls "$nas" >/dev/null 2>&1 && [ "$(stat -c %d "$nas")" != "$(stat -c %d "$nas/..")" ]; then
    mkdir -p "$nas/postgres" "$nas/garage"
    rsync -a "$local/postgres/" "$nas/postgres/"
    rsync -a --delete "$local/garage/" "$nas/garage/"
    find "$nas/postgres" -name 'brumesh-*.dump' -mtime +"$keep_nas" -delete
    date +%s > "$nas/last-success"
    date +%s > "$local/nas-last-success"  # zabbix cannot enter the share (DSM ACL)
else
    echo "$nas is not mounted: NAS copy skipped" >&2; exit 1
fi
