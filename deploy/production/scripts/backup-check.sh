#!/bin/sh
# Manara production: check the RDS backup policy and that a recent automated backup exists.
# OPTIONAL: it needs Huawei Cloud's KooCLI (`hcloud`, configured with a read-only IAM user) and
# jq. Without them it says so and exits 2; check the same in the console (RDS > the instance >
# Backups & Restorations). Run it daily from cron on the bastion and alert on a non-zero exit.
#
#   RDS_INSTANCE_ID=<id> HCLOUD_REGION=<region-id> backup-check.sh
#
# Settings: MIN_KEEP_DAYS (default 7; the plan asks 7-14), MAX_BACKUP_AGE_HOURS (default 26).
# The field names follow the RDS API (ShowBackupPolicy, ListBackups); confirm them on the
# first run, as KooCLI output can differ between versions.
set -eu

REGION=${HCLOUD_REGION:?set HCLOUD_REGION (e.g. the Riyadh region id)}
INSTANCE=${RDS_INSTANCE_ID:?set RDS_INSTANCE_ID}
MIN_KEEP_DAYS=${MIN_KEEP_DAYS:-7}
MAX_AGE_HOURS=${MAX_BACKUP_AGE_HOURS:-26}

for tool in hcloud jq; do
	command -v "$tool" >/dev/null 2>&1 || {
		echo "backup-check.sh: $tool is not installed; check the backup policy in the console instead" >&2
		exit 2
	}
done

FAILED=0
policy=$(hcloud RDS ShowBackupPolicy --cli-region="$REGION" --instance_id="$INSTANCE")
keep_days=$(printf '%s' "$policy" | jq -r '.backup_policy.keep_days // empty')
if [ -z "$keep_days" ]; then
	echo "FAIL  no backup policy in the answer: $policy"
	FAILED=1
elif [ "$keep_days" -lt "$MIN_KEEP_DAYS" ]; then
	echo "FAIL  automated backups kept $keep_days days; at least $MIN_KEEP_DAYS wanted"
	FAILED=1
else
	echo "ok    automated backups kept $keep_days days (window $(printf '%s' "$policy" | jq -r '.backup_policy.start_time // "?"'))"
fi

backups=$(hcloud RDS ListBackups --cli-region="$REGION" --instance_id="$INSTANCE" --backup_type=auto)
latest=$(printf '%s' "$backups" | jq -r '[.backups[]? | select(.status == "COMPLETED") | .end_time] | sort | last // empty')
if [ -z "$latest" ]; then
	echo "FAIL  no completed automated backup listed"
	FAILED=1
else
	# end_time looks like 2026-11-30T21:14:07+0000; GNU date reads it once the offset has a colon.
	stamp=$(printf '%s' "$latest" | sed 's/\([+-][0-9][0-9]\)\([0-9][0-9]\)$/\1:\2/')
	if ended=$(date -d "$stamp" +%s 2>/dev/null); then
		age_h=$((($(date +%s) - ended) / 3600))
		if [ "$age_h" -gt "$MAX_AGE_HOURS" ]; then
			echo "FAIL  newest automated backup ended $age_h h ago ($latest)"
			FAILED=1
		else
			echo "ok    newest automated backup ended $age_h h ago ($latest)"
		fi
	else
		echo "WARN  could not read the backup time '$latest'; check it by hand"
	fi
fi

exit "$FAILED"
