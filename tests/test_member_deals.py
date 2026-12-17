"""
Partner deals (decision 0043): written by the owner, seen only by members with
an active membership, with a code to show. Nothing is sent or checked.
"""

import uuid
from datetime import timedelta

import pytest
from django.core.exceptions import PermissionDenied
from django.urls import reverse
from django.utils import timezone

from apps.billing import services as billing
from apps.billing.services import PaymentInput
from apps.gyms.models import Role
from apps.members import portal, services
from apps.members.models import MemberDeal
from apps.members.services import InvalidDetails, MemberDetails
from apps.modules import services as module_services
from apps.modules.catalog import ATTENDANCE_ACCESS, PAYMENTS_FINANCE

pytestmark = pytest.mark.django_db


@pytest.fixture
def alpha(make_gym):
    staff = make_gym("Alpha Fitness", "0788000001", "Aline Uwase")
    for code in (PAYMENTS_FINANCE, ATTENDANCE_ACCESS):
        module_services.enable_module(gym=staff.gym, code=code)
    return staff


@pytest.fixture
def bravo(make_gym):
    return make_gym("Bravo Fitness", "0788000002", "Bosco Kamanzi")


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


def a_member(alpha, monthly, active=True):
    member = services.register_member(
        by=alpha.assignment, phone="0788111111", details=MemberDetails(full_name="Grace Kamanzi")
    )
    if active:
        billing.sell_package(
            by=alpha.assignment,
            member=member,
            package=monthly,
            start_date=timezone.localdate(),
            idempotency_key=uuid.uuid4(),
            payment=PaymentInput(method="cash", amount_rwf=None, reference=""),
        )
    return member


def chicken(alpha, **extra):
    values = {"partner": "Fresh Poultry Ltd", "title": "15% off a whole chicken", "code": "GYM15"}
    values.update(extra)
    return portal.create_deal(by=alpha.assignment, **values)


def test_only_members_with_an_active_membership_see_a_deal(alpha, monthly):
    chicken(alpha)
    active = a_member(alpha, monthly)

    assert [d.title for d in portal.deals_for_member(active)] == ["15% off a whole chicken"]


def test_somebody_who_never_paid_or_whose_package_ended_sees_none(alpha, monthly):
    chicken(alpha)
    never_paid = a_member(alpha, monthly, active=False)

    assert portal.deals_for_member(never_paid) == []


def test_a_stopped_or_finished_deal_is_not_shown(alpha, monthly):
    stopped = chicken(alpha)
    chicken(alpha, title="Eggs", valid_until=timezone.localdate() + timedelta(days=5))
    over = chicken(alpha, title="Old", valid_until=timezone.localdate())
    MemberDeal.objects.filter(pk=over.pk).update(
        valid_until=timezone.localdate() - timedelta(days=1)
    )
    member = a_member(alpha, monthly)

    portal.stop_deal(by=alpha.assignment, public_id=stopped.public_id)

    assert [d.title for d in portal.deals_for_member(member)] == ["Eggs"]


def test_a_deal_needs_a_partner_and_what_members_get(alpha):
    for bad in (
        {"partner": ""},
        {"title": ""},
        {"code": "x" * 31},
        {"valid_until": timezone.localdate() - timedelta(days=1)},
    ):
        with pytest.raises(InvalidDetails):
            chicken(alpha, **bad)
    assert not MemberDeal.objects.exists()


def test_only_the_owner_writes_deals(alpha, add_staff):
    desk = add_staff(alpha.gym, "0788000007", Role.RECEPTIONIST, "Gisele Mugwaneza")

    with pytest.raises(PermissionDenied):
        portal.create_deal(by=desk.assignment, partner="Shop", title="Half price")


def test_the_member_sees_it_in_the_app_with_the_code(alpha, monthly, client):
    chicken(alpha)
    member = a_member(alpha, monthly)

    page = client.get(reverse("memberapp:offers", args=[member.card_token])).content.decode()

    assert "Fresh Poultry Ltd" in page and "15% off a whole chicken" in page and "GYM15" in page


def test_a_member_without_an_active_membership_is_told_to_renew_not_shown_the_deal(
    alpha, monthly, client
):
    chicken(alpha)
    lapsed = a_member(alpha, monthly, active=False)

    page = client.get(reverse("memberapp:offers", args=[lapsed.card_token])).content.decode()

    assert "GYM15" not in page and "15% off a whole chicken" not in page
    assert "active membership" in page


def test_another_gyms_members_never_see_my_deal(alpha, bravo, monthly):
    chicken(alpha)
    for code in (PAYMENTS_FINANCE, ATTENDANCE_ACCESS):
        module_services.enable_module(gym=bravo.gym, code=code)
    other = services.create_service(by=bravo.assignment, name="Gym", price_rwf=5000)
    other_package = services.create_package(
        by=bravo.assignment,
        name="Gym, monthly",
        price_rwf=35000,
        services=[other],
        duration_count=1,
        duration_unit="month",
    )
    member = services.register_member(
        by=bravo.assignment, phone="0788222222", details=MemberDetails(full_name="Eric Habimana")
    )
    billing.sell_package(
        by=bravo.assignment,
        member=member,
        package=other_package,
        start_date=timezone.localdate(),
        idempotency_key=uuid.uuid4(),
        payment=PaymentInput(method="cash", amount_rwf=None, reference=""),
    )

    assert portal.deals_for_member(member) == []


def test_the_owner_adds_and_stops_a_deal_from_the_screen(alpha, sign_in):
    client = sign_in(alpha)

    client.post(
        reverse("memberapp:deal_add"),
        {"partner": "Fresh Poultry Ltd", "title": "15% off a chicken", "code": "GYM15"},
    )
    deal = MemberDeal.objects.get()
    assert "Fresh Poultry Ltd" in client.get(reverse("memberapp:settings")).content.decode()

    client.post(reverse("memberapp:deal_stop", args=[deal.public_id]))
    deal.refresh_from_db()
    assert deal.stopped_at is not None
