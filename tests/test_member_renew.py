"""
Tests for renewing from the member's own card.

Nothing on these screens buys anything yet: mobile money is not connected.
What is tested here is that the member is shown the right packages, the
right price, and the right days, and that the page says plainly that it
cannot take the money.
"""

import uuid
from datetime import timedelta

import pytest
from django.urls import reverse
from django.utils import timezone

from apps.billing import services as billing
from apps.billing.services import PaymentInput
from apps.memberapp import services as memberapp
from apps.members import services as members
from apps.members.models import Package
from apps.members.services import MemberDetails
from apps.modules import services as modules
from apps.modules.catalog import ATTENDANCE_ACCESS, PAYMENTS_FINANCE

pytestmark = pytest.mark.django_db


def today():
    return timezone.localdate()


@pytest.fixture
def gym(make_gym):
    staff = make_gym("Imbaraga Fitness", "0788000001", "Joselyne Habiyaremye")
    modules.enable_module(gym=staff.gym, code=PAYMENTS_FINANCE)
    modules.enable_module(gym=staff.gym, code=ATTENDANCE_ACCESS)
    return staff


@pytest.fixture
def monthly(gym):
    return members.create_package(
        by=gym.assignment, name="Monthly", price_rwf=20000, duration_count=1, duration_unit="month"
    )


@pytest.fixture
def quarterly(gym):
    return members.create_package(
        by=gym.assignment,
        name="Quarterly",
        price_rwf=50000,
        duration_count=3,
        duration_unit="month",
    )


def a_member(gym, name="Eric Mugisha", phone="0788111222"):
    return members.register_member(
        by=gym.assignment, phone=phone, details=MemberDetails(full_name=name)
    )


def sell(gym, who, package, start=None):
    return billing.sell_membership(
        by=gym.assignment,
        member=who,
        package=package,
        start_date=start or today(),
        idempotency_key=uuid.uuid4(),
        payment=PaymentInput(method="cash"),
    )


def card_of(gym, who):
    return members.create_card_link(by=gym.assignment, member=who)


# --- What is offered --------------------------------------------------------


def test_the_package_the_member_is_on_is_offered_first(gym, monthly, quarterly):
    who = a_member(gym)
    sell(gym, who, quarterly)

    offers = memberapp.renewal_choices(who)

    assert [offer.package.name for offer in offers] == ["Quarterly", "Monthly"]
    assert offers[0].is_current is True
    assert offers[1].is_current is False


def test_a_renewal_starts_the_day_after_the_present_one_ends(gym, monthly):
    who = a_member(gym)
    sale = sell(gym, who, monthly)

    offer = memberapp.renewal_choices(who)[0]

    assert offer.start == sale.membership.end_date + timedelta(days=1)
    assert offer.end > offer.start
    assert offer.price_rwf == 20000


def test_a_member_with_nothing_renews_from_today(gym, monthly):
    who = a_member(gym)

    offer = memberapp.renewal_choices(who)[0]

    assert offer.start == today()
    assert offer.is_current is False


def test_books_of_visits_are_not_offered_as_a_renewal(gym, monthly):
    """A book of massages is a different purchase, not a renewal."""
    members.create_package(
        by=gym.assignment,
        name="5 massages",
        price_rwf=25000,
        kind="count",
        visit_count=5,
    )
    who = a_member(gym)

    names = [offer.package.name for offer in memberapp.renewal_choices(who)]

    assert names == ["Monthly"]


def test_an_archived_package_is_not_offered(gym, monthly, quarterly):
    """A package the gym has stopped selling stays for history, not for sale."""
    Package.objects.filter(pk=quarterly.pk).update(is_active=False)
    who = a_member(gym)

    names = [offer.package.name for offer in memberapp.renewal_choices(who)]

    assert names == ["Monthly"]


# --- The screens ------------------------------------------------------------


def test_the_payments_page_shows_a_renew_button(client, gym, monthly):
    who = a_member(gym)
    sell(gym, who, monthly)
    token = card_of(gym, who)

    page = client.get(reverse("memberapp:payments", args=[token])).content.decode()

    assert reverse("memberapp:card_renew", args=[token]) in page
    assert "Renew" in page


def test_the_renew_page_lists_the_packages_with_prices_and_days(client, gym, monthly, quarterly):
    who = a_member(gym)
    sale = sell(gym, who, monthly)
    token = card_of(gym, who)

    page = client.get(reverse("memberapp:card_renew", args=[token])).content.decode()

    assert "Monthly" in page and "Quarterly" in page
    assert "RWF 20,000" in page and "RWF 50,000" in page
    assert "The one you have" in page
    starts = (sale.membership.end_date + timedelta(days=1)).strftime("%-d %b")
    assert starts in page


def test_the_confirm_page_says_it_cannot_take_the_money_yet(client, gym, monthly):
    who = a_member(gym)
    token = card_of(gym, who)

    page = client.get(
        reverse("memberapp:card_renew_confirm", args=[token, monthly.public_id])
    ).content.decode()

    assert "RWF 20,000" in page
    assert "has not connected mobile money yet" in page
    assert "pay there" in page


def test_the_confirm_page_hides_most_of_the_members_number(client, gym, monthly):
    who = a_member(gym, phone="0788999111")
    token = card_of(gym, who)

    page = client.get(
        reverse("memberapp:card_renew_confirm", args=[token, monthly.public_id])
    ).content.decode()

    assert "788999111" not in page
    assert "111" in page  # the last digits are shown so they know whose number it is


def test_a_card_link_only_reaches_its_own_gyms_packages(client, gym, monthly, make_gym):
    other = make_gym("Other Gym", "0788000002", "Other Owner")
    modules.enable_module(gym=other.gym, code=PAYMENTS_FINANCE)
    theirs = members.create_package(
        by=other.assignment,
        name="Theirs",
        price_rwf=99000,
        duration_count=1,
        duration_unit="month",
    )
    token = card_of(gym, a_member(gym))

    answer = client.get(reverse("memberapp:card_renew_confirm", args=[token, theirs.public_id]))

    assert answer.status_code == 404


def test_a_wrong_card_link_renews_nothing(client, gym, monthly):
    answer = client.get(reverse("memberapp:card_renew", args=["not-a-real-token"]))

    assert answer.status_code == 404


def test_the_renew_pages_are_never_cached_or_indexed(client, gym, monthly):
    token = card_of(gym, a_member(gym))

    for url in (
        reverse("memberapp:card_renew", args=[token]),
        reverse("memberapp:card_renew_confirm", args=[token, monthly.public_id]),
    ):
        answer = client.get(url)
        assert answer["Cache-Control"] == "no-store"
        assert "noindex" in answer["X-Robots-Tag"]


def test_a_gym_selling_no_memberships_offers_no_renewal(client, make_gym):
    staff = make_gym("Empty Gym", "0788000003", "Owner")
    who = a_member(staff)
    token = card_of(staff, who)

    card = client.get(reverse("memberapp:card", args=[token])).content.decode()
    page = client.get(reverse("memberapp:card_renew", args=[token])).content.decode()

    assert reverse("memberapp:card_renew", args=[token]) not in card
    assert "no memberships on sale" in page
