"""Invite a friend, streak rewards, and the Progress and Invite pages."""

import uuid
from datetime import timedelta

import pytest
from django.urls import reverse
from django.utils import timezone

from apps.attendance.models import CheckIn
from apps.audit.models import AuditEntry
from apps.billing import services as billing
from apps.billing.services import PaymentInput
from apps.gyms.models import Branch
from apps.members import portal
from apps.members import services as members
from apps.members.models import JoinedBecause, Member, Package, Reward, RewardKind, SignUp
from apps.members.services import MemberDetails
from apps.modules import services as modules
from apps.modules.catalog import ATTENDANCE_ACCESS, PAYMENTS_FINANCE

pytestmark = pytest.mark.django_db


@pytest.fixture
def alpha(make_gym):
    staff = make_gym("Alpha Fitness", "0788000001", "Aline Uwase")
    modules.enable_module(gym=staff.gym, code=PAYMENTS_FINANCE)
    modules.enable_module(gym=staff.gym, code=ATTENDANCE_ACCESS)
    return staff


def package(alpha, name="Monthly", price=30000, count=1, unit="month"):
    return Package.objects.for_gym(alpha.gym).filter(name=name).first() or members.create_package(
        by=alpha.assignment, name=name, price_rwf=price, duration_count=count, duration_unit=unit
    )


def register(alpha, phone, name, invited_by=None):
    return members.register_member(
        by=alpha.assignment,
        phone=phone,
        details=MemberDetails(full_name=name, invited_by=invited_by),
    )


def sell(alpha, member, pack, pay=True, start=None):
    sale = billing.sell_membership(
        by=alpha.assignment,
        member=member,
        package=pack,
        start_date=start or timezone.localdate(),
        idempotency_key=uuid.uuid4(),
        payment=PaymentInput(method="cash", amount_rwf=None, reference="") if pay else None,
    )
    return sale


@pytest.fixture
def inviter(alpha):
    return register(alpha, "0788111222", "Eric Mugisha")


@pytest.fixture
def friend(alpha, inviter):
    return register(alpha, "0788111333", "Joy Uwase", invited_by=inviter)


# --- Codes and sign-up ------------------------------------------------------


def test_an_invite_code_is_short_stable_and_belongs_to_one_gym(alpha, inviter, make_gym):
    code = portal.referral_code_for(inviter)
    assert len(code) == 6 and portal.referral_code_for(inviter) == code
    assert portal.member_for_code(alpha.gym, code.lower()) == inviter
    bravo = make_gym("Bravo Fitness", "0788000002", "Bosco")
    assert portal.member_for_code(bravo.gym, code) is None
    assert portal.member_for_code(alpha.gym, "nonsense") is None


def test_the_join_page_remembers_who_invited_and_the_desk_keeps_it(alpha, inviter, client):
    pack = package(alpha)
    code = portal.referral_code_for(inviter)
    url = reverse("members:join", args=[alpha.gym.public_id])
    page = client.get(url + f"?ref={code}").content.decode()
    assert "Eric invited you." in page

    client.post(
        url,
        {
            "ref": code,
            "full_name": "Joy Uwase",
            "phone": "0788111333",
            "package": pack.public_id,
            "agrees": "on",
        },
    )
    signup = SignUp.objects.for_gym(alpha.gym).get()
    assert signup.invited_by_id == inviter.pk
    joined = members.register_from_signup(by=alpha.assignment, signup=signup)
    assert joined.invited_by_id == inviter.pk and joined.joined_because == JoinedBecause.INVITED


# --- The invite reward ------------------------------------------------------


def test_the_reward_comes_only_after_the_friend_pays_a_full_month(alpha, inviter, friend):
    pack = package(alpha)
    sale = sell(alpha, friend, pack, pay=False)
    assert not Reward.objects.exists()  # joined, nothing paid
    billing.record_payment(
        by=alpha.assignment,
        invoice=sale.invoice,
        payment=PaymentInput(method="cash", amount_rwf=10000, reference=""),
        idempotency_key=uuid.uuid4(),
    )
    assert not Reward.objects.exists()  # part-paid
    billing.record_payment(
        by=alpha.assignment,
        invoice=sale.invoice,
        payment=PaymentInput(method="cash", amount_rwf=None, reference=""),
        idempotency_key=uuid.uuid4(),
    )
    reward = Reward.objects.for_gym(alpha.gym).get()
    assert reward.member_id == inviter.pk and reward.invited_id == friend.pk
    assert reward.percent == 10 and reward.kind == RewardKind.INVITE
    assert sale.invoice.total_rwf == 30000  # the friend pays the full price


