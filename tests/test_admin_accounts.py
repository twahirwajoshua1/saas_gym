"""The platform administrator's Accounts screen: usernames, emails, password resets."""

import pytest
from django.urls import reverse

from apps.accounts import services, throttle
from apps.accounts.models import SignInEvent, User
from apps.audit.models import AuditEntry
from apps.gyms import services as gym_services
from apps.people import services as people_services

pytestmark = pytest.mark.django_db

PASSWORD = "correct-horse-battery-41"


@pytest.fixture
def admin(client):
    made = services.create_platform_admin(
        full_name="Platform Owner", phone="0788555555", password=PASSWORD
    )
    client.force_login(made)
    return made


@pytest.fixture
def staff():
    person = people_services.create_person(full_name="Aline Uwase", phone="0788123456")
    user = services.create_user_account(person=person, password=PASSWORD)
    gym_services.create_gym(name="Alpha Fitness", owner=person)
    return user


def test_the_accounts_screen_lists_everyone_with_where_they_work(client, admin, staff):
    page = client.get(reverse("platformadmin:account_list")).content.decode()

    assert "aline.uwase" in page and "Owner, Alpha Fitness" in page
    assert "Platform administrator" in page


def test_the_accounts_screen_can_be_searched(client, admin, staff):
    page = client.get(reverse("platformadmin:account_list"), {"q": "uwase"}).content.decode()

    assert "aline.uwase" in page
    assert "platform.owner" not in page


def test_the_admin_resets_a_password_and_it_is_shown_once_and_recorded(client, admin, staff):
    for _ in range(3):
        try:
            services.authenticate_by_identifier(None, identifier="aline.uwase", password="wrong-1")
        except services.TooManyAttempts:
            pass

    response = client.post(reverse("platformadmin:account_reset_password", args=[staff.pk]))

    page = response.content.decode()
    assert "New password for Aline Uwase" in page and "shown only once" in page
    assert "aline.uwase" in page
    staff.refresh_from_db()
    assert staff.must_change_password
    assert not staff.check_password(PASSWORD)
    assert throttle.locked_until("aline.uwase") is None
    assert SignInEvent.objects.filter(kind="password_reset", user=staff).exists()
    assert AuditEntry.objects.filter(action="account.password_reset").exists()


def test_the_new_temporary_password_works_and_must_be_changed(client, admin, staff):
    from django.test import Client

    reset = client.post(reverse("platformadmin:account_reset_password", args=[staff.pk]))
    password = reset.content.decode().split('class="password-shown">')[-1].split("<")[0]

    fresh = Client()
    fresh.post(reverse("accounts:login"), {"username": "aline.uwase", "password": password})

    assert fresh.get(reverse("gyms:home")).url == reverse("accounts:password_change")


def test_the_admin_cannot_reset_their_own_password_this_way(client, admin):
    response = client.post(
        reverse("platformadmin:account_reset_password", args=[admin.pk]), follow=True
    )

    assert "Use Change password" in response.content.decode()
    admin.refresh_from_db()
    assert admin.check_password(PASSWORD)


def test_nobody_but_the_admin_can_reset_passwords_or_see_the_screen(client, staff):
    other = people_services.create_person(full_name="Eric Habimana", phone="0788222222")
    eric = services.create_user_account(person=other, password=PASSWORD)
    client.force_login(staff)  # a gym owner

    assert client.get(reverse("platformadmin:account_list")).status_code == 403
    assert (
        client.post(reverse("platformadmin:account_reset_password", args=[eric.pk])).status_code
        == 403
    )
    assert (
        client.post(
            reverse("platformadmin:account_update", args=[eric.pk]), {"username": "x.y"}
        ).status_code
        == 403
    )
    eric.refresh_from_db()
    assert eric.check_password(PASSWORD)


def test_the_admin_changes_a_username_and_the_old_one_stops_working(client, admin, staff):
    client.post(
        reverse("platformadmin:account_update", args=[staff.pk]),
        {"username": "Aline.U", "email": ""},
    )

    staff.refresh_from_db()
    assert staff.username == "aline.u"
    assert (
        services.authenticate_by_identifier(None, identifier="aline.uwase", password=PASSWORD)
        is None
    )
    assert (
        services.authenticate_by_identifier(None, identifier="aline.u", password=PASSWORD) == staff
    )
    assert SignInEvent.objects.filter(kind="account_changed", user=staff).exists()


def test_a_username_that_is_taken_or_malformed_is_refused(client, admin, staff):
    for bad in ["platform.owner", "has space", "bad@sign", "12345", ""]:
        client.post(
            reverse("platformadmin:account_update", args=[staff.pk]),
            {"username": bad, "email": ""},
        )
        staff.refresh_from_db()
        assert staff.username == "aline.uwase", bad


def test_the_admin_can_give_an_officer_an_email(client, admin, staff):
    client.post(
        reverse("platformadmin:account_update", args=[staff.pk]),
        {"username": "aline.uwase", "email": "Aline@Wasac.rw"},
    )

    staff.refresh_from_db()
    assert staff.email == "aline@wasac.rw"
    assert (
        services.authenticate_by_identifier(None, identifier="aline@wasac.rw", password=PASSWORD)
        == staff
    )


def test_an_email_already_used_is_refused(client, admin, staff):
    other = people_services.create_person(full_name="Eric Habimana", phone="0788222222")
    services.create_user_account(person=other, password=PASSWORD, email="eric@wasac.rw")

    client.post(
        reverse("platformadmin:account_update", args=[staff.pk]),
        {"username": "aline.uwase", "email": "eric@wasac.rw"},
    )

    staff.refresh_from_db()
    assert staff.email == ""


def test_the_migration_gives_old_accounts_unique_usernames_from_their_names(db):
    import importlib

    from django.apps import apps

    migration = importlib.import_module("apps.accounts.migrations.0007_usernames_and_keys")
    first = services.create_user_account(
        person=people_services.create_person(full_name="Aline Uwase", phone="0788000011"),
        password=PASSWORD,
    )
    second = services.create_user_account(
        person=people_services.create_person(full_name="Aline Uwase", phone="0788000012"),
        password=PASSWORD,
    )
    User.objects.filter(pk=first.pk).update(username="old-1")
    User.objects.filter(pk=second.pk).update(username="old-2")

    migration.give_usernames(apps, None)

    first.refresh_from_db()
    second.refresh_from_db()
    assert (first.username, second.username) == ("aline.uwase", "aline.uwase2")
