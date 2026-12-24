"""Places, the training log, and the Book / Train / Progress / Offers pages."""

import uuid
from datetime import time, timedelta
from decimal import Decimal

import pytest
from django.core.exceptions import PermissionDenied
from django.urls import reverse
from django.utils import timezone

from apps.billing import services as billing
from apps.billing.services import PaymentInput
from apps.gyms.models import Role
from apps.members import portal
from apps.members import services as members
from apps.members.models import Member, Reward, RewardKind
from apps.members.services import InvalidDetails, MemberDetails
from apps.modules import services as modules
from apps.modules.catalog import ATTENDANCE_ACCESS, PAYMENTS_FINANCE, TRAINING_CLASSES
from apps.places import services as places
from apps.places.models import PlaceKind, PlaceUse
from apps.training import services as training
from apps.training.models import ActivityKind

pytestmark = pytest.mark.django_db


@pytest.fixture
def alpha(make_gym):
    staff = make_gym("Alpha Fitness", "0788000001", "Aline Uwase")
    for code in (PAYMENTS_FINANCE, ATTENDANCE_ACCESS, TRAINING_CLASSES):
        modules.enable_module(gym=staff.gym, code=code)
    return staff


@pytest.fixture
def sauna_service(alpha):
    return members.create_service(by=alpha.assignment, name="Sauna", price_rwf=5000)


def join(alpha, phone, name, *, services=None, price=30000):
    who = members.register_member(
        by=alpha.assignment, phone=phone, details=MemberDetails(full_name=name)
    )
    pack = members.create_package(
        by=alpha.assignment,
        name=f"Monthly {name}",
        price_rwf=price,
        duration_count=1,
        duration_unit="month",
        services=services,
    )
    billing.sell_membership(
        by=alpha.assignment,
        member=who,
        package=pack,
        start_date=timezone.localdate(),
        idempotency_key=uuid.uuid4(),
        payment=PaymentInput(method="cash", amount_rwf=price, reference=""),
    )
    return who


@pytest.fixture
def eric(alpha):
    return join(alpha, "0788111222", "Eric Mugisha")


@pytest.fixture
def branch(eric):
    return eric.branch


def pool(alpha, branch, **more):
    return places.save_place(
        by=alpha.assignment,
        branch=branch,
        name=more.pop("name", "Pool"),
        kind=PlaceKind.POOL,
        use=PlaceUse.SLOT,
        units=more.pop("units", 4),
        pool_length_m=25,
        opens_at=time(0, 0),
        closes_at=time(23, 59),
        **more,
    )


def tomorrow():
    return timezone.localdate() + timedelta(days=1)


# --- Places -----------------------------------------------------------------


def test_only_managers_write_places_down(alpha, branch):
    receptionist = alpha.assignment
    receptionist.role = Role.RECEPTIONIST
    with pytest.raises(PermissionDenied):
        pool(alpha, branch)
    receptionist.role = Role.OWNER


def test_a_place_needs_a_sensible_name_size_and_hours(alpha, branch):
    with pytest.raises(InvalidDetails):
        places.save_place(by=alpha.assignment, branch=branch, name=" ", kind="pool", use="slot")
    with pytest.raises(InvalidDetails):
        pool(alpha, branch, name="Short", slot_minutes=5)
    with pytest.raises(InvalidDetails):
        places.save_place(
            by=alpha.assignment,
            branch=branch,
            name="Backwards",
            kind="court",
            use="slot",
            opens_at=time(20, 0),
            closes_at=time(8, 0),
        )
    pool(alpha, branch)
    with pytest.raises(InvalidDetails) as same:
        pool(alpha, branch)
    assert same.value.reason == "taken"


