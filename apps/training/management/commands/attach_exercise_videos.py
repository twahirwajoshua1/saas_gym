"""
Attach a folder of licensed exercise clips to the library (decision 0066).

    python manage.py attach_exercise_videos D:\\videos\\movekit

Each .mp4 is matched to the exercise with the same name, ignoring capitals,
spaces, dashes and underscores. Files with no matching exercise are listed.
"""

from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from apps.accounts.models import User
from apps.training import services


class Command(BaseCommand):
    help = "Attach .mp4 clips in a folder to the exercises with the same names."

    def add_arguments(self, parser):
        parser.add_argument("folder")

    def handle(self, folder, **options):
        path = Path(folder)
        if not path.is_dir():
            raise CommandError(f"{folder} is not a folder.")
        admin = User.objects.filter(is_staff=True, is_active=True).order_by("pk").first()
        if admin is None:
            raise CommandError("Create a platform account first.")
        attached, unmatched = services.attach_videos_from(user=admin, folder=path)
        self.stdout.write(f"Attached {len(attached)} video(s).")
        for name in unmatched:
            self.stdout.write(f"  No exercise for: {name}")