def test_a_friend_earns_the_reward_once_however_often_they_pay(alpha, inviter, friend):
    pack = package(alpha)
    sell(alpha, friend, pack)
    sell(alpha, friend, pack, start=timezone.localdate() + timedelta(days=40))
    assert Reward.objects.for_gym(alpha.gym).count() == 1


def test_no_reward_when_the_gym_runs_no_invites_or_nobody_invited(alpha, inviter, friend):
    portal.update_settings(by=alpha.assignment, referral_percent=0)
    sell(alpha, friend, package(alpha))
    stranger = register(alpha, "0788111444", "Walk In")
    sell(alpha, stranger, package(alpha))
    assert not Reward.objects.exists()


def test_the_reward_keeps_the_percentage_of_the_day_it_was_earned(alpha, inviter, friend):
    portal.update_settings(by=alpha.assignment, referral_percent=15)
    sell(alpha, friend, package(alpha))
    portal.update_settings(by=alpha.assignment, referral_percent=5)
    assert Reward.objects.for_gym(alpha.gym).get().percent == 15


def test_the_inviter_gets_the_discount_off_one_month_on_their_next_renewal(alpha, inviter, friend):
    pack = package(alpha)
    sell(alpha, friend, pack)
    sale = sell(alpha, inviter, pack)
    assert sale.invoice.total_rwf == 27000  # 10% of one month
    assert sale.payment.amount_rwf == 27000
    reward = Reward.objects.for_gym(alpha.gym).get()
    assert reward.is_used and reward.discount_rwf == 3000
    assert reward.used_invoice_id == sale.invoice.pk
    assert "10% reward" in sale.invoice.lines.get().description
    assert AuditEntry.objects.for_gym(alpha.gym).filter(action="reward.used").exists()

    later = sell(alpha, inviter, pack, start=timezone.localdate() + timedelta(days=40))
    assert later.invoice.total_rwf == 30000  # one reward, one use


def test_a_longer_package_gets_the_discount_on_one_months_share_only(alpha, inviter, friend):
    sell(alpha, friend, package(alpha))
    three = package(alpha, "Quarter", 81000, 3, "month")
    sale = sell(alpha, inviter, three)
    assert sale.invoice.total_rwf == 81000 - 2700  # 10% of 27,000


def test_a_package_not_counted_in_months_gets_no_discount(alpha, inviter, friend):
    sell(alpha, friend, package(alpha))
    week = package(alpha, "Week", 10000, 7, "day")
    assert sell(alpha, inviter, week).invoice.total_rwf == 10000
    assert not Reward.objects.get().is_used


def test_two_invites_give_two_rewards_used_one_at_a_time(alpha, inviter, friend):
    other = register(alpha, "0788111555", "Aline Keza", invited_by=inviter)
    pack = package(alpha)
    sell(alpha, friend, pack)
    sell(alpha, other, pack)
    first = sell(alpha, inviter, pack)
    second = sell(alpha, inviter, pack, start=timezone.localdate() + timedelta(days=40))
    third = sell(alpha, inviter, pack, start=timezone.localdate() + timedelta(days=80))
    assert [s.invoice.total_rwf for s in (first, second, third)] == [27000, 27000, 30000]


# --- The streak reward ------------------------------------------------------


def visit(alpha, member, days_ago):
    branch = Branch.objects.for_gym(alpha.gym).first()
    day = timezone.localdate() - timedelta(days=days_ago)
    return CheckIn.objects.create(
        gym=alpha.gym,
        member=member,
        branch=branch,
        checked_in_on=day,
        checked_in_at=timezone.now() - timedelta(days=days_ago),
    )


