#!/bin/sh
# Manara production: deploy one release (an image tag built by .github/workflows/release.yml,
# the git commit SHA) to every VM, from an operator machine or bastion with ssh access.
#
#   deploy.sh [--sync-kit] [--skip-migrate] [--no-smoke] <tag>
#   deploy.sh --local [--skip-migrate] [--no-smoke] <tag>     (one VM running app and worker,
#                                                              e.g. staging; run as root on it)
#
# Steps; any failure after step 3 rolls every VM already moved back to the previous tag:
#   0. --sync-kit: copy the committed deploy/production and realm file (git HEAD, no env/conf
#      files) to every VM (MANARA_REMOTE_KIT)
#   1. pull the new images on every VM (nothing changes if a pull fails)
#   2. migrate the database once, on the first app VM (scripts/migrate.sh)
#   3. the app VMs ONE AT A TIME: drain (optional hook), up, wait for /api/health/ready, undrain
#   4. the worker VMs
#   5. smoke test the public URL (scripts/smoke.sh)
#   6. record the deployed tag (each VM's /etc/manara/release-history, and MANARA_DEPLOY_LOG here)
#
# Settings (environment; put them in a file and `set -a; . ./deploy.conf; set +a`):
#   MANARA_REGISTRY      registry host (required): Huawei SWR swr.<region-id>.myhuaweicloud.com,
#                        or OCI OCIR <region>.ocir.io
#   MANARA_ORG           SWR organisation, or on OCIR <namespace>/<repo prefix>       (required)
#   MANARA_APP_HOSTS     app VMs' private addresses, space-separated (not with --local)
#   MANARA_WORKER_HOSTS  worker VMs' private addresses, space-separated
#   MANARA_SSH_USER      ssh user with passwordless sudo on the VMs (default: manara)
#   MANARA_SSH           ssh command (default: ssh -o BatchMode=yes)
#   MANARA_REMOTE_KIT    the kit's directory on the VMs (default: /opt/manara/kit)
#   MANARA_PUBLIC_URL    e.g. https://app.example.sa, for the smoke test
#   MANARA_DRAIN_CMD     optional: run with the VM's address before it restarts (e.g. set its ELB
#   MANARA_UNDRAIN_CMD   backend weight to 0 with hcloud, or drain its OCI LB backend with
#                        `oci lb backend update`), and after it is ready again
#   MANARA_DEPLOY_LOG    local record of deployments (default: $HOME/.manara-deploys.log)
set -eu

SCRIPT_DIR=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
REPO_ROOT=$(CDPATH='' cd -- "$SCRIPT_DIR/../../.." && pwd)
SSH=${MANARA_SSH:-ssh -o BatchMode=yes}
SSH_USER=${MANARA_SSH_USER:-manara}
REMOTE_KIT=${MANARA_REMOTE_KIT:-/opt/manara/kit}
DEPLOY_LOG=${MANARA_DEPLOY_LOG:-${HOME:-.}/.manara-deploys.log}

LOCAL=0 SYNC=0 MIGRATE=1 SMOKE=1
while [ $# -gt 0 ]; do
	case $1 in
	--local) LOCAL=1 ;;
	--sync-kit) SYNC=1 ;;
	--skip-migrate) MIGRATE=0 ;;
	--no-smoke) SMOKE=0 ;;
	-h | --help)
		sed -n '2,32p' "$0"
		exit 0
		;;
	-*)
		echo "deploy.sh: unknown option $1" >&2
		exit 2
		;;
	*) break ;;
	esac
	shift
done
[ $# -eq 1 ] || {
	echo "usage: deploy.sh [--local] [--sync-kit] [--skip-migrate] [--no-smoke] <tag>" >&2
	exit 2
}
TAG=$1

log() { printf '%s deploy.sh: %s\n' "$(date -u +%H:%M:%S)" "$*"; }
die() {
	log "FAILED: $*" >&2
	exit 1
}

for pair in "registry:${MANARA_REGISTRY:-}" "org:${MANARA_ORG:-}" "tag:$TAG"; do
	value=${pair#*:}
	case $value in
	'' | *[!A-Za-z0-9._:/-]*) die "invalid or missing ${pair%%:*}: '$value'" ;;
	esac
