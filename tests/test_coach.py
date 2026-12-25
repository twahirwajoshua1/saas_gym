"""
The coach's own three screens: their day, their people, their figures.

The rule these protect: a coach sees the people who trained with them and
nobody else. A trainer still cannot open the gym's member list, and this is
the only place in the system where a trainer sees a telephone number.
"""

import itertools
import uuid
from datetime import time, timedelta

import pytest
from django.urls import reverse
from django.utils import timezone

from apps.attendance import services as attendance
from apps.billing import services as billing
from apps.billing.services import PaymentInput
from apps.classes import services
from apps.classes.models import ClassSession
from apps.gyms.models import Branch, Role
from apps.members import services as members
from apps.members.models import JoinedBecause, Member
from apps.members.services import MemberDetails
from apps.modules import services as module_services
from apps.modules.catalog import ATTENDANCE_ACCESS, PAYMENTS_FINANCE, TRAINING_CLASSES

pytestmark = pytest.mark.django_db


def today():
    return timezone.localdate()


def days(n):
    return today() + timedelta(days=n)


@pytest.fixture
def alpha(make_gym):
    staff = make_gym("Alpha Fitness", "0788000001", "Aline Uwase")
    for code in (PAYMENTS_FINANCE, ATTENDANCE_ACCESS, TRAINING_CLASSES):
        module_services.enable_module(gym=staff.gym, code=code)
    return staff


@pytest.fixture
def branch(alpha):
    return Branch.objects.for_gym(alpha.gym).first()


@pytest.fixture
def coach_staff(alpha, add_staff):
    return add_staff(alpha.gym, "0788000070", Role.TRAINER, "Eric Habimana")


@pytest.fixture
def coach(alpha, coach_staff):
    return services.save_trainer(
        by=alpha.assignment,
        staff=coach_staff.assignment,
        headline="Strength and conditioning",
        about="Ten years coaching.",
    )


@pytest.fixture
def other_coach(alpha, add_staff):
    staff = add_staff(alpha.gym, "0788000071", Role.TRAINER, "Jeanne Mukandayisenga")
    return services.save_trainer(
        by=alpha.assignment, staff=staff.assignment, headline="Yoga", about="Breathe."
    )


@pytest.fixture
def aerobics(alpha):
    return services.save_class_type(
        by=alpha.assignment,
        name="Aerobics",
        what_to_expect="An hour of movement to music.",
        minutes=60,
        places=10,
    )


@pytest.fixture
def monthly(alpha):
    return members.create_package(
        by=alpha.assignment,
        name="Monthly",
        price_rwf=30000,
        duration_count=1,
        duration_unit="month",
    )


def a_member(alpha, name, phone, monthly=None, **extra):
    member = members.register_member(
        by=alpha.assignment, phone=phone, details=MemberDetails(full_name=name, **extra)
    )
    if monthly is not None:
        billing.sell_membership(
            by=alpha.assignment,
            member=member,
            package=monthly,
            start_date=today(),
            idempotency_key=uuid.uuid4(),
            payment=PaymentInput(method="cash"),
        )
    return member


_HOURS = itertools.count(6)


def a_class(alpha, branch, aerobics, coach, on=None):
    """
    One class with this coach on the timetable, at an hour of its own so two
    classes never land in the same room at the same moment.
    """
    at = time(next(_HOURS) % 16 + 6, 0)
    ahead = today() + timedelta(days=2)
    session = services.add_to_timetable(
        by=alpha.assignment,
        class_type=aerobics,
        branch=branch,
        first_day=ahead,
        at=at,
        trainer=coach,
    )[0]
    if on is not None:
        _move(session, on)
    return session


def _move(session, on):
    """
    Put a class on a day that has gone by. The timetable will not take a past
    day, and a past class cannot be booked, so the day is written on last.
    """
    ClassSession.objects.filter(pk=session.pk).update(held_on=on)
    session.refresh_from_db()
    return session


