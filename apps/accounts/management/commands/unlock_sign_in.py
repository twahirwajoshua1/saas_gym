"""
Removes a sign-in lock before its 15 minutes are up.

    python manage.py unlock_sign_in --username aline.uwase
"""

from django.core.management.base import BaseCommand

from apps.accounts import services


class Command(BaseCommand):
    help = "Remove the sign-in lock on a username or email."

    def add_arguments(self, parser):
        parser.add_argument("--username", required=True, help="The username or email.")

    def handle(self, *args, **options):
        unlocked = services.unlock_sign_in(identifier=options["username"])

        if unlocked:
            self.stdout.write(self.style.SUCCESS("Unlocked. Wrong attempts were also forgotten."))
        else:
            self.stdout.write("That name was not locked and had no wrong attempts.")
