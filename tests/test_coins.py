# ruff: noqa: F811  (fixtures are imported from the desk tests)
"""
Coins (decision 0053): one wallet per person, earned only from proven records,
never paid twice, corrected by reversal, spent on rewards set by the platform.
"""

import uuid
from datetime import timedelta

import pytest
from django.db import DatabaseError, transaction
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.attendance import services as attendance
from apps.attendance.models import CheckIn, CheckInMethod
from apps.billing import services as billing
from apps.billing.services import PaymentInput
from apps.coins import earning
from apps.coins import services as coins
from apps.coins.models import CoinEntry, MessageTap, Rule
from apps.gyms.models import Role
from apps.members.services import InvalidDetails
from tests.test_frontdesk import alpha, branch, monthly, new_member  # noqa: F401

pytestmark = pytest.mark.django_db


@pytest.fixture
def desk(alpha, branch, add_staff):
    return add_staff(alpha.gym, "0788000222", Role.RECEPTIONIST, name="Diane Desk", branch=branch)


@pytest.fixture
def platform(alpha):
    User.objects.filter(pk=alpha.user.pk).update(is_staff=True)
    return User.objects.get(pk=alpha.user.pk)


def settle(days_ahead=0):
    return earning.settle(timezone.localdate() + timedelta(days=days_ahead))


def coins_of(person, rule=None):
    rows = CoinEntry.objects.filter(person=person)
    return sum(e.coins for e in (rows.filter(rule=rule) if rule else rows))


def renew(staff, member, package):
    """Renew early: the new month starts when the current one ends."""
    current = member.memberships.order_by("-end_date").first()
    return billing.sell_membership(
        by=staff.assignment,
        member=member,
        package=package,
        start_date=current.end_date + timedelta(days=1),
        idempotency_key=uuid.uuid4(),
        payment=PaymentInput(method="cash"),
    )


def test_a_check_in_earns_10_and_the_first_visit_20_once(alpha, branch, monthly, desk):
    eric = new_member(desk, monthly)
    attendance.check_in(by=desk.assignment, member=eric, branch=branch)

    settle()
    settle()  # safe to run twice

    assert coins_of(eric.person, Rule.CHECK_IN) == 10
    assert coins_of(eric.person, Rule.FIRST_VISIT) == 20
    assert coins.balance(eric.person) == coins_of(eric.person)


def test_the_desk_earns_for_scans_not_manual_check_ins(alpha, branch, monthly, desk):
    eric = new_member(desk, monthly)
    grace = new_member(desk, monthly, name="Grace Uwase", phone="0788111333")
    attendance.check_in(by=desk.assignment, member=eric, branch=branch)  # manual: 0
    attendance.check_in(by=desk.assignment, member=grace, branch=branch, method=CheckInMethod.QR)

    settle()

    assert coins_of(desk.assignment.person, Rule.DESK_SCAN) == 2
    assert coins_of(desk.assignment.person, Rule.NEW_MEMBER) == 80  # two new paying members


def test_coin_entries_can_never_be_changed(alpha, branch, monthly, desk):
    eric = new_member(desk, monthly)
    attendance.check_in(by=desk.assignment, member=eric, branch=branch)
    settle()
    entry = CoinEntry.objects.filter(person=eric.person).first()
    entry.coins = 1000
    with pytest.raises(DatabaseError), transaction.atomic():
        entry.save()


def test_a_reversed_payment_takes_back_what_it_earned(alpha, branch, monthly, desk):
    eric = new_member(desk, monthly)
    settle()
    assert coins_of(desk.assignment.person, Rule.NEW_MEMBER) == 40

    payment = billing.payments_for(eric).first()
    billing.reverse_payment(by=alpha.assignment, payment=payment, reason="Wrong member")
    settle()

    assert coins_of(desk.assignment.person) == 0  # +40 and the -40 correction
    assert CoinEntry.objects.filter(rule=Rule.REVERSAL).count() == 1


def test_whoever_messaged_last_before_a_renewal_gets_the_coins(
    alpha, branch, monthly, desk, add_staff
):
    other = add_staff(alpha.gym, "0788000333", Role.RECEPTIONIST, name="Olive", branch=branch)
    eric = new_member(desk, monthly)
    coins.record_tap(by=desk.assignment, member=eric, reason="ending")
    coins.record_tap(by=other.assignment, member=eric, reason="ending")
    renew(desk, eric, monthly)

    settle()

    assert coins_of(other.assignment.person, Rule.RENEWED_AFTER_MESSAGE) == 20
    assert coins_of(desk.assignment.person, Rule.RENEWED_AFTER_MESSAGE) == 0


def test_the_message_button_records_first_and_only_opens_whatsapp_or_sms(
    alpha, monthly, desk, sign_in
):
    eric = new_member(desk, monthly)
    client = sign_in(desk)
    url = reverse("frontdesk:message_tap", args=[eric.public_id])

    bad = client.post(url, {"to": "https://evil.example/", "reason": "ending"})
    good = client.post(url, {"to": "https://wa.me/250788111222?text=Hi", "reason": "ending"})

    assert bad.status_code == 400
    assert good.status_code == 302 and good["Location"].startswith("https://wa.me/")
    assert MessageTap.objects.filter(member=eric).count() == 1


