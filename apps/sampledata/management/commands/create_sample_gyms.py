"""
Creates the five sample gyms (Uptownn, Fitfactory, Bodymaxi, Lapalise, Wakaa),
their staff, massage therapists, places, packages and members, five company
customers, and weeks of history: sales, payments, renewals, freezes, check-ins,
classes, massages, and members using the app (weights, lifts, swims, bookings).

At the end it prints the logins, a few members' app links, how many members are
active in each gym, and what happened in the awkward cases it tried.

    python manage.py create_sample_gyms
    python manage.py create_sample_gyms --days 30 --scale 0.5     (smaller and faster)

For demonstrations and testing only. Run it on an empty development database.
Every staff login uses the password printed at the end.
"""

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from apps.accounts.models import User
from apps.gyms.models import Gym
from apps.people.phones import normalize_phone
from apps.sampledata import rwanda
from apps.sampledata.generator import DEMO_PASSWORD, Generator


class Command(BaseCommand):
    help = "Create five sample Rwandan gyms with weeks of realistic history."

    def add_arguments(self, parser):
        parser.add_argument("--days", type=int, default=75, help="Days of history (default 75).")
        parser.add_argument(
            "--scale", type=float, default=1.0, help="Fraction of the usual member numbers."
        )
        parser.add_argument("--seed", type=int, default=2026, help="Same seed, same data.")
        parser.add_argument(
            "--allow-production",
            action="store_true",
            help="Allow running when DEBUG is off. Never use on a real gym's database.",
        )

    def handle(self, *args, **options):
        if not settings.DEBUG and not options["allow_production"]:
            raise CommandError(
                "DEBUG is off, so this looks like a real installation. Sample data was not created."
            )
        names = [g["name"] for g in rwanda.GYMS]
        if Gym.objects.filter(name__in=names).exists():
            raise CommandError(
                "Sample gyms already exist in this database. Money records cannot be deleted, "
                "so start from an empty database to create them again."
            )
        if not 1 <= options["days"] <= 365:
            raise CommandError("--days must be between 1 and 365.")

        generator = Generator(
            seed=options["seed"],
            days=options["days"],
            scale=options["scale"],
            log=lambda line: self.stdout.write(line),
        )
        counts = generator.run()

        self.stdout.write(self.style.SUCCESS("\nSample data created:"))
        for key, value in counts.items():
            self.stdout.write(f"  {key.replace('_', ' ')}: {value:,}")
        self.stdout.write(f"\nEvery login below uses the password: {DEMO_PASSWORD}\n")
        self.stdout.write("Sign in with the username in the last column.\n")
        usernames = dict(User.objects.values_list("phone", "username"))
        for gym, role, name, number in generator.logins:
            username = usernames.get(normalize_phone(number), "")
            self.stdout.write(f"  {gym:<12} {role:<36} {name:<26} {username}")

        self.stdout.write("\nActive members today:")
        for spec in rwanda.GYMS:
            got = generator.active.get(spec["name"])
            self.stdout.write(f"  {spec['name']:<12} {got}")

        self.stdout.write("\nMembers' app, open on a phone (add the server address in front):")
        for gym_name, cards in generator.cards.items():
            for name, token, _order in cards[:3]:
                self.stdout.write(f"  {gym_name:<12} {name:<26} /card/{token}/")

        self.stdout.write("\nAwkward cases tried:")
        for case, expected, happened in generator.findings:
            self.stdout.write(f"  - {case}\n      should: {expected}\n      did:    {happened}")