def trained(alpha, branch, aerobics, coach, member, on):
    """The member booked a place with this coach on that day, and came."""
    session = a_class(alpha, branch, aerobics, coach)
    booking = services.book(member=member, session=session)
    services.mark_came(by=alpha.assignment, booking=booking, came=True)
    _move(session, on)
    return session


# --- Whose people -----------------------------------------------------------


def test_a_coach_sees_only_the_people_who_trained_with_them(
    alpha, branch, aerobics, coach, other_coach, monthly
):
    mine = a_member(alpha, "Solange Keza", "0788111001", monthly)
    theirs = a_member(alpha, "Not Mine", "0788111002", monthly)
    stranger = a_member(alpha, "Never Trained", "0788111003", monthly)
    trained(alpha, branch, aerobics, coach, mine, days(-1))
    trained(alpha, branch, aerobics, other_coach, theirs, days(-2))

    names = [p.member.full_name for p in services.my_people(coach)]

    assert names == ["Solange Keza"]
    assert stranger.full_name not in names


def test_a_one_to_one_client_is_one_of_the_coachs_people(alpha, branch, coach, monthly):
    member = a_member(alpha, "Solange Keza", "0788111010", monthly)
    services.set_trainer_hours(
        by=alpha.assignment,
        trainer=coach,
        windows=[(day, time(8, 0), time(18, 0), branch) for day in range(7)],
    )
    slot = services.free_slots(coach, today())[0]
    services.book_trainer(member=member, trainer=coach, held_on=slot.held_on, at=slot.starts_at)

    assert [p.member.full_name for p in services.my_people(coach)] == ["Solange Keza"]


def test_a_booking_still_to_come_does_not_count_as_a_session_attended(
    alpha, branch, aerobics, coach, monthly
):
    """The coach may message them, but they have not trained with them yet."""
    member = a_member(alpha, "Coming Friday", "0788111015", monthly)
    services.book(member=member, session=a_class(alpha, branch, aerobics, coach))

    person = services.my_people(coach)[0]

    assert person.recent_sessions == 0
    assert person.is_regular is False
    assert person.days_quiet is None


def test_a_cancelled_booking_does_not_make_someone_your_person(
    alpha, branch, aerobics, coach, monthly
):
    member = a_member(alpha, "Changed Mind", "0788111020", monthly)
    session = a_class(alpha, branch, aerobics, coach, days(1))
    services.book(member=member, session=session)
    services.give_up_place(member=member, session=session)

    assert services.my_people(coach) == []


# --- Who needs a message ----------------------------------------------------


def test_someone_who_stopped_coming_is_shown_as_slipping(alpha, branch, aerobics, coach, monthly):
    member = a_member(alpha, "Drifted Away", "0788111030", monthly)
    trained(alpha, branch, aerobics, coach, member, days(-20))

    person = services.my_people(coach)[0]

    assert person.is_slipping is True
    assert person.days_quiet is None or person.days_quiet >= 14


def test_someone_who_came_today_is_not_slipping(alpha, branch, aerobics, coach, monthly):
    member = a_member(alpha, "Still Here", "0788111040", monthly)
    trained(alpha, branch, aerobics, coach, member, days(-20))
    attendance.check_in(by=alpha.assignment, member=member)

    person = services.my_people(coach)[0]

    assert person.days_quiet == 0
    assert person.is_slipping is False


def test_three_sessions_in_a_month_makes_a_regular(alpha, branch, aerobics, coach, monthly):
    member = a_member(alpha, "Keeps Coming", "0788111050", monthly)
    for back in (2, 5, 9):
        trained(alpha, branch, aerobics, coach, member, days(-back))

    person = services.my_people(coach)[0]

    assert person.sessions == 3
    assert person.is_regular is True


# --- The figures ------------------------------------------------------------


