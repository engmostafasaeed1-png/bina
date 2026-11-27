#!/bin/sh
# Restore a backup made by backup.sh, run inside the db container by `manara.ps1 restore`:
#   sh /manara/restore.sh [--check] <folder-name>   (MANARA_BACKUP_PASSPHRASE in the environment)
# --check only verifies the checksum and the passphrase; manara.ps1 runs it before it stops the
# other services, then runs the restore itself. The bina and keycloak databases are dropped and
# re-created from the dumps, and the object storage files are replaced. Nothing is changed when
# the checksum or the passphrase is wrong.
set -eu

check=no
if [ "${1:-}" = "--check" ]; then
  check=yes
  shift
fi
name="${1:-}"
case "$name" in
  '' | .* | *[!A-Za-z0-9_.-]*) echo "restore: bad folder name" >&2; exit 2 ;;
esac
if [ -z "${MANARA_BACKUP_PASSPHRASE:-}" ]; then
  echo "restore: no passphrase given" >&2
  exit 2
fi
dir="/backups/$name"
(cd "$dir" && sha256sum -c --quiet manara-backup.sha256) || {
  echo "restore: the backup file is damaged (checksum mismatch)" >&2
  exit 1
}

stage="$(mktemp -d)"
trap 'rm -rf "$stage"' EXIT
openssl enc -d -aes-256-cbc -pbkdf2 -iter 600000 -pass env:MANARA_BACKUP_PASSPHRASE \
  -in "$dir/manara-backup.tar.gz.enc" -out "$stage/backup.tar.gz" 2>/dev/null || {
  echo "restore: wrong passphrase, or not a Manara backup" >&2
  exit 1
}
tar -C "$stage" -xzf "$stage/backup.tar.gz"
for f in bina.dump keycloak.dump s3-data.tar; do
  [ -s "$stage/$f" ] || { echo "restore: $f is missing from the backup" >&2; exit 1; }
done
if [ "$check" = yes ]; then
  echo "restore: $name checked (checksum and passphrase)"
  exit 0
fi

psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d postgres -q <<'SQL'
DROP DATABASE IF EXISTS keycloak WITH (FORCE);
CREATE DATABASE keycloak OWNER keycloak;
DROP DATABASE IF EXISTS bina WITH (FORCE);
CREATE DATABASE bina OWNER bina;
SQL
pg_restore -U "$POSTGRES_USER" -d bina --exit-on-error "$stage/bina.dump"
pg_restore -U "$POSTGRES_USER" -d keycloak --no-owner --role=keycloak --exit-on-error \
  "$stage/keycloak.dump"

find /s3-data -mindepth 1 -delete
tar -C /s3-data -xf "$stage/s3-data.tar"
echo "restore: $name restored"
