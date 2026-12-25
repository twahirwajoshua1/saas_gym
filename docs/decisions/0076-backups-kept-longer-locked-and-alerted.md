# 0076: Backups kept longer, locked copies, and an email when one fails

Date: 2026-12-25
Status: Built and tried on the build machine (backup.ps1 and copy-backup.ps1 run under
PowerShell 7; a locked monthly copy restored with restore.ps1: 5 gyms, 189 members,
217 payments back). Joshua: "Build that surely."

- **Nightly stays.** Weekly or monthly would lose up to a week or a month of payments.
- **Kept longer:** the last 14 nightly backups, plus one a week for 8 weeks
  (`backups\weekly`, named by the Monday) and one a month for 12 months (`backups\monthly`),
  so a mistake noticed weeks later can still be undone.
- **Locked copies:** `copy-backup.ps1` locks every copy that leaves the server with
  AES-256-GCM and `BACKUP_PASSPHRASE` from `.env` (`python manage.py backup_file
  new-passphrase` makes one). Each locked copy is opened again and compared before it
  counts. No unlocked copy leaves the server. `restore.ps1` / `restore.sh` unlock a `.enc`
  file first.
- **The passphrase is written down and kept away from the server.** Without it the copies
  cannot be opened by anybody, us included.
- **Email:** a failed backup, copy or restore test emails the alert addresses (Platform >
  Alert emails, the same list as community reports), when a mailbox is set up in `.env`.
  The nightly job also emails when a backup was missed for 26 hours. Every platform page
  warns too.
- Not covered: if the whole server is off, nothing on it can send an email (question 36).
  Where the second place is: question 9.
