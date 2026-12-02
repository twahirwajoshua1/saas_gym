"""
The three things that turn the system from a turnstile into a growth tool:
where each member came from, trial passes and whether they convert, and the
owner's growth screen.

The rule being protected: every number here is read off what actually
happened — registrations, memberships, check-ins — never off a counter that
somebody has to remember to update.
"""

import uuid
from datetime import timedelta

import pytest
from django.urls import reverse
from django.utils import timezone

from apps.attendance import services as attendance
from apps.billing import services as billing
from apps.billing.services import PaymentInput
from apps.dashboard import services
from apps.gyms.models import Role
from apps.members import services as members
from apps.members.models import JoinedBecause, Member, Membership
from apps.members.services import InvalidDetails, MemberDetails
from apps.modules import services as modules
from apps.modules.catalog import ATTENDANCE_ACCESS, PAYMENTS_FINANCE

pytestmark = pytest.mark.django_db


def today():
    return timezone.localdate()


def days(n):
    return today() + timedelta(days=n)


@pytest.fixture
def gym(make_gym):
    staff = make_gym("Imbaraga Fitness", "0788000001", "Joselyne Habiyaremye")
    modules.enable_module(gym=staff.gym, code=PAYMENTS_FINANCE)
    modules.enable_module(gym=staff.gym, code=ATTENDANCE_ACCESS)
    return staff


@pytest.fixture
def monthly(gym):
    return members.create_package(
        by=gym.assignment, name="Monthly", price_rwf=20000, duration_count=1, duration_unit="month"
    )


@pytest.fixture
def gym_quarterly(gym):
    return members.create_package(
        by=gym.assignment,
        name="Quarterly",
        price_rwf=50000,
        duration_count=3,
        duration_unit="month",
    )


@pytest.fixture
def trial_pass(gym):
    return members.create_package(
        by=gym.assignment,
        name="Three day pass",
        price_rwf=0,
        duration_count=3,
        duration_unit="day",
        is_trial=True,
    )


def register(gym, name, phone, **extra):
    return members.register_member(
        by=gym.assignment, phone=phone, details=MemberDetails(full_name=name, **extra)
    )


def sell(gym, who, package, start=None):
    return billing.sell_membership(
        by=gym.assignment,
        member=who,
        package=package,
        start_date=start or today(),
        idempotency_key=uuid.uuid4(),
        payment=PaymentInput(method="cash") if package.price_rwf else None,
    )


def came_in(gym, who, times=1):
    for _ in range(times):
        attendance.check_in(by=gym.assignment, member=who)


# --- Where members came from ------------------------------------------------


def test_the_desk_can_record_how_a_member_heard_about_the_gym(gym):
    who = register(gym, "Eric Mugisha", "0788111001", joined_because=JoinedBecause.ONLINE)

    assert who.joined_because == "online"


def test_naming_the_member_who_brought_them_is_enough(gym):
    """
    A receptionist who picks the inviter but forgets the dropdown still gets
    a correctly recorded referral.
    """
    grace = register(gym, "Grace Kamanzi", "0788111002")

    eric = register(gym, "Eric Mugisha", "0788111003", invited_by=grace)

    assert eric.joined_because == JoinedBecause.INVITED
    assert eric.invited_by_id == grace.id
    assert list(grace.invited.all()) == [eric]


def test_a_member_of_another_gym_cannot_be_named_as_the_inviter(gym, make_gym):
    other = make_gym("Other Gym", "0788000002", "Other Owner")
    theirs = register(other, "Their Member", "0788111004")

    with pytest.raises(InvalidDetails) as problem:
        register(gym, "Eric Mugisha", "0788111005", invited_by=theirs)

    assert problem.value.field == "invited_by"


def test_a_made_up_reason_is_refused(gym):
    with pytest.raises(InvalidDetails) as problem:
        register(gym, "Eric Mugisha", "0788111006", joined_because="facebook_maybe")

    assert problem.value.field == "joined_because"


def test_members_registered_before_the_question_existed_are_not_guessed_at(gym):
    who = register(gym, "Old Member", "0788111007")

    figures = services.growth(gym.gym, days(-30), today())

    assert who.joined_because == ""
    assert figures["recorded"] == 0
    assert figures["where_from"][0]["code"] == ""  # shown as not recorded, not as a walk-in