def test_a_package_that_includes_the_service_lets_the_member_in(alpha, branch, sauna_service, eric):
    sauna = places.save_place(
        by=alpha.assignment,
        branch=branch,
        name="Sauna",
        kind="sauna",
        use="open",
        service=sauna_service,
    )
    assert places.access_for(eric, sauna).allowed is False
    assert places.access_for(eric, sauna).reason == "not_in_package"
    assert places.access_for(eric, sauna).price_rwf == 5000
    plus = join(alpha, "0788222333", "Sauna Sam", services=[sauna_service])
    assert places.access_for(plus, sauna).allowed is True
    with pytest.raises(places.NotAllowed):
        places.check_in(member=eric, place=sauna)
    places.check_in(member=plus, place=sauna)
    assert places.people_in(sauna) == 1


def test_a_member_without_a_running_membership_is_turned_away(alpha, branch):
    stranger = members.register_member(
        by=alpha.assignment, phone="0788333444", details=MemberDetails(full_name="No Pack")
    )
    lane = pool(alpha, branch)
    assert places.access_for(stranger, lane).reason == "no_membership"


def test_booking_takes_a_lane_and_the_place_cannot_be_overfull(alpha, branch, eric):
    lane = pool(alpha, branch, units=1)
    other = join(alpha, "0788444555", "Other One")
    day = tomorrow()
    first = places.book(member=eric, place=lane, day=day, at=time(10, 0))
    assert first.is_open
    with pytest.raises(places.PlaceFull):
        places.book(member=other, place=lane, day=day, at=time(10, 0))
    assert all(slot.at != time(10, 0) for slot in places.free_times(lane, day))


def test_lanes_are_numbered_and_freed_by_cancelling(alpha, branch, eric):
    lane = pool(alpha, branch, units=2)
    friend = join(alpha, "0788555666", "Friend Two")
    day = tomorrow() + timedelta(days=1)
    a = places.book(member=eric, place=lane, day=day, at=time(9, 0))
    b = places.book(member=friend, place=lane, day=day, at=time(9, 0))
    assert {a.unit, b.unit} == {1, 2}
    places.cancel(member=eric, booking=a)
    assert any(s.at == time(9, 0) for s in places.free_times(lane, day))


def test_the_past_and_far_future_cannot_be_booked(alpha, branch, eric):
    lane = pool(alpha, branch)
    with pytest.raises(InvalidDetails):
        places.book(
            member=eric,
            place=lane,
            day=timezone.localdate() + timedelta(days=places.BOOK_AHEAD_DAYS + 3),
            at=time(10, 0),
        )
    with pytest.raises(InvalidDetails):
        places.book(
            member=eric, place=lane, day=timezone.localdate() - timedelta(days=1), at=time(10, 0)
        )


def test_a_frozen_member_cannot_book_while_frozen(alpha, branch, eric):
    lane = pool(alpha, branch)
    membership = members.current_membership(eric)
    members.freeze_membership(
        by=alpha.assignment, membership=membership, start=tomorrow(), days=7, reason="Travel"
    )
    assert places.access_for(eric, lane).allowed  # today is not frozen
    assert places.access_for(eric, lane, tomorrow()).reason == "frozen"
    with pytest.raises(places.NotAllowed) as refused:
        places.book(member=eric, place=lane, day=tomorrow(), at=time(10, 0))
    assert refused.value.reason == "frozen"


def test_how_busy_counts_only_the_branch_asked_about(alpha, branch, eric):
    from apps.attendance import services as attendance
    from apps.gyms import services as gyms

    friend = join(alpha, "0788777888", "Friend Three")
    other_branch = gyms.create_branch(by=alpha.assignment, name="Remera")
    attendance.self_check_in(gym=alpha.gym, branch=branch, member=eric)
    attendance.self_check_in(gym=alpha.gym, branch=other_branch, member=friend)
    assert training.busy_now(alpha.gym) == 2
    assert training.busy_now(alpha.gym, branch=branch) == 1
    assert training.busy_now(alpha.gym, branch=other_branch) == 1


