#!/bin/sh
# Manara production: what runs ON one VM. scripts/deploy.sh calls it over ssh (or directly in
# --local mode); an operator can run it by hand as root.
#
#   node.sh <app|worker> pull     <registry> <org> <tag>   pull this VM's images for <tag>
#   node.sh <app|worker> up       <registry> <org> <tag>   switch to <tag>, wait until healthy
#   node.sh <app|worker> current                           the running tag (empty if none)
#   node.sh <app|worker> previous                          the tag deployed before it
#   node.sh <app|worker> status                            docker compose ps
#   node.sh <app|worker> check-env                         refuse placeholders, warn on file modes
#
# Files (MANARA_ETC, default /etc/manara):
#   app.env or worker.env  settings and secrets from CSMS (env/*.env.example)
#   node.env               app VMs only: MANARA_NODE_IP=<this VM's private address>
#   release.env            REGISTRY, ORG, TAG: written here, never by hand
#   release-history        one line per successful `up`: <UTC time> <tag>
set -eu

ETC=${MANARA_ETC:-/etc/manara}
KIT_DIR=${MANARA_KIT_DIR:-$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd)}
# Caddy's port on this VM (docker-compose.app.yml maps the VM's port 80 to it).
LOCAL_URL=${MANARA_LOCAL_URL:-http://127.0.0.1:80}
READY_TIMEOUT=${MANARA_READY_TIMEOUT:-300}

die() {
	printf 'node.sh: %s\n' "$*" >&2
	exit 1
}

usage() {
	sed -n '2,19p' "$0" >&2
	exit 2
}

[ $# -ge 2 ] || usage
ROLE=$1
CMD=$2
shift 2

case $ROLE in
app) ENV_FILE=$ETC/app.env COMPOSE_FILE=$KIT_DIR/docker-compose.app.yml IMAGES="manara-backend manara-frontend" ;;
worker) ENV_FILE=$ETC/worker.env COMPOSE_FILE=$KIT_DIR/docker-compose.worker.yml IMAGES="manara-backend" ;;
*) usage ;;
esac

# Registry host[:port][/path], organisation and tag: plain tokens only (they reach a shell over ssh).
check_token() {
	case $2 in
	'' | *[!A-Za-z0-9._:/-]*) die "invalid $1: '$2'" ;;
	esac
}

check_env() {
	files=$ENV_FILE
	if [ "$ROLE" = app ]; then files="$files $ETC/node.env"; fi
	for f in $files; do
		[ -f "$f" ] || die "$f is missing (see deploy/production/env/ and README.md)"
		# The templates' placeholders are <...> without an @ (a sender such as
		# "Project 3D AI <no-reply@example.sa>" is a real value).
		if grep -v '^[[:space:]]*#' "$f" | grep -Eq '<[^<>@]*>'; then
			die "$f still holds a <placeholder> value"
		fi
		if [ "$f" = "$ENV_FILE" ] && ! grep -Eq '^[[:space:]]*BINA_EDITION=' "$f"; then
			printf 'node.sh: warning: %s does not set BINA_EDITION; the compose default saas applies\n' "$f" >&2
		fi
		mode=$(stat -c '%a' "$f" 2>/dev/null || echo '?')
		case $mode in
		600 | 400 | '?') ;;
		*) printf 'node.sh: warning: %s has mode %s; expected 600\n' "$f" "$mode" >&2 ;;
		esac
	done
}

compose() {
	if [ "$ROLE" = app ]; then
		docker compose --env-file "$ENV_FILE" --env-file "$ETC/node.env" --env-file "$ETC/release.env" \
			-f "$COMPOSE_FILE" "$@"
	else
		docker compose --env-file "$ENV_FILE" --env-file "$ETC/release.env" -f "$COMPOSE_FILE" "$@"
	fi
}

current_tag() {
	[ -f "$ETC/release.env" ] || return 0
	sed -n 's/^TAG=//p' "$ETC/release.env" | tail -n 1
}

write_release() {
	umask 077
	tmp=$ETC/release.env.tmp
	printf 'REGISTRY=%s\nORG=%s\nTAG=%s\n' "$1" "$2" "$3" >"$tmp"
	mv -f "$tmp" "$ETC/release.env"
}

wait_ready() {
	[ "$ROLE" = app ] || return 0
	waited=0
	while :; do
		if curl -fsS -o /dev/null --max-time 6 "$LOCAL_URL/api/health/ready"; then
			return 0
		fi
		[ "$waited" -ge "$READY_TIMEOUT" ] && return 1
		sleep 5
		waited=$((waited + 5))
	done
}

case $CMD in
pull)
	[ $# -eq 3 ] || usage
	check_token registry "$1"
	check_token org "$2"
	check_token tag "$3"
	for image in $IMAGES; do
		docker pull --quiet "$1/$2/$image:$3"
	done
	;;
up)
	[ $# -eq 3 ] || usage
	check_token registry "$1"
	check_token org "$2"
	check_token tag "$3"
	check_env
	write_release "$1" "$2" "$3"
	# Only the services whose image or settings changed are recreated (api, frontend, worker on
	# a new tag; Keycloak and Caddy keep running). --wait: every healthcheck must pass.
	compose up -d --remove-orphans --wait --wait-timeout "$READY_TIMEOUT"
	wait_ready || die "$LOCAL_URL/api/health/ready did not answer 200 within ${READY_TIMEOUT}s"
	printf '%s %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$3" >>"$ETC/release-history"
	printf 'node.sh: %s on %s now runs %s\n' "$ROLE" "$(hostname)" "$3"
	;;
current)
	current_tag
	;;
previous)
	cur=$(current_tag)
	[ -f "$ETC/release-history" ] || exit 0
	awk -v cur="$cur" '{ if ($2 != cur) prev = $2 } END { if (prev != "") print prev }' "$ETC/release-history"
	;;
status)
	compose ps
	;;
check-env)
	check_env
	echo "node.sh: $ENV_FILE looks complete"
	;;
*)
	usage
	;;
esac
