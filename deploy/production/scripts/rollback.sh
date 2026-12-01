#!/bin/sh
# Manara production: put the previous release (or a given tag) back on every VM, with the same
# settings as scripts/deploy.sh (MANARA_REGISTRY, MANARA_ORG, MANARA_APP_HOSTS, ...).
#
#   rollback.sh [--local] [<tag>]
#
# Without <tag>: the tag deployed before the current one on the first app VM
# (`node.sh app previous`, from /etc/manara/release-history). It runs deploy.sh --skip-migrate:
# the code goes back, the database schema does not (migrations are written to be backward
# compatible for exactly this). If a migration itself must be undone, restore the database
# instead (README, "Backups and restore").
set -eu

SCRIPT_DIR=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
SSH=${MANARA_SSH:-ssh -o BatchMode=yes}
SSH_USER=${MANARA_SSH_USER:-manara}
REMOTE_KIT=${MANARA_REMOTE_KIT:-/opt/manara/kit}

local_flag=
if [ "${1:-}" = --local ]; then
	local_flag=--local
	shift
fi

if [ $# -ge 1 ]; then
	TAG=$1
elif [ -n "$local_flag" ]; then
	TAG=$(sh "$SCRIPT_DIR/node.sh" app previous)
else
	first=${MANARA_APP_HOSTS:?set MANARA_APP_HOSTS}
	first=${first%% *}
	# shellcheck disable=SC2086 # $SSH is a command with options
	TAG=$($SSH "$SSH_USER@$first" sudo -n sh "$REMOTE_KIT/deploy/production/scripts/node.sh" app previous)
fi
[ -n "$TAG" ] || {
	echo "rollback.sh: no previous tag recorded; give one: rollback.sh <tag>" >&2
	exit 1
}

echo "rollback.sh: rolling back to $TAG"
# shellcheck disable=SC2086 # $local_flag is empty or one flag
exec sh "$SCRIPT_DIR/deploy.sh" $local_flag --skip-migrate "$TAG"
