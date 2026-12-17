"""
Signing up on your own phone.

Nothing is a membership until somebody pays. The page shows what the gym
offers, then three steps; the person is put on the desk's list, saying how
they will pay. "I have paid" (mobile money) is only what they say: the
receptionist checks the money arrived and takes it in, and the membership
starts then. That is the honest order while the system cannot take money.
"""

import pytest
from django.urls import reverse

from apps.billing.models import Invoice, Payment
from apps.gyms.models import Role
from apps.members import services
from apps.members.models import Member, Membership, SignUp, SignUpStatus
from apps.members.services import MemberDetails
from apps.modules import services as module_services
from apps.modules.catalog import ATTENDANCE_ACCESS, PAYMENTS_FINANCE

pytestmark = pytest.mark.django_db


@pytest.fixture
def gym(make_gym):
    staff = make_gym("Umucyo Wellness", "0788000001", "Aline Uwase")
    for code in (PAYMENTS_FINANCE, ATTENDANCE_ACCESS):
        module_services.enable_module(gym=staff.gym, code=code)
    return staff


@pytest.fixture
def gym_service(gym):
    return services.create_service(by=gym.assignment, name="Gym", price_rwf=5000)


@pytest.fixture
def monthly(gym, gym_service):
    return services.create_package(
        by=gym.assignment,
        name="Gym, monthly",
        price_rwf=50000,
        services=[gym_service],
        duration_count=1,
        duration_unit="month",
    )


@pytest.fixture
def desk(gym, add_staff):
    return add_staff(gym.gym, "0788000007", Role.RECEPTIONIST, "Gisele Mugwaneza")


def join_form(monthly, **extra):
    form = {
        "full_name": "Grace Kamanzi",
        "phone": "0788123456",
        "gender": "female",
        "dob_day": "14",
        "dob_month": "3",
        "dob_year": "1996",
        "emergency_contact_name": "Jeanne Kamanzi",
        "emergency_contact_phone": "0788765432",
        "package": str(monthly.public_id),
        "pay_method": "desk",
        "agrees": "on",
    }
    form.update(extra)
    return form


# --- The public page ---------------------------------------------------------


def test_the_sign_up_page_is_open_to_anybody_and_lists_what_is_on_sale(gym, monthly, client):
    page = client.get(reverse("members:join", args=[gym.gym.public_id])).content.decode()

    # What the gym offers comes first, with prices; then the steps.
    assert "Join Umucyo Wellness" in page
    assert "50,000" in page and "Monthly" in page
    assert "Step 1 of 3" in page and "How will you pay?" in page
    # One agreement, no offers box, no branch question.
    assert "terms and privacy notice" in page
    assert "wants_messages" not in page and "Which one will you use?" not in page


def test_filling_it_in_makes_nobody_a_member(gym, monthly, client):
    response = client.post(
        reverse("members:join", args=[gym.gym.public_id]), join_form(monthly), follow=True
    )

    page = response.content.decode()
    signup = SignUp.objects.get()
    assert signup.status == SignUpStatus.WAITING
    assert "give your name" in page and signup.code not in page  # no code to remember
    assert signup.phone == "+250788123456"
    assert str(signup.date_of_birth) == "1996-03-14"
    assert signup.package_name == "Gym, monthly" and signup.price_rwf == 50000
    assert signup.wants_messages is False  # it was not ticked
    assert not Member.objects.exists()
    assert not Membership.objects.exists()


def test_offers_cannot_be_agreed_to_when_joining(gym, monthly, client):
    """Consent to offers is the member's own switch in their app, never part of joining."""
    client.post(
        reverse("members:join", args=[gym.gym.public_id]),
        join_form(monthly, wants_messages="on"),
    )

    assert SignUp.objects.get().wants_messages is False


def test_a_date_that_does_not_exist_is_refused(gym, monthly, client):
    page = client.post(
        reverse("members:join", args=[gym.gym.public_id]),
        join_form(monthly, dob_day="31", dob_month="2"),
    ).content.decode()
    assert "does not exist" in page and not SignUp.objects.exists()


def test_the_needed_agreement_cannot_be_skipped(gym, monthly, client):
    form = join_form(monthly)
    del form["agrees"]

    response = client.post(reverse("members:join", args=[gym.gym.public_id]), form)

    assert response.status_code == 200
    assert not SignUp.objects.exists()