def test_the_coach_counts_sessions_people_and_stars(alpha, branch, aerobics, coach, monthly):
    member = a_member(alpha, "Solange Keza", "0788111060", monthly)
    session = trained(alpha, branch, aerobics, coach, member, days(-1))
    services.leave_review(member=member, session=session, stars=5, words="He is patient.")

    figures = services.my_numbers(coach, today().replace(day=1), today())

    assert figures["people"] == 1
    assert figures["classes_held"] == 1
    assert figures["new_people"] == 1
    assert figures["stars"] == 5.0


def test_members_who_joined_for_this_coach_are_counted(alpha, coach):
    a_member(
        alpha,
        "Came For Eric",
        "0788111070",
        joined_because=JoinedBecause.COACH,
        joined_note="Eric Habimana",
    )
    a_member(alpha, "Came For Nobody", "0788111071", joined_because=JoinedBecause.WALK_IN)

    figures = services.my_numbers(coach, today().replace(day=1), today())

    assert figures["came_for_me"] == 1


def test_a_member_who_came_for_another_coach_is_not_counted(alpha, coach, other_coach):
    a_member(
        alpha,
        "Came For Jeanne",
        "0788111080",
        joined_because=JoinedBecause.COACH,
        joined_note="Jeanne Mukandayisenga",
    )

    assert services.my_numbers(coach, today().replace(day=1), today())["came_for_me"] == 0


# --- The screens ------------------------------------------------------------


def test_the_coach_opens_their_own_day_people_and_numbers(
    alpha, branch, aerobics, coach, coach_staff, monthly, sign_in
):
    member = a_member(alpha, "Solange Keza", "0788111090", monthly)
    trained(alpha, branch, aerobics, coach, member, days(-1))
    client = sign_in(coach_staff)

    for url_name in ("classes:my_day", "classes:my_people", "classes:my_numbers"):
        page = client.get(reverse(url_name))
        assert page.status_code == 200, url_name

    people = client.get(reverse("classes:my_people")).content.decode()
    assert "Solange Keza" in people
    assert "+250788111090" in people  # the coach may ring their own people
    assert "wa.me/250788111090" in people


def test_a_coach_still_cannot_open_the_gyms_member_list(alpha, coach, coach_staff, sign_in):
    client = sign_in(coach_staff)

    assert client.get(reverse("frontdesk:people")).status_code in (302, 403)
    assert client.get(reverse("members:member_register")).status_code in (302, 403)


def test_a_coach_cannot_see_another_coachs_person_or_their_number(
    alpha, branch, aerobics, coach, coach_staff, other_coach, monthly, sign_in
):
    theirs = a_member(alpha, "Not Mine", "0788111100", monthly)
    trained(alpha, branch, aerobics, other_coach, theirs, days(-1))

    page = sign_in(coach_staff).get(reverse("classes:my_people")).content.decode()

    assert "Not Mine" not in page
    assert "788111100" not in page


def test_the_menu_shows_the_coachs_screens_only_to_a_coach(
    alpha, coach, coach_staff, sign_in, add_staff
):
    desk = add_staff(alpha.gym, "0788000072", Role.RECEPTIONIST, "Diana")

    coach_page = sign_in(coach_staff).get(reverse("classes:my_day")).content.decode()
    desk_page = sign_in(desk).get(reverse("frontdesk:desk")).content.decode()

    assert reverse("classes:my_people") in coach_page
    assert reverse("classes:my_people") not in desk_page


def test_someone_with_no_trainer_profile_is_not_shown_a_coachs_screen(alpha, add_staff, sign_in):
    """A person given the trainer role but no profile has no people yet."""
    fresh = add_staff(alpha.gym, "0788000073", Role.TRAINER, "No Profile Yet")

    assert sign_in(fresh).get(reverse("classes:my_people")).status_code == 404


