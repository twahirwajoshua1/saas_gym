"""
List the monthly company bills that are ready for a person to check.

Bills are no longer issued automatically (question 35, decided 2026-12-24): an
owner or manager opens Companies > Bills, checks every line and taps Issue.
This command, still run every evening, only says which bills are waiting, for
the log. It never issues anything.

    python manage.py issue_corporate_bills
"""

from django.core.management.base import BaseCommand

from apps.corporate import services
from apps.gyms.models import Gym


class Command(BaseCommand):
    help = "List the company bills ready for a person to check (issues nothing)."

    def handle(self, *args, **options):
        waiting = 0
        for gym in Gym.objects.filter(is_active=True):
            for contract, month in services.bills_ready(gym):
                waiting += 1
                self.stdout.write(f"{gym.name} -> {contract.company.name}  {month:%B %Y}")
        self.stdout.write(
            self.style.SUCCESS(f"{waiting} bill(s) ready for the gym to check and issue.")
        )