def test_filling_it_in_twice_shows_the_first_code_again(gym, monthly, client):
    url = reverse("members:join", args=[gym.gym.public_id])
    client.post(url, join_form(monthly))

    client.post(url, join_form(monthly), follow=True)

    assert SignUp.objects.count() == 1


def test_somebody_who_is_already_a_member_is_sent_to_reception(gym, monthly, client):
    services.register_member(
        by=gym.assignment,
        phone="0788123456",
        details=MemberDetails(full_name="Grace Kamanzi"),
    )

    page = client.post(
        reverse("members:join", args=[gym.gym.public_id]), join_form(monthly)
    ).content.decode()

    assert "already a member" in page
    assert not SignUp.objects.exists()


def test_another_gyms_package_cannot_be_chosen(gym, monthly, make_gym, client):
    other = make_gym("Bravo Fitness", "0788000002", "Bosco Kamanzi")
    their_service = services.create_service(by=other.assignment, name="Gym", price_rwf=5000)
    theirs = services.create_package(
        by=other.assignment,
        name="Theirs",
        price_rwf=1000,
        services=[their_service],
        duration_count=1,
        duration_unit="month",
    )

    response = client.post(
        reverse("members:join", args=[gym.gym.public_id]),
        join_form(monthly, package=str(theirs.public_id)),
    )

    assert response.status_code == 200
    assert not SignUp.objects.exists()


def test_a_closed_gym_has_no_sign_up_page(gym, monthly, client):
    gym.gym.is_active = False
    gym.gym.save()

    assert client.get(reverse("members:join", args=[gym.gym.public_id])).status_code == 404


# --- The desk ----------------------------------------------------------------


def waiting_signup(gym, monthly):
    return services.create_signup(
        gym.gym,
        full_name="Grace Kamanzi",
        phone="0788123456",
        package=monthly,
        date_of_birth=None,
        wants_messages=True,
    )


def test_the_desk_sees_who_is_waiting_to_pay(gym, monthly, desk, sign_in):
    signup = waiting_signup(gym, monthly)

    page = sign_in(desk).get(reverse("frontdesk:desk")).content.decode()

    assert "Pays at reception" in page
    assert "Grace Kamanzi" in page and signup.code not in page
    assert "Record payment" in page


def test_taking_the_money_registers_the_member_and_starts_the_membership(
    gym, monthly, desk, sign_in
):
    signup = waiting_signup(gym, monthly)
    client = sign_in(desk)

    response = client.post(
        reverse("frontdesk:signup_accept", args=[signup.public_id]),
        {
            "pay_now": "full",
            "method": "cash",
            "idempotency_key": "11111111-1111-4111-8111-111111111111",
        },
        follow=True,
    )

    assert response.status_code == 200
    member = Member.objects.get()
    assert member.full_name == "Grace Kamanzi"
    assert Membership.objects.get().member_id == member.pk
    assert Payment.objects.get().amount_rwf == 50000
    assert Invoice.objects.count() == 1
    signup.refresh_from_db()
    assert signup.status == SignUpStatus.JOINED
    assert signup.member_id == member.pk


def test_the_same_sign_up_cannot_be_paid_for_twice(gym, monthly, desk, sign_in):
    signup = waiting_signup(gym, monthly)
    client = sign_in(desk)
    form = {
        "pay_now": "full",
        "method": "cash",
        "idempotency_key": "22222222-2222-4222-8222-222222222222",
    }
    client.post(reverse("frontdesk:signup_accept", args=[signup.public_id]), form)

    client.post(reverse("frontdesk:signup_accept", args=[signup.public_id]), form, follow=True)

    assert Member.objects.count() == 1
    assert Membership.objects.count() == 1
    assert Payment.objects.count() == 1


def test_somebody_who_never_came_is_taken_off_the_list(gym, monthly, desk, sign_in):
    signup = waiting_signup(gym, monthly)

    sign_in(desk).post(reverse("frontdesk:signup_drop", args=[signup.public_id]))

    signup.refresh_from_db()
    assert signup.status == SignUpStatus.DROPPED
    assert not Member.objects.exists()