done
REGISTRY=$MANARA_REGISTRY ORG=$MANARA_ORG

if [ "$LOCAL" = 1 ]; then
	APP_HOSTS=local WORKER_HOSTS=local
	[ "$SYNC" = 0 ] || die "--sync-kit does not apply to --local"
else
	APP_HOSTS=${MANARA_APP_HOSTS:?set MANARA_APP_HOSTS (space-separated private addresses)}
	WORKER_HOSTS=${MANARA_WORKER_HOSTS:-}
fi
FIRST_APP=${APP_HOSTS%% *}

# on <host> <script> <args...>: a kit script as root on that VM. The arguments are plain tokens
# (checked above), so passing them through ssh's command line is safe.
on() {
	host=$1 script=$2
	shift 2
	if [ "$host" = local ]; then
		sh "$SCRIPT_DIR/$script" "$@"
	else
		# shellcheck disable=SC2086 # $SSH is a command with options
		$SSH "$SSH_USER@$host" sudo -n sh "$REMOTE_KIT/deploy/production/scripts/$script" "$@"
	fi
}

hook() {
	cmd=$1 host=$2
	[ -n "$cmd" ] || return 0
	log "hook: $cmd $host"
	sh -c "$cmd \"\$1\"" hook "$host"
}

# --- 0. kit ---------------------------------------------------------------------------------
# Only committed files (git archive of HEAD), never the working tree: git-ignored env files,
# deploy.conf and the like stay on the operator machine. Env, conf, key and secret-named files
# are excluded even if someone commits one. The kit holds no secrets (those live in
# /etc/manara), so on the VM it is root-owned and read-only for everyone else; the containers
# read the Caddyfile, log config and realm file through bind mounts. The old kit is replaced
# whole, so deleted files do not linger.
if [ "$SYNC" = 1 ]; then
	# An absolute plain path (it is used unquoted in the remote command and removed with rm -rf).
	case $REMOTE_KIT in
	/ | */ | *..* | *[!A-Za-z0-9._/-]*) die "invalid MANARA_REMOTE_KIT: '$REMOTE_KIT'" ;;
	/?*/?*) ;;
	*) die "MANARA_REMOTE_KIT must be an absolute path at least two levels deep: '$REMOTE_KIT'" ;;
	esac
	git -C "$REPO_ROOT" diff --quiet HEAD -- deploy/production laptop/keycloak/realm-manara.json ||
		log "warning: uncommitted changes under deploy/production are NOT shipped (HEAD only)"
	KIT_TAR=$(mktemp)
	trap 'rm -f "$KIT_TAR"' EXIT
	git -C "$REPO_ROOT" archive --format=tar -o "$KIT_TAR" HEAD -- \
		deploy/production laptop/keycloak/realm-manara.json \
		':(exclude,glob)**/*.env' ':(exclude,glob)**/*.conf' ':(exclude,glob)**/*.key' \
		':(exclude,glob)**/*.pem' ':(exclude,glob)**/*secret*' ||
		die "git archive of the kit failed"
	if tar -tf "$KIT_TAR" | grep -Eq '\.(env|conf|key|pem)$|secret'; then
		die "the kit archive contains an env, conf, key or secret file; refusing to ship it"
	fi
	K=$REMOTE_KIT
	remote="set -e; rm -rf $K.new $K.old; mkdir -p $K.new; tar --no-same-owner -C $K.new -xf -; chown -R root:root $K.new; chmod -R u=rwX,go=rX $K.new; chmod 755 $K.new; if [ -d $K ]; then mv $K $K.old; fi; mv $K.new $K; rm -rf $K.old"
	for host in $APP_HOSTS $WORKER_HOSTS; do
		log "kit (HEAD $(git -C "$REPO_ROOT" rev-parse --short HEAD)) -> $host:$REMOTE_KIT"
		# shellcheck disable=SC2086 # $SSH is a command with options
		$SSH "$SSH_USER@$host" sudo -n sh -c "'$remote'" <"$KIT_TAR" || die "kit sync to $host"
	done
	rm -f "$KIT_TAR"
	trap - EXIT
