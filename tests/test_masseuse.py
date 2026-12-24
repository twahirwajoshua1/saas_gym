"""
A masseuse's own three screens: her day, her people, her figures.

Two rules these protect. She sees her own clients and nobody else's, with
their telephone numbers, because she is the one who should be messaging them.
And "due" follows each person's own rhythm, not one number for everybody: a
client who books every fortnight is lost long before a six-week rule notices.
"""

import itertools
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest
import time_machine
from django.core.exceptions import PermissionDenied
from django.urls import reverse
from django.utils import timezone

from apps.classes import services as classes
from apps.gyms.models import Branch, Role
from apps.massage import services
from apps.massage.models import BookingStatus, MassageBooking
from apps.members import services as member_services
from apps.members.services import InvalidDetails, MemberDetails
from apps.modules import services as module_services
from apps.modules.catalog import ATTENDANCE_ACCESS, PAYMENTS_FINANCE, TRAINING_CLASSES

pytestmark = pytest.mark.django_db

KIGALI = ZoneInfo("Africa/Kigali")


@pytest.fixture(autouse=True)
def fixed_clock():
    """A Monday morning. Due dates and free times both depend on the clock."""
    with time_machine.travel(datetime(2027, 3, 1, 9, 0, tzinfo=KIGALI), tick=False):
        yield


@pytest.fixture
def gym(make_gym):
    staff = make_gym("Umucyo Wellness", "0788000001", "Aline Uwase")
    for code in (PAYMENTS_FINANCE, ATTENDANCE_ACCESS, TRAINING_CLASSES):
        module_services.enable_module(gym=staff.gym, code=code)
    return staff


@pytest.fixture
def branch(gym):
    return Branch.objects.for_gym(gym.gym).first()


@pytest.fixture
def make_masseuse(gym, branch, add_staff):
    def build(phone, name):
        staff = add_staff(gym.gym, phone, Role.TRAINER, name)
        profile = classes.save_trainer(
            by=gym.assignment,
            staff=staff.assignment,
            gives_massages=True,
            # She gives massages. She does not train anybody.
            takes_personal_sessions=False,
        )
        classes.set_trainer_hours(
            by=gym.assignment,
            trainer=profile,
            windows=[(day, time(8, 0), time(18, 0), branch) for day in range(7)],
        )
        return staff, profile

    return build


@pytest.fixture
def claudine_pair(make_masseuse):
    return make_masseuse("0788000011", "Claudine Uwase")


@pytest.fixture
def claudine(claudine_pair):
    return claudine_pair[1]


@pytest.fixture
def claudine_staff(claudine_pair):
    return claudine_pair[0]


@pytest.fixture
def esther(make_masseuse):
    return make_masseuse("0788000012", "Esther Ndahiro")[1]


@pytest.fixture
def deep_tissue(gym):
    return services.create_type(
        by=gym.assignment,
        name="Deep tissue",
        minutes=60,
        price_rwf=20000,
        commission_rwf=4000,
    )


def today():
    return timezone.localdate()


def a_person(gym, name, phone):
    return member_services.register_member(
        by=gym.assignment, phone=phone, details=MemberDetails(full_name=name)
    )


_HOURS = itertools.count(10)


def massaged_on(gym, branch, masseuse, deep_tissue, member, days_ago):
    """
    One massage that happened. The day is written on afterwards, because a
    booking cannot be made for a day that has gone.
    """
    booking = services.book(
        by=gym.assignment,
        massage_type=deep_tissue,
        masseuse=masseuse,
        branch=branch,
        day=today(),
        at=time(next(_HOURS) % 8 + 10, 0),
        person=member.person,
        member=member,
    )
    MassageBooking.objects.filter(pk=booking.pk).update(
        held_on=today() - timedelta(days=days_ago), status=BookingStatus.DONE
    )
    booking.refresh_from_db()
    return booking


# --- Whose clients ----------------------------------------------------------


