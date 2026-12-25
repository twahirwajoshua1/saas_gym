"""Community, stage 1: date of birth, the parent's tick, who may enter, names, gyms, the finder."""

from datetime import date, timedelta

import pytest
from django.core.exceptions import PermissionDenied
from django.urls import NoReverseMatch, reverse
from django.utils import timezone

from apps.community import services as community
from apps.community.models import GymLink, Profile, ProfileKind
from apps.gyms.models import PublicListing, Role
from apps.members import portal as member_portal
from apps.members import services as member_services
from apps.members.models import Member, SignUp
from apps.members.services import InvalidDetails
from apps.modules import services as module_services
from tests.community_support import (
    ADULT,
    TEEN,
    coach_of,
    community_gym,
    into_community,
    member_of,
    monthly,
    url,
)

pytestmark = pytest.mark.django_db


@pytest.fixture
def alpha(make_gym):
    return community_gym(make_gym)


@pytest.fixture
def bravo(make_gym):
    return community_gym(make_gym, "Bravo Fitness", "0788000002")


def join_form(package, **extra):
    form = {
        "full_name": "Grace Kamanzi",
        "phone": "0788123456",
        "package": str(package.public_id),
        "pay_method": "desk",
        "agrees": "on",
        "dob_day": "14",
        "dob_month": "3",
        "dob_year": "1996",
    }
    form.update(extra)
    return form


# --- Date of birth is required on all three forms ---


def test_the_phone_sign_up_needs_a_date_of_birth(alpha, client):
    package = monthly(alpha)
    form = join_form(package)
    for part in ("dob_day", "dob_month", "dob_year"):
        del form[part]

    client.post(reverse("members:join", args=[alpha.gym.public_id]), form)

    assert not SignUp.objects.exists()


def test_the_phone_sign_up_keeps_the_date_of_birth(alpha, client):
    client.post(reverse("members:join", args=[alpha.gym.public_id]), join_form(monthly(alpha)))

    assert SignUp.objects.get().date_of_birth == date(1996, 3, 14)


def test_the_booking_form_needs_a_date_of_birth():
    from apps.memberapp.forms import PhoneBookingForm

    data = {"full_name": "A B", "phone": "0788111111", "pay_method": "desk", "agrees": "on"}
    form = PhoneBookingForm(data, pay_methods=[("desk", "At reception")])
    assert not form.is_valid() and "dob_year" in form.errors

    data |= {"dob_day": "1", "dob_month": "2", "dob_year": "1990"}
    assert PhoneBookingForm(data, pay_methods=[("desk", "At reception")]).is_valid()


def test_the_reception_form_needs_a_date_of_birth(alpha, sign_in):
    client = sign_in(alpha)

    refused = client.post(
        reverse("members:member_register"), {"full_name": "No Birthday", "phone": "0788111222"}
    )

    assert "Enter the date of birth." in refused.content.decode()
    assert not Member.objects.for_gym(alpha.gym).filter(full_name="No Birthday").exists()


# --- The parent's tick ---


def test_the_tick_is_shown_only_to_somebody_under_18(alpha, client):
    package = monthly(alpha)
    teen_year = str(TEEN.year)
    teen = join_form(package, dob_year=teen_year, agrees="")  # not agreed: the page comes back
    adult = join_form(package, agrees="")

    teen_page = client.post(reverse("members:join", args=[alpha.gym.public_id]), teen)
    adult_page = client.post(reverse("members:join", args=[alpha.gym.public_id]), adult)

    assert "data-parent-tick >" in teen_page.content.decode()
    assert "data-parent-tick hidden>" in adult_page.content.decode()


def test_the_phone_tick_is_kept_for_a_teen_and_ignored_for_an_adult(alpha, client):
    package = monthly(alpha)
    join = reverse("members:join", args=[alpha.gym.public_id])
    client.post(join, join_form(package, dob_year=str(TEEN.year), parent_consent="on"))
    client.post(join, join_form(package, phone="0788123457", parent_consent="on"))

    teen, adult = (
        SignUp.objects.get(phone="+250788123456"),
        SignUp.objects.get(phone="+250788123457"),
    )
    assert teen.parent_consent is True
    assert adult.parent_consent is False


def test_the_tick_goes_from_the_sign_up_to_the_member(alpha):
    signup = member_services.create_signup(
        alpha.gym,
        full_name="Young Person",
        phone="0788222111",
        package=monthly(alpha),
        date_of_birth=TEEN,
        parent_consent=True,
    )

    member = member_services.register_from_signup(by=alpha.assignment, signup=signup)

    assert member.parent_consent is True and member.date_of_birth == TEEN


