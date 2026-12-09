"""
Shows the usernames of the platform administrators, for someone who forgot theirs.

    python manage.py list_platform_admins

Run on the server only: it needs access to the database, which is the check.
"""

from django.core.management.base import BaseCommand

from apps.accounts.models import User


class Command(BaseCommand):
    help = "List the platform administrators and their usernames."

    def handle(self, *args, **options):
        admins = User.objects.filter(is_staff=True).select_related("person").order_by("id")
        if not admins:
            self.stdout.write("There are no platform administrators.")
        for user in admins:
            self.stdout.write(f"{user.username:<24} {user.person.full_name}")