def test_a_masseuse_sees_only_the_people_she_has_massaged(
    gym, branch, claudine, esther, deep_tissue
):
    mine = a_person(gym, "Grace Kamanzi", "0788111001")
    hers = a_person(gym, "Not Mine", "0788111002")
    massaged_on(gym, branch, claudine, deep_tissue, mine, 10)
    massaged_on(gym, branch, esther, deep_tissue, hers, 10)

    assert [client.full_name for client in services.my_clients(claudine)] == ["Grace Kamanzi"]


def test_a_booking_that_never_happened_does_not_make_somebody_a_client(
    gym, branch, claudine, deep_tissue
):
    person = a_person(gym, "Called Off", "0788111010")
    booking = services.book(
        by=gym.assignment,
        massage_type=deep_tissue,
        masseuse=claudine,
        branch=branch,
        day=today() + timedelta(days=1),
        at=time(10, 0),
        person=person.person,
        member=person,
    )
    services.cancel(by=gym.assignment, booking=booking, reason="Travelling")

    assert services.my_clients(claudine) == []


# --- Due, by each person's own rhythm ---------------------------------------


def test_somebody_who_comes_every_fortnight_is_due_after_a_fortnight(
    gym, branch, claudine, deep_tissue
):
    person = a_person(gym, "Every Fortnight", "0788111020")
    for days_ago in (45, 31, 17):
        massaged_on(gym, branch, claudine, deep_tissue, person, days_ago)

    client = services.my_clients(claudine)[0]

    assert client.rhythm_days == 14
    assert client.is_due is True
    assert client.days_over == 3


def test_somebody_who_comes_monthly_is_not_due_after_a_fortnight(
    gym, branch, claudine, deep_tissue
):
    """The whole point of the rhythm: chasing this one now would annoy them."""
    person = a_person(gym, "Once A Month", "0788111030")
    for days_ago in (74, 44, 14):
        massaged_on(gym, branch, claudine, deep_tissue, person, days_ago)

    client = services.my_clients(claudine)[0]

    assert client.rhythm_days == 30
    assert client.is_due is False


def test_somebody_who_has_been_once_is_chased_at_the_gyms_number(
    gym, branch, claudine, deep_tissue
):
    person = a_person(gym, "Been Once", "0788111040")
    massaged_on(gym, branch, claudine, deep_tissue, person, 29)

    client = services.my_clients(claudine)[0]

    assert client.knows_their_rhythm is False
    assert client.is_due is True  # the gym's default is four weeks


def test_the_gym_can_change_how_soon_a_first_timer_is_chased(gym, branch, claudine, deep_tissue):
    person = a_person(gym, "Been Once", "0788111050")
    massaged_on(gym, branch, claudine, deep_tissue, person, 29)
    services.set_rules(
        by=gym.assignment,
        cut_off_minutes=120,
        gap_minutes=10,
        reminder_minutes=10,
        due_weeks=8,
    )

    assert services.my_clients(claudine)[0].is_due is False


def test_somebody_already_booked_in_is_not_chased(gym, branch, claudine, deep_tissue):
    person = a_person(gym, "Coming Back", "0788111060")
    massaged_on(gym, branch, claudine, deep_tissue, person, 40)
    services.book(
        by=gym.assignment,
        massage_type=deep_tissue,
        masseuse=claudine,
        branch=branch,
        day=today() + timedelta(days=2),
        at=time(11, 0),
        person=person.person,
        member=person,
    )

    client = services.my_clients(claudine)[0]

    assert client.booked_next is not None
    assert client.is_due is False
    assert services.due_now(claudine) == []


# --- Her figures ------------------------------------------------------------


def test_she_earns_the_rate_for_each_massage_she_gave(gym, branch, claudine, deep_tissue):
    person = a_person(gym, "Grace Kamanzi", "0788111070")
    for days_ago in (20, 6, 1):
        massaged_on(gym, branch, claudine, deep_tissue, person, days_ago)

    figures = services.my_numbers(claudine, today() - timedelta(days=30), today())

    assert figures["massages"] == 3
    assert figures["people"] == 1
    assert figures["came_back"] == 1
    assert figures["earned_rwf"] == 12000
    assert figures["brought_in_rwf"] == 60000


