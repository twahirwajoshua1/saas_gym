"""The platform administrator's authenticator code (decision 0053, question 8)."""

import time

import pytest
from django.core.management import call_command
from django.urls import reverse

from apps.accounts import two_step
from apps.accounts.models import SignInCode, User
from tests.conftest import TEST_PASSWORD

pytestmark = pytest.mark.django_db

RFC_SECRET = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"  # "12345678901234567890"


def test_codes_match_the_published_standard():
    # RFC 6238, appendix B (SHA-1), last 6 of the 8 digits.
    assert two_step.code_for(RFC_SECRET, 59 // 30) == "287082"
    assert two_step.code_for(RFC_SECRET, 1111111109 // 30) == "081804"
    assert two_step.code_for(RFC_SECRET, 2000000000 // 30) == "279037"


@pytest.fixture
def admin(make_gym):
    staff = make_gym("Platform Home", "0788000099", owner_name="Platform Admin")
    User.objects.filter(pk=staff.user.pk).update(is_staff=True)
    return User.objects.get(pk=staff.user.pk)


def with_code(user) -> SignInCode:
    row = two_step.start_setup(user)
    assert two_step.confirm_setup(user, two_step.code_for(row.secret, two_step.current_step() - 1))
    row.refresh_from_db()
    return row


def sign_in(client, user):
    return client.post(
        reverse("accounts:login"), {"username": user.username, "password": TEST_PASSWORD}
    )


def test_after_the_password_platform_staff_need_the_code(client, admin):
    row = with_code(admin)

    response = sign_in(client, admin)
    assert response["Location"] == reverse("accounts:sign_in_code")
    assert "_auth_user_id" not in client.session  # not signed in yet

    wrong = client.post(reverse("accounts:sign_in_code"), {"code": "000000"})
    assert "not right" in wrong.content.decode()
    right = two_step.code_for(row.secret, two_step.current_step())
    client.post(reverse("accounts:sign_in_code"), {"code": right})
    assert client.session["_auth_user_id"] == str(admin.pk)


def test_a_code_works_only_once(admin):
    row = with_code(admin)
    code = two_step.code_for(row.secret, two_step.current_step())
    assert two_step.check(admin, code)
    assert not two_step.check(admin, code)


def test_five_wrong_codes_send_you_back_to_the_password(client, admin):
    with_code(admin)
    sign_in(client, admin)
    for _ in range(5):
        response = client.post(reverse("accounts:sign_in_code"), {"code": "000000"})
    assert response["Location"] == reverse("accounts:login")
    assert client.get(reverse("accounts:sign_in_code"))["Location"] == reverse("accounts:login")


def test_gym_staff_and_unset_accounts_are_not_asked(client, make_gym, admin):
    owner = make_gym("Alpha Fitness", "0788000001")
    assert sign_in(client, owner.user)["Location"] != reverse("accounts:sign_in_code")
    client.logout()
    assert sign_in(client, admin)["Location"] != reverse("accounts:sign_in_code")  # not set up


def test_setup_needs_a_right_code_before_it_counts(client, admin):
    client.force_login(admin)
    page = client.get(reverse("accounts:code_setup")).content.decode()
    assert "<svg" in page and not two_step.is_on(admin)

    client.post(reverse("accounts:code_setup"), {"code": "123456"})
    assert not two_step.is_on(admin)
    secret = SignInCode.objects.get(user=admin).secret
    client.post(
        reverse("accounts:code_setup"), {"code": two_step.code_for(secret, two_step.current_step())}
    )
    assert two_step.is_on(admin)


def test_a_lost_phone_is_removed_on_the_server(admin):
    with_code(admin)
    call_command("remove_sign_in_code", admin.username)
    assert not two_step.is_on(admin)


def test_the_slow_clock_window_is_one_step(admin):
    row = with_code(admin)
    old = two_step.code_for(row.secret, two_step.current_step(time.time() - 120))
    assert not two_step.check(admin, old)
