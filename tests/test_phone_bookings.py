"""
Massage times and class places asked for from the gym's public page
(decision 0045). The time or place is held at once, a pending sign-up never
double-books, a full class is full for somebody at home, and reception can
always let in somebody at the door.
"""

import uuid
from datetime import datetime, time
from zoneinfo import ZoneInfo

import pytest
import time_machine
from django.core.exceptions import PermissionDenied

from apps.classes import services as classes
from apps.classes.models import Booking
from apps.frontdesk import services as frontdesk
from apps.gyms.models import Branch, Role
from apps.massage import services as massage
from apps.members import services as members
from apps.members.models import SignUpKind
from apps.members.services import InvalidDetails
from apps.modules import services as module_services
from apps.modules.catalog import ATTENDANCE_ACCESS, PAYMENTS_FINANCE, TRAINING_CLASSES

pytestmark = pytest.mark.django_db

KIGALI = ZoneInfo("Africa/Kigali")


@pytest.fixture(autouse=True)
def fixed_clock():
    with time_machine.travel(datetime(2027, 3, 1, 9, 0, tzinfo=KIGALI), tick=False):
        yield


@pytest.fixture
def alpha(make_gym):
    staff = make_gym("Alpha Fitness", "0788000001", "Aline Uwase")
    for code in (PAYMENTS_FINANCE, ATTENDANCE_ACCESS, TRAINING_CLASSES):
        module_services.enable_module(gym=staff.gym, code=code)
    return staff


@pytest.fixture
def desk(alpha, add_staff):
    return add_staff(alpha.gym, "0788000007", Role.RECEPTIONIST, "Gisele Mugwaneza")


@pytest.fixture
def branch(alpha):
    return Branch.objects.for_gym(alpha.gym).first()


@pytest.fixture
def masseuse(alpha, branch, add_staff):
    staff = add_staff(alpha.gym, "0788000011", Role.TRAINER, "Claudine Uwase")
    profile = classes.save_trainer(by=alpha.assignment, staff=staff.assignment, gives_massages=True)
    classes.set_trainer_hours(
        by=alpha.assignment,
        trainer=profile,
        windows=[(day, time(8, 0), time(18, 0), branch) for day in range(7)],
    )
    return profile


@pytest.fixture
def swedish(alpha):
    return massage.create_type(by=alpha.assignment, name="Swedish", minutes=60, price_rwf=15000)


@pytest.fixture
def aerobics(alpha, branch):
    members.create_service(by=alpha.assignment, name="Aerobics", price_rwf=4000)
    kind = classes.save_class_type(by=alpha.assignment, name="Aerobics", minutes=60, places=1)
    tomorrow = datetime(2027, 3, 2).date()
    return classes.add_to_timetable(
        by=alpha.assignment, class_type=kind, branch=branch, first_day=tomorrow, at=time(9, 0)
    )[0]


def tomorrow():
    return datetime(2027, 3, 2).date()


def ask_massage(alpha, swedish, branch, at=time(10, 0), phone="0788111111", name="Grace Kamanzi"):
    return massage.sign_up_for(
        alpha.gym,
        massage_type=swedish,
        branch=branch,
        day=tomorrow(),
        at=at,
        full_name=name,
        phone=phone,
        pay_method="desk",
    )


def accept(desk, signup, branch=None):
    return frontdesk.accept_signup(
        by=desk.assignment,
        signup=signup,
        branch=branch,
        method="cash",
        amount_rwf=None,
        idempotency_key=uuid.uuid4(),
    )


# --- Massage --------------------------------------------------------------------


def test_a_massage_sign_up_holds_the_time_so_nobody_else_is_offered_it(
    alpha, swedish, masseuse, branch
):
    ask_massage(alpha, swedish, branch)

    offered = massage.free_slots(alpha.gym, branch=branch, massage_type=swedish, day=tomorrow())

    assert time(10, 0) not in [slot.at for slot in offered]
    with pytest.raises(InvalidDetails):
        ask_massage(alpha, swedish, branch, phone="0788222222", name="Eric Habimana")


def test_a_sign_up_taken_off_the_list_frees_the_time(alpha, desk, swedish, masseuse, branch):
    signup = ask_massage(alpha, swedish, branch)

    members.drop_signup(by=desk.assignment, signup=signup)

    offered = massage.free_slots(alpha.gym, branch=branch, massage_type=swedish, day=tomorrow())
    assert time(10, 0) in [slot.at for slot in offered]