def test_changing_the_rate_later_does_not_rewrite_what_she_already_earned(
    gym, branch, claudine, deep_tissue
):
    person = a_person(gym, "Grace Kamanzi", "0788111080")
    massaged_on(gym, branch, claudine, deep_tissue, person, 3)
    services.update_type(
        by=gym.assignment,
        massage_type=deep_tissue,
        name="Deep tissue",
        minutes=60,
        price_rwf=20000,
        commission_rwf=1000,
    )

    figures = services.my_numbers(claudine, today() - timedelta(days=30), today())

    assert figures["earned_rwf"] == 4000


def test_a_gym_cannot_promise_more_than_the_massage_costs(gym):
    with pytest.raises(InvalidDetails) as raised:
        services.create_type(
            by=gym.assignment,
            name="Hot stone",
            minutes=60,
            price_rwf=10000,
            commission_rwf=15000,
        )

    assert (raised.value.field, raised.value.reason) == ("commission_rwf", "above_price")


# --- Answering her own requests ---------------------------------------------


def test_a_masseuse_accepts_a_request_asked_of_her(
    gym, branch, claudine, claudine_staff, deep_tissue
):
    person = a_person(gym, "Grace Kamanzi", "0788111090")
    asked = services.book(
        by=gym.assignment,
        massage_type=deep_tissue,
        masseuse=claudine,
        branch=branch,
        day=today() + timedelta(days=1),
        at=time(10, 0),
        person=person.person,
        member=person,
        accepted=False,
    )

    services.accept(by=claudine_staff.assignment, booking=asked)

    asked.refresh_from_db()
    assert asked.status == BookingStatus.ACCEPTED


def test_a_masseuse_cannot_answer_a_request_asked_of_somebody_else(
    gym, branch, claudine_staff, esther, deep_tissue
):
    person = a_person(gym, "Grace Kamanzi", "0788111100")
    asked = services.book(
        by=gym.assignment,
        massage_type=deep_tissue,
        masseuse=esther,
        branch=branch,
        day=today() + timedelta(days=1),
        at=time(10, 0),
        person=person.person,
        member=person,
        accepted=False,
    )

    with pytest.raises(PermissionDenied):
        services.accept(by=claudine_staff.assignment, booking=asked)


def test_the_desk_can_still_answer(gym, branch, claudine, deep_tissue, add_staff):
    desk = add_staff(gym.gym, "0788000007", Role.RECEPTIONIST, "Diana")
    person = a_person(gym, "Grace Kamanzi", "0788111110")
    asked = services.book(
        by=gym.assignment,
        massage_type=deep_tissue,
        masseuse=claudine,
        branch=branch,
        day=today() + timedelta(days=1),
        at=time(10, 0),
        person=person.person,
        member=person,
        accepted=False,
    )

    services.decline(by=desk.assignment, booking=asked, reason="She is off sick")

    asked.refresh_from_db()
    assert asked.status == BookingStatus.DECLINED


# --- What she is called --------------------------------------------------


def test_a_masseuse_is_never_called_a_trainer(claudine):
    """
    She holds the trainer role because that is the role for staff who work
    with members. It is not her trade, and no screen may say it is.
    """
    assert claudine.job_name == "Massage therapist"


def test_a_therapist_cannot_also_be_a_trainer(gym, branch, add_staff):
    """
    Two trades, never both. Asking for both gives a massage therapist, and
    nobody may book her for training.
    """
    staff = add_staff(gym.gym, "0788000021", Role.TRAINER, "Asked For Both")
    profile = classes.save_trainer(
        by=gym.assignment,
        staff=staff.assignment,
        gives_massages=True,
        takes_personal_sessions=True,
    )

    assert profile.job_name == "Massage therapist"
    assert profile.takes_personal_sessions is False


def test_a_therapist_is_not_offered_for_a_class_or_a_session(gym, claudine, add_staff):
    coach_staff = add_staff(gym.gym, "0788000023", Role.TRAINER, "Real Coach")
    coach = classes.save_trainer(by=gym.assignment, staff=coach_staff.assignment)

    offered = list(classes.list_trainers(gym.gym))

    assert coach in offered
    assert claudine not in offered
    assert claudine in list(classes.list_therapists(gym.gym))


