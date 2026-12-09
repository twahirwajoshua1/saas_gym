"""Tests for login accounts and the sign-in pages."""

import pytest
from django.core.exceptions import ValidationError
from django.urls import reverse

from apps.accounts import services
from apps.accounts.models import User
from apps.people import services as people_services

pytestmark = pytest.mark.django_db

GOOD_PASSWORD = "correct-horse-battery-41"


@pytest.fixture
def person():
    return people_services.create_person(full_name="Aline Uwase", phone="0788123456")


@pytest.fixture
def user(person):
    return services.create_user_account(person=person, password=GOOD_PASSWORD)


def test_account_keeps_the_persons_phone_and_hides_the_password(person):
    user = services.create_user_account(person=person, password=GOOD_PASSWORD)

    assert user.phone == person.phone
    assert user.password != GOOD_PASSWORD  # stored scrambled, never as typed
    assert user.check_password(GOOD_PASSWORD)
    assert user.is_staff is False


def test_a_person_cannot_have_two_accounts(person, user):
    with pytest.raises(services.AccountAlreadyExists):
        services.create_user_account(person=person, password=GOOD_PASSWORD)


def test_weak_passwords_are_refused(person):
    with pytest.raises(ValidationError):
        services.create_user_account(person=person, password="12345")

    assert User.objects.count() == 0


def test_the_username_is_made_from_the_name(user):
    assert user.username == "aline.uwase"


def test_a_taken_username_gets_a_number_for_the_newer_person(user):
    other = people_services.create_person(full_name="Aline Uwase", phone="0788000002")

    newer = services.create_user_account(person=other, password=GOOD_PASSWORD)

    assert newer.username == "aline.uwase2"


@pytest.mark.parametrize(
    "name, expected",
    [
        ("Écarre Nzeyimana", "ecarre.nzeyimana"),
        ("Jean de Dieu Mugisha", "jean.mugisha"),
        ("Aline", "aline"),
        ("  Mary-Ann  O'Neil ", "maryann.oneil"),
        ("???", "user"),
    ],
)
def test_usernames_are_plain_lower_case(name, expected, db):
    from apps.accounts import usernames

    assert usernames.base_from_name(name) == expected


def test_signing_in_does_not_care_about_capitals_or_spaces(user):
    assert (
        services.authenticate_by_identifier(
            None, identifier=" Aline.UWASE ", password=GOOD_PASSWORD
        )
        == user
    )


def test_a_phone_number_no_longer_signs_anyone_in(user):
    assert (
        services.authenticate_by_identifier(None, identifier="0788123456", password=GOOD_PASSWORD)
        is None
    )
    assert (
        services.authenticate_by_identifier(
            None, identifier="+250788123456", password=GOOD_PASSWORD
        )
        is None
    )


def test_an_officer_signs_in_with_their_email(person):
    officer = services.create_user_account(
        person=person, password=GOOD_PASSWORD, email="Aline@Wasac.rw"
    )

    assert officer.email == "aline@wasac.rw"
    assert (
        services.authenticate_by_identifier(
            None, identifier="ALINE@wasac.rw", password=GOOD_PASSWORD
        )
        == officer
    )
    assert (
        services.authenticate_by_identifier(None, identifier="aline.uwase", password=GOOD_PASSWORD)
        == officer
    )


def test_two_accounts_cannot_share_an_email(person, db):
    services.create_user_account(person=person, password=GOOD_PASSWORD, email="a@wasac.rw")
    other = people_services.create_person(full_name="Eric Habimana", phone="0788000003")

    with pytest.raises(ValidationError):
        services.create_user_account(person=other, password=GOOD_PASSWORD, email="A@wasac.rw")


def test_a_bad_email_is_refused(person):
    with pytest.raises(ValidationError):
        services.create_user_account(person=person, password=GOOD_PASSWORD, email="not-an-email")


def test_authenticate_refuses_wrong_password_and_unknown_name(user):
    assert (
        services.authenticate_by_identifier(None, identifier="aline.uwase", password="wrong")
        is None
    )
    assert (
        services.authenticate_by_identifier(None, identifier="nobody", password=GOOD_PASSWORD)
        is None
    )
    assert services.authenticate_by_identifier(None, identifier="", password=GOOD_PASSWORD) is None


def test_inactive_account_cannot_sign_in(user):
    user.is_active = False
    user.save()

    assert (
        services.authenticate_by_identifier(None, identifier="aline.uwase", password=GOOD_PASSWORD)
        is None
    )


def test_create_platform_admin(db):
    admin = services.create_platform_admin(
        full_name="Platform Owner", phone="0788555555", password=GOOD_PASSWORD
    )

    assert admin.is_staff and admin.is_superuser
    assert admin.person.full_name == "Platform Owner"


def test_home_page_requires_sign_in(client):
    response = client.get(reverse("accounts:home"))

    assert response.status_code == 302
    assert response.url.startswith(reverse("accounts:login"))


def test_sign_in_and_sign_out_through_the_pages(client, user):
    response = client.post(
        reverse("accounts:login"), {"username": "Aline.Uwase", "password": GOOD_PASSWORD}
    )
    assert response.status_code == 302
    assert response.url == reverse("corporate:start")

    home = client.get(reverse("accounts:home"))
    assert "Welcome, Aline Uwase" in home.content.decode()

    client.post(reverse("accounts:logout"))
    assert client.get(reverse("accounts:home")).status_code == 302


def test_sign_in_with_wrong_password_shows_one_generic_message(client, user):
    response = client.post(
        reverse("accounts:login"), {"username": "aline.uwase", "password": "wrong"}
    )

    assert response.status_code == 200
    assert "The username or password is not correct." in response.content.decode()


def test_sign_out_must_be_a_post(client, user):
    client.force_login(user)

    assert client.get(reverse("accounts:logout")).status_code == 405
