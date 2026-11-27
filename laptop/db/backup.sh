#!/bin/sh
# Encrypted backup of the laptop stack, run inside the db container by `manara.ps1 backup`:
#   sh /manara/backup.sh <folder-name>   (MANARA_BACKUP_PASSPHRASE in the environment)
# Writes /backups/<folder-name>/manara-backup.tar.gz.enc (pg_dump of the bina and keycloak
# databases plus the object storage files, AES-256 with a PBKDF2 key from the passphrase) and a
# SHA-256 checksum. manara.ps1 stops s3, api and worker first so the files are consistent.
# Decrypt by hand: openssl enc -d -aes-256-cbc -pbkdf2 -iter 600000 -in <file> -out backup.tar.gz
set -eu

name="${1:-}"
case "$name" in
  '' | .* | *[!A-Za-z0-9_.-]*) echo "backup: bad folder name" >&2; exit 2 ;;
esac
if [ -z "${MANARA_BACKUP_PASSPHRASE:-}" ]; then
  echo "backup: no passphrase given" >&2
  exit 2
fi
out="/backups/$name"
if [ -e "$out" ]; then
  echo "backup: $name exists already" >&2
  exit 1
fi

stage="$(mktemp -d)"
trap 'rm -rf "$stage"' EXIT
pg_dump -U "$POSTGRES_USER" -Fc -d bina -f "$stage/bina.dump"
pg_dump -U "$POSTGRES_USER" -Fc -d keycloak -f "$stage/keycloak.dump"
tar -C /s3-data -cf "$stage/s3-data.tar" .
tar -C "$stage" -czf "$stage/backup.tar.gz" bina.dump keycloak.dump s3-data.tar

mkdir -p "$out"
openssl enc -aes-256-cbc -pbkdf2 -iter 600000 -salt -pass env:MANARA_BACKUP_PASSPHRASE \
  -in "$stage/backup.tar.gz" -out "$out/manara-backup.tar.gz.enc"
(cd "$out" && sha256sum manara-backup.tar.gz.enc > manara-backup.sha256)
echo "backup: $(du -h "$out/manara-backup.tar.gz.enc" | cut -f1) written"
