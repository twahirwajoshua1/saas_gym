"""
Being a member is what paying buys (decision 0043). Somebody who joined and has
not paid, or whose package ended, keeps their history and gets a Renew button;
the pages only members use are closed to them.
"""

import uuid
from datetime import timedelta

import pytest
from django.urls import reverse
from django.utils import timezone

from apps.billing import services as billing
from apps.billing.services import PaymentInput
from apps.members import services
from apps.members.models import Membership
from apps.members.services import MemberDetails
from apps.modules import services as module_services
from apps.modules.catalog import ATTENDANCE_ACCESS, PAYMENTS_FINANCE

pytestmark = pytest.mark.django_db

MEMBERS_ONLY = ("book", "train", "invite")
STILL_OPEN = ("card", "progress", "payments", "offers", "card_renew")


@pytest.fixture
def alpha(make_gym):
    staff = make_gym("Alpha Fitness", "0788000001", "Aline Uwase")
    for code in (PAYMENTS_FINANCE, ATTENDANCE_ACCESS):
        module_services.enable_module(gym=staff.gym, code=code)
    return staff


@pytest.fixture
def monthly(alpha):
    gym_service = services.create_service(by=alpha.assignment, name="Gym", price_rwf=5000)
    return services.create_package(
        by=alpha.assignment,
        name="Gym, monthly",
        price_rwf=35000,
        services=[gym_service],
        duration_count=1,
        duration_unit="month",
    )


def joined(alpha):
    return services.register_member(
        by=alpha.assignment, phone="0788111111", details=MemberDetails(full_name="Grace Kamanzi")
    )


def pay(alpha, member, package):
    billing.sell_package(
        by=alpha.assignment,
        member=member,
        package=package,
        start_date=timezone.localdate(),
        idempotency_key=uuid.uuid4(),
        payment=PaymentInput(method="cash", amount_rwf=None, reference=""),
    )


def page(client, name, member):
    return client.get(reverse(f"memberapp:{name}", args=[member.card_token]))


def test_somebody_who_has_not_paid_is_not_a_member(alpha, monthly):
    member = joined(alpha)

    assert not services.is_active_member(member)
    pay(alpha, member, monthly)
    assert services.is_active_member(member)


def test_a_package_that_ended_makes_them_not_a_member_again(alpha, monthly):
    member = joined(alpha)
    pay(alpha, member, monthly)
    Membership.objects.filter(member=member).update(
        start_date=timezone.localdate() - timedelta(days=60),
        end_date=timezone.localdate() - timedelta(days=30),
    )

    assert not services.is_active_member(member)


def test_a_membership_that_starts_next_week_already_counts(alpha, monthly):
    member = joined(alpha)
    billing.sell_package(
        by=alpha.assignment,
        member=member,
        package=monthly,
        start_date=timezone.localdate() + timedelta(days=7),
        idempotency_key=uuid.uuid4(),
        payment=PaymentInput(method="cash", amount_rwf=None, reference=""),
    )

    assert services.is_active_member(member)


def test_the_pages_only_members_use_are_closed_to_somebody_who_never_paid(alpha, monthly, client):
    member = joined(alpha)

    for name in MEMBERS_ONLY:
        response = page(client, name, member)
        text = response.content.decode()
        assert response.status_code == 200
        assert "Waiting for your first membership" in text, name


def test_somebody_who_paid_once_is_a_member_even_when_the_package_has_ended(alpha, monthly, client):
    member = joined(alpha)
    pay(alpha, member, monthly)
    Membership.objects.filter(member=member).update(
        start_date=timezone.localdate() - timedelta(days=60),
        end_date=timezone.localdate() - timedelta(days=30),
    )

    for name in MEMBERS_ONLY:
        text = page(client, name, member).content.decode()
        assert "Waiting for your first membership" not in text, name


def test_a_day_pass_makes_somebody_a_member(alpha, client):
    pool = services.create_service(by=alpha.assignment, name="Swimming", price_rwf=3000)
    member = joined(alpha)
    billing.sell_sessions(
        by=alpha.assignment,
        member=member,
        service=pool,
        quantity=1,
        idempotency_key=uuid.uuid4(),
        payment=PaymentInput(method="cash"),
    )

    text = page(client, "invite", member).content.decode()

    assert "Waiting for your first membership" not in text


def test_history_payments_and_renewing_stay_open(alpha, monthly, client):
    member = joined(alpha)
    pay(alpha, member, monthly)
    Membership.objects.filter(member=member).update(
        start_date=timezone.localdate() - timedelta(days=60),
        end_date=timezone.localdate() - timedelta(days=30),
    )

    for name in STILL_OPEN:
        text = page(client, name, member).content.decode()
        assert "Your membership has ended" not in text, name
        assert page(client, name, member).status_code == 200


def test_somebody_who_never_paid_is_told_reception_must_confirm(alpha, monthly, client):
    member = joined(alpha)

    text = page(client, "invite", member).content.decode()

    assert "Waiting for your first membership" in text


def test_an_active_member_goes_straight_through(alpha, monthly, client):
    member = joined(alpha)
    pay(alpha, member, monthly)

    text = page(client, "invite", member).content.decode()

    assert "Your membership has ended" not in text and "Waiting for your first" not in text


# --- The age reminder on the classes page ---------------------------------------


def classes_gym(alpha, monthly):
    from apps.modules.catalog import TRAINING_CLASSES

    module_services.enable_module(gym=alpha.gym, code=TRAINING_CLASSES)
    member = joined(alpha)
    pay(alpha, member, monthly)
    return member


def test_the_reminder_shows_until_the_member_gives_a_birthday(alpha, monthly, client):
    member = classes_gym(alpha, monthly)

    assert "Tell us your birthday?" in page(client, "card_classes", member).content.decode()

    client.post(
        reverse("memberapp:age_reminder", args=[member.card_token]),
        {"date_of_birth": "1995-04-12", "gender": ""},
    )
    member.refresh_from_db()
    assert str(member.date_of_birth) == "1995-04-12"
    assert "Tell us your birthday?" not in page(client, "card_classes", member).content.decode()


def test_skip_hides_it_and_nothing_is_saved(alpha, monthly, client):
    member = classes_gym(alpha, monthly)

    client.post(reverse("memberapp:age_reminder", args=[member.card_token]), {"skip": "1"})

    member.refresh_from_db()
    assert member.date_of_birth is None
    assert "Tell us your birthday?" not in page(client, "card_classes", member).content.decode()


def test_saving_the_age_leaves_the_emergency_contact_alone(alpha, monthly, client):
    member = classes_gym(alpha, monthly)
    member.emergency_contact_name = "Jeanne"
    member.emergency_contact_phone = "0788555555"
    member.save()

    client.post(
        reverse("memberapp:age_reminder", args=[member.card_token]),
        {"date_of_birth": "1990-01-01"},
    )

    member.refresh_from_db()
    assert member.emergency_contact_name == "Jeanne"
    assert member.emergency_contact_phone == "0788555555"


def test_a_birthday_in_the_future_is_refused(alpha, monthly, client):
    member = classes_gym(alpha, monthly)

    client.post(
        reverse("memberapp:age_reminder", args=[member.card_token]),
        {"date_of_birth": "2999-01-01"},
    )

    member.refresh_from_db()
    assert member.date_of_birth is None
