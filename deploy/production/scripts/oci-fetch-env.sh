#!/bin/sh
# Manara on OCI: write this VM's env files from the install's OCI Vault (the OCI counterpart of
# the KooCLI/CSMS command in README.md, "Secrets"). Run ON the VM, as root. It signs in with the
# VM's instance principal (deploy/terraform-oci, module iam), so no key or password is stored on
# the VM for it.
#
#   oci-fetch-env.sh [--docker-login] <app|worker|migrate>...
#   oci-fetch-env.sh --docker-login
#
#   app      secret <prefix>-app-env     -> /etc/manara/app.env, and node.env from the metadata
#   worker   secret <prefix>-worker-env  -> /etc/manara/worker.env
#   migrate  secret <prefix>-migrate-env -> /etc/manara/migrate.env (app VM 1, for migrate.sh /
#            cli.sh only; remove it afterwards: rm -f /etc/manara/migrate.env)
#   --docker-login  docker login to OCIR with the auth token in secret <prefix>-ocir-pull-token
#
# Settings (environment):
#   MANARA_OCI_VAULT_ID       the install's vault OCID (Terraform output vault_id)      (required)
#   MANARA_OCI_SECRET_PREFIX  secret name prefix, e.g. p3dai-acme (output secret_prefix) (required)
#   MANARA_OCI_REGION         region for the OCI CLI (default: the CLI's own detection)
#   MANARA_OCI_AUTH           OCI CLI auth (default: instance_principal)
#   MANARA_OCIR_REGISTRY      for --docker-login: e.g. me-riyadh-1.ocir.io (output ocir_registry)
#   MANARA_OCIR_USERNAME      for --docker-login: <namespace>/<pull-only user name>
#   MANARA_NODE_IP            app: this VM's private address, if the metadata service is not used
#   MANARA_ETC                default /etc/manara
#
# Files are written owner root, mode 0600, through a temporary file in the same directory, and
# replaced whole. No secret value is printed: the contents go from the CLI to the file only. A
# secret that still holds Terraform's placeholder is refused.
set -eu

ETC=${MANARA_ETC:-/etc/manara}
AUTH=${MANARA_OCI_AUTH:-instance_principal}
METADATA=http://169.254.169.254/opc/v2

die() {
	printf 'oci-fetch-env.sh: %s\n' "$*" >&2
	exit 1
}

usage() {
	sed -n '2,28p' "$0" >&2
	exit 2
}

LOGIN=0
NAMES=
for arg in "$@"; do
	case $arg in
	--docker-login) LOGIN=1 ;;
	app | worker | migrate) NAMES="$NAMES $arg" ;;
	-h | --help) usage ;;
	*) die "unknown argument: $arg" ;;
	esac
done
[ -n "$NAMES" ] || [ "$LOGIN" = 1 ] || usage

[ "$(id -u)" = 0 ] || die "run as root (the files are root-owned, mode 0600)"
command -v oci >/dev/null 2>&1 || die "the OCI CLI (oci) is not installed (cloud-init installs it in /opt/oci-cli)"

VAULT=${MANARA_OCI_VAULT_ID:?set MANARA_OCI_VAULT_ID (Terraform output vault_id)}
PREFIX=${MANARA_OCI_SECRET_PREFIX:?set MANARA_OCI_SECRET_PREFIX (Terraform output secret_prefix)}
case $VAULT in
ocid1.vault.*) ;;
*) die "MANARA_OCI_VAULT_ID does not look like a vault OCID" ;;
esac
case $PREFIX in
'' | *[!a-z0-9-]*) die "invalid MANARA_OCI_SECRET_PREFIX: '$PREFIX'" ;;
esac

region_opt=
if [ -n "${MANARA_OCI_REGION:-}" ]; then
	case $MANARA_OCI_REGION in
	*[!a-z0-9-]*) die "invalid MANARA_OCI_REGION" ;;
	esac
	region_opt="--region $MANARA_OCI_REGION"
fi

umask 077
install -d -m 0700 -o root -g root "$ETC"

# A temporary file left by a failure is removed (it may hold secret content).
TMP_FILE=
cleanup() {
	if [ -n "$TMP_FILE" ]; then rm -f "$TMP_FILE"; fi
}
trap cleanup EXIT
trap 'exit 1' INT TERM HUP