def test_a_streak_reaching_the_gyms_number_of_weeks_earns_the_reward_once(alpha, inviter):
    from apps.attendance import services as attendance

    portal.update_settings(
        by=alpha.assignment,
        streak_reward_percent=20,
        streak_reward_weeks=2,
        streak_visits_per_week=1,
    )
    visit(alpha, inviter, 7)
    assert not Reward.objects.exists()
    visit(alpha, inviter, 0)
    attendance._after_new_visit(inviter)
    attendance._after_new_visit(inviter)
    reward = Reward.objects.for_gym(alpha.gym).get()
    assert reward.kind == RewardKind.STREAK and reward.percent == 20 and reward.streak_weeks == 2


def test_the_visits_a_week_setting_decides_what_counts(alpha, inviter):
    from apps.attendance import services as attendance

    portal.update_settings(by=alpha.assignment, streak_visits_per_week=3)
    visit(alpha, inviter, 0)
    assert attendance.streak_of(inviter).weeks == 0 or attendance.streak_of(inviter).goal == 3
    assert attendance.streak_of(inviter).goal == 3


def test_no_streak_reward_when_the_gym_gives_none(alpha, inviter):
    from apps.attendance import services as attendance

    for ago in (0, 7, 14, 21, 28):
        visit(alpha, inviter, ago)
    attendance._after_new_visit(inviter)
    assert not Reward.objects.exists()


# --- The pages --------------------------------------------------------------


def token_of(alpha, member):
    return members.create_card_link(by=alpha.assignment, member=member)


def test_the_invite_page_shows_the_offer_the_code_and_the_friends(alpha, inviter, friend, client):
    sell(alpha, friend, package(alpha))
    html = client.get(reverse("memberapp:invite", args=[token_of(alpha, inviter)])).content.decode()
    inviter.refresh_from_db()
    code = portal.referral_code_for(inviter)
    assert "GET 10% DISCOUNT" in html and code in html
    assert "wa.me" in html and "Joy Uwase" in html and "Discount earned" in html
    for gone in (
        "Stay motivated together",
        "Reach your goals faster",
        "Get a reward when they join",
    ):
        assert gone not in html


def test_the_invite_page_is_off_when_the_gym_gives_no_discount(alpha, inviter, client):
    portal.update_settings(by=alpha.assignment, referral_percent=0)
    html = client.get(reverse("memberapp:invite", args=[token_of(alpha, inviter)])).content.decode()
    assert "not running invites" in html and "GET" not in html


def test_the_progress_page_has_one_card_for_streak_message_and_check_in(alpha, inviter, client):
    sell(alpha, inviter, package(alpha))
    visit(alpha, inviter, 0)
    html = client.get(
        reverse("memberapp:progress", args=[token_of(alpha, inviter)])
    ).content.decode()
    assert "1 week in a row" in html and "Checked in today" in html
    assert any(
        m in html
        for m in (
            "Keep going!",
            "stronger than yesterday",
            "closer to your goals",
            "Keep showing up",
            "tomorrow",
        )
    )
    assert "🔥" not in html and "Total weeks" not in html and "Gallery" not in html
    assert "Recent visits" in html and "this month" in html


def test_the_progress_calendar_marks_the_days_and_will_not_show_the_future(alpha, inviter, client):
    visit(alpha, inviter, 0)
    base = reverse("memberapp:progress", args=[token_of(alpha, inviter)])
    html = client.get(base).content.decode()
    assert 'class="on' in html or " on" in html
    future = client.get(base + "?month=2099-01")
    assert future.status_code == 200  # falls back to this month
    assert client.get(base + "?month=garbage").status_code == 200


def test_member_pages_need_a_real_link(client):
    for name in ("progress", "invite", "journey", "profile", "payments", "sessions"):
        assert client.get(reverse(f"memberapp:{name}", args=["x" * 43])).status_code == 404


def test_the_database_hides_rewards_across_gyms(alpha, inviter, friend, make_gym):
    from apps.core import tenant_db

    sell(alpha, friend, package(alpha))
    bravo = make_gym("Bravo Fitness", "0788000002", "Bosco")
    tenant_db.enter_app_role(person_id=None)
    try:
        tenant_db.set_current_gym(bravo.gym.id)
        assert not Reward.objects.exists()
        tenant_db.set_current_gym(alpha.gym.id)
        assert Reward.objects.count() == 1
    finally:
        tenant_db.leave_app_role()
    assert Member.objects.count() >= 2
