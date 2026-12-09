"""The sign-in log: what is recorded, who may read it, and the 3-strike lock."""

from datetime import timedelta

import pytest
from django.db import connection
from django.db.utils import InternalError, ProgrammingError
from django.urls import reverse
from django.utils import timezone

from apps.accounts import services, signins, throttle
from apps.accounts.models import LoginThrottle, SignInEvent
from apps.gyms import services as gym_services
from apps.people import services as people_services

pytestmark = pytest.mark.django_db

PASSWORD = "correct-horse-battery-41"
PHONE = "0788123456"
NAME = "aline.uwase"
K = SignInEvent.Kind


@pytest.fixture
def user():
    person = people_services.create_person(full_name="Aline Uwase", phone=PHONE)
    return services.create_user_account(person=person, password=PASSWORD)


@pytest.fixture
def admin(client):
    made = services.create_platform_admin(
        full_name="Platform Owner", phone="0788555555", password=PASSWORD
    )
    client.force_login(made)
    return made


def kinds():
    return list(SignInEvent.objects.order_by("id").values_list("kind", flat=True))


def test_the_account_being_created_is_recorded(user):
    assert kinds() == [K.ACCOUNT_CREATED]


def test_signing_in_and_out_is_recorded_with_the_address_and_device(client, user):
    headers = {"HTTP_USER_AGENT": "Chrome on Android", "REMOTE_ADDR": "10.1.2.3"}
    client.post(reverse("accounts:login"), {"username": NAME, "password": PASSWORD}, **headers)
    client.post(reverse("accounts:logout"), **headers)

    signed_in = SignInEvent.objects.get(kind=K.SIGNED_IN)
    assert signed_in.name == "Aline Uwase"
    assert signed_in.ip_address == "10.1.2.3"
    assert signed_in.device == "Chrome on Android"
    assert SignInEvent.objects.filter(kind=K.SIGNED_OUT).count() == 1


def test_a_wrong_password_is_recorded_and_the_password_is_not(client, user):
    client.post(reverse("accounts:login"), {"username": NAME, "password": "SecretGuess-99"})

    event = SignInEvent.objects.get(kind=K.WRONG_PASSWORD)
    assert event.user == user
    assert "SecretGuess" not in str(event.__dict__)


def test_a_wrong_password_for_a_number_with_no_account_is_recorded(client, db):
    client.post(
        reverse("accounts:login"), {"username": "no.such.person", "password": "nope-nope-1"}
    )

    event = SignInEvent.objects.get(kind=K.WRONG_PASSWORD)
    assert event.user is None
    assert event.identifier == "no.such.person"


def test_three_wrong_passwords_lock_and_a_fourth_try_is_recorded_as_blocked(client, user):
    for _ in range(3):
        client.post(reverse("accounts:login"), {"username": NAME, "password": "wrong-wrong-1"})
    client.post(reverse("accounts:login"), {"username": NAME, "password": PASSWORD})

    assert kinds()[1:] == [K.WRONG_PASSWORD] * 3 + [K.LOCKED, K.BLOCKED]


def test_the_lock_message_says_who_to_ask_and_does_not_reveal_accounts(client, user):
    for _ in range(3):
        response = client.post(
            reverse("accounts:login"), {"username": NAME, "password": "wrong-wrong-1"}
        )
    page = response.content.decode()
    assert "contact the platform administrator" in page

    stranger = client.post(
        reverse("accounts:login"), {"username": "stranger", "password": "x-y-z-1"}
    )
    for _ in range(2):
        stranger = client.post(
            reverse("accounts:login"), {"username": "stranger", "password": "x-y-z-1"}
        )
    assert "contact the platform administrator" in stranger.content.decode()


def test_someone_else_on_the_same_connection_is_not_affected(client, user):
    other = people_services.create_person(full_name="Eric Habimana", phone="0788222222")
    services.create_user_account(person=other, password=PASSWORD)
    same_wifi = {"REMOTE_ADDR": "10.9.9.9"}
    for _ in range(3):
        client.post(
            reverse("accounts:login"), {"username": NAME, "password": "wrong-wrong-1"}, **same_wifi
        )

    client.post(
        reverse("accounts:login"), {"username": "eric.habimana", "password": PASSWORD}, **same_wifi
    )

    assert "_auth_user_id" in client.session


def test_a_password_reset_removes_the_lock_and_is_recorded(user):
    boss_person = people_services.create_person(full_name="Gym Boss", phone="0788333333")
    boss = services.create_user_account(person=boss_person, password=PASSWORD)
    gym = gym_services.create_gym(name="Alpha Fitness", owner=boss.person)
    for _ in range(3):
        try:
            services.authenticate_by_identifier(None, identifier=NAME, password="wrong-wrong-1")
        except services.TooManyAttempts:
            pass

    services.set_temporary_password(user=user, actor=boss.person, gym=gym)

    assert throttle.locked_until(NAME) is None
    assert {K.PASSWORD_RESET, K.UNLOCKED} <= set(kinds())