def test_one_gym_never_leaks_into_another_coachs_people(
    alpha, branch, aerobics, coach, make_gym, monthly
):
    other_gym = make_gym("Other Gym", "0788000002", "Other Owner")
    members.register_member(
        by=other_gym.assignment,
        phone="0788111110",
        details=MemberDetails(full_name="Their Member"),
    )

    assert services.my_people(coach) == []
    assert Member.objects.for_gym(alpha.gym).filter(full_name="Their Member").count() == 0


def test_the_day_marks_who_is_coming_for_the_first_time(
    alpha, branch, aerobics, coach, coach_staff, monthly, sign_in
):
    old_hand = a_member(alpha, "Been Before", "0788111120", monthly)
    newcomer = a_member(alpha, "First Timer", "0788111121", monthly)
    trained(alpha, branch, aerobics, coach, old_hand, days(-7))
    todays = a_class(alpha, branch, aerobics, coach)
    services.book(member=old_hand, session=todays)
    services.book(member=newcomer, session=todays)
    _move(todays, today())

    page = sign_in(coach_staff).get(reverse("classes:my_day")).content.decode()

    assert "First time with you" in page
    assert "First Timer" in page


# --- Coaching online (decision 0067) -------------------------------------------


def _bookable(alpha, branch, coach):
    services.set_trainer_hours(
        by=alpha.assignment,
        trainer=coach,
        windows=[(day, time(6, 0), time(22, 0), branch) for day in range(7)],
    )
    return services.free_slots(coach, today())[0]


def test_a_coach_saves_a_call_link_and_is_booked_online(alpha, branch, coach, coach_staff, monthly):
    member = a_member(alpha, "Solange Keza", "0788111010", monthly)
    slot = _bookable(alpha, branch, coach)
    with pytest.raises(members.InvalidDetails):
        services.book_trainer(
            member=member, trainer=coach, held_on=slot.held_on, at=slot.starts_at, online=True
        )
    services.set_online_link(
        by=coach_staff.assignment, trainer=coach, link="https://meet.google.com/abc-defg-hij"
    )
    session = services.book_trainer(
        member=member, trainer=coach, held_on=slot.held_on, at=slot.starts_at, online=True
    )
    assert session.online and session.join_link == ""  # not time yet


def test_only_real_call_services_are_accepted(coach, coach_staff):
    for bad in ("http://meet.google.com/x", "https://evil.example/zoom.us", "javascript:alert(1)"):
        with pytest.raises(members.InvalidDetails):
            services.set_online_link(by=coach_staff.assignment, trainer=coach, link=bad)
    services.set_online_link(
        by=coach_staff.assignment, trainer=coach, link="https://us02web.zoom.us/j/1"
    )


def test_join_opens_fifteen_minutes_before_and_closes_at_the_end(
    alpha, branch, coach, coach_staff, monthly, monkeypatch
):
    from datetime import datetime

    member = a_member(alpha, "Solange Keza", "0788111010", monthly)
    slot = _bookable(alpha, branch, coach)
    services.set_online_link(
        by=coach_staff.assignment, trainer=coach, link="https://wa.me/250788000070"
    )
    session = services.book_trainer(
        member=member, trainer=coach, held_on=slot.held_on, at=slot.starts_at, online=True
    )
    start = timezone.make_aware(datetime.combine(slot.held_on, slot.starts_at))
    for minutes, open_ in ((-20, False), (-10, True), (30, True), (session.minutes + 5, False)):
        monkeypatch.setattr(timezone, "now", lambda m=minutes: start + timedelta(minutes=m))
        assert bool(session.join_link) is open_


def test_the_coach_saves_the_link_from_their_day(coach_staff, coach, sign_in):
    client = sign_in(coach_staff)
    client.post(reverse("classes:my_online_link"), {"online_link": "https://meet.google.com/a"})
    coach.refresh_from_db()
    assert coach.online_link == "https://meet.google.com/a"
    assert "Coach online" in client.get(reverse("classes:my_day")).content.decode()