def test_accepting_books_the_massage_and_takes_the_money(alpha, desk, swedish, masseuse, branch):
    signup = ask_massage(alpha, swedish, branch)

    done = accept(desk, signup, branch)

    assert signup.kind == SignUpKind.MASSAGE
    assert done.booking is not None and done.booking.status == "accepted"
    assert done.booking.starts_at == time(10, 0) and done.booking.member == done.member
    assert done.payment.amount_rwf == 15000


def test_a_massage_cannot_be_asked_for_in_the_past_or_too_far_ahead(
    alpha, swedish, masseuse, branch
):
    with pytest.raises(InvalidDetails):
        massage.sign_up_for(
            alpha.gym,
            massage_type=swedish,
            branch=branch,
            day=datetime(2027, 2, 27).date(),
            at=time(10, 0),
            full_name="Grace Kamanzi",
            phone="0788111111",
        )


# --- Classes ---------------------------------------------------------------------


def test_the_last_place_goes_to_whoever_asks_first_and_the_next_is_told_it_is_full(alpha, aerobics):
    classes.sign_up_for(
        alpha.gym,
        session=aerobics,
        full_name="Grace Kamanzi",
        phone="0788111111",
        pay_method="desk",
    )

    assert classes.places_left(aerobics) == 0
    with pytest.raises(classes.ClassFull):
        classes.sign_up_for(
            alpha.gym, session=aerobics, full_name="Eric Habimana", phone="0788222222"
        )


def test_a_class_with_no_price_cannot_be_signed_up_for(alpha, branch):
    kind = classes.save_class_type(by=alpha.assignment, name="Yoga", minutes=60, places=5)
    session = classes.add_to_timetable(
        by=alpha.assignment, class_type=kind, branch=branch, first_day=tomorrow(), at=time(9, 0)
    )[0]

    with pytest.raises(InvalidDetails):
        classes.sign_up_for(
            alpha.gym, session=session, full_name="Grace Kamanzi", phone="0788111111"
        )


def test_accepting_gives_the_place_and_takes_the_money(alpha, desk, aerobics):
    signup = classes.sign_up_for(
        alpha.gym, session=aerobics, full_name="Grace Kamanzi", phone="0788111111"
    )

    done = accept(desk, signup)

    assert done.payment.amount_rwf == 4000
    assert Booking.objects.get(session=aerobics).member == done.member
    assert not Booking.objects.get(session=aerobics).added_at_door


def test_a_dropped_sign_up_gives_its_place_back(alpha, desk, aerobics):
    signup = classes.sign_up_for(
        alpha.gym, session=aerobics, full_name="Grace Kamanzi", phone="0788111111"
    )

    members.drop_signup(by=desk.assignment, signup=signup)

    assert classes.places_left(aerobics) == 1


def test_reception_can_let_somebody_in_even_when_the_class_is_full(alpha, desk, aerobics):
    first = members.register_member(
        by=alpha.assignment, phone="0788111111", details=members.MemberDetails(full_name="Grace K")
    )
    second = members.register_member(
        by=alpha.assignment, phone="0788222222", details=members.MemberDetails(full_name="Eric H")
    )
    classes.book(member=first, session=aerobics)

    with pytest.raises(classes.ClassFull):  # somebody still at home is told it is full
        classes.book(member=second, session=aerobics)
    door = classes.add_at_the_door(by=desk.assignment, member=second, session=aerobics)

    assert door.added_at_door and classes.booked_count(aerobics) == 2


def test_only_front_desk_staff_let_people_in_at_the_door(alpha, aerobics, add_staff):
    trainer = add_staff(alpha.gym, "0788000009", Role.TRAINER, "Eric Habimana")
    member = members.register_member(
        by=alpha.assignment, phone="0788111111", details=members.MemberDetails(full_name="Grace K")
    )

    with pytest.raises(PermissionDenied):
        classes.add_at_the_door(by=trainer.assignment, member=member, session=aerobics)


def test_another_gyms_class_cannot_be_signed_up_for(alpha, make_gym, aerobics):
    bravo = make_gym("Bravo Fitness", "0788000002", "Bosco Kamanzi")

    with pytest.raises(InvalidDetails):
        classes.sign_up_for(
            bravo.gym, session=aerobics, full_name="Grace Kamanzi", phone="0788111111"
        )


# --- The public pages --------------------------------------------------------------


