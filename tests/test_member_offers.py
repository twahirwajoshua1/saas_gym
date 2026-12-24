"""The member's Offers tab: only real promotions and deals, in clear sections."""

from datetime import timedelta

import pytest
from django.urls import reverse
from django.utils import timezone

from apps.memberapp import services as memberapp
from apps.members import services as members
from apps.members.models import Package
from tests.test_member_home import make_member

pytestmark = pytest.mark.django_db


@pytest.fixture
def alpha(make_gym):
    return make_gym("Alpha Fitness", "0788000001", "Aline Uwase")


@pytest.fixture
def member(alpha):
    return make_member(alpha, "0788111222", "Eric Mugisha")  # has bought a month


def promotion(gym_staff, name, *, days_left=10, **extra):
    today = timezone.localdate()
    values = {"kind": "percent", "value": 20, "all_packages": True} | extra
    return members.create_promotion(
        by=gym_staff.assignment,
        name=name,
        starts_on=today,
        ends_on=today + timedelta(days=days_left),
        **values,
    )


def test_a_running_promotion_is_shown_with_its_packages_and_last_day(client, alpha, member):
    monthly = Package.objects.for_gym(alpha.gym).get(name="Monthly")
    promotion(alpha, "December deal", all_packages=False, packages=[monthly])
    token = members.create_card_link(by=alpha.assignment, member=member)

    page = client.get(reverse("memberapp:offers", args=[token])).content.decode()

    assert "December deal" in page and "20% off" in page and "Monthly" in page
    assert "taken off when you pay" in page


def test_new_joiner_offers_are_not_shown_to_someone_who_already_bought(alpha, member):
    promotion(alpha, "Join now", new_joiners_only=True)
    promotion(alpha, "For everyone")

    names = [p["promotion"].name for p in memberapp.promotions_for_member(member)]

    assert names == ["For everyone"]


def test_a_stopped_or_finished_promotion_is_not_shown(alpha, member):
    stopped = promotion(alpha, "Stopped one")
    members.stop_promotion(by=alpha.assignment, promotion=stopped)
    promotion(alpha, "Running one")

    assert [p["promotion"].name for p in memberapp.promotions_for_member(member)] == ["Running one"]
    later = timezone.localdate() + timedelta(days=30)
    assert memberapp.promotions_for_member(member, later) == []


def test_another_gyms_promotion_never_shows(make_gym, member):
    beta = make_gym("Beta Gym", "0788000009", "Bea Ingabire")
    make_member(beta, "0788333444", "Other Person")
    promotion(beta, "Beta secret")

    assert memberapp.promotions_for_member(member) == []


def test_empty_sections_say_so_instead_of_inventing_offers(client, alpha, member):
    token = members.create_card_link(by=alpha.assignment, member=member)

    page = client.get(reverse("memberapp:offers", args=[token])).content.decode()

    assert "No promotions right now" in page
    assert "No partner deals yet" in page
    assert "See packages and renew" in page