def test_a_kept_weekly_promise_pays_10_per_visit_promised(alpha, branch, monthly, desk):
    eric = new_member(desk, monthly)
    today = timezone.localdate()
    last_monday = earning.monday(today) - timedelta(days=7)
    coins.set_promise(eric.person, 2, today=last_monday)
    for day in (last_monday, last_monday + timedelta(days=2)):
        CheckIn.objects.create(gym=alpha.gym, member=eric, branch=branch, checked_in_on=day)

    settle()

    assert coins_of(eric.person, Rule.WEEK_KEPT) == 20


def test_a_new_promise_counts_from_next_monday(alpha, monthly, desk):
    eric = new_member(desk, monthly)
    today = timezone.localdate()
    coins.set_promise(eric.person, 1, today=today)
    later = coins.set_promise(eric.person, 4, today=today)
    assert later.from_week == earning.monday(today) + timedelta(days=7)
    with pytest.raises(InvalidDetails):
        coins.set_promise(eric.person, 5)


def test_rewards_are_set_by_the_platform_and_bought_with_coins(
    alpha, branch, monthly, desk, platform
):
    eric = new_member(desk, monthly)
    with pytest.raises(Exception):  # noqa: B017
        coins.add_reward(user=desk.user, name="Bottle", coins=20)
    bottle = coins.add_reward(user=platform, name="Water bottle", coins=25)

    with pytest.raises(InvalidDetails):
        coins.claim(eric.person, bottle)  # no coins yet
    attendance.check_in(by=desk.assignment, member=eric, branch=branch)
    settle()  # 10 + 20
    made = coins.claim(eric.person, bottle)
    assert coins.balance(eric.person) == 5

    coins.hand_over(by=desk.assignment, made=made)
    with pytest.raises(InvalidDetails):
        coins.hand_over(by=desk.assignment, made=made)
    with pytest.raises(InvalidDetails):
        coins.cancel_claim(eric.person, made)


def test_cancelling_a_reward_gives_the_coins_back(alpha, branch, monthly, desk, platform):
    eric = new_member(desk, monthly)
    attendance.check_in(by=desk.assignment, member=eric, branch=branch)
    settle()
    made = coins.claim(eric.person, coins.add_reward(user=platform, name="Towel", coins=30))
    coins.cancel_claim(eric.person, made)
    assert coins.balance(eric.person) == 30


def test_the_member_sees_their_coins(alpha, branch, monthly, desk, client):
    eric = new_member(desk, monthly)
    attendance.check_in(by=desk.assignment, member=eric, branch=branch)
    settle()

    home = client.get(reverse("memberapp:card", args=[eric.card_token])).content.decode()
    page = client.get(reverse("memberapp:coins", args=[eric.card_token])).content.decode()

    assert "30 coins" in home
    assert "My weekly promise" in page and "First visit ever" in page


def test_staff_see_their_own_wallet(alpha, desk, sign_in):
    page = sign_in(desk).get(reverse("frontdesk:my_coins")).content.decode()
    assert "My coins" in page and "A card scanned at your desk" in page


@pytest.fixture
def coach(alpha, branch, add_staff):
    from apps.classes.models import TrainerProfile

    staff = add_staff(alpha.gym, "0788000444", Role.TRAINER, name="Claude Coach", branch=branch)
    return TrainerProfile.objects.create(gym=alpha.gym, staff=staff.assignment)


def test_a_coach_earns_for_a_session_and_a_thank_you_once(
    alpha, branch, monthly, desk, coach, client
):
    from apps.classes.models import PersonalSession

    eric = new_member(desk, monthly)
    today = timezone.localdate()
    session = PersonalSession.objects.create(
        gym=alpha.gym,
        trainer=coach,
        member=eric,
        branch=branch,
        held_on=today,
        starts_at=timezone.localtime().time(),
    )
    assert coins.sessions_to_thank(eric) == []  # he has not checked in: nothing to thank
    attendance.check_in(by=desk.assignment, member=eric, branch=branch)

    page = reverse("memberapp:coins", args=[eric.card_token])
    client.post(page, {"action": "thanks", "session": session.public_id})
    client.post(page, {"action": "thanks", "session": session.public_id})
    settle()

    coach_person = coach.staff.person
    assert coins_of(coach_person, Rule.THANKS) == 5  # once per session
    assert coins_of(coach_person, Rule.COACH_SESSION) == 10
    assert coins_of(eric.person, Rule.TRAINER_SESSION) == 10