fi

# --- previous tags (the rollback targets) ---------------------------------------------------
PREV_APP=$(on "$FIRST_APP" node.sh app current)
PREV_WORKER=
for host in $WORKER_HOSTS; do
	PREV_WORKER=$(on "$host" node.sh worker current)
	break
done
log "deploying $TAG (app was: ${PREV_APP:-none}; worker was: ${PREV_WORKER:-none})"

# --- 1. pull --------------------------------------------------------------------------------
for host in $APP_HOSTS; do
	log "pull app images on $host"
	on "$host" node.sh app pull "$REGISTRY" "$ORG" "$TAG" || die "pull on $host; nothing was changed"
done
for host in $WORKER_HOSTS; do
	log "pull worker image on $host"
	on "$host" node.sh worker pull "$REGISTRY" "$ORG" "$TAG" || die "pull on $host; nothing was changed"
done

MOVED_APP='' MOVED_WORKER=''

rollback() {
	reason=$1
	log "ROLLING BACK: $reason"
	if [ -z "$PREV_APP" ] && [ -z "$PREV_WORKER" ]; then
		die "$reason (first deployment: nothing to roll back to)"
	fi
	for host in $MOVED_APP; do
		if [ -n "$PREV_APP" ]; then
			log "app $host -> $PREV_APP"
			on "$host" node.sh app up "$REGISTRY" "$ORG" "$PREV_APP" || log "rollback of app $host FAILED: fix by hand"
		fi
	done
	for host in $MOVED_WORKER; do
		if [ -n "$PREV_WORKER" ]; then
			log "worker $host -> $PREV_WORKER"
			on "$host" node.sh worker up "$REGISTRY" "$ORG" "$PREV_WORKER" || log "rollback of worker $host FAILED: fix by hand"
		fi
	done
	printf '%s %s ROLLED-BACK to %s: %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$TAG" "${PREV_APP:-?}" "$reason" >>"$DEPLOY_LOG"
	die "$reason (rolled back to ${PREV_APP:-$PREV_WORKER}; the database stays migrated)"
}

# --- 2. migrate -----------------------------------------------------------------------------
if [ "$MIGRATE" = 1 ]; then
	log "migrate on $FIRST_APP"
	on "$FIRST_APP" migrate.sh "$REGISTRY" "$ORG" "$TAG" || die "migration failed; no VM was changed"
fi

# --- 3. app VMs, one at a time --------------------------------------------------------------
for host in $APP_HOSTS; do
	hook "${MANARA_DRAIN_CMD:-}" "$host" || rollback "drain hook for $host"
	log "app $host -> $TAG"
	MOVED_APP="$MOVED_APP $host"
	on "$host" node.sh app up "$REGISTRY" "$ORG" "$TAG" || rollback "app $host did not become ready"
	hook "${MANARA_UNDRAIN_CMD:-}" "$host" || rollback "undrain hook for $host"
done

# --- 4. worker VMs --------------------------------------------------------------------------
for host in $WORKER_HOSTS; do
	log "worker $host -> $TAG"
	MOVED_WORKER="$MOVED_WORKER $host"
	on "$host" node.sh worker up "$REGISTRY" "$ORG" "$TAG" || rollback "worker $host did not become healthy"
done

# --- 5. smoke -------------------------------------------------------------------------------
if [ "$SMOKE" = 1 ]; then
	if [ -n "${MANARA_PUBLIC_URL:-}" ]; then
		log "smoke test $MANARA_PUBLIC_URL"
		sh "$SCRIPT_DIR/smoke.sh" "$MANARA_PUBLIC_URL" || rollback "smoke test failed"
	else
		log "MANARA_PUBLIC_URL is not set: smoke test skipped"
	fi
fi

# --- 6. record ------------------------------------------------------------------------------
printf '%s %s deployed (app was %s)\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$TAG" "${PREV_APP:-none}" >>"$DEPLOY_LOG"
log "done: $TAG is live on app [$APP_HOSTS] and worker [${WORKER_HOSTS:-none}]"