def test_the_receptionist_ticks_for_a_teen_through_the_form(alpha, sign_in):
    client = sign_in(alpha)

    client.post(
        reverse("members:member_register"),
        {
            "full_name": "Young Person",
            "phone": "0788222111",
            "date_of_birth": TEEN.isoformat(),
            "parent_consent": "on",
        },
    )

    assert Member.objects.for_gym(alpha.gym).get(full_name="Young Person").parent_consent is True


# --- What each age may do ---


def teen_profile(consent):
    return Profile(birth_date=TEEN, parent_consent=consent)


def test_a_teen_without_consent_may_look_but_not_take_part():
    profile = teen_profile(False)
    assert not community.can_take_part(profile)
    with pytest.raises(PermissionDenied):
        community.require_taking_part(profile)


def test_a_teen_with_consent_may_do_everything_an_adult_may():
    profile = teen_profile(True)
    assert community.can_take_part(profile)
    community.require_taking_part(profile)


def test_an_adult_may_take_part_and_a_blocked_person_may_not():
    assert community.can_take_part(Profile(birth_date=ADULT))
    with pytest.raises(PermissionDenied):
        community.require_taking_part(Profile(birth_date=ADULT, posting_blocked=True))


def test_somebody_turns_adult_on_the_18th_birthday_with_no_job_to_run():
    born = date(2008, 6, 15)
    profile = Profile(birth_date=born)
    assert community.is_minor(profile, today=date(2026, 6, 14))
    assert not community.is_minor(profile, today=date(2026, 6, 15))
    assert not Profile(birth_date=None).birth_date  # unknown counts as adult
    assert not community.is_minor(Profile(birth_date=None))


# --- Who may enter ---


def test_somebody_who_never_paid_cannot_enter(alpha, client):
    member = member_of(alpha, "0788111111", paid=False)

    page = client.get(url("home", member))

    assert "almost ready" in page.content.decode()
    assert not Profile.objects.exists()


def test_a_paying_member_enters_and_first_chooses_a_name(alpha, client):
    member = member_of(alpha, "0788111111")

    first = client.get(url("home", member))

    assert first.status_code == 302 and first.url == url("welcome", member)
    assert Profile.objects.get().kind == ProfileKind.MEMBER


def test_a_member_whose_package_ended_still_enters(alpha, client):
    member = member_of(alpha, "0788111111")
    from apps.members.models import Membership

    Membership.objects.for_gym(alpha.gym).update(
        end_date=timezone.localdate() - timedelta(days=30),
        start_date=timezone.localdate() - timedelta(days=60),
    )

    assert client.get(url("home", member)).status_code == 302  # to the welcome page, not closed


def test_community_is_a_404_for_a_gym_that_has_it_switched_off(make_gym, client):
    off = community_gym(make_gym, "Quiet Gym", "0788000009", community=False)
    member = member_of(off, "0788111111")

    assert client.get(url("home", member)).status_code == 404


def test_a_card_that_does_not_exist_is_a_404(client):
    response = client.get(reverse("community:m_home", args=["x" * 40]))
    assert response.status_code == 404


def test_a_member_without_a_birthday_goes_straight_in(alpha, client):
    """Decision 0060: the community never asks; a missing birthday waits in the profile."""
    member = member_of(alpha, "0788111111", born=None)

    assert client.get(url("home", member)).url == url("welcome", member)  # just the name
    with pytest.raises(NoReverseMatch):
        url("birth", member)


def test_a_birthday_added_in_the_profile_reaches_the_community_with_the_parents_tick(alpha, client):
    member = member_of(alpha, "0788111111", born=None)
    client.post(
        reverse("memberapp:profile", args=[member.card_token]),
        {
            "action": "details",
            "dob_day": "1",
            "dob_month": "6",
            "dob_year": str(TEEN.year),
            "parent_consent": "on",
        },
    )
    member.refresh_from_db()
    assert member.date_of_birth == date(TEEN.year, 6, 1) and member.parent_consent is True

    client.get(url("home", member))  # entering the community copies it from the gym's record
    assert Profile.objects.get().parent_consent is True


def test_a_trainer_who_is_also_a_member_has_two_separate_profiles(
    alpha, add_staff, sign_in, client
):
    trainer = coach_of(add_staff, alpha, "0788333333")
    member = member_of(alpha, "0788333333", name="Coach Eric")  # the same person, now a member too

    client.get(url("home", member))
    sign_in(trainer)
    client.get(reverse("community:s_home"))

    kinds = sorted(Profile.objects.values_list("kind", flat=True))
    assert kinds == ["member", "trainer"]
    assert Profile.objects.values("person").distinct().count() == 1


def test_only_a_trainer_uses_the_community_from_the_staff_side(alpha, add_staff, sign_in):
    receptionist = add_staff(alpha.gym, "0788444444", Role.RECEPTIONIST)
    client = sign_in(receptionist)

    assert client.get(reverse("community:s_home")).status_code == 403