def test_a_class_pays_the_coach_10_plus_5_a_person(alpha, branch, monthly, desk, coach):
    from apps.classes.models import Booking, ClassSession, ClassType

    kind = ClassType.objects.create(gym=alpha.gym, name="Spin")
    today = timezone.localdate()
    session = ClassSession.objects.create(
        gym=alpha.gym,
        class_type=kind,
        branch=branch,
        trainer=coach,
        held_on=today,
        starts_at=timezone.localtime().time(),
        minutes=45,
        places=10,
    )
    for i, phone in enumerate(("0788111501", "0788111502", "0788111503")):
        member = new_member(desk, monthly, name=f"Rider {i}", phone=phone)
        Booking.objects.create(
            gym=alpha.gym,
            session=session,
            member=member,
            came_at=None if i == 2 else timezone.now(),
        )

    settle()

    assert coins_of(coach.staff.person, Rule.CLASS_TAUGHT) == 20  # 10 + 2 people who came


def test_two_coaches_on_a_class_each_get_10_plus_2_a_person(
    alpha, branch, monthly, desk, coach, add_staff
):
    from apps.classes import services as classes  # noqa: PLC0415
    from apps.classes.models import Booking, ClassSession, ClassType, TrainerProfile  # noqa: PLC0415

    helper_staff = add_staff(alpha.gym, "0788000445", Role.TRAINER, name="Helper", branch=branch)
    helper = TrainerProfile.objects.create(gym=alpha.gym, staff=helper_staff.assignment)
    kind = ClassType.objects.create(gym=alpha.gym, name="Circuit")
    session = ClassSession.objects.create(
        gym=alpha.gym,
        class_type=kind,
        branch=branch,
        trainer=coach,
        held_on=timezone.localdate(),
        starts_at=timezone.localtime().time(),
        minutes=45,
        places=10,
    )
    classes.add_helper(by=alpha.assignment, session=session, trainer=helper)
    with pytest.raises(InvalidDetails):
        classes.add_helper(by=alpha.assignment, session=session, trainer=coach)
    for i, phone in enumerate(("0788111601", "0788111602", "0788111603")):
        member = new_member(desk, monthly, name=f"Mover {i}", phone=phone)
        Booking.objects.create(
            gym=alpha.gym, session=session, member=member, came_at=timezone.now()
        )

    settle()

    assert coins_of(coach.staff.person, Rule.CLASS_TAUGHT) == 16  # 10 + 2 x 3
    assert coins_of(helper.staff.person, Rule.CLASS_TAUGHT) == 16


def test_a_clean_shift_pays_10_and_a_short_one_nothing(alpha, branch, desk):
    from apps.frontdesk import services as frontdesk  # noqa: PLC0415

    frontdesk.close_shift(by=desk.assignment, branch=branch, counted_cash_rwf=0)
    frontdesk.close_shift(by=desk.assignment, branch=branch, counted_cash_rwf=500)
    settle()
    assert coins_of(desk.assignment.person, Rule.CLEAN_SHIFT) == 10


def test_reliable_weeks_and_a_called_off_session(alpha, branch, monthly, desk, coach):
    from apps.classes import services as classes  # noqa: PLC0415
    from apps.classes.models import PersonalSession  # noqa: PLC0415

    eric = new_member(desk, monthly)
    last_week = earning.monday(timezone.localdate()) - timedelta(days=7)
    week_before = last_week - timedelta(days=7)
    for week in (week_before, last_week):
        for day in (0, 1, 2):
            on = week + timedelta(days=day)
            PersonalSession.objects.create(
                gym=alpha.gym,
                trainer=coach,
                member=eric,
                branch=branch,
                held_on=on,
                starts_at=timezone.localtime().time(),
            )
            CheckIn.objects.create(gym=alpha.gym, member=eric, branch=branch, checked_in_on=on)
    # Last week the coach also called one session off: that week is not reliable.
    extra = PersonalSession.objects.create(
        gym=alpha.gym,
        trainer=coach,
        member=eric,
        branch=branch,
        held_on=last_week + timedelta(days=4),
        starts_at=timezone.localtime().time(),
    )
    classes.cancel_personal_session(session=extra, by=coach.staff)

    settle()

    assert coins_of(coach.staff.person, Rule.RELIABLE_WEEK) == 10  # only the week before


def test_a_coach_confirmed_record_and_a_finished_challenge(make_gym, client):
    from apps.community.models import Post, PostKind, Profile, Verification  # noqa: PLC0415
    from tests.community_support import (  # noqa: PLC0415
        community_gym,
        into_community,
        member_of,
    )

    staff = community_gym(make_gym, name="Beta Gym", phone="0788000901")
    grace = member_of(staff, "0788111901")
    into_community(client, grace, "grace")
    me = Profile.objects.get(username="grace")
    record = Post.objects.create(author=me, kind=PostKind.RECORD, text="100 kg squat")
    coach_profile = Profile.objects.create(person=me.person, kind="trainer", username="c_one")
    Verification.objects.create(post=record, coach=coach_profile)
    challenge = Post.objects.create(
        author=me,
        kind=PostKind.CHALLENGE,
        text="Plank",
        ends_on=timezone.localdate() + timedelta(days=3),
    )
    Post.objects.create(author=me, kind=PostKind.ENTRY, challenge=challenge, result=60)

    settle()

    assert coins_of(me.person, Rule.RECORD) == 20
    assert coins_of(me.person, Rule.CHALLENGE) == 30
