#!/bin/sh
# Nightly BeMeshLink backup to the R2 bucket bemeshlink-backup: a verified dump of the PlanetScale database, and a
# mirror of the reports and compute buckets. R2 rules on that bucket: postgres/ locked 14 days and deleted after 60,
# deleted/ (what the mirror replaced or removed) deleted after 14. Runs as ops, which can use Docker.
set -eu
config=${BRUMESH_HOME_CONFIG:-"$HOME/.local/share/brumesh-home"}
work=${BEMESHLINK_BACKUP:-"$HOME/backup"}
day=$(date -u +%Y%m%d-%H%M)
umask 077
mkdir -p "$work"

dsn=$(sed -n 's/^MESHINSIGHT_POSTGRES_DSN=//p' "$config/runtime.env")
[ -n "$dsn" ] || { echo "no PostgreSQL connection in $config/runtime.env" >&2; exit 1; }
# The connection string goes through the environment: a command line shows in `ps`.
export PGDATABASE="$dsn"
pg() { docker run -i --rm --network host --user "$(id -u):$(id -g)" -e PGDATABASE \
    -v "$config/pg-ca.crt:/etc/brumesh/pg-ca.crt:ro" -v "$work:/backup" postgres:17 "$@"; }
trap 'rm -f "$work/brumesh.dump" "$work/blocked-nodes.txt"' EXIT
pg sh -c 'pg_dump -d "$PGDATABASE" -Fc -Z zstd:6 --no-owner --no-privileges -f /backup/brumesh.dump'
pg pg_restore --list /backup/brumesh.dump | grep -q 'TABLE DATA mesh observations'
# The hidden node keys: after restoring an older dump, `node block --from` puts them back.
pg sh -c 'psql "$PGDATABASE" -AtX -v ON_ERROR_STOP=1 -c "SELECT pubkey FROM mesh.blocked ORDER BY since"' > "$work/blocked-nodes.txt"

# backup.env holds the R2 key that can write this bucket and only read the others.
rc() { docker run --rm --network host --user "$(id -u):$(id -g)" --env-file "$config/backup.env" -v "$work:/backup:ro" \
    rclone/rclone:1 "$@"; }
rc copyto /backup/brumesh.dump "R2:bemeshlink-backup/postgres/brumesh-$day.dump" -q
rc copyto /backup/blocked-nodes.txt "R2:bemeshlink-backup/postgres/blocked-nodes-$day.txt" -q
# Not what a volunteer's computer works on (compute/v1/private), which goes within hours: nor what an older copy kept of it.
for bucket in history compute; do
    rc sync "R2:bemeshlink-$bucket" "R2:bemeshlink-backup/mirror/$bucket" --checksum --transfers 16 -q --exclude 'compute/v1/private/**' --delete-excluded \
        --backup-dir "R2:bemeshlink-backup/deleted/$day/$bucket"
done
date +%s > "$work/last-success"
