from django.core.management.base import BaseCommand

from apps.community import challenges


class Command(BaseCommand):
    help = (
        "Remove the names from post-view records older than 12 months. The counts stay. "
        "Not scheduled: run it by hand (open question 30)."
    )

    def handle(self, *args, **options):
        count = challenges.forget_old_views()
        self.stdout.write(f"Forgot who opened {count} old views.")