def test_the_log_page_is_for_platform_administrators_only(client, user):
    assert client.get(reverse("platformadmin:sign_in_log")).status_code == 302  # not signed in
    client.force_login(user)
    assert client.get(reverse("platformadmin:sign_in_log")).status_code == 403


def test_a_gym_owner_cannot_read_or_unlock(client, user):
    gym_services.create_gym(name="Alpha Fitness", owner=user.person)
    client.force_login(user)

    assert client.get(reverse("platformadmin:sign_in_log")).status_code == 403
    assert client.post(reverse("platformadmin:sign_in_unlock"), {"key": NAME}).status_code == 403


def test_the_administrator_sees_events_and_can_filter(client, user, admin):
    client.post(reverse("accounts:login"), {"username": NAME, "password": "wrong-wrong-1"})

    page = client.get(reverse("platformadmin:sign_in_log")).content.decode()
    assert "Aline Uwase" in page
    assert "Wrong password" in page

    only_lockouts = client.get(reverse("platformadmin:sign_in_log"), {"kind": K.LOCKED})
    assert "Nothing matches." in only_lockouts.content.decode()

    by_name = client.get(reverse("platformadmin:sign_in_log"), {"q": "uwase"})
    assert "Aline Uwase" in by_name.content.decode()


def test_filtering_by_gym_shows_only_that_gyms_people(client, user, admin):
    gym = gym_services.create_gym(name="Alpha Fitness", owner=user.person)
    stranger = people_services.create_person(full_name="Zed Nobody", phone="0788444444")
    services.create_user_account(person=stranger, password=PASSWORD)

    page = client.get(reverse("platformadmin:sign_in_log"), {"gym": str(gym.public_id)})

    body = page.content.decode()
    assert "Aline Uwase" in body
    assert "Zed Nobody" not in body


def test_a_nonsense_filter_does_not_break_the_page(client, admin):
    page = client.get(
        reverse("platformadmin:sign_in_log"), {"gym": "nope", "since": "x", "kind": "??"}
    )
    assert page.status_code == 200


def test_locked_numbers_are_listed_and_the_administrator_can_unlock(client, user, admin):
    for _ in range(3):
        try:
            services.authenticate_by_identifier(None, identifier=NAME, password="wrong-wrong-1")
        except services.TooManyAttempts:
            pass
    assert "Locked now" in client.get(reverse("platformadmin:sign_in_log")).content.decode()

    client.post(reverse("platformadmin:sign_in_unlock"), {"key": NAME})

    assert throttle.locked_until(NAME) is None
    unlocked = SignInEvent.objects.get(kind=K.UNLOCKED)
    assert unlocked.note == "by Platform Owner"


def test_entries_cannot_be_changed_or_deleted_while_young(user):
    with pytest.raises((InternalError, ProgrammingError)):
        SignInEvent.objects.update(note="edited")
    with pytest.raises((InternalError, ProgrammingError)), connection.cursor() as cursor:
        cursor.execute("DELETE FROM accounts_signinevent")


def test_old_entries_are_pruned_and_young_ones_stay(user):
    from django.core.management import call_command

    with connection.cursor() as cursor:  # a row from 14 months ago, added directly
        cursor.execute(
            "INSERT INTO accounts_signinevent"
            " (kind, identifier, name, device, note, created_at)"
            " VALUES ('signed_in', 'old.entry', '', '', '', %s)",
            [timezone.now() - timedelta(days=430)],
        )
    assert SignInEvent.objects.count() == 2

    call_command("prune_sign_in_log")

    assert SignInEvent.objects.count() == 1  # only the young one (account created) remains


def test_the_address_header_is_believed_only_behind_the_tunnel(rf, settings):
    request = rf.get("/", REMOTE_ADDR="127.0.0.1", HTTP_CF_CONNECTING_IP="41.186.1.1")
    settings.BEHIND_HTTPS_PROXY = True
    assert signins.client_address(request) == "41.186.1.1"

    settings.BEHIND_HTTPS_PROXY = False
    assert signins.client_address(request) == "127.0.0.1"

    settings.BEHIND_HTTPS_PROXY = True
    outsider = rf.get("/", REMOTE_ADDR="8.8.8.8", HTTP_CF_CONNECTING_IP="1.2.3.4")
    assert signins.client_address(outsider) == "8.8.8.8"

    garbage = rf.get("/", REMOTE_ADDR="127.0.0.1", HTTP_CF_CONNECTING_IP="not-an-address")
    assert signins.client_address(garbage) == "127.0.0.1"


def test_a_log_that_cannot_be_written_never_blocks_sign_in(client, user, monkeypatch):
    monkeypatch.setattr(SignInEvent.objects, "create", lambda **k: 1 / 0)

    client.post(reverse("accounts:login"), {"username": NAME, "password": PASSWORD})

    assert "_auth_user_id" in client.session


def test_tablet_pairing_pauses_after_five_wrong_codes(db):
    from apps.frontdesk import services as frontdesk

    for _ in range(5):
        assert frontdesk.connect("123456") is None

    assert frontdesk.pairing_paused()
    assert LoginThrottle.objects.get(key=frontdesk.PAIRING_KEY).locked_until
