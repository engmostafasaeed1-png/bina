#!/bin/bash
# Production policies for Keycloak, applied with kcadm INSIDE the keycloak container. Run it
# through scripts/keycloak-harden.sh on an app VM (never by hand in the image). Safe to repeat.
#
#   harden-realm.sh [--otp-for-admins]
#
# Both realms (manara and master):
#   - password policy: 12+ characters, not the username or email, not one of the last 5
#   - brute-force detection: lock for 1 min after 5 failures, growing to 15 min; quick-login
#     check; never a permanent lock (an attacker could lock out every admin)
#   - sign-in and admin events stored for 90 days
# manara only: TOTP settings and, with --otp-for-admins, the "configure OTP" action for every
# user holding the realm role admin or platform_owner who has no OTP yet (they set it up at their
# next sign-in; the default browser flow then asks for the code every time).
#
# The admin credentials come from the container's environment: KC_ADMIN_USER and
# KC_CLI_PASSWORD when given (scripts/keycloak-harden.sh passes them), else the bootstrap admin.
set -euo pipefail

KC=/opt/keycloak/bin/kcadm.sh
CFG=/tmp/kcadm-harden.config
trap 'rm -f "$CFG"' EXIT

otp_for_admins=0
[ "${1:-}" = --otp-for-admins ] && otp_for_admins=1

export KC_CLI_PASSWORD="${KC_CLI_PASSWORD:-${KC_BOOTSTRAP_ADMIN_PASSWORD:-}}"
admin_user="${KC_ADMIN_USER:-${KC_BOOTSTRAP_ADMIN_USERNAME:-}}"
if [ -z "$admin_user" ] || [ -z "$KC_CLI_PASSWORD" ]; then echo "no admin credentials" >&2; exit 1; fi

# kcadm reads the password from KC_CLI_PASSWORD: it is never in a process's arguments.
"$KC" config credentials --config "$CFG" --server http://127.0.0.1:8080/auth --realm master --user "$admin_user"

policy='length(12) and maxLength(128) and notUsername and notEmail and passwordHistory(5)'
for realm in manara master; do
	"$KC" update "realms/$realm" --config "$CFG" \
		-s "passwordPolicy=$policy" \
		-s bruteForceProtected=true \
		-s permanentLockout=false \
		-s failureFactor=5 \
		-s waitIncrementSeconds=60 \
		-s maxFailureWaitSeconds=900 \
		-s maxDeltaTimeSeconds=43200 \
		-s quickLoginCheckMilliSeconds=1000 \
		-s minimumQuickLoginWaitSeconds=60 \
		-s sslRequired=external \
		-s eventsEnabled=true \
		-s eventsExpiration=7776000 \
		-s adminEventsEnabled=true \
		-s adminEventsDetailsEnabled=false
	echo "realm $realm: password policy, brute-force detection and events set"
done

"$KC" update realms/manara --config "$CFG" \
	-s otpPolicyType=totp \
	-s otpPolicyAlgorithm=HmacSHA1 \
	-s otpPolicyDigits=6 \
	-s otpPolicyPeriod=30 \
	-s otpPolicyLookAheadWindow=1
echo "realm manara: TOTP policy set (6 digits, 30 s; works with common authenticator apps)"

if [ "$otp_for_admins" = 1 ]; then
	declare -A seen=()
	for role in admin platform_owner; do
		while IFS=, read -r id username; do
			[ -n "$id" ] || continue
			[ -z "${seen[$id]:-}" ] || continue
			seen[$id]=1
			if "$KC" get "users/$id/credentials" -r manara --config "$CFG" | grep -q '"type" *: *"otp"'; then
				echo "OTP already set: $username"
				continue
			fi
			"$KC" update "users/$id" -r manara --config "$CFG" -s 'requiredActions=["CONFIGURE_TOTP"]'
			echo "OTP required at next sign-in: $username"
		done < <("$KC" get "roles/$role/users" -r manara --config "$CFG" --fields id,username --format csv --noquotes 2>/dev/null || true)
	done
fi
