"""
Take the authenticator app off a platform account, for example after a lost
phone. Run on the server itself, so only someone with server access can do it.
The person then signs in with the password and sets up a new phone.

    python manage.py remove_sign_in_code <username>
"""

from django.core.management.base import BaseCommand, CommandError

from apps.accounts import two_step
from apps.accounts.models import User


class Command(BaseCommand):
    help = "Remove the authenticator app from one account (a lost phone)."

    def add_arguments(self, parser):
        parser.add_argument("username")

    def handle(self, *args, username, **options):
        user = User.objects.filter(username=username.strip().lower()).first()
        if user is None:
            raise CommandError("No account has that username.")
        if two_step.remove(user, note="removed on the server"):
            self.stdout.write(
                self.style.SUCCESS(f"Removed. {username} signs in with the password only.")
            )
        else:
            self.stdout.write("That account has no authenticator app.")
