"""Premium's deep figures (decision 0070)."""

from datetime import timedelta

import pytest
from django.urls import reverse
from django.utils import timezone

from apps.dashboard import deep
from apps.gyms import plans as gym_plans

pytestmark = pytest.mark.django_db


def _plan(owner, members):
    gym_plans.start(
        gym=owner.gym,
        members=members,
        actor=owner.person,
        today=timezone.localdate() - timedelta(days=40),
    )
    gym_plans.record_payment(
        gym=owner.gym, months=1, method="momo", reference="x", actor=owner.person
    )


def test_premium_sees_the_deep_figures(make_gym, sign_in):
    owner = make_gym("Alpha Fitness", "0788000001", "Aline Uwase")
    _plan(owner, 500)
    page = sign_in(owner).get(reverse("dashboard:deep")).content.decode()
    assert "When the gym is busy" in page and "How full each class is" in page


def test_standard_is_shown_what_premium_adds(make_gym, sign_in):
    owner = make_gym("Alpha Fitness", "0788000001", "Aline Uwase")
    _plan(owner, 150)
    response = sign_in(owner).get(reverse("dashboard:deep"))
    assert response.status_code == 403
    assert "This comes with the Premium plan" in response.content.decode()


def test_months_before_the_first_record_are_left_out():
    rows = [{"amount": 0}, {"amount": 0}, {"amount": 5}, {"amount": 0}]
    assert deep._from_first_record(rows) == [{"amount": 5}, {"amount": 0}]


def test_a_class_counts_its_places_once_whatever_the_bookings(make_gym):
    from apps.classes.models import Booking, ClassSession, ClassType
    from apps.gyms.models import Branch
    from apps.members import services as members
    from apps.members.services import MemberDetails
    from apps.modules import services as module_services
    from apps.modules.catalog import ATTENDANCE_ACCESS, PAYMENTS_FINANCE, TRAINING_CLASSES

    owner = make_gym("Alpha Fitness", "0788000001", "Aline Uwase")
    for code in (PAYMENTS_FINANCE, ATTENDANCE_ACCESS, TRAINING_CLASSES):
        module_services.enable_module(gym=owner.gym, code=code)
    kind = ClassType.objects.create(gym=owner.gym, name="Yoga")
    session = ClassSession.objects.create(
        gym=owner.gym,
        class_type=kind,
        branch=Branch.objects.for_gym(owner.gym).first(),
        held_on=timezone.localdate() - timedelta(days=2),
        starts_at="07:00",
        minutes=60,
        places=10,
    )
    for n in range(4):
        member = members.register_member(
            by=owner.assignment, phone=f"078811100{n}", details=MemberDetails(full_name=f"M {n}")
        )
        Booking.objects.create(gym=owner.gym, session=session, member=member)
    by_class, _ = deep.class_fill(owner.gym, timezone.localdate())
    assert by_class[0]["label"] == "Yoga" and by_class[0]["amount"] == 40
