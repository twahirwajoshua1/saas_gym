"""
Signing up on the phone for a day pass (decision 0044): the same short form,
paid at reception or by mobile money, and the desk's one Accept does the rest.
"""

import uuid

import pytest
from django.urls import reverse

from apps.billing import services as billing
from apps.gyms.models import Role
from apps.members import services
from apps.members.models import Member, SignUpKind
from apps.members.services import AlreadyMember, InvalidDetails, MemberDetails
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
def desk(alpha, add_staff):
    return add_staff(alpha.gym, "0788000007", Role.RECEPTIONIST, "Gisele Mugwaneza")


@pytest.fixture
def pool(alpha):
    return services.create_service(by=alpha.assignment, name="Swimming", price_rwf=3000)


def sign_up(alpha, service, phone="0788111111", name="Grace Kamanzi"):
    return services.create_signup(
        alpha.gym, full_name=name, phone=phone, service=service, pay_method="desk"
    )


def accept(desk, signup, method="cash"):
    from apps.frontdesk import services as frontdesk

    return frontdesk.accept_signup(
        by=desk.assignment,
        signup=signup,
        branch=None,
        method=method,
        amount_rwf=None,
        idempotency_key=uuid.uuid4(),
    )


def test_a_day_pass_sign_up_keeps_what_they_asked_for_and_its_price(alpha, pool):
    signup = sign_up(alpha, pool)

    assert signup.kind == SignUpKind.DAY_PASS
    assert signup.package is None and signup.service == pool
    assert signup.price_rwf == 3000 and "Swimming" in signup.package_name


def test_something_the_gym_does_not_sell_cannot_be_asked_for(alpha, make_gym, pool):
    bravo = make_gym("Bravo Fitness", "0788000002", "Bosco Kamanzi")
    theirs = services.create_service(by=bravo.assignment, name="Sauna", price_rwf=2000)
    archived = services.create_service(by=alpha.assignment, name="Water", price_rwf=500)
    services.set_service_active(by=alpha.assignment, service=archived, active=False)

    for wrong in (theirs, archived):
        with pytest.raises(InvalidDetails):
            sign_up(alpha, wrong)


def test_it_must_be_a_package_or_a_service_never_neither(alpha):
    with pytest.raises(InvalidDetails):
        services.create_signup(alpha.gym, full_name="Grace Kamanzi", phone="0788111111")


def test_somebody_who_is_already_a_member_may_still_buy_a_day_pass(alpha, pool):
    services.register_member(
        by=alpha.assignment, phone="0788111111", details=MemberDetails(full_name="Grace Kamanzi")
    )

    assert sign_up(alpha, pool).kind == SignUpKind.DAY_PASS


def test_the_desk_accepting_takes_the_whole_price_and_makes_the_member(alpha, desk, pool):
    done = accept(desk, sign_up(alpha, pool))

    assert done.is_new_member and done.member.full_name == "Grace Kamanzi"
    assert done.payment.amount_rwf == 3000
    assert billing.outstanding_on(done.invoice) == 0


def test_accepting_for_a_known_phone_uses_the_record_they_already_have(alpha, desk, pool):
    known = services.register_member(
        by=alpha.assignment, phone="0788111111", details=MemberDetails(full_name="Grace K.")
    )

    done = accept(desk, sign_up(alpha, pool))

    assert done.member == known and not done.is_new_member
    assert Member.objects.for_gym(alpha.gym).count() == 1


def test_a_sign_up_is_accepted_once(alpha, desk, pool):
    signup = sign_up(alpha, pool)
    accept(desk, signup)

    with pytest.raises(InvalidDetails):
        accept(desk, signup)


def test_only_front_desk_staff_can_accept(alpha, pool, add_staff):
    from django.core.exceptions import PermissionDenied

    trainer = add_staff(alpha.gym, "0788000009", Role.TRAINER, "Eric Habimana")

    with pytest.raises(PermissionDenied):
        accept(trainer, sign_up(alpha, pool))


def test_a_package_sign_up_still_refuses_a_member_who_is_already_here(alpha, pool):
    package = services.create_package(
        by=alpha.assignment,
        name="Swim monthly",
        price_rwf=20000,
        services=[pool],
        duration_count=1,
        duration_unit="month",
    )
    services.register_member(
        by=alpha.assignment, phone="0788111111", details=MemberDetails(full_name="Grace Kamanzi")
    )

    with pytest.raises(AlreadyMember):
        services.create_signup(
            alpha.gym, full_name="Grace Kamanzi", phone="0788111111", package=package
        )


def test_the_desk_screen_accepts_a_day_pass_and_shows_the_receipt(alpha, desk, pool, sign_in):
    signup = sign_up(alpha, pool)
    client = sign_in(desk)

    page = client.get(reverse("frontdesk:signup_accept", args=[signup.public_id])).content.decode()
    assert "Swimming, day pass" in page and "Take the money" in page

    answer = client.post(
        reverse("frontdesk:signup_accept", args=[signup.public_id]),
        {"pay_now": "full", "method": "cash", "idempotency_key": str(uuid.uuid4())},
    )

    assert answer.status_code == 302 and "/receipts/" in answer.url or "receipt" in answer.url


# --- The joining page: a tapped day pass, and the phone's cards ----------------


def test_the_join_page_offers_a_day_pass_button_and_phone_cards(alpha, pool, client):
    page = client.get(reverse("members:join", args=[alpha.gym.public_id])).content.decode()

    assert f'data-pick-service="{pool.public_id}"' in page
    assert 'class="jm"' in page and "One session" in page  # the menu by length (0057)
    assert "js/join-menu" in page


def test_the_form_signs_somebody_up_for_a_day_pass(alpha, pool, client):
    answer = client.post(
        reverse("members:join", args=[alpha.gym.public_id]),
        {
            "full_name": "Grace Kamanzi",
            "phone": "0788111111",
            "service": str(pool.public_id),
            "pay_method": "desk",
            "agrees": "on",
            "dob_day": "14",
            "dob_month": "3",
            "dob_year": "1996",
        },
    )

    assert answer.status_code == 302
    signup = services.waiting_signups(alpha.gym).get()
    assert signup.kind == SignUpKind.DAY_PASS and signup.service == pool


def test_choosing_nothing_is_refused_and_so_is_choosing_two(alpha, pool, client):
    package = services.create_package(
        by=alpha.assignment,
        name="Swim monthly",
        price_rwf=20000,
        services=[pool],
        duration_count=1,
        duration_unit="month",
    )
    base = {
        "full_name": "Grace Kamanzi",
        "phone": "0788111111",
        "pay_method": "desk",
        "agrees": "on",
        "dob_day": "14",
        "dob_month": "3",
        "dob_year": "1996",
    }
    url = reverse("members:join", args=[alpha.gym.public_id])

    nothing = client.post(url, base)
    both = client.post(
        url, {**base, "service": str(pool.public_id), "package": str(package.public_id)}
    )

    assert nothing.status_code == 200 and both.status_code == 200
    assert not services.waiting_signups(alpha.gym).exists()