# secret_content <short name>: the decoded current version of <prefix>-<short name> on stdout.
# Callers capture it; it is never echoed to the terminal.
secret_content() {
	# shellcheck disable=SC2086 # $region_opt is empty or one option with its value
	b64=$(oci secrets secret-bundle get-secret-bundle-by-name $region_opt \
		--auth "$AUTH" --vault-id "$VAULT" --secret-name "$PREFIX-$1" --stage CURRENT \
		--query 'data."secret-bundle-content".content' --raw-output) ||
		die "could not read secret $PREFIX-$1 (instance principal policy, vault id, secret name?)"
	[ -n "$b64" ] || die "secret $PREFIX-$1 is empty"
	printf '%s' "$b64" | base64 -d || die "secret $PREFIX-$1 is not valid base64 content"
}

# write_file <dest> <content>: <content> plus a newline -> <dest>, root 0600, replaced
# atomically. printf is a shell builtin, so the content never appears in a process list.
write_file() {
	TMP_FILE=$(mktemp "$1.XXXXXX")
	printf '%s\n' "$2" >"$TMP_FILE"
	chown root:root "$TMP_FILE"
	chmod 600 "$TMP_FILE"
	mv -f "$TMP_FILE" "$1"
	TMP_FILE=
}

# strip_cr <text>: the text without carriage returns (a file pasted with CRLF line ends).
strip_cr() {
	printf '%s' "$1" | tr -d '\r'
}

fetch_env() {
	name=$1
	dest=$ETC/$name.env
	content=$(secret_content "$name-env")
	content=$(strip_cr "$content")
	case $content in
	PLACEHOLDER-set-outside-terraform*) die "secret $PREFIX-$name-env still holds the Terraform placeholder; add the real env file as a new version" ;;
	esac
	write_file "$dest" "$content"
	content=
	printf 'oci-fetch-env.sh: wrote %s (%s lines, mode 600)\n' "$dest" "$(wc -l <"$dest" | tr -d ' ')"
}

node_ip() {
	if [ -n "${MANARA_NODE_IP:-}" ]; then
		printf '%s' "$MANARA_NODE_IP"
		return
	fi
	command -v jq >/dev/null 2>&1 || die "jq is needed to read the VM's address (or set MANARA_NODE_IP)"
	curl -fsS --max-time 5 -H 'Authorization: Bearer Oracle' "$METADATA/vnics/" | jq -r '.[0].privateIp // empty'
}

for name in $NAMES; do
	fetch_env "$name"
	if [ "$name" = app ]; then
		ip=$(node_ip) || die "could not read this VM's private address from the metadata service"
		case $ip in
		'' | *[!0-9.]*) die "unexpected private address: '$ip' (set MANARA_NODE_IP)" ;;
		esac
		write_file "$ETC/node.env" "MANARA_NODE_IP=$ip"
		printf 'oci-fetch-env.sh: wrote %s (MANARA_NODE_IP=%s)\n' "$ETC/node.env" "$ip"
	fi
done

if [ "$LOGIN" = 1 ]; then
	registry=${MANARA_OCIR_REGISTRY:?set MANARA_OCIR_REGISTRY (e.g. me-riyadh-1.ocir.io)}
	user=${MANARA_OCIR_USERNAME:?set MANARA_OCIR_USERNAME (<namespace>/<user>)}
	case $registry in
	'' | *[!A-Za-z0-9.:-]*) die "invalid MANARA_OCIR_REGISTRY: '$registry'" ;;
	esac
	token=$(secret_content ocir-pull-token)
	token=$(strip_cr "$token")
	case $token in
	PLACEHOLDER-set-outside-terraform*) die "secret $PREFIX-ocir-pull-token still holds the Terraform placeholder" ;;
	esac
	# The token goes to docker on stdin only. Docker keeps the login in /root/.docker/config.json.
	printf '%s' "$token" | docker login --username "$user" --password-stdin "$registry" >/dev/null ||
		die "docker login to $registry as $user failed"
	token=
	printf 'oci-fetch-env.sh: docker is logged in to %s as %s\n' "$registry" "$user"
fi