def test_a_coach_enters_with_their_staff_login(alpha, add_staff, sign_in):
    trainer = coach_of(add_staff, alpha, "0788333333")
    client = sign_in(trainer)

    response = client.get(reverse("community:s_home"))

    assert response.status_code == 302 and response.url == reverse("community:s_welcome")
    assert Profile.objects.get().kind == ProfileKind.TRAINER


# --- Names ---


@pytest.mark.parametrize(
    "name", ["ab", "x" * 31, "Has Space", "dash-ed", "émile", "", "admin", "Coach"]
)
def test_bad_usernames_are_refused(name):
    with pytest.raises(InvalidDetails):
        community.clean_username(name)


def test_a_good_username_is_lowercased():
    assert community.clean_username("  Grace_K.77 ") == "grace_k.77"


def test_a_username_is_unique(alpha, client):
    one = member_of(alpha, "0788111111")
    two = member_of(alpha, "0788111112", name="Second Person")
    into_community(client, one, "grace")
    client.get(url("home", two))

    refused = client.post(url("welcome", two), {"username": "GRACE"})

    assert "already uses that name" in refused.content.decode()
    assert Profile.objects.filter(username="grace").count() == 1


# --- Gym links ---


def test_a_gym_link_is_made_only_from_that_gyms_own_card(alpha, bravo, client):
    here = member_of(alpha, "0788111111")
    there = member_of(bravo, "0788111111", name="Grace at Bravo")  # same person, other gym

    client.get(url("home", here))
    profile = Profile.objects.get()
    assert set(GymLink.objects.values_list("gym_id", flat=True)) == {alpha.gym.id}

    client.get(url("home", there))
    assert Profile.objects.count() == 1  # one member profile for the person
    assert set(GymLink.objects.filter(profile=profile).values_list("gym_id", flat=True)) == {
        alpha.gym.id,
        bravo.gym.id,
    }


def test_the_profile_page_never_shows_gyms(alpha, client):
    member = member_of(alpha, "0788111111")
    into_community(client, member, "grace")

    page = client.get(url("me", member)).content.decode()

    assert "@grace" in page and "Alpha Fitness" not in page


# --- The gym finder ---


def publish(staff, slug, district="Gasabo", on=True, **extra):
    member_portal.update_settings(
        by=staff.assignment, site_slug=slug, district=district, site_on=on, **extra
    )


def test_the_finder_lists_only_gyms_whose_page_is_on(alpha, bravo, client):
    publish(alpha, "alpha-fitness")
    member = member_of(alpha, "0788111111")
    into_community(client, member, "grace")

    page = client.get(url("find_gym", member)).content.decode()

    assert "Alpha Fitness" in page and "Bravo Fitness" not in page


def test_switching_the_page_off_removes_the_gym_from_the_finder(alpha):
    publish(alpha, "alpha-fitness")
    assert PublicListing.objects.count() == 1

    publish(alpha, "alpha-fitness", on=False)

    assert PublicListing.objects.count() == 0


def test_the_finder_filters_by_district_and_never_shows_private_settings(alpha, bravo, client):
    publish(alpha, "alpha-fitness", district="Gasabo", momo_code="MTN 123456")
    publish(bravo, "bravo-fitness", district="Huye")
    member = member_of(alpha, "0788111111")
    into_community(client, member, "grace")

    page = client.get(url("find_gym", member), {"district": "Huye"}).content.decode()

    assert "Bravo Fitness" in page and "Alpha Fitness" not in page
    everything = client.get(url("find_gym", member)).content.decode()
    assert "123456" not in everything


def test_a_wrong_district_is_refused():
    with pytest.raises(InvalidDetails):
        community.find_gyms(district="Atlantis")


def test_nearest_gym_comes_first_and_the_location_is_not_saved(alpha, bravo, client):
    publish(alpha, "alpha-fitness", gym_latitude="-1.95", gym_longitude="30.06")
    publish(bravo, "bravo-fitness", gym_latitude="-2.60", gym_longitude="29.74")
    member = member_of(alpha, "0788111111")
    into_community(client, member, "grace")
    before = (
        Profile.objects.count(),
        list(PublicListing.objects.values_list("latitude", flat=True)),
    )

    page = client.get(url("find_gym", member), {"lat": "-1.94", "lon": "30.05"})

    body = page.content.decode()
    assert body.index("Alpha Fitness") < body.index("Bravo Fitness") and "km" in body
    after = (
        Profile.objects.count(),
        list(PublicListing.objects.values_list("latitude", flat=True)),
    )
    assert before == after
    assert "-1.94" not in "".join(str(v) for v in client.session.values())


