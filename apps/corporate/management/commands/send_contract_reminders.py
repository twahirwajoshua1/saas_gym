"""
Email company officers when a contract has 30, 14 or 7 days left.

Run it once a day. Each reminder goes once per contract; running it twice
does no harm. Without a mailbox in .env nothing is sent.

    python manage.py send_contract_reminders
"""

from django.core.management.base import BaseCommand

from apps.corporate import services


class Command(BaseCommand):
    help = "Email company officers about contracts ending in 30, 14 or 7 days."

    def handle(self, *args, **options):
        sent = services.send_contract_reminders()
        self.stdout.write(self.style.SUCCESS(f"{sent} reminder(s) sent."))