def test_nobody_cancels_somebody_elses_place(alpha, branch, eric):
    lane = pool(alpha, branch)
    other = join(alpha, "0788666777", "Other Two")
    booking = places.book(member=eric, place=lane, day=tomorrow(), at=time(11, 0))
    with pytest.raises(InvalidDetails):
        places.cancel(member=other, booking=booking)


# --- Lifting ----------------------------------------------------------------


def test_last_time_and_a_new_best_are_remembered(eric):
    first = training.open_session(eric, title="Push")
    training.log_set(member=eric, workout=first, exercise="Bench press", kg="50", reps=12)
    training.finish_session(member=eric, workout=first)

    second = training.open_session(eric, title="Push")
    assert training.last_time(eric, "bench PRESS ", before=second).kg == Decimal("50")
    heavier = training.log_set(
        member=eric, workout=second, exercise="bench press", kg="52.5", reps=10
    )
    assert heavier.new_best is True
    same_again = training.log_set(
        member=eric, workout=second, exercise="bench press", kg="52.5", reps=9
    )
    assert same_again.new_best is False  # already this session's best
    assert training.exercise_history(eric, "Bench press")[-1][1] == Decimal("52.5")


def test_the_first_ever_set_is_not_called_a_new_best(eric):
    session = training.open_session(eric)
    assert (
        training.log_set(member=eric, workout=session, exercise="Squat", kg="60", reps=8).new_best
        is False
    )


def test_sets_with_nonsense_numbers_are_refused(eric):
    session = training.open_session(eric)
    for kg, reps in (("abc", 5), ("1000", 5), ("50", 0), ("50", "x")):
        with pytest.raises(InvalidDetails):
            training.log_set(member=eric, workout=session, exercise="Squat", kg=kg, reps=reps)
    with pytest.raises(InvalidDetails):
        training.log_set(member=eric, workout=session, exercise="  ", kg="10", reps=5)


def test_a_finished_session_takes_no_more_sets_and_is_not_anyone_elses(alpha, eric):
    session = training.open_session(eric)
    training.finish_session(member=eric, workout=session)
    with pytest.raises(InvalidDetails):
        training.log_set(member=eric, workout=session, exercise="Squat", kg="60", reps=8)
    other = join(alpha, "0788777888", "Other Three")
    with pytest.raises(InvalidDetails):
        training.log_set(member=other, workout=session, exercise="Squat", kg="60", reps=8)


def test_a_member_and_a_trainer_both_write_plans(alpha, eric):
    plan = training.save_plan(
        member=eric,
        name="Push day",
        exercises=[
            {"name": "Bench press", "sets": 3, "reps": 10, "kg": "50"},
            {"name": "", "sets": 3, "reps": 10},
            {"name": "Dips", "sets": "4", "reps": "8", "kg": ""},
        ],
    )
    assert [e.name for e in plan.exercises.all()] == ["Bench press", "Dips"]
    by_trainer = training.save_plan(
        member=eric, name="Leg day", exercises=[{"name": "Squat"}], by=alpha.assignment
    )
    assert by_trainer.made_by == alpha.assignment.person
    assert training.plans_for(eric).count() == 2
    with pytest.raises(InvalidDetails):
        training.save_plan(member=eric, name="Empty", exercises=[{"name": ""}])


# --- Swims, runs, weight -----------------------------------------------------


def test_laps_become_distance_and_pace(eric):
    result = training.log_activity(
        member=eric, kind=ActivityKind.SWIM, time_text="24:10", laps=40, lap_length_m=25
    )
    assert result.row.distance_m == 1000
    assert training.pace_text(result.row) == "2:25 / 100 m"
    assert training.distance_text(1000) == "1 km" and training.distance_text(450) == "450 m"
    faster = training.log_activity(
        member=eric, kind=ActivityKind.SWIM, time_text="23:35", laps=40, lap_length_m=25
    )
    assert "faster than your best" in faster.new_best


