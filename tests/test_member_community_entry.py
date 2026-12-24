"""Community in the member's bottom bar, and the crew and offers cards on Home (0052, A+D)."""

import pytest
from django.urls import reverse

from apps.community.models import Profile
from tests.community_support import community_gym, into_community, make_crew, member_of

pytestmark = pytest.mark.django_db


def home(client, member):
    return client.get(reverse("memberapp:card", args=[member.card_token])).content.decode()


def test_community_takes_the_offers_place_when_the_member_may_enter(make_gym, client):
    staff = community_gym(make_gym)
    grace = member_of(staff, "0788111111")

    page = home(client, grace)

    assert reverse("community:m_home", args=[grace.card_token]) in page
    assert "Join your gym&#x27;s community" in page or "Join your gym's community" in page
    assert "Offers for you" in page  # Offers moved to a card on Home


def test_without_community_the_bar_keeps_offers(make_gym, client):
    staff = community_gym(make_gym, community=False)
    grace = member_of(staff, "0788111111")

    page = home(client, grace)

    assert "community/" not in page
    assert reverse("memberapp:offers", args=[grace.card_token]) in page


def test_someone_who_never_paid_keeps_offers_in_the_bar(make_gym, client):
    staff = community_gym(make_gym)
    eric = member_of(staff, "0788222222", name="Eric Mugisha", paid=False)

    page = home(client, eric)

    assert reverse("community:m_home", args=[eric.card_token]) not in page


def test_home_shows_the_members_crew(make_gym, client):
    staff = community_gym(make_gym)
    grace = member_of(staff, "0788111111")
    aline = member_of(staff, "0788333333", name="Aline Uwase")
    into_community(client, grace, "grace")
    into_community(client, aline, "aline")
    crew = make_crew(Profile.objects.get(username="grace"), Profile.objects.get(username="aline"))

    page = home(client, grace)

    assert "Friends" in page and "2 people" in page
    assert reverse("community:m_crew_detail", args=[grace.card_token, crew.public_id]) in page


def test_opening_home_never_creates_a_community_profile(make_gym, client):
    staff = community_gym(make_gym)
    grace = member_of(staff, "0788111111")

    home(client, grace)

    assert not Profile.objects.filter(person=grace.person).exists()
