#!/bin/sh
# Manara production: smoke test of a deployment through its public URL (the load balancer).
#
#   smoke.sh https://app.example.sa
#
# Checks, each with curl (15 s limit):
#   - /api/health/ready answers 200 "ready" (database, object storage, Keycloak)
#   - /config.json holds the sign-in settings for this origin
#   - the sign-in page renders (Keycloak's login form for the bina-web client)
#   - the app's home page answers
#   - Keycloak's admin console and API, the master realm, health and metrics are NOT reachable
#   - over https: HSTS and nosniff headers are present
# Exit 0 when all pass, 1 otherwise. SMOKE_CURL_OPTS adds curl options (e.g. --resolve to test
# one VM, or -k on a staging certificate). The manual sign-in walk-through stays in README.md.
set -eu

[ $# -eq 1 ] || {
	sed -n '2,15p' "$0" >&2
	exit 2
}
BASE=${1%/}
case $BASE in
http://* | https://*) ;;
*)
	echo "smoke.sh: give the URL with http:// or https://" >&2
	exit 2
	;;
esac

TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT INT TERM
FAILED=0

pass() { printf 'ok    %s\n' "$*"; }
fail() {
	printf 'FAIL  %s\n' "$*"
	FAILED=1
}

# fetch <path>: status code on stdout; body in $TMP/body, headers in $TMP/headers.
fetch() {
	: >"$TMP/body"
	: >"$TMP/headers"
	# --path-as-is: send dot segments as written (the blocked-path checks rely on it). On a
	# connection failure curl still prints 000 as the code.
	# shellcheck disable=SC2086 # SMOKE_CURL_OPTS is a list of options
	curl -sS --path-as-is --max-time 15 ${SMOKE_CURL_OPTS:-} -o "$TMP/body" -D "$TMP/headers" \
		-w '%{http_code}' "$BASE$1" 2>"$TMP/err" || true
}

code=$(fetch /api/health/ready)
if [ "$code" = 200 ] && grep -q '"ready"' "$TMP/body"; then
	pass "/api/health/ready"
else
	fail "/api/health/ready answered $code: $(head -c 300 "$TMP/body" 2>/dev/null)"
fi

code=$(fetch /config.json)
if [ "$code" = 200 ] && grep -q "\"oidcIssuer\":\"$BASE/auth/realms/manara\"" "$TMP/body" &&
	grep -q '"oidcClientId":"bina-web"' "$TMP/body"; then
	pass "/config.json"
else
	fail "/config.json answered $code: $(head -c 300 "$TMP/body" 2>/dev/null)"
fi
if [ "${BASE#https://}" != "$BASE" ]; then
	if grep -qi '^strict-transport-security:' "$TMP/headers"; then pass "HSTS header"; else fail "no Strict-Transport-Security header"; fi
fi
if grep -qi '^x-content-type-options: *nosniff' "$TMP/headers"; then pass "nosniff header"; else fail "no X-Content-Type-Options header"; fi

code=$(fetch /auth/realms/manara/.well-known/openid-configuration)
if [ "$code" = 200 ] && grep -q "\"issuer\":\"$BASE/auth/realms/manara\"" "$TMP/body"; then
	pass "OIDC discovery (issuer $BASE/auth/realms/manara)"
else
	fail "OIDC discovery answered $code (is KC hostname = MANARA_ORIGIN/auth?)"
fi

# The authorisation request the web app sends (PKCE S256; the challenge is a fixed dummy).
redirect=$(printf '%s/' "$BASE" | sed 's/:/%3A/g; s#/#%2F#g')
challenge=E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM
code=$(fetch "/auth/realms/manara/protocol/openid-connect/auth?client_id=bina-web&response_type=code&scope=openid&redirect_uri=$redirect&code_challenge=$challenge&code_challenge_method=S256")
if [ "$code" = 200 ] && grep -q 'kc-form-login\|id="username"' "$TMP/body"; then
	pass "sign-in page"
else
	fail "sign-in page answered $code (redirect URIs of bina-web must allow $BASE/*)"
fi

code=$(fetch /en)
case $code in
200) pass "home page /en" ;;
*) fail "home page /en answered $code" ;;
esac

for path in /auth/admin/ /auth/admin/master/console/ /auth/admin/realms/manara/users \
	/auth/realms/master/ /auth/realms/master/protocol/openid-connect/token \
	/auth/health /auth/metrics /auth/realms/manara/../../admin/ "/auth/realms/manara/%2e%2e/master/"; do
	code=$(fetch "$path")
	case $code in
	404 | 403 | 400) pass "blocked: $path ($code)" ;;
	*) fail "reachable: $path answered $code (must be 404)" ;;
	esac
done

if [ "$FAILED" = 0 ]; then
	echo "smoke.sh: all checks passed for $BASE"
else
	echo "smoke.sh: FAILED for $BASE" >&2
fi
exit "$FAILED"