def test_a_class_cannot_be_given_to_a_therapist(gym, branch, claudine):
    kind = classes.save_class_type(
        by=gym.assignment,
        name="Aerobics",
        what_to_expect="An hour of movement to music.",
        minutes=60,
        places=10,
    )

    with pytest.raises(InvalidDetails) as raised:
        classes.add_to_timetable(
            by=gym.assignment,
            class_type=kind,
            branch=branch,
            first_day=today() + timedelta(days=1),
            at=time(18, 0),
            trainer=claudine,
        )

    assert (raised.value.field, raised.value.reason) == ("trainer", "gives_massages")


def test_a_trainer_with_classes_still_to_take_cannot_become_a_therapist(gym, branch, add_staff):
    """Somebody has to take those classes."""
    staff = add_staff(gym.gym, "0788000024", Role.TRAINER, "Busy Coach")
    coach = classes.save_trainer(by=gym.assignment, staff=staff.assignment)
    kind = classes.save_class_type(
        by=gym.assignment,
        name="Spin",
        what_to_expect="Forty minutes on the bikes.",
        minutes=40,
        places=12,
    )
    classes.add_to_timetable(
        by=gym.assignment,
        class_type=kind,
        branch=branch,
        first_day=today() + timedelta(days=1),
        at=time(7, 0),
        trainer=coach,
    )

    with pytest.raises(InvalidDetails) as raised:
        classes.save_trainer(by=gym.assignment, staff=staff.assignment, gives_massages=True)

    assert (raised.value.field, raised.value.reason) == ("gives_massages", "still_teaching")


def test_a_coach_is_still_a_trainer(gym, add_staff):
    staff = add_staff(gym.gym, "0788000022", Role.TRAINER, "Pure Coach")
    profile = classes.save_trainer(by=gym.assignment, staff=staff.assignment)

    assert profile.job_name == "Trainer"


def test_her_own_screens_call_her_by_her_trade(claudine, claudine_staff, sign_in):
    page = sign_in(claudine_staff).get(reverse("massage:my_day")).content.decode()

    assert "Massage therapist" in page
    assert ">Trainer<" not in page


def test_a_trainer_cannot_be_booked_for_a_massage(gym, branch, deep_tissue, add_staff):
    """A trainer is not a massage therapist, so no massage may land on them."""
    staff = add_staff(gym.gym, "0788000025", Role.TRAINER, "Pure Coach")
    coach = classes.save_trainer(by=gym.assignment, staff=staff.assignment)
    person = a_person(gym, "Grace Kamanzi", "0788111170")

    with pytest.raises(InvalidDetails) as raised:
        services.book(
            by=gym.assignment,
            massage_type=deep_tissue,
            masseuse=coach,
            branch=branch,
            day=today() + timedelta(days=1),
            at=time(10, 0),
            person=person.person,
            member=person,
        )

    assert raised.value.field == "masseuse"


def test_a_trainer_is_not_offered_in_the_massage_diary(gym, claudine, add_staff):
    staff = add_staff(gym.gym, "0788000026", Role.TRAINER, "Pure Coach")
    coach = classes.save_trainer(by=gym.assignment, staff=staff.assignment)

    offered = list(services.masseuses_for(gym.gym))

    assert claudine in offered
    assert coach not in offered


def test_a_therapist_with_massages_booked_cannot_be_made_a_trainer(
    gym, branch, claudine, claudine_staff, deep_tissue
):
    """Those massages would be left with somebody who may not give them."""
    person = a_person(gym, "Grace Kamanzi", "0788111180")
    services.book(
        by=gym.assignment,
        massage_type=deep_tissue,
        masseuse=claudine,
        branch=branch,
        day=today() + timedelta(days=2),
        at=time(11, 0),
        person=person.person,
        member=person,
    )

    with pytest.raises(InvalidDetails) as raised:
        classes.save_trainer(
            by=gym.assignment, staff=claudine_staff.assignment, gives_massages=False
        )

    assert (raised.value.field, raised.value.reason) == ("gives_massages", "still_massaging")


