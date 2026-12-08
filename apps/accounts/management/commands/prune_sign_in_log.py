"""
Removes sign-in log entries older than 12 months. Run it once a month.

    python manage.py prune_sign_in_log

The database itself refuses to delete anything younger than 12 months.
"""

from datetime import timedelta

from django.core.management.base import BaseCommand
from django.utils import timezone

from apps.accounts.models import SignInEvent


class Command(BaseCommand):
    help = "Delete sign-in log entries older than 12 months."

    def handle(self, *args, **options):
        cutoff = timezone.now() - timedelta(days=366)
        deleted, _ = SignInEvent.objects.filter(created_at__lt=cutoff).delete()
        self.stdout.write(f"Removed {deleted} old sign-in log entries.")