def test_nonsense_coordinates_are_ignored():
    assert community.parse_point("abc", "30") is None
    assert community.parse_point("95", "30") is None
    assert community.parse_point("-1.9", "30.0") == (-1.9, 30.0)


# --- Employees of a company with a contract ---


@pytest.fixture
def employee_at_alpha(alpha):
    from apps.corporate import services as corp
    from apps.corporate.models import Contract
    from apps.corporate.services import ContractTerms, EmployeeDetails
    from apps.gyms.models import Branch
    from apps.modules.catalog import CORPORATE_WELLNESS

    module_services.enable_module(gym=alpha.gym, code=CORPORATE_WELLNESS)
    company = corp.create_company(
        name="Test Bank",
        tin="100000001",
        officer_name="Diane",
        officer_phone="0788900001",
        actor=None,
    )
    gym_service = member_services.create_service(by=alpha.assignment, name="Gym", price_rwf=3000)
    branch = Branch.objects.for_gym(alpha.gym).first()
    today = timezone.localdate()
    contract = corp.propose_contract(
        by=alpha.assignment,
        company_code=company.officer.company.code,
        terms=ContractTerms(
            start_date=today.replace(day=1),
            end_date=today + timedelta(days=300),
            payment_days=30,
            prices={(gym_service.id, branch.id): 2500},
        ),
    )
    corp.decide_contract(by=company.officer, contract=contract, approve=True)
    employee = corp.add_employee(
        by=company.officer,
        details=EmployeeDetails(
            full_name="Eric Mugisha", phone="0788111222", employee_number="B-1", department="IT"
        ),
    )
    assert Contract.objects.filter(pk=contract.pk).exists()
    return employee


def test_an_employee_of_a_company_with_a_contract_enters_like_a_paying_member(
    alpha, employee_at_alpha, client
):
    client.get(reverse("corporate:card", args=[employee_at_alpha.card_token]))  # claims the phone

    page = client.get(reverse("community:e_home", args=[employee_at_alpha.card_token]))

    assert page.status_code == 302 and page.url.endswith("/welcome/")  # never asked a birthday
    profile = Profile.objects.get()
    assert profile.person == employee_at_alpha.person and profile.kind == ProfileKind.MEMBER
    assert set(GymLink.objects.values_list("gym_id", flat=True)) == {alpha.gym.id}


def test_an_employee_card_on_another_phone_is_not_let_in(alpha, employee_at_alpha, client):
    other_phone = client.__class__()
    other_phone.get(reverse("corporate:card", args=[employee_at_alpha.card_token]))  # claims it

    assert (
        client.get(reverse("community:e_home", args=[employee_at_alpha.card_token])).status_code
        == 404
    )


def test_an_employee_whose_gym_has_no_community_cannot_enter(alpha, employee_at_alpha, client):
    from apps.modules.catalog import COMMUNITY

    module_services.disable_module(gym=alpha.gym, code=COMMUNITY)
    client.get(reverse("corporate:card", args=[employee_at_alpha.card_token]))

    assert (
        client.get(reverse("community:e_home", args=[employee_at_alpha.card_token])).status_code
        == 404
    )


def test_the_employee_door_works_with_the_restricted_database_role(alpha, employee_at_alpha):
    from apps.core import tenant_db
    from apps.corporate.models import Employee

    token = employee_at_alpha.card_token
    tenant_db.enter_app_role(person_id=None)
    try:
        tenant_db.set_current_company(employee_at_alpha.company_id)
        employee = Employee.objects.select_related("person", "company").get(card_token=token)
        gyms = community.gyms_of_employee(employee)
    finally:
        tenant_db.leave_app_role()

    assert [g.id for g in gyms] == [alpha.gym.id]


def test_reception_is_nudged_to_ask_a_missing_birthday_at_check_in(alpha, sign_in):
    """Decision 0060: the reminder goes to reception, not to the member."""
    member = member_of(alpha, "0788111111", born=None)
    desk = sign_in(alpha)
    page = desk.post(reverse("attendance:check_in", args=[member.public_id]), follow=True)
    assert "ask for their birthday" in page.content.decode()

    known = member_of(alpha, "0788111112", name="Eric Mugisha")
    page = desk.post(reverse("attendance:check_in", args=[known.public_id]), follow=True)
    assert "ask for their birthday" not in page.content.decode()


def test_the_profile_shows_the_same_birthday_fields_as_joining(alpha, client):
    member = member_of(alpha, "0788111111")
    page = client.get(reverse("memberapp:profile", args=[member.card_token])).content.decode()
    assert 'name="dob_day" type="text" inputmode="numeric"' in page
    assert 'name="date_of_birth"' not in page  # the old calendar box is gone
