#!/usr/bin/env bash
# Proves the newest backup can be restored (decision 0074). Run weekly (cron).
#
#   scripts/restore-test.sh backups postgres://gymos:...@localhost:5432/gymos_restore_test
#
# The spare database is made once and owned by the same user; its contents are
# replaced each run. The result is written where the platform's nightly page shows it.
set -euo pipefail
dir="${1:?Give the backups folder}"
spare="${2:?Give the address of the spare database}"
here="$(cd "$(dirname "$0")/.." && pwd)"
py="$here/.venv/bin/python"

newest=$(ls -t "$dir"/gymos-*.dump 2>/dev/null | head -1 || true)
if [[ -z "$newest" ]]; then
  "$py" "$here/manage.py" record_restore_test --failed "No backup in $dir."
  exit 1
fi
sql="SELECT (SELECT count(*) FROM pg_tables WHERE schemaname='public') || ' tables, ' || (SELECT count(*) FROM members_member) || ' members, ' || (SELECT count(*) FROM billing_payment) || ' payments'"
if pg_restore --clean --if-exists --no-owner --dbname="$spare" "$newest" && counted=$(psql "$spare" -At -c "$sql"); then
  tables=${counted%% *}
  if (( tables >= 50 )); then
    "$py" "$here/manage.py" record_restore_test --ok "Restored $(basename "$newest"): $counted."
    exit 0
  fi
  "$py" "$here/manage.py" record_restore_test --failed "Only $tables tables came back from $(basename "$newest")."
  exit 1
fi
"$py" "$here/manage.py" record_restore_test --failed "pg_restore could not restore $(basename "$newest")."
exit 1