def test_a_therapist_with_an_empty_diary_can_be_made_a_trainer(gym, claudine, claudine_staff):
    profile = classes.save_trainer(
        by=gym.assignment, staff=claudine_staff.assignment, gives_massages=False
    )

    assert profile.job_name == "Trainer"


# --- Her screens ------------------------------------------------------------


def test_she_opens_her_day_her_people_and_her_numbers(
    gym, branch, claudine, claudine_staff, deep_tissue, sign_in
):
    person = a_person(gym, "Grace Kamanzi", "0788111120")
    massaged_on(gym, branch, claudine, deep_tissue, person, 40)
    client = sign_in(claudine_staff)

    for name in ("massage:my_day", "massage:my_people", "massage:my_numbers"):
        assert client.get(reverse(name)).status_code == 200, name

    page = client.get(reverse("massage:my_people")).content.decode()
    assert "Grace Kamanzi" in page
    assert "+250788111120" in page
    assert "wa.me/250788111120" in page


def test_she_cannot_see_another_masseuses_client_or_their_number(
    gym, branch, claudine_staff, esther, deep_tissue, sign_in
):
    theirs = a_person(gym, "Not Mine", "0788111130")
    massaged_on(gym, branch, esther, deep_tissue, theirs, 40)

    page = sign_in(claudine_staff).get(reverse("massage:my_people")).content.decode()

    assert "Not Mine" not in page
    assert "788111130" not in page


def test_her_note_is_hers_alone_even_on_her_own_people_page(
    gym, branch, claudine, claudine_staff, esther, deep_tissue, sign_in, add_staff
):
    person = a_person(gym, "Grace Kamanzi", "0788111140")
    booking = massaged_on(gym, branch, claudine, deep_tissue, person, 40)
    services.write_note(by=claudine_staff.assignment, booking=booking, note="Sore left shoulder")
    desk = add_staff(gym.gym, "0788000008", Role.RECEPTIONIST, "Diana")

    hers = sign_in(claudine_staff).get(reverse("massage:my_people")).content.decode()
    desk_diary = sign_in(desk).get(reverse("massage:diary")).content.decode()

    assert "Sore left shoulder" in hers
    assert "Sore left shoulder" not in desk_diary


def test_the_menu_shows_her_one_my_day_not_two(gym, claudine, claudine_staff, sign_in):
    page = sign_in(claudine_staff).get(reverse("massage:my_day")).content.decode()

    menu = page.split('<header class="sidebar">', 1)[1].split("</header>", 1)[0]
    assert menu.count("My day</a>") == 1  # one My day in the menu, not two
    assert reverse("classes:my_day") not in page
    assert reverse("massage:my_people") in page


def test_a_request_waiting_for_her_is_on_her_day(
    gym, branch, claudine, claudine_staff, deep_tissue, sign_in
):
    person = a_person(gym, "Grace Kamanzi", "0788111150")
    services.book(
        by=gym.assignment,
        massage_type=deep_tissue,
        masseuse=claudine,
        branch=branch,
        day=today() + timedelta(days=1),
        at=time(10, 0),
        person=person.person,
        member=person,
        accepted=False,
    )

    page = sign_in(claudine_staff).get(reverse("massage:my_day")).content.decode()

    assert "Waiting for your answer" in page
    assert "Grace Kamanzi" in page


def test_her_free_time_is_shown_so_she_can_fill_it(
    gym, branch, claudine, claudine_staff, deep_tissue, sign_in
):
    page = sign_in(claudine_staff).get(reverse("massage:my_day")).content.decode()

    assert "Your free time" in page


def test_one_gym_never_leaks_into_another_masseuses_people(
    gym, branch, claudine, deep_tissue, make_gym
):
    other = make_gym("Other Gym", "0788000002", "Other Owner")
    member_services.register_member(
        by=other.assignment, phone="0788111160", details=MemberDetails(full_name="Their Member")
    )

    assert services.my_clients(claudine) == []
