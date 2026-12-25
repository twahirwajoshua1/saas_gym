"""
Write down the result of a backup restore test (decision 0074).

    python manage.py record_restore_test --ok "Restored gymos-2026-12-25.dump: 212 tables"
    python manage.py record_restore_test --failed "pg_restore stopped: ..."

Called by scripts/windows/restore-test.ps1; the platform's nightly page shows it.
"""

from django.core.management.base import BaseCommand, CommandError

from apps.platformadmin import jobs


class Command(BaseCommand):
    help = "Record the result of a backup restore test."

    def add_arguments(self, parser):
        group = parser.add_mutually_exclusive_group(required=True)
        group.add_argument("--ok", action="store_true")
        group.add_argument("--failed", action="store_true")
        parser.add_argument("summary", nargs="?", default="")

    def handle(self, *args, ok, failed, summary, **options):
        if not (ok or failed):
            raise CommandError("Say --ok or --failed.")
        jobs.record_restore_test(ok=ok, summary=summary)
        self.stdout.write("Recorded.")
