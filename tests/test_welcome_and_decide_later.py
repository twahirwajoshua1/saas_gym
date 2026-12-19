"""
A member on their own phone is welcomed by name and does not retype their
details (decision 0046); somebody unsure can "decide at reception", and the
desk chooses the package with them.
"""

import uuid
from datetime import timedelta

import pytest
from django.urls import reverse
from django.utils import timezone

from apps.frontdesk import services as frontdesk
from apps.gyms.models import Role
from apps.members import services
from apps.members.models import SignUpKind
from apps.members.services import AlreadyMember, InvalidDetails, MemberDetails
from apps.modules import services as module_services
from apps.modules.catalog import ATTENDANCE_ACCESS, PAYMENTS_FINANCE

pytestmark = pytest.mark.django_db

COOKIE = "gymos_member"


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


@pytest.fixture
def monthly(alpha, pool):
    return services.create_package(
        by=alpha.assignment,
        name="Swim monthly",
        price_rwf=20000,
        services=[pool],
        duration_count=1,
        duration_unit="month",
    )


@pytest.fixture
def clarisse(alpha):
    return services.register_member(
        by=alpha.assignment, phone="0788111111", details=MemberDetails(full_name="Clarisse Mbabazi")
    )


def join_url(alpha):
    return reverse("members:join", args=[alpha.gym.public_id])


# --- Welcome back --------------------------------------------------------------------


def test_a_member_on_their_own_phone_is_welcomed_by_name(alpha, clarisse, client):
    client.cookies[COOKIE] = clarisse.card_token

    page = client.get(join_url(alpha)).content.decode()

    assert "Welcome, Clarisse." in page and 'name="full_name"' not in page


def test_a_stranger_sees_no_welcome_and_the_form_asks_for_details(alpha, clarisse, client):
    page = client.get(join_url(alpha)).content.decode()

    assert "Welcome back" not in page and 'name="full_name"' in page


def test_typing_somebodys_phone_number_never_welcomes_or_reveals_them(alpha, clarisse, client):
    page = client.get(join_url(alpha), {"phone": "0788111111", "full_name": "x"}).content.decode()

    assert "Clarisse" not in page


def test_a_card_from_another_gym_is_not_recognised_here(alpha, make_gym, clarisse, client):
    bravo = make_gym("Bravo Fitness", "0788000002", "Bosco Kamanzi")
    client.cookies[COOKIE] = clarisse.card_token

    page = client.get(reverse("members:join", args=[bravo.gym.public_id])).content.decode()

    assert "Welcome back" not in page and "Clarisse" not in page


def test_not_you_forgets_the_phone(alpha, clarisse, client):
    client.cookies[COOKIE] = clarisse.card_token

    answer = client.get(join_url(alpha), {"not_me": "1"})

    assert answer.status_code == 302
    assert not client.cookies[COOKIE].value


def test_a_member_buys_a_day_pass_without_typing_and_it_goes_on_their_own_record(
    alpha, desk, pool, clarisse, client
):
    client.cookies[COOKIE] = clarisse.card_token

    client.post(
        join_url(alpha),
        {
            "service": str(pool.public_id),
            "pay_method": "desk",
            "agrees": "on",
            "dob_day": "14",
            "dob_month": "3",
            "dob_year": "1996",
            "full_name": "Somebody Else",
            "phone": "0788999999",
        },
    )

    signup = services.waiting_signups(alpha.gym).get()
    assert signup.full_name == "Clarisse Mbabazi" and signup.phone == clarisse.person.phone


def test_a_known_member_choosing_a_package_is_sent_to_their_own_renewal(
    alpha, monthly, clarisse, client
):
    client.cookies[COOKIE] = clarisse.card_token

    answer = client.post(
        join_url(alpha), {"package": str(monthly.public_id), "pay_method": "desk", "agrees": "on"}
    )

    assert answer.status_code == 302 and "renew" in answer.url
    assert not services.waiting_signups(alpha.gym).exists()


# --- Decide at reception ---------------------------------------------------------------


def test_deciding_at_reception_signs_somebody_up_with_no_price_yet(alpha, monthly, client):
    client.post(
        join_url(alpha),
        {
            "later": "1",
            "full_name": "Grace Kamanzi",
            "phone": "0788222222",
            "pay_method": "desk",
            "agrees": "on",
            "dob_day": "14",
            "dob_month": "3",
            "dob_year": "1996",
        },
    )

    signup = services.waiting_signups(alpha.gym).get()
    assert signup.kind == SignUpKind.PACKAGE and signup.package is None and signup.price_rwf == 0


def test_deciding_later_cannot_be_paid_by_mobile_money(alpha):
    with pytest.raises(InvalidDetails):
        services.create_signup(
            alpha.gym,
            full_name="Grace Kamanzi",
            phone="0788222222",
            decide_later=True,
            pay_method="momo",
        )


def test_it_is_one_choice_not_two(alpha, monthly, client):
    client.post(
        join_url(alpha),
        {
            "later": "1",
            "package": str(monthly.public_id),
            "full_name": "Grace Kamanzi",
            "phone": "0788222222",
            "pay_method": "desk",
            "agrees": "on",
            "dob_day": "14",
            "dob_month": "3",
            "dob_year": "1996",
        },
    )

    assert not services.waiting_signups(alpha.gym).exists()


