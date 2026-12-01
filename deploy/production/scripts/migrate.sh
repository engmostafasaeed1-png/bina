#!/bin/sh
# Manara production: database migrations, once per release, BEFORE the app and worker VMs move
# to the new tag (scripts/deploy.sh runs it on the first app VM).
#
#   migrate.sh <registry> <org> <tag>
#
# A one-off container of the new backend image runs `alembic upgrade head` with
# MANARA_MIGRATE_ENV (default /etc/manara/migrate.env, see env/migrate.env.example). Together
# with scripts/cli.sh it is the only place the owner database URL (BINA_DATABASE_OWNER_URL) is
# used: the api and worker never get it.
#
# Migrations must be backward compatible with the previous release (add first, remove a release
# later), because a rollback (scripts/rollback.sh) moves the code back but never the schema.
set -eu

ENV_FILE=${MANARA_MIGRATE_ENV:-/etc/manara/migrate.env}

die() {
	printf 'migrate.sh: %s\n' "$*" >&2
	exit 1
}

[ $# -eq 3 ] || {
	sed -n '2,14p' "$0" >&2
	exit 2
}
for value in "$1" "$2" "$3"; do
	case $value in
	'' | *[!A-Za-z0-9._:/-]*) die "invalid argument: '$value'" ;;
	esac
done
IMAGE=$1/$2/manara-backend:$3

[ -f "$ENV_FILE" ] || die "$ENV_FILE is missing: write it from CSMS first (README, Secrets)"
if grep -v '^[[:space:]]*#' "$ENV_FILE" | grep -Eq '<[^<>@]*>'; then
	die "$ENV_FILE still holds a <placeholder> value"
fi
grep -q '^BINA_DATABASE_OWNER_URL=.' "$ENV_FILE" || die "$ENV_FILE has no BINA_DATABASE_OWNER_URL"

# The app VM's network when it exists (not needed for migrations, harmless), else Docker's default.
network=bridge
if docker network inspect manara-app >/dev/null 2>&1; then network=manara-app; fi

echo "migrate.sh: alembic upgrade head with $IMAGE"
docker run --rm \
	--network "$network" \
	--env-file "$ENV_FILE" \
	--read-only --tmpfs /tmp:size=64m \
	--security-opt no-new-privileges:true --cap-drop ALL \
	--memory 1g --pids-limit 256 \
	--log-driver json-file --log-opt max-size=10m \
	"$IMAGE" python -m alembic upgrade head
echo "migrate.sh: the database is at head for $3"
