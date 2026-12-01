#!/bin/sh
# Manara production: the operator commands (companies, users, the owner, licences), in a one-off
# container of the backend image this VM runs. Run it on an app VM (it joins the manara-app
# network to reach Keycloak) as root:
#
#   cli.sh app.platform company create --name "Acme Developments" --admin-email admin@acme.example --password-stdin
#   cli.sh app.platform company list
#   cli.sh app.licensing upload --tenant <tenant-uuid> /work/acme.bina-licence
#
# The current directory is mounted read-only at /work, so a licence file in it is /work/<name>.
# Standard input is passed through (for --password-stdin). Settings come from MANARA_MIGRATE_ENV
# (default /etc/manara/migrate.env): with scripts/migrate.sh, the only place the owner database
# URL and the provisioning secret are used. Remove that file when you are done.
set -eu

ETC=${MANARA_ETC:-/etc/manara}
ENV_FILE=${MANARA_MIGRATE_ENV:-$ETC/migrate.env}

die() {
	printf 'cli.sh: %s\n' "$*" >&2
	exit 1
}

[ $# -ge 1 ] || {
	sed -n '2,14p' "$0" >&2
	exit 2
}
case $1 in
app.platform | app.licensing) ;;
*) die "not an operator module: $1 (app.platform or app.licensing)" ;;
esac

[ -f "$ENV_FILE" ] || die "$ENV_FILE is missing: write it from CSMS first (README, Secrets)"
if grep -v '^[[:space:]]*#' "$ENV_FILE" | grep -Eq '<[^<>@]*>'; then
	die "$ENV_FILE still holds a <placeholder> value"
fi
[ -f "$ETC/release.env" ] || die "$ETC/release.env is missing: deploy a release first"
REGISTRY=$(sed -n 's/^REGISTRY=//p' "$ETC/release.env")
ORG=$(sed -n 's/^ORG=//p' "$ETC/release.env")
TAG=$(sed -n 's/^TAG=//p' "$ETC/release.env")
docker network inspect manara-app >/dev/null 2>&1 || die "the manara-app network is missing: run this on an app VM"

tty=
if [ -t 0 ] && [ -t 1 ]; then tty=-t; fi
module=$1
shift
# shellcheck disable=SC2086 # $tty is empty or one flag
exec docker run --rm -i $tty \
	--network manara-app \
	--env-file "$ENV_FILE" \
	-v "$(pwd):/work:ro" \
	--read-only --tmpfs /tmp:size=64m \
	--security-opt no-new-privileges:true --cap-drop ALL \
	--memory 1g --pids-limit 256 \
	"$REGISTRY/$ORG/manara-backend:$TAG" python -m "$module" "$@"