def test_another_gym_never_sees_the_sign_up(gym, monthly, make_gym, sign_in):
    waiting_signup(gym, monthly)
    other = make_gym("Bravo Fitness", "0788000002", "Bosco Kamanzi")
    module_services.enable_module(gym=other.gym, code=PAYMENTS_FINANCE)
    module_services.enable_module(gym=other.gym, code=ATTENDANCE_ACCESS)

    page = sign_in(other).get(reverse("frontdesk:desk")).content.decode()

    assert "Grace Kamanzi" not in page


def test_with_several_branches_the_member_joins_at_the_desk_that_takes_the_money(
    gym, monthly, sign_in, add_staff
):
    """Nobody is asked which branch: they may use any. The desk's branch is recorded."""
    from apps.gyms import services as gym_services

    kacyiru = gym_services.create_branch(by=gym.assignment, name="Kacyiru")
    there = add_staff(gym.gym, "0788000071", Role.RECEPTIONIST, "Desk Kacyiru", branch=kacyiru)
    signup = waiting_signup(gym, monthly)

    sign_in(there).post(
        reverse("frontdesk:signup_accept", args=[signup.public_id]),
        {
            "pay_now": "full",
            "method": "cash",
            "idempotency_key": "44444444-4444-4444-8444-444444444444",
        },
    )

    assert Member.objects.get().branch_id == kacyiru.pk


def test_the_branch_they_picked_is_where_they_are_registered(gym, monthly, desk, sign_in):
    from apps.gyms import services as gym_services

    kacyiru = gym_services.create_branch(by=gym.assignment, name="Kacyiru")
    signup = services.create_signup(
        gym.gym,
        full_name="Grace Kamanzi",
        phone="0788123456",
        package=monthly,
        branch=kacyiru,
    )

    sign_in(desk).post(
        reverse("frontdesk:signup_accept", args=[signup.public_id]),
        {
            "pay_now": "full",
            "method": "cash",
            "idempotency_key": "33333333-3333-4333-8333-333333333333",
        },
    )

    assert Member.objects.get().branch_id == kacyiru.pk


# --- Paying by mobile money ---------------------------------------------------


def test_mobile_money_shows_the_gyms_code_with_the_amount(gym, monthly, client):
    from apps.members import portal

    portal.update_settings(by=gym.assignment, momo_dial="*182*8*1*123456*{amount}#")
    page = client.post(
        reverse("members:join", args=[gym.gym.public_id]),
        join_form(monthly, pay_method="momo"),
        follow=True,
    ).content.decode()
    assert "*182*8*1*123456*50000#" in page and "I have paid" in page


def test_airtel_is_only_offered_when_the_gym_gave_its_code(gym, monthly, client):
    from apps.members import portal

    url = reverse("members:join", args=[gym.gym.public_id])
    assert 'value="airtel"' not in client.get(url).content.decode()
    portal.update_settings(by=gym.assignment, airtel_dial="*500*1*777*{amount}#")
    assert 'value="airtel"' in client.get(url).content.decode()


def test_i_have_paid_records_no_payment_and_makes_nobody_a_member(
    gym, monthly, client, desk, sign_in
):
    from apps.members import portal

    portal.update_settings(by=gym.assignment, momo_dial="*182*8*1*123456*{amount}#")
    client.post(
        reverse("members:join", args=[gym.gym.public_id]), join_form(monthly, pay_method="momo")
    )
    signup = SignUp.objects.get()
    joined = reverse("members:joined", args=[gym.gym.public_id, signup.public_id])

    page = client.post(joined, {"paid": "yes"}, follow=True).content.decode()

    signup.refresh_from_db()
    assert signup.says_paid_at is not None and "checking your payment" in page
    assert not Payment.objects.exists() and not Member.objects.exists()
    desk_page = sign_in(desk).get(reverse("frontdesk:desk")).content.decode()
    assert "Says paid by MTN MoMo" in desk_page


def test_the_terms_page_shows_the_default_or_the_gyms_own(gym, client):
    from apps.members import portal

    url = reverse("members:join_terms", args=[gym.gym.public_id])
    assert "Your personal data" in client.get(url).content.decode()
    portal.update_settings(by=gym.assignment, terms_text="Our own rules.")
    assert "Our own rules." in client.get(url).content.decode()
