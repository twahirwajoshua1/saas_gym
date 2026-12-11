"""
python manage.py create_demo_gym

One small, clearly named gym ("Demo Fit Club") with invented people, so every
screen of the members' app can be looked at with real-looking numbers: places,
packages, ten weeks of visits, lifts, swims, weight, a plan, friends and offers.

    Owner login:  the username printed at the end   (password printed at the end)

Never use real people's names. Money records cannot be deleted, so this gym stays
in the database once made: only create it on a test installation.
"""

import io
import random
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from apps.accounts import services as accounts
from apps.attendance.models import CheckIn, CheckInMethod
from apps.billing import services as billing
from apps.billing.services import PaymentInput
from apps.core import tenant_db
from apps.gyms import services as gyms
from apps.gyms.models import Branch, Gym, StaffAssignment
from apps.members import portal
from apps.members import services as members
from apps.members.models import Member, Reward, RewardKind
from apps.members.services import MemberDetails
from apps.modules import services as modules
from apps.modules.catalog import ATTENDANCE_ACCESS, PAYMENTS_FINANCE, TRAINING_CLASSES
from apps.people import services as people
from apps.places import services as places
from apps.sampledata.generator import DEMO_PASSWORD
from apps.training import services as training
from apps.training.models import SetLog

NAME = "Demo Fit Club"
OWNER_PHONE = "0788990001"


def _illustration() -> bytes:
    """Two cartoon people on a flat background: a stand-in until the gym uploads its own photo."""
    from PIL import Image, ImageDraw

    image = Image.new("RGB", (960, 540), "#33516e")
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 400, 960, 540), fill="#27405a")
    for cx, skin, shirt in ((380, "#8a5a3c", "#d9534f"), (590, "#6b4430", "#f0b95a")):
        draw.ellipse((cx - 62, 130, cx + 62, 254), fill=skin)
        draw.rounded_rectangle((cx - 75, 270, cx + 75, 470), radius=64, fill=shirt)
    draw.line((430, 330, 540, 330), fill="#8a5a3c", width=26)
    out = io.BytesIO()
    image.save(out, "PNG")
    return out.getvalue()