def test_runs_take_kilometres_and_other_things_only_a_time(eric):
    run = training.log_activity(
        member=eric, kind=ActivityKind.RUN, time_text="30:00", distance_m="5"
    )
    assert run.row.distance_m == 5000 and training.pace_text(run.row) == "6:00 / km"
    football = training.log_activity(
        member=eric, kind=ActivityKind.OTHER, time_text="90", note="Football"
    )
    assert football.row.seconds == 5400 and football.row.distance_m is None
    with pytest.raises(InvalidDetails):
        training.log_activity(member=eric, kind=ActivityKind.SWIM, time_text="20:00")
    with pytest.raises(InvalidDetails):
        training.log_activity(
            member=eric, kind=ActivityKind.RUN, time_text="nonsense", distance_m="5"
        )


def test_weight_keeps_one_a_day_smooths_and_measures_the_goal(eric):
    today = timezone.localdate()
    for days_ago, kg in ((6, "76.0"), (4, "75.0"), (2, "75.8"), (0, "74.0")):
        training.log_weight(member=eric, kg=kg, on=today - timedelta(days=days_ago))
    training.log_weight(member=eric, kg="73.8")  # same day: replaces
    training.set_goal(member=eric, target_kg="70")
    view = training.weight_view(eric)
    assert len(view.points) == 4 and view.latest.kg == Decimal("73.8")
    assert view.change == Decimal("-2.2") and view.to_go == Decimal("3.8")
    assert view.trend[-1][1] > view.latest.kg  # the line moves slower than one morning
    for bad in ("10", "500", "abc"):
        with pytest.raises(InvalidDetails):
            training.log_weight(member=eric, kg=bad)
    with pytest.raises(InvalidDetails):
        training.log_weight(member=eric, kg="70", on=today + timedelta(days=1))


# --- The invited friend's welcome discount ----------------------------------


def test_an_invited_friend_gets_a_welcome_discount_taken_off_their_first_month(alpha, eric):
    from apps.members.models import SignUp

    assert portal.settings_for(alpha.gym).friend_percent == 10
    pack = members.create_package(
        by=alpha.assignment,
        name="Friends",
        price_rwf=30000,
        duration_count=1,
        duration_unit="month",
    )
    signup = members.create_signup(
        alpha.gym,
        full_name="Joy Friend",
        phone="0788999000",
        package=pack,
        branch=eric.branch,
        invited_by=eric,
    )
    assert isinstance(signup, SignUp)
    friend = members.register_from_signup(by=alpha.assignment, signup=signup)
    welcome = Reward.objects.get(member=friend, kind=RewardKind.FRIEND)
    assert welcome.percent == 10
    invoice = billing.sell_membership(
        by=alpha.assignment,
        member=friend,
        package=pack,
        start_date=timezone.localdate(),
        idempotency_key=uuid.uuid4(),
    )
    assert invoice.invoice.total_rwf == 27000
    welcome.refresh_from_db()
    assert welcome.used_on is not None
    # And it can be asked for only once.
    again = portal.give_welcome_discount(member=friend)
    assert (
        again.pk == welcome.pk and Reward.objects.filter(member=friend, kind="friend").count() == 1
    )


def test_no_welcome_discount_when_the_gym_gives_none_or_nobody_invited(alpha, eric):
    assert portal.give_welcome_discount(member=eric) is None  # nobody invited Eric
    portal.update_settings(by=alpha.assignment, friend_percent=0)
    eric.invited_by = None
    assert portal.give_welcome_discount(member=eric) is None


# --- The pages -------------------------------------------------------------


@pytest.fixture
def token(alpha, eric):
    return members.create_card_link(by=alpha.assignment, member=eric)


