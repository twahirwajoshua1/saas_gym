"""
Write down the result of a backup script (decision 0076). A failure is emailed.

    python manage.py record_backup --step backup --ok "Backup written: gymos-....dump (1.4 MB)"
    python manage.py record_backup --step copy --failed "The second place is not reachable"

Called by scripts/windows/backup.ps1 and copy-backup.ps1 (and scripts/backup.sh).
"""

from django.core.management.base import BaseCommand

from apps.platformadmin import backups


class Command(BaseCommand):
    help = "Record the result of a nightly backup or of the copy to the second place."

    def add_arguments(self, parser):
        parser.add_argument("--step", choices=sorted(backups.STEPS), required=True)
        group = parser.add_mutually_exclusive_group(required=True)
        group.add_argument("--ok", action="store_true")
        group.add_argument("--failed", action="store_true")
        parser.add_argument("summary", nargs="?", default="")

    def handle(self, *args, step, ok, failed, summary, **options):
        backups.record(step, ok=ok, summary=summary)
        self.stdout.write("Recorded.")
