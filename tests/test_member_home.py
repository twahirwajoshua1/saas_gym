"""The member's Home tab: this week's figures, the streak nudge and the quick actions."""

import uuid
from datetime import datetime, time, timedelta

import pytest
from django.urls import reverse
from django.utils import timezone

from apps.attendance import services as attendance
from apps.billing import services as billing
from apps.billing.services import PaymentInput
from apps.classes.models import Booking, ClassSession, ClassType
from apps.gyms.models import Branch
from apps.memberapp import services as memberapp
from apps.members import portal as member_portal
from apps.members import services as members
from apps.members.services import MemberDetails
from apps.modules import services as modules
from apps.modules.catalog import ATTENDANCE_ACCESS, PAYMENTS_FINANCE, TRAINING_CLASSES
from apps.training import services as training
from apps.training.models import WorkoutSession

pytestmark = pytest.mark.django_db


def monday():
    today = timezone.localdate()
    return today - timedelta(days=today.weekday())


def make_member(staff, phone, name):
    modules.enable_module(gym=staff.gym, code=PAYMENTS_FINANCE)
    modules.enable_module(gym=staff.gym, code=ATTENDANCE_ACCESS)
    who = members.register_member(
        by=staff.assignment, phone=phone, details=MemberDetails(full_name=name)
    )
    package = members.create_package(
        by=staff.assignment,
        name="Monthly",
        price_rwf=30000,
        duration_count=1,
        duration_unit="month",
    )
    billing.sell_membership(
        by=staff.assignment,
        member=who,
        package=package,
        start_date=timezone.localdate(),
        idempotency_key=uuid.uuid4(),
        payment=PaymentInput(method="mtn_momo", amount_rwf=30000, reference=f"TX{phone}"),
    )
    return who


@pytest.fixture
def alpha(make_gym):
    return make_gym("Alpha Fitness", "0788000001", "Aline Uwase")


@pytest.fixture
def member(alpha):
    return make_member(alpha, "0788111222", "Eric Mugisha")


def workout(member, started, minutes=None):
    return WorkoutSession.objects.create(
        gym=member.gym,
        member=member,
        started_at=started,
        finished_at=started + timedelta(minutes=minutes) if minutes else None,
    )


def attended_class(member, came=True, at="18:00"):
    branch = Branch.objects.for_gym(member.gym).first()
    kind, _ = ClassType.objects.get_or_create(gym=member.gym, name="Spin")
    session = ClassSession.objects.create(
        gym=member.gym,
        class_type=kind,
        branch=branch,
        held_on=monday(),
        starts_at=at,
        minutes=60,
        places=20,
    )
    return Booking.objects.create(
        gym=member.gym, session=session, member=member, came_at=timezone.now() if came else None
    )


def test_counts_this_weeks_workouts_and_minutes_only(member):
    start_of_week = timezone.make_aware(datetime.combine(monday(), time(0, 1)))
    workout(member, start_of_week, minutes=45)
    workout(member, start_of_week)  # still open: counts, adds no minutes
    workout(member, start_of_week - timedelta(days=2), minutes=60)  # last week
    training.log_activity(member=member, kind="other", time_text="30")

    week = memberapp.week_summary(member)

    assert week.workouts == 2
    assert week.minutes == 45 + 30


def test_classes_count_only_when_the_member_came(alpha, member):
    modules.enable_module(gym=alpha.gym, code=TRAINING_CLASSES)
    attended_class(member, came=True)
    attended_class(member, came=False, at="19:30")

    assert memberapp.week_summary(member).classes == 1


def test_classes_are_left_out_when_the_gym_has_no_classes(member):
    assert memberapp.week_summary(member).classes is None


def test_visits_count_days_against_the_gyms_own_goal(alpha, member):
    member_portal.update_settings(by=alpha.assignment, streak_visits_per_week=3)
    attendance.check_in(by=alpha.assignment, member=member)

    week = memberapp.week_summary(member)

    assert (week.visits, week.visits_goal, week.visits_left) == (1, 3, 2)


def test_another_gyms_member_is_not_counted(make_gym, member):
    beta = make_gym("Beta Gym", "0788000009", "Bea Ingabire")
    other = make_member(beta, "0788333444", "Other Person")
    workout(other, timezone.now(), minutes=50)

    assert memberapp.week_summary(member).workouts == 0


def test_home_shows_the_week_the_nudge_and_quick_actions(client, alpha, member):
    token = members.create_card_link(by=alpha.assignment, member=member)

    page = client.get(reverse("memberapp:card", args=[token])).content.decode()

    assert "This week" in page
    assert "Keep the momentum!" in page
    assert reverse("memberapp:train", args=[token]) in page
    # Renewing early is allowed, so an active member still gets the Renew action.
    assert reverse("memberapp:payments", args=[token]) in page
    assert "Renew your membership" not in page  # that button is only for a lapsed member