def test_the_registration_form_asks_the_question(gym, sign_in):
    page = sign_in(gym).get(reverse("members:member_register")).content.decode()

    assert "How did they hear about us?" in page
    assert "Invited by" in page


def test_the_question_is_not_asked_again_when_editing(gym, sign_in):
    who = register(gym, "Eric Mugisha", "0788111008", joined_because=JoinedBecause.WALK_IN)

    page = sign_in(gym).get(reverse("members:member_edit", args=[who.public_id])).content.decode()

    assert "How did they hear about us?" not in page


# --- Trial passes -----------------------------------------------------------


def test_a_trial_is_just_a_package_the_gym_marked_as_one(gym, trial_pass):
    assert trial_pass.is_trial is True
    assert trial_pass.price_rwf == 0


def test_someone_on_a_trial_shows_with_days_left_and_visits(gym, trial_pass):
    who = register(gym, "Eric Mugisha", "0788111010", joined_because=JoinedBecause.TRIAL)
    sell(gym, who, trial_pass)
    came_in(gym, who)

    found = services.trials(gym.gym)

    assert len(found) == 1
    assert found[0].member.full_name == "Eric Mugisha"
    assert found[0].visits == 1
    assert found[0].came_back is False  # one visit is not coming back
    assert found[0].converted is False
    assert found[0].days_left == 2


def test_a_trial_counts_as_converted_when_they_buy_something_real(gym, trial_pass, monthly):
    who = register(gym, "Eric Mugisha", "0788111011")
    sell(gym, who, trial_pass)

    sell(gym, who, monthly, start=days(3))

    found = services.trials(gym.gym)
    assert found[0].converted is True
    assert found[0].bought.package_name == "Monthly"


def test_an_older_purchase_is_not_counted_as_the_trial_working(gym, trial_pass, monthly):
    """
    A member who paid in the past, lapsed, and was later given a pass must
    not show the old purchase as the trial having converted. (A trial that
    overlaps a running membership cannot be sold at all, which is why this
    is the lapsed case.)
    """
    who = register(gym, "Eric Mugisha", "0788111012")
    sell(gym, who, monthly, start=days(-31))  # ended before today

    sell(gym, who, trial_pass)

    assert services.trials(gym.gym)[0].converted is False


def test_the_conversion_rate_is_worked_out_from_what_was_bought(gym, trial_pass, monthly):
    for number in range(4):
        who = register(gym, f"Person {number}", f"078811202{number}")
        sell(gym, who, trial_pass)
        if number < 1:
            sell(gym, who, monthly, start=days(3))

    figures = services.trial_figures(gym.gym, today().replace(day=1), today())

    assert figures["given"] == 4
    assert figures["converted"] == 1
    assert figures["rate"] == 25


def test_the_trials_page_separates_who_can_still_be_asked(gym, trial_pass, monthly, sign_in):
    live = register(gym, "Still Trying", "0788111030")
    sell(gym, live, trial_pass)
    won = register(gym, "Bought It", "0788111031")
    sell(gym, won, trial_pass)
    sell(gym, won, monthly, start=days(3))

    page = sign_in(gym).get(reverse("dashboard:trials")).content.decode()

    assert "On a trial now" in page
    assert "Still Trying" in page
    assert "Sell them a membership" in page
    assert "Stayed" in page and "Bought It" in page


def test_the_receptionist_can_work_the_trials_list(gym, trial_pass, add_staff, sign_in):
    desk = add_staff(gym.gym, "0788000009", Role.RECEPTIONIST, name="Diana")
    who = register(gym, "Eric Mugisha", "0788111040")
    sell(gym, who, trial_pass)

    page = sign_in(desk).get(reverse("dashboard:trials"))

    assert page.status_code == 200
    assert "Eric Mugisha" in page.content.decode()


def test_trials_is_in_the_desk_menu_because_she_is_the_one_who_asks(gym, add_staff, sign_in):
    desk = add_staff(gym.gym, "0788000010", Role.RECEPTIONIST, name="Diana")

    page = sign_in(desk).get(reverse("frontdesk:desk")).content.decode()

    assert reverse("dashboard:trials") in page


# --- The growth screen ------------------------------------------------------