class Command(BaseCommand):
    help = "Create one demo gym with a full set of invented data for the members' app."

    def add_arguments(self, parser):
        parser.add_argument("--allow-production", action="store_true")

    def handle(self, *args, **options):
        if not settings.DEBUG and not options["allow_production"]:
            raise CommandError("DEBUG is off. Add --allow-production on a test server only.")
        if Gym.objects.filter(name=NAME).exists():
            raise CommandError(f"{NAME} already exists.")
        rng = random.Random(7)
        today = timezone.localdate()

        owner_person = people.find_person_by_phone(OWNER_PHONE) or people.create_person(
            full_name="Demo Owner", phone=OWNER_PHONE
        )
        owner_user = accounts.create_user_account(person=owner_person, password=DEMO_PASSWORD)
        gym = gyms.create_gym(name=NAME, owner=owner_person)
        tenant_db.set_current_gym(gym.id)
        owner = StaffAssignment.objects.for_gym(gym).select_related("gym", "person").get()
        branch = Branch.objects.for_gym(gym).get()
        for code in (PAYMENTS_FINANCE, ATTENDANCE_ACCESS, TRAINING_CLASSES):
            modules.enable_module(gym=gym, code=code)

        pool_svc = members.create_service(by=owner, name="Swimming", price_rwf=4000)
        sauna_svc = members.create_service(by=owner, name="Sauna", price_rwf=5000)
        gym_svc = members.create_service(by=owner, name="Gym floor", price_rwf=3000)
        basic = members.create_package(
            by=owner,
            name="Basic monthly",
            price_rwf=30000,
            duration_count=1,
            duration_unit="month",
            services=[gym_svc],
        )
        premium = members.create_package(
            by=owner,
            name="Premium monthly",
            price_rwf=55000,
            duration_count=1,
            duration_unit="month",
            services=[gym_svc, pool_svc, sauna_svc],
        )
        for name, kind, use, kw in (
            ("Gym floor", "floor", "open", {"service": gym_svc}),
            (
                "Swimming pool",
                "pool",
                "slot",
                {"service": pool_svc, "units": 4, "pool_length_m": 25, "slot_minutes": 45},
            ),
            ("Sauna", "sauna", "open", {"service": sauna_svc}),
            ("Boxing area", "boxing", "slot", {"people_per_unit": 8, "slot_minutes": 60}),
            ("Basketball court", "court", "slot", {"units": 1, "people_per_unit": 10}),
        ):
            places.save_place(
                by=owner,
                branch=branch,
                name=name,
                kind=kind,
                use=use,
                opens_at=time(5, 30),
                closes_at=time(21, 0),
                **kw,
            )
        portal.update_settings(
            by=owner, location_check=False, friend_percent=10, referral_percent=10
        )
        portal.save_invite_photo(by=owner, data=_illustration())
        portal.post_announcement(
            by=owner, text="Spinning night on Friday at 19:00. Bring a friend free."
        )
        portal.post_announcement(
            by=owner, text="The pool is closed on Sunday morning for cleaning."
        )

        def join(name, phone, package, started):
            who = members.register_member(
                by=owner, phone=phone, details=MemberDetails(full_name=name)
            )
            billing.sell_membership(
                by=owner,
                member=who,
                package=package,
                start_date=started,
                idempotency_key=__import__("uuid").uuid4(),
                payment=PaymentInput(method="cash", amount_rwf=package.price_rwf, reference=""),
            )
            who.joined_on = started - timedelta(days=60)
            who.save(update_fields=["joined_on"])
            return who

        started = today - timedelta(days=12)
        aline = join("Aline Uwase", "0788990002", premium, started)
        eric = join("Eric Mugisha", "0788990003", basic, started)
        joy = join("Joy Ingabire", "0788990004", basic, started)
        patrick = join("Patrick Habimana", "0788990005", premium, started)
        diane = join("Diane Kamikazi", "0788990006", basic, started)
        for friend in (eric, joy):
            friend.invited_by = aline
            friend.save(update_fields=["invited_by"])

        def visit(who, day, hour, minute=0):
            when = timezone.make_aware(datetime.combine(day, time(hour, minute)))
            CheckIn.objects.get_or_create(
                gym=gym,
                member=who,
                checked_in_on=day,
                defaults={"branch": branch, "checked_in_at": when, "method": CheckInMethod.QR},
            )

        for back in range(70, -1, -1):
            day = today - timedelta(days=back)
            if day.weekday() in (0, 2, 4) or (day.weekday() == 5 and rng.random() < 0.5):
                visit(aline, day, rng.choice((6, 6, 7)), rng.randrange(0, 50))
            if day.weekday() in (1, 3) or rng.random() < 0.15:
                visit(eric, day, rng.choice((17, 18, 18, 19)), rng.randrange(0, 50))
            if back < 30 and day.weekday() in (0, 4):
                visit(joy, day, 6, 30)
            if rng.random() < 0.5:
                visit(patrick, day, rng.choice((12, 13, 17, 18)), rng.randrange(0, 50))
            if rng.random() < 0.4:
                visit(diane, day, rng.choice((5, 6, 7, 18, 19)), rng.randrange(0, 50))

        for weeks_ago, kg in zip(
            range(10, -1, -1),
            (76.0, 75.6, 75.9, 75.1, 74.8, 74.9, 74.2, 73.8, 73.5, 72.9, 72.4),
            strict=True,
        ):
            training.log_weight(member=aline, kg=kg, on=today - timedelta(weeks=weeks_ago))
        training.set_goal(member=aline, target_kg="68")

        def session(who, day, lifts):
            workout = training.open_session(who, title="Push day")
            workout.started_at = timezone.make_aware(datetime.combine(day, time(6, 30)))
            workout.save(update_fields=["started_at"])
            for exercise, sets in lifts.items():
                for number, (kg, reps) in enumerate(sets, start=1):
                    row = training.log_set(
                        member=who,
                        workout=workout,
                        exercise=exercise,
                        kg=kg,
                        reps=reps,
                        set_no=number,
                    ).row
                    SetLog.objects.filter(pk=row.pk).update(done_at=workout.started_at)
            training.finish_session(member=who, workout=workout)

        bench = [40, 42.5, 45, 45, 47.5, 50, 50, 52.5]
        for index, kg in enumerate(bench):
            day = today - timedelta(weeks=len(bench) - index)
            session(
                aline,
                day,
                {
                    "Bench press": [(kg, 12), (kg, 10), (kg, 8)],
                    "Shoulder press": [(Decimal(kg) / 2, 10)] * 3,
                    "Squat": [(kg + 20, 8)] * 3,
                },
            )
        training.save_plan(
            member=aline,
            name="Push day",
            exercises=[
                {"name": "Bench press", "sets": 3, "reps": 10, "kg": "52.5"},
                {"name": "Shoulder press", "sets": 3, "reps": 10, "kg": "26"},
                {"name": "Dips", "sets": 3, "reps": 12},
            ],
        )
        training.save_plan(
            member=aline,
            name="Leg day",
            by=owner,
            exercises=[
                {"name": "Squat", "sets": 4, "reps": 8, "kg": "70"},
                {"name": "Leg press", "sets": 3, "reps": 12, "kg": "120"},
            ],
        )
        for index, minutes in enumerate((27, 26, 25, 25, 24, 24)):
            training.log_activity(
                member=aline,
                kind="swim",
                laps=40,
                lap_length_m=25,
                time_text=f"{minutes}:{rng.randrange(0, 60):02d}",
                done_on=today - timedelta(days=40 - index * 7),
            )
        training.log_activity(
            member=aline,
            kind="run",
            distance_m="5",
            time_text="31:20",
            done_on=today - timedelta(days=9),
        )
        training.log_activity(
            member=aline,
            kind="other",
            time_text="75",
            note="Football with friends",
            done_on=today - timedelta(days=4),
        )

        Reward.objects.create(
            gym=gym, member=aline, kind=RewardKind.STREAK, percent=10, streak_weeks=4
        )
        for who in (aline, eric, joy, patrick, diane):
            members.create_card_link(by=owner, member=who)
        card = Member.objects.for_gym(gym).get(pk=aline.pk).card_token
        self.stdout.write(self.style.SUCCESS(f"{NAME} created."))
        self.stdout.write(f"  Owner sign-in: {owner_user.username} / {DEMO_PASSWORD}")
        self.stdout.write(f"  Aline's member page: /card/{card}/")
        _ = (date,)