def test_every_new_page_opens_and_has_its_words(client, alpha, eric, token, branch):
    pool(alpha, branch)
    for name, words in (
        ("card", ("Check-in", "This week", "Eric")),
        ("book", ("Reserve classes", "Classes", "Facilities")),
        ("train", ("Start workout", "My plans", "Log activity", "When it's quiet")),
        ("progress", ("Progress", "Consistency", "visits this month", "Read it from a photo")),
        ("offers", ("Offers", "Special deals")),
        ("invite", ("Train together, stay together",)),
    ):
        page = client.get(reverse(f"memberapp:{name}", args=[token]))
        assert page.status_code == 200, name
        html = page.content.decode()
        for word in words:
            assert word in html, (name, word)
        for tab in ("Home", "Book", "Train", "Progress", "Offers"):
            assert tab in html
    # The Check-in quick action still opens the page for scanning the gym's code.
    home = client.get(reverse("memberapp:card", args=[token])).content.decode()
    assert reverse("memberapp:check_in", args=[token]) in home


def test_a_member_books_a_lane_from_the_page(client, alpha, eric, token, branch):
    lane = pool(alpha, branch)
    day = tomorrow()
    page = client.get(reverse("memberapp:place", args=[token, lane.public_id]) + f"?day={day}")
    assert "10:00" in page.content.decode()
    client.post(
        reverse("memberapp:place", args=[token, lane.public_id]),
        {"day": str(day), "at": "10:00"},
    )
    assert places.bookings_for(eric).count() == 1
    html = client.get(reverse("memberapp:book", args=[token]) + "?tab=places").content.decode()
    assert "Pool" in html and "lane" in html


def test_a_package_without_the_service_sees_the_place_greyed_out(
    client, alpha, branch, sauna_service, eric, token
):
    places.save_place(
        by=alpha.assignment,
        branch=branch,
        name="Sauna",
        kind="sauna",
        use="open",
        service=sauna_service,
    )
    html = client.get(reverse("memberapp:book", args=[token]) + "?tab=places").content.decode()
    assert "Not in your package" in html


def test_lifting_from_the_page_shows_last_times_numbers(client, alpha, eric, token):
    start = client.post(reverse("memberapp:workout_start", args=[token]))
    first = start["Location"]
    client.post(first, {"action": "set", "exercise": "Bench press", "kg": "50", "reps": "12"})
    client.post(first, {"action": "finish"})
    second = client.post(reverse("memberapp:workout_start", args=[token]))["Location"]
    client.post(second, {"action": "set", "exercise": "Bench press", "kg": "50", "reps": "12"})
    # A plan brings the exercise back with last time's numbers.
    client.post(
        reverse("memberapp:plan_new", args=[token]),
        {"name": "Push", "name_row": ["Bench press"], "sets": ["3"], "reps": ["10"], "kg": ["50"]},
    )
    plan = training.plans_for(eric).get()
    html = client.get(second).content.decode()
    assert "Bench press" in html and "Last time" in html
    assert plan.name == "Push"


def test_logging_a_swim_and_a_weight_from_the_pages(client, alpha, eric, token, branch):
    pool(alpha, branch)
    client.post(
        reverse("memberapp:activity", args=[token]),
        {"kind": "swim", "laps": "40", "lap_length": "25", "time": "24:10"},
    )
    html = client.get(reverse("memberapp:train", args=[token]) + "?kind=swim").content.decode()
    assert "1 km" in html and "2:25 / 100 m" in html
    client.post(reverse("memberapp:progress", args=[token]), {"action": "weight", "kg": "72.4"})
    html = client.get(reverse("memberapp:progress", args=[token])).content.decode()
    assert '<p class="g-big">72.4<small>kg</small></p>' in html  # the mockup look (0055)


def test_the_calendar_reminder_is_a_real_calendar_file(client, token):
    answer = client.get(
        reverse("memberapp:reminder", args=[token]) + "?day=2030-01-07&at=13:00&title=Training"
    )
    text = answer.content.decode()
    assert answer["Content-Type"].startswith("text/calendar")
    assert "DTSTART:20300107T130000" in text and "SUMMARY:Training" in text