def test_growth_counts_who_joined_and_who_was_lost(gym, monthly):
    stayed = register(gym, "Stayed", "0788111050")
    sell(gym, stayed, monthly)
    gone = register(gym, "Gone", "0788111051")
    old = sell(gym, gone, monthly, start=days(-31))
    Membership.objects.filter(pk=old.membership.pk).update(end_date=days(-5))

    figures = services.growth(gym.gym, days(-60), today())

    assert figures["joined_count"] == 2
    assert figures["left_count"] == 1
    assert figures["net"] == 1
    assert figures["lost_rwf"] == 20000


def test_growth_shows_who_is_still_paying_but_has_stopped_coming(gym, gym_quarterly):
    """
    A month is not long enough: a monthly membership bought 31 days ago has
    already expired, and an expired member cannot be at risk, they are lost.
    """
    quiet = register(gym, "Quiet One", "0788111060")
    sell(gym, quiet, gym_quarterly, start=days(-31))
    active = register(gym, "Still Here", "0788111061")
    sell(gym, active, gym_quarterly, start=days(-31))
    came_in(gym, active)

    figures = services.growth(gym.gym, days(-30), today())

    names = [m.member.full_name for m in figures["at_risk"]]
    assert names == ["Quiet One"]
    assert figures["at_risk_rwf"] == 50000


def test_a_member_who_came_yesterday_is_not_at_risk(gym, gym_quarterly):
    who = register(gym, "Came Yesterday", "0788111070")
    sell(gym, who, gym_quarterly, start=days(-31))
    came_in(gym, who)

    assert services.growth(gym.gym, days(-30), today())["at_risk"] == []


def test_growth_groups_the_new_members_by_where_they_came_from(gym):
    register(gym, "One", "0788111080", joined_because=JoinedBecause.WALK_IN)
    register(gym, "Two", "0788111081", joined_because=JoinedBecause.ONLINE)
    register(gym, "Three", "0788111082", joined_because=JoinedBecause.ONLINE)

    rows = services.growth(gym.gym, days(-7), today())["where_from"]

    assert rows[0]["label"] == "Found us online"
    assert rows[0]["count"] == 2
    assert rows[0]["share"] == 67


def test_the_owner_sees_the_growth_screen_and_the_receptionist_does_not(
    gym, monthly, add_staff, sign_in
):
    desk = add_staff(gym.gym, "0788000011", Role.RECEPTIONIST, name="Diana")
    register(gym, "Eric Mugisha", "0788111090", joined_because=JoinedBecause.INVITED)

    owner_page = sign_in(gym).get(reverse("dashboard:growth"))
    desk_page = sign_in(desk).get(reverse("dashboard:growth"))

    assert owner_page.status_code == 200
    assert "Where the new members came from" in owner_page.content.decode()
    assert desk_page.status_code in (302, 403)


def test_the_growth_screen_says_plainly_when_nobody_has_been_asked(gym, sign_in):
    register(gym, "Nobody Asked", "0788111100")

    page = sign_in(gym).get(reverse("dashboard:growth")).content.decode()

    assert "Not recorded" in page
    assert "Nobody has been asked yet" in page


def test_one_gym_never_counts_another_gyms_members(gym, monthly, make_gym, sign_in):
    other = make_gym("Other Gym", "0788000003", "Other Owner")
    register(other, "Someone Else", "0788111110")

    figures = services.growth(gym.gym, days(-30), today())

    assert all(m.full_name != "Someone Else" for m in figures["joined"])
    assert Member.objects.for_gym(gym.gym).count() == 0


def test_the_month_buttons_do_not_skip_a_short_month(gym, sign_in):
    """
    Stepping back 31 days from 1 December lands in October and November
    vanishes. The buttons are built from month starts, not from day counts.
    """
    page = sign_in(gym).get(reverse("dashboard:growth"))

    months = page.context["months"]
    assert all(m.day == 1 for m in months)
    gaps = {
        (a.year * 12 + a.month) - (b.year * 12 + b.month)
        for a, b in zip(months, months[1:], strict=False)
    }
    assert gaps == {1}


def test_choosing_a_past_month_does_not_include_this_one(gym, monthly, sign_in):
    """Picking November must show November, not November plus December."""
    today = timezone.localdate()
    last_month = (today.replace(day=1) - timedelta(days=1)).replace(day=1)

    page = sign_in(gym).get(reverse("dashboard:growth"), {"start": last_month.isoformat()})

    figures = page.context["figures"]
    assert figures["start"] == last_month
    assert figures["end"].month == last_month.month
    assert figures["end"] < today.replace(day=1)
