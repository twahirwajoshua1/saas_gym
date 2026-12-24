"""Experts the platform team signs up directly: verified, no gym, their own link."""

import pytest
from django.core.exceptions import PermissionDenied
from django.urls import reverse

from apps.accounts.models import User
from apps.community import experts, nutrition
from apps.community.models import ExpertStatus, Profile

pytestmark = pytest.mark.django_db


@pytest.fixture
def team(make_gym):
    staff = make_gym("Platform Home", "0788000099", owner_name="Platform Admin")
    User.objects.filter(pk=staff.user.pk).update(is_staff=True)
    return User.objects.get(pk=staff.user.pk)


def test_only_the_platform_team_signs_up_an_expert(make_gym, team):
    owner = make_gym("Alpha Fitness", "0788000001")
    with pytest.raises(PermissionDenied):
        experts.sign_up_expert(
            owner.user, full_name="Dr Aline", phone="0788555111", profession="nutritionist"
        )
    access = experts.sign_up_expert(
        team, full_name="Dr Aline Mukamana", phone="0788555111", profession="nutritionist"
    )
    assert access.person.credential.status == ExpertStatus.APPROVED
    assert len(access.token) >= 32


def test_the_expert_link_opens_the_community_with_no_gym(team, client):
    access = experts.sign_up_expert(
        team, full_name="Dr Aline Mukamana", phone="0788555111", profession="nutritionist"
    )
    home = reverse("community:x_home", args=[access.token])

    first = client.get(home)
    assert first.status_code == 302  # chooses a username (and birth date) first
    profile = Profile.objects.get(person=access.person)
    profile.username = "dr_aline"
    profile.save()
    from datetime import date  # noqa: PLC0415

    Profile.objects.filter(pk=profile.pk).update(birth_date=date(1985, 5, 1))

    page = client.get(home).content.decode()
    assert "Rwandan foods" in page and "Leaderboards" not in page
    assert nutrition.is_nutritionist(profile)
    assert client.get(reverse("community:x_leaderboards", args=[access.token])).status_code == 302


def test_a_taken_away_link_stops_working(team, client):
    access = experts.sign_up_expert(
        team, full_name="Dr Aline Mukamana", phone="0788555111", profession="nutritionist"
    )
    experts.revoke_access(team, access)
    assert client.get(reverse("community:x_home", args=[access.token])).status_code == 404


def test_the_platform_page_offers_the_whatsapp_link(team, client):
    client.force_login(team)
    client.post(
        reverse("platformadmin:experts"),
        {"full_name": "Dr Aline Mukamana", "phone": "0788555111", "profession": "nutritionist"},
    )
    page = client.get(reverse("platformadmin:experts")).content.decode()
    assert "Dr Aline Mukamana" in page and "https://wa.me/250788555111" in page
