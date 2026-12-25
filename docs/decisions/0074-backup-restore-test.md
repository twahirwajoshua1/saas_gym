# 0074: The weekly backup restore test

Date: 2026-12-25
Status: Built and tried on the build machine (a real backup restored: 153 tables, all
members and payments back, in 3 seconds). Joshua: "backup, restore, test, do it".

- `scripts/windows/restore-test.ps1` (Linux: `scripts/restore-test.sh`): takes the newest
  backup, restores it into a spare database (never the live one), counts tables, members
  and payments, compares with the live database, and records the result.
- One-time setup on the server: make the spare database `gymos_restore_test` as the
  postgres superuser (command at the top of the script), then schedule the script weekly
  in Task Scheduler after the nightly backup.
- Platform → Nightly job lists the tests. Every platform page warns if no test has run,
  the last one failed, or the last good one is over 8 days old.
- A test fails if fewer than 50 tables come back, so an empty or cut-off backup is caught.
