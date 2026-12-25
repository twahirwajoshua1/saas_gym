"""
Lock and unlock backup copies with the backup passphrase (decision 0076).

    python manage.py backup_file new-passphrase        a new passphrase to put in .env
    python manage.py backup_file lock   SOURCE TARGET   used by copy-backup.ps1
    python manage.py backup_file unlock SOURCE TARGET   used by restore.ps1 for a .enc file
    python manage.py backup_file check  SOURCE          opens a locked copy, writes nothing

The passphrase is BACKUP_PASSPHRASE in .env. On a new server after a disaster, put the
written-down passphrase in its .env first.
"""

from django.core.management.base import BaseCommand, CommandError

from apps.platformadmin import backups


class Command(BaseCommand):
    help = "Lock, unlock or check a backup copy, or make a new backup passphrase."

    def add_arguments(self, parser):
        parser.add_argument("action", choices=["new-passphrase", "lock", "unlock", "check"])
        parser.add_argument("source", nargs="?")
        parser.add_argument("target", nargs="?")

    def handle(self, *args, action, source, target, **options):
        if action == "new-passphrase":
            self.stdout.write(backups.new_passphrase())
            return
        if not source or (action != "check" and not target):
            raise CommandError("Give the file(s): see the top of this command.")
        try:
            if action == "lock":
                done = backups.lock_file(source, target)
                self.stdout.write(f"Locked and checked: {target} (sha256 {done})")
            elif action == "unlock":
                done = backups.unlock_file(source, target)
                self.stdout.write(f"Unlocked: {target} (sha256 {done})")
            else:
                self.stdout.write(f"Opens correctly (sha256 {backups.check_file(source)})")
        except (backups.BackupLockError, OSError) as problem:
            raise CommandError(str(problem)) from None
