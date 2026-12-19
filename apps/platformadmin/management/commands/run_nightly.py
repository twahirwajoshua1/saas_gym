"""
The nightly housekeeping. Start it once a night from the server's scheduler:

    python manage.py run_nightly

Safe to run twice. It exits with an error if any step failed.
"""

from django.core.management.base import BaseCommand, CommandError

from apps.platformadmin import jobs


class Command(BaseCommand):
    help = "Run the nightly housekeeping steps and record the run."

    def handle(self, *args, **options):
        run = jobs.run_nightly()
        self.stdout.write(run.summary)
        if not run.ok:
            raise CommandError("At least one nightly step failed. See the platform pages.")
        self.stdout.write(self.style.SUCCESS("Nightly run finished."))