def accept(desk, signup, package_ref=None):
    return frontdesk.accept_signup(
        by=desk.assignment,
        signup=signup,
        branch=None,
        method="cash",
        amount_rwf=None,
        idempotency_key=uuid.uuid4(),
        package_ref=package_ref,
    )


def test_the_desk_chooses_the_package_and_takes_the_money(alpha, desk, monthly):
    signup = services.create_signup(
        alpha.gym,
        full_name="Grace Kamanzi",
        phone="0788222222",
        decide_later=True,
        pay_method="desk",
    )

    done = accept(desk, signup, monthly.public_id)

    assert done.payment.amount_rwf == 20000 and done.label == "Swim monthly"
    assert services.current_membership(done.member) is not None


def test_the_desk_cannot_accept_without_choosing(alpha, desk, monthly):
    signup = services.create_signup(
        alpha.gym,
        full_name="Grace Kamanzi",
        phone="0788222222",
        decide_later=True,
    )

    with pytest.raises(InvalidDetails):
        accept(desk, signup)


def test_a_package_from_another_gym_cannot_be_chosen_at_the_desk(alpha, desk, make_gym):
    bravo = make_gym("Bravo Fitness", "0788000002", "Bosco Kamanzi")
    theirs = services.create_package(
        by=bravo.assignment,
        name="Theirs",
        price_rwf=1000,
        duration_count=1,
        duration_unit="month",
    )
    signup = services.create_signup(
        alpha.gym,
        full_name="Grace Kamanzi",
        phone="0788222222",
        decide_later=True,
    )

    with pytest.raises(InvalidDetails):
        accept(desk, signup, theirs.public_id)


def test_the_desk_screen_asks_which_package_for_an_undecided_sign_up(alpha, desk, monthly, sign_in):
    signup = services.create_signup(
        alpha.gym,
        full_name="Grace Kamanzi",
        phone="0788222222",
        decide_later=True,
    )
    client = sign_in(desk)

    page = client.get(reverse("frontdesk:signup_accept", args=[signup.public_id])).content.decode()

    assert (
        "Which package?" in page
        and "Swim monthly" in page
        and "Swim monthly · 20,000 RWF" in page
        and "To be chosen at reception · 0" not in page
    )


def test_somebody_already_a_member_cannot_decide_later_as_a_new_sign_up(alpha, clarisse):
    with pytest.raises(AlreadyMember):
        services.create_signup(
            alpha.gym,
            full_name="Clarisse Mbabazi",
            phone="0788111111",
            decide_later=True,
        )


# --- How long it has been ----------------------------------------------------------------


def checked_in(alpha, member, days_ago):
    from apps.attendance.models import CheckIn
    from apps.gyms.models import Branch

    return CheckIn.objects.create(
        gym=alpha.gym,
        member=member,
        branch=Branch.objects.for_gym(alpha.gym).first(),
        checked_in_on=timezone.localdate() - timedelta(days=days_ago),
    )


def test_somebody_who_never_visited_is_welcomed_but_not_welcomed_back(alpha, clarisse, client):
    client.cookies[COOKIE] = clarisse.card_token

    page = client.get(join_url(alpha)).content.decode()

    assert "Welcome, Clarisse." in page and "Welcome back" not in page and "a while" not in page


def test_somebody_who_came_lately_is_welcomed_back_without_a_number(alpha, clarisse, client):
    checked_in(alpha, clarisse, 3)
    client.cookies[COOKIE] = clarisse.card_token

    page = client.get(join_url(alpha)).content.decode()

    assert "Welcome back, Clarisse." in page and "a while" not in page


def test_somebody_away_for_weeks_is_told_how_long(alpha, clarisse, client):
    checked_in(alpha, clarisse, 25)
    client.cookies[COOKIE] = clarisse.card_token

    page = client.get(join_url(alpha)).content.decode()

    assert "Welcome back, Clarisse." in page and "been a while: 3 weeks" in page


@pytest.mark.parametrize(
    ("days", "expected"),
    [(13, "back"), (14, "while"), (59, "while"), (60, "while")],
)
def test_the_greeting_changes_at_fourteen_days(alpha, clarisse, days, expected):
    checked_in(alpha, clarisse, days)

    assert services.greeting_for(clarisse).kind == expected


def test_after_two_months_it_counts_months(alpha, clarisse):
    checked_in(alpha, clarisse, 95)

    greeting = services.greeting_for(clarisse)

    assert (greeting.amount, greeting.unit) == (3, "month")


def test_the_booking_pages_greet_the_same_way(alpha, clarisse, client):
    from apps.modules.catalog import TRAINING_CLASSES

    module_services.enable_module(gym=alpha.gym, code=TRAINING_CLASSES)
    checked_in(alpha, clarisse, 30)
    client.cookies[COOKIE] = clarisse.card_token

    page = client.get(reverse("members:join", args=[alpha.gym.public_id])).content.decode()

    assert "a while: 4 weeks" in page