def test_offers_show_rewards_and_the_friend_offer(client, alpha, eric, token):
    Reward.objects.create(gym=alpha.gym, member=eric, kind=RewardKind.STREAK, percent=15)
    html = client.get(reverse("memberapp:offers", args=[token])).content.decode()
    assert "15% off one month" in html and "Your friend gets 10% off" in html


def test_a_massage_can_be_asked_for_from_the_page(client, alpha, eric, token):
    # No masseuse is set up in this gym: the page still opens, and says nothing is free.
    from apps.massage import services as massage

    kind = massage.create_type(
        by=alpha.assignment, name="Deep tissue", minutes=60, price_rwf=25000, commission_rwf=0
    )
    page = client.get(reverse("memberapp:massage_request", args=[token, kind.public_id]))
    assert page.status_code == 200 and "Nothing free" in page.content.decode()


def test_the_owner_adds_a_place_and_a_trainer_writes_a_plan_from_their_pages(
    alpha, eric, branch, sauna_service, sign_in
):
    owner = sign_in(alpha)
    answer = owner.post(
        reverse("memberapp:places_admin"),
        {
            "name": "Main pool",
            "branch": str(branch.public_id),
            "kind": "pool",
            "use": "slot",
            "units": "6",
            "people_per_unit": "1",
            "slot_minutes": "45",
            "opens_at": "06:00",
            "closes_at": "20:00",
            "pool_length_m": "25",
            "service": str(sauna_service.public_id),
        },
        follow=True,
    )
    assert "Saved" in answer.content.decode()
    place = places.places_for(alpha.gym).get()
    assert place.units == 6 and place.pool_length_m == 25 and place.service_id == sauna_service.pk
    bad = owner.post(
        reverse("memberapp:places_admin"),
        {"name": "", "branch": str(branch.public_id), "kind": "pool", "use": "slot"},
        follow=True,
    )
    assert "Give the place a name" in bad.content.decode()

    plans = reverse("memberapp:member_plans", args=[eric.public_id])
    owner.post(
        plans,
        {"name": "Leg day", "name_row": ["Squat"], "sets": ["5"], "reps": ["5"], "kg": ["80"]},
    )
    assert training.plans_for(eric).get().made_by == alpha.assignment.person


def test_the_owner_sets_the_friend_discount_and_the_invite_picture(alpha, sign_in):
    import io

    from PIL import Image

    owner = sign_in(alpha)
    owner.post(reverse("memberapp:settings"), {"friend_percent": "15", "referral_percent": "10"})
    assert portal.settings_for(alpha.gym).friend_percent == 15
    out = io.BytesIO()
    Image.new("RGB", (1200, 900), "#3355aa").save(out, "PNG")
    out.name = "us.png"
    out.seek(0)
    owner.post(reverse("memberapp:invite_photo_upload"), {"photo": out})
    kept = portal.invite_photo_of(alpha.gym)
    assert kept and Image.open(io.BytesIO(kept)).size == (960, 540)
    assert owner.post(reverse("memberapp:settings"), {"friend_percent": "500"}, follow=True)


def test_the_database_hides_places_and_training_across_gyms(alpha, make_gym, eric, branch):
    from apps.core import tenant_db
    from apps.places.models import Place
    from apps.training.models import WeightLog

    pool(alpha, branch)
    training.log_weight(member=eric, kg="70")
    bravo = make_gym("Bravo Fitness", "0788000002", "Bosco")
    tenant_db.enter_app_role(person_id=None)
    try:
        tenant_db.set_current_gym(bravo.gym.id)
        assert not Place.objects.exists() and not WeightLog.objects.exists()
        tenant_db.set_current_gym(alpha.gym.id)
        assert Place.objects.count() == 1 and WeightLog.objects.count() == 1
    finally:
        tenant_db.leave_app_role()
    assert Member.objects.count() >= 1
