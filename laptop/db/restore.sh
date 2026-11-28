#!/bin/bash
# Restore a backup made by backup.sh, run inside the db container by `manara.ps1 restore`:
#   bash /manara/restore.sh --check <folder>   verify every chunk of every part; change nothing
#   bash /manara/restore.sh --env <folder>     print the backed-up laptop/.env.local
#   bash /manara/restore.sh <folder>           verify again, then replace both databases and the
#                                              object storage files (manara.ps1 stops the rest)
# MANARA_BACKUP_PASSPHRASE comes from the environment. A wrong passphrase, a changed byte, a
# missing, truncated or swapped part is refused by the verify step before anything changes.
set -euo pipefail

mode=restore
case "${1:-}" in
  --check) mode=check; shift ;;
  --env) mode=env; shift ;;
esac
name="${1:-}"
if [[ -z "$name" || "$name" == .* || "$name" =~ [^A-Za-z0-9_.-] ]]; then
  echo "restore: bad folder name" >&2
  exit 2
fi
if [[ -z "${MANARA_BACKUP_PASSPHRASE:-}" ]]; then
  echo "restore: no passphrase given" >&2
  exit 2
fi
dir="/backups/$name"
crypt=/manara/manara_backup.py
parts=(env.local bina.dump keycloak.dump s3-data.tar)
for part in "${parts[@]}"; do
  if [[ ! -s "$dir/$part.mbk" ]]; then
    echo "restore: $name has no $part part" >&2
    exit 1
  fi
done

# The backup id from one part; every other part must carry the same one.
id="$(python3 "$crypt" verify --part env.local < "$dir/env.local.mbk")" || {
  echo "restore: env.local refused" >&2
  exit 1
}
open_part() { python3 "$crypt" decrypt --part "$1" --backup-id "$id" < "$dir/$1.mbk"; }

if [[ $mode == env ]]; then
  open_part env.local
  exit 0
fi
for part in "${parts[@]}"; do
  python3 "$crypt" verify --part "$part" --backup-id "$id" < "$dir/$part.mbk" > /dev/null || {
    echo "restore: $part refused; nothing was changed" >&2
    exit 1
  }
done
if [[ $mode == check ]]; then
  echo "restore: $name checked (every chunk of every part)"
  exit 0
fi

psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d postgres -q <<'SQL'
DROP DATABASE IF EXISTS keycloak WITH (FORCE);
CREATE DATABASE keycloak OWNER keycloak;
DROP DATABASE IF EXISTS bina WITH (FORCE);
CREATE DATABASE bina OWNER bina;
SQL
open_part bina.dump | pg_restore -U "$POSTGRES_USER" -d bina --exit-on-error
open_part keycloak.dump | pg_restore -U "$POSTGRES_USER" -d keycloak --no-owner --role=keycloak \
  --exit-on-error
find /s3-data -mindepth 1 -delete
open_part s3-data.tar | tar -C /s3-data -xf -
echo "restore: $name restored"
