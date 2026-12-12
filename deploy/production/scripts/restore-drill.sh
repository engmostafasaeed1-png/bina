#!/bin/sh
# Manara production: timed restore drill. Restores a backup of the database into an EMPTY
# scratch database, checks it is complete, and writes down how long it took.
#
#   SOURCE_URL=postgresql://... TARGET_URL=postgresql://.../restore_drill restore-drill.sh
#   DUMP_FILE=backup.dump TARGET_URL=postgresql://.../restore_drill restore-drill.sh
#
# With SOURCE_URL it takes a fresh pg_dump of that database first (read only); with DUMP_FILE
# it restores an existing pg_dump custom-format file (e.g. one copied from the managed
# database's backups) and, if SOURCE_URL is also set, compares against it. TARGET_URL must be
# an empty database created for the drill (never the live one): the script refuses a target
# that already has tables. Drop the scratch database afterwards.
#
# Checks: pg_restore ends without errors; every source table exists in the target; the
# migration version (alembic_version) matches; no table is empty in the target while the
# source has rows. Row counts that differ are listed as WARN (the source keeps changing after
# the dump). The report (DRILL_REPORT, default ./restore-drill-<date>.txt) records the
# restore time and, for DUMP_FILE, the dump's age: the recovery time and the data-loss window
# the plan asks to write down. Needs pg_dump, pg_restore and psql 16. Exit 0 pass, 1 fail.
set -eu

TARGET=${TARGET_URL:?set TARGET_URL to an empty scratch database}
SOURCE=${SOURCE_URL:-}
DUMP=${DUMP_FILE:-}
[ -n "$SOURCE" ] || [ -n "$DUMP" ] || {
	sed -n '2,19p' "$0" >&2
	exit 2
}
[ "$SOURCE" != "$TARGET" ] || {
	echo "restore-drill.sh: TARGET_URL is the source database; use a scratch database" >&2
	exit 2
}
for tool in pg_dump pg_restore psql; do
	command -v "$tool" >/dev/null 2>&1 || {
		echo "restore-drill.sh: $tool is not installed" >&2
		exit 2
	}
done

REPORT=${DRILL_REPORT:-./restore-drill-$(date -u +%Y%m%d-%H%M%S).txt}
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT INT TERM
FAILED=0
out() { printf '%s\n' "$*" | tee -a "$REPORT"; }
fail() {
	out "FAIL  $*"
	FAILED=1
}
q() { psql "$1" -Atq -v ON_ERROR_STOP=1 -c "$2"; }
tables() { q "$1" "select table_name from information_schema.tables where table_schema = 'public' and table_type = 'BASE TABLE' order by 1"; }

: >"$REPORT"
out "Restore drill $(date -u +%Y-%m-%dT%H:%M:%SZ)"

existing=$(tables "$TARGET" | wc -l)
[ "$existing" -eq 0 ] || {
	echo "restore-drill.sh: the target already has $existing tables; give an empty scratch database" >&2
	exit 2
}

if [ -z "$DUMP" ]; then
	DUMP=$TMP/drill.dump
	started=$(date +%s)
	pg_dump --format=custom --no-owner --no-acl --file="$DUMP" "$SOURCE"
	out "ok    dump taken in $(($(date +%s) - started)) s ($(wc -c <"$DUMP") bytes)"
else
	[ -r "$DUMP" ] || {
		echo "restore-drill.sh: cannot read DUMP_FILE $DUMP" >&2
		exit 2
	}
	age_h=$((($(date +%s) - $(date -r "$DUMP" +%s)) / 3600))
	out "info  restoring $DUMP, written $age_h h ago (data-loss window if restored now)"
fi

started=$(date +%s)
if pg_restore --no-owner --no-acl --exit-on-error --dbname="$TARGET" "$DUMP" 2>"$TMP/restore.err"; then
	out "ok    restored in $(($(date +%s) - started)) s (recovery time of the database step)"
else
	fail "pg_restore stopped: $(head -c 400 "$TMP/restore.err")"
fi

restored=$(tables "$TARGET")
out "info  $(printf '%s\n' "$restored" | grep -c . || true) tables restored"

if [ -n "$SOURCE" ]; then
	tables "$SOURCE" >"$TMP/source.tables"
	printf '%s\n' "$restored" >"$TMP/target.tables"
	missing=$(comm -23 "$TMP/source.tables" "$TMP/target.tables" | tr '\n' ' ')
	[ -z "$missing" ] || fail "tables missing in the restore: $missing"

	if grep -qx alembic_version "$TMP/source.tables"; then
		src_v=$(q "$SOURCE" "select string_agg(version_num, ',') from alembic_version")
		dst_v=$(q "$TARGET" "select string_agg(version_num, ',') from alembic_version" 2>/dev/null || echo none)
		if [ "$src_v" = "$dst_v" ]; then out "ok    migration version $dst_v"; else fail "migration version $dst_v, source $src_v"; fi
	fi

	differ=0
	while read -r t; do
		grep -qx "$t" "$TMP/target.tables" || continue
		s=$(q "$SOURCE" "select count(*) from \"$t\"")
		d=$(q "$TARGET" "select count(*) from \"$t\"")
		if [ "$d" -eq 0 ] && [ "$s" -gt 0 ]; then
			fail "$t is empty in the restore; the source has $s rows"
		elif [ "$s" != "$d" ]; then
			out "WARN  $t: $d rows restored, $s in the source now"
			differ=$((differ + 1))
		fi
	done <"$TMP/source.tables"
	out "info  row counts differ in $differ tables (expected only where the source changed since the dump)"
fi

if [ "$FAILED" -eq 0 ]; then out "PASS  restore drill"; else out "FAIL  restore drill"; fi
echo "report: $REPORT" >&2
exit "$FAILED"
