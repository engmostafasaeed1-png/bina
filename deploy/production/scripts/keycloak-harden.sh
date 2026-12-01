#!/bin/sh
# Manara production: apply the Keycloak production policies (keycloak/harden-realm.sh) through
# kcadm inside this app VM's keycloak container. Run as root on ONE app VM (the realm lives in
# the shared database): after the first start, after onboarding a company (new admins), and
# after any Keycloak upgrade.
#
#   keycloak-harden.sh [--otp-for-admins]
#
# By default it signs in as the bootstrap admin from the container's environment. Once that
# admin is replaced (keycloak/README.md), run it with KC_ADMIN_USER=<name>; it then asks for
# that admin's password (not echoed, never on a command line).
set -eu

KIT_DIR=${MANARA_KIT_DIR:-$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd)}
container=$(docker ps -q --filter label=com.docker.compose.project=manara-app \
	--filter label=com.docker.compose.service=keycloak | head -n 1)
[ -n "$container" ] || {
	echo "keycloak-harden.sh: no running manara-app keycloak container on this VM" >&2
	exit 1
}

if [ -n "${KC_ADMIN_USER:-}" ] && [ -z "${KC_CLI_PASSWORD:-}" ]; then
	printf 'Password of Keycloak admin %s: ' "$KC_ADMIN_USER" >&2
	stty -echo 2>/dev/null || true
	IFS= read -r KC_CLI_PASSWORD
	stty echo 2>/dev/null || true
	printf '\n' >&2
	export KC_CLI_PASSWORD
fi

if [ -n "${KC_ADMIN_USER:-}" ]; then
	# -e NAME (no value) copies the variable from this process: never in docker's arguments.
	export KC_ADMIN_USER
	exec docker exec -i -e KC_ADMIN_USER -e KC_CLI_PASSWORD "$container" bash -s -- "$@" <"$KIT_DIR/keycloak/harden-realm.sh"
fi
exec docker exec -i "$container" bash -s -- "$@" <"$KIT_DIR/keycloak/harden-realm.sh"