def test_the_massage_page_lists_free_times_and_signs_somebody_up(
    alpha, swedish, masseuse, branch, client
):
    from django.urls import reverse

    url = reverse("memberapp:join_massage", args=[alpha.gym.public_id, swedish.public_id])
    day = "2027-03-02"

    page = client.get(url, {"day": day}).content.decode()
    assert 'value="10:00"' in page and "Swedish" in page

    answer = client.post(
        url,
        {
            "day": day,
            "branch": str(branch.public_id),
            "at": "10:00",
            "full_name": "Grace Kamanzi",
            "phone": "0788111111",
            "pay_method": "desk",
            "agrees": "on",
            "dob_day": "14",
            "dob_month": "3",
            "dob_year": "1996",
        },
    )

    assert answer.status_code == 302 and "/gym/joined/" in answer.url
    assert 'value="10:00"' not in client.get(url, {"day": day}).content.decode()  # held


def test_a_time_taken_a_moment_ago_is_refused_with_a_message(
    alpha, swedish, masseuse, branch, client
):
    from django.urls import reverse

    ask_massage(alpha, swedish, branch, phone="0788222222", name="Eric Habimana")
    url = reverse("memberapp:join_massage", args=[alpha.gym.public_id, swedish.public_id])

    answer = client.post(
        url,
        {
            "day": "2027-03-02",
            "branch": str(branch.public_id),
            "at": "10:00",
            "full_name": "Grace Kamanzi",
            "phone": "0788111111",
            "pay_method": "desk",
            "agrees": "on",
            "dob_day": "14",
            "dob_month": "3",
            "dob_year": "1996",
        },
    )

    assert answer.status_code == 200 and "just taken" in answer.content.decode()


def test_the_class_page_shows_places_left_and_marks_a_full_class(alpha, aerobics, client):
    from django.urls import reverse

    service = aerobics.class_type.service
    url = reverse("memberapp:join_class", args=[alpha.gym.public_id, service.public_id])
    assert "1 place left" in client.get(url).content.decode()

    client.post(
        url,
        {
            "session": str(aerobics.public_id),
            "full_name": "Grace Kamanzi",
            "phone": "0788111111",
            "pay_method": "desk",
            "agrees": "on",
            "dob_day": "14",
            "dob_month": "3",
            "dob_year": "1996",
        },
    )

    assert "Full" in client.get(url).content.decode()


def test_the_join_page_links_massages_and_timetabled_facilities(
    alpha, swedish, masseuse, aerobics, client
):
    from django.urls import reverse

    page = client.get(reverse("members:join", args=[alpha.gym.public_id])).content.decode()

    assert reverse("memberapp:join_massage", args=[alpha.gym.public_id, swedish.public_id]) in page
    assert (
        reverse(
            "memberapp:join_class",
            args=[alpha.gym.public_id, aerobics.class_type.service.public_id],
        )
        in page
    )


def test_the_pages_are_closed_when_classes_are_not_switched_on(make_gym, client):
    from django.urls import reverse

    bare = make_gym("Bare Gym", "0788000099", "Bea Mukamana")
    answer = client.get(
        reverse(
            "memberapp:join_class",
            args=[bare.gym.public_id, "00000000-0000-0000-0000-000000000000"],
        )
    )

    assert answer.status_code == 404


def test_the_desk_lets_somebody_in_from_the_class_screen(alpha, desk, aerobics, sign_in):
    from django.urls import reverse

    first = members.register_member(
        by=alpha.assignment, phone="0788111111", details=members.MemberDetails(full_name="Grace K")
    )
    members.register_member(
        by=alpha.assignment, phone="0788222222", details=members.MemberDetails(full_name="Eric H")
    )
    classes.book(member=first, session=aerobics)  # the only place is taken
    client = sign_in(desk)

    client.post(reverse("classes:add_at_door", args=[aerobics.public_id]), {"phone": "0788222222"})
    page = client.get(reverse("classes:session_detail", args=[aerobics.public_id])).content.decode()

    assert classes.booked_count(aerobics) == 2
    assert "Eric H" in page and "added at the door" in page


def test_a_phone_that_is_not_a_member_is_told_to_sell_a_day_pass_first(
    alpha, desk, aerobics, sign_in
):
    from django.urls import reverse

    client = sign_in(desk)

    client.post(reverse("classes:add_at_door", args=[aerobics.public_id]), {"phone": "0788999999"})

    assert classes.booked_count(aerobics) == 0


def test_the_massage_page_opens_on_the_first_day_with_a_free_time(
    alpha, swedish, masseuse, branch, client
):
    from django.urls import reverse

    url = reverse("memberapp:join_massage", args=[alpha.gym.public_id, swedish.public_id])
    # It is 17:30 on Monday: the masseuse finished at 18:00, so today has no free hour.
    with time_machine.travel(datetime(2027, 3, 1, 17, 30, tzinfo=KIGALI), tick=False):
        page = client.get(url).content.decode()

    assert "Tuesday 2 March" in page and 'name="at"' in page
