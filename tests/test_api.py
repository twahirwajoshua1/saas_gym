"""Connections for other software: the read-only API (decision 0073)."""

import pytest
from django.urls import reverse

from apps.api import services
from apps.gyms.models import Role
from apps.members import services as member_services
from apps.members.services import MemberDetails

pytestmark = pytest.mark.django_db


@pytest.fixture
def owner(make_gym):
    return make_gym("Alpha Fitness", "0788000001", "Aline Uwase")


def made(owner):
    return services.make_key(by=owner.assignment, name="Accounting")


def test_a_key_reads_its_own_gym(owner, make_gym, client):
    member_services.register_member(
        by=owner.assignment, phone="0788111222", details=MemberDetails(full_name="Eric Mugisha")
    )
    other = make_gym("Bravo", "0788000002", "Bosco")
    member_services.register_member(
        by=other.assignment, phone="0788333444", details=MemberDetails(full_name="Grace Uwera")
    )
    key = made(owner)
    response = client.get(reverse("api:members"), HTTP_AUTHORIZATION=f"Bearer {key.secret}")
    names = [m["name"] for m in response.json()["results"]]
    assert names == ["Eric Mugisha"]


def test_no_key_or_a_wrong_or_stopped_key_reads_nothing(owner, client):
    assert client.get(reverse("api:members")).status_code == 401
    bad = client.get(reverse("api:members"), HTTP_AUTHORIZATION="Bearer gymos_nothing")
    assert bad.status_code == 401
    key = made(owner)
    services.stop_key(by=owner.assignment, key=key.key)
    stopped = client.get(reverse("api:members"), HTTP_AUTHORIZATION=f"Bearer {key.secret}")
    assert stopped.status_code == 401


def test_only_a_hash_of_the_key_is_kept(owner):
    key = made(owner)
    assert key.secret not in key.key.key_hash and key.key.prefix == key.secret[:12]


def test_the_api_cannot_change_anything(owner, client):
    key = made(owner)
    response = client.post(reverse("api:members"), HTTP_AUTHORIZATION=f"Bearer {key.secret}")
    assert response.status_code == 405


def test_payments_need_a_sensible_range(owner, client):
    key = made(owner)
    url = reverse("api:payments") + "?from=2026-01-01&to=2027-06-01"
    assert client.get(url, HTTP_AUTHORIZATION=f"Bearer {key.secret}").status_code == 400
    ok = client.get(reverse("api:payments"), HTTP_AUTHORIZATION=f"Bearer {key.secret}")
    assert ok.status_code == 200 and ok.json()["results"] == []


def test_only_the_owner_makes_keys(owner, add_staff, sign_in):
    from django.core.exceptions import PermissionDenied

    desk = add_staff(owner.gym, "0788000005", Role.RECEPTIONIST)
    with pytest.raises(PermissionDenied):
        services.make_key(by=desk.assignment, name="X")
    page = sign_in(owner).post(reverse("api:keys"), {"name": "Accounting"}).content.decode()
    assert "gymos_" in page and "will not be shown again" in page


def test_basic_gyms_have_no_connections(owner, client, sign_in):
    from datetime import timedelta

    from django.utils import timezone

    from apps.gyms import plans as gym_plans

    key = made(owner)
    gym_plans.start(
        gym=owner.gym,
        members=10,
        actor=owner.person,
        today=timezone.localdate() - timedelta(days=40),
    )
    gym_plans.record_payment(
        gym=owner.gym, months=1, method="momo", reference="x", actor=owner.person
    )
    response = client.get(reverse("api:members"), HTTP_AUTHORIZATION=f"Bearer {key.secret}")
    assert response.status_code == 403
    page = sign_in(owner).get(reverse("api:keys"))
    assert "This comes with the Standard plan" in page.content.decode()
