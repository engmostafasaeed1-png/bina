#!/bin/bash
# Encrypted backup of the laptop stack, run inside the db container by `manara.ps1 backup`:
#   bash /manara/backup.sh <folder-name>  < laptop/.env.local
#   (MANARA_BACKUP_PASSPHRASE in the environment, never on a command line)
# Writes /backups/<folder-name>/ with four parts, each AES-256-GCM in chunks by manara_backup.py
# and tagged with one random backup id:
#   env.local.mbk      laptop/.env.local (all the secrets; read from stdin)
#   bina.dump.mbk      pg_dump -Fc of the bina database
#   keycloak.dump.mbk  pg_dump -Fc of the keycloak database (users survive)
#   s3-data.tar.mbk    the object storage files
# Everything is streamed: no plaintext copy is written anywhere. manara.ps1 stops s3, api and
# worker first so the files are consistent. On any failure the folder is removed again.
set -euo pipefail

name="${1:-}"
if [[ -z "$name" || "$name" == .* || "$name" =~ [^A-Za-z0-9_.-] ]]; then
  echo "backup: bad folder name" >&2
  exit 2
fi
if [[ -z "${MANARA_BACKUP_PASSPHRASE:-}" ]]; then
  echo "backup: no passphrase given" >&2
  exit 2
fi
out="/backups/$name"
if [[ -e "$out" ]]; then
  echo "backup: $name exists already" >&2
  exit 1
fi

mkdir -p "$out"
finished=no
trap '[[ $finished == yes ]] || rm -rf "$out"' EXIT
id="$(python3 -c 'import secrets; print(secrets.token_hex(16))')"
seal() { python3 /manara/manara_backup.py encrypt --part "$1" --backup-id "$id" > "$out/$1.mbk"; }

seal env.local
pg_dump -U "$POSTGRES_USER" -Fc -d bina | seal bina.dump
pg_dump -U "$POSTGRES_USER" -Fc -d keycloak | seal keycloak.dump
tar -C /s3-data -cf - . | seal s3-data.tar
finished=yes
echo "backup: $(du -sh "$out" | cut -f1) written (backup id $id)"
