"""Gym plans with Gym OS: the free month, paying, limited mode, limits. Decision 0061."""

from datetime import date, timedelta

import pytest
from django.db import connection
from django.db.utils import DatabaseError
from django.urls import reverse
from django.utils import timezone

from apps.gyms import plans
from apps.gyms import services as gym_services
from apps.gyms.models import Plan, PlanPayment, Subscription
from apps.modules import services as modules
from apps.modules.catalog import (
    BUSINESS_INTELLIGENCE,
    INVENTORY_MAINTENANCE,
    PAYMENTS_FINANCE,
    RETENTION_LOYALTY,
    SALES_GROWTH,
)
from apps.modules.plans import CRM, LEAD_LIST, has_feature

pytestmark = pytest.mark.django_db

TODAY = date(2027, 1, 10)


@pytest.fixture
def owner(make_gym):
    return make_gym("Alpha Fitness", "0788000001", "Aline Uwase")


def started(owner, members=90, today=TODAY):
    plans.start(gym=owner.gym, members=members, actor=owner.person, today=today)
    modules.apply_plan(gym=owner.gym)
    return owner.gym


def pay(owner, months=1, today=TODAY, amount=None):
    return plans.record_payment(
        gym=owner.gym,
        months=months,
        method="momo",
        reference="MP12345",
        actor=owner.person,
        amount=amount,
        today=today,
    )


def test_the_size_a_gym_gives_picks_its_plan():
    assert plans.suggest_plan(0) == Plan.BASIC
    assert plans.suggest_plan(100) == Plan.BASIC
    assert plans.suggest_plan(101) == Plan.STANDARD
    assert plans.suggest_plan(200) == Plan.STANDARD
    assert plans.suggest_plan(201) == Plan.PREMIUM


def test_a_new_gym_gets_a_free_month_of_everything(owner):
    gym = started(owner, members=90)
    s = plans.standing(gym, TODAY)
    assert s.state == plans.TRIAL
    assert s.plan.code == Plan.BASIC  # what it moves to afterwards
    assert s.working_plan.code == Plan.PREMIUM
    assert s.ends_on == TODAY + timedelta(days=29)
    assert Subscription.objects.get(gym=gym).members_at_signup == 90


def test_the_free_month_switches_every_application_on(owner):
    gym = started(owner)
    for code in (SALES_GROWTH, INVENTORY_MAINTENANCE, BUSINESS_INTELLIGENCE):
        assert modules.is_switched_on(gym, code)


def test_after_the_free_month_an_unpaid_gym_is_limited(owner):
    gym = started(owner)
    later = TODAY + timedelta(days=30)
    assert plans.standing(gym, later).state == plans.LIMITED


def test_unpaid_members_notice_nothing_and_staff_tools_rest(owner, monkeypatch):
    from apps.modules.plans import staff_tools_resting

    gym = started(owner)
    monkeypatch.setattr(timezone, "localdate", lambda: TODAY + timedelta(days=40))
    # Everything the plan had stays on for members (coins, classes, community...).
    assert modules.is_enabled(gym, PAYMENTS_FINANCE)
    assert modules.is_enabled(gym, RETENTION_LOYALTY)
    # The owner's and staff's extras rest.
    assert staff_tools_resting(gym)
    assert not has_feature(gym, LEAD_LIST)


def test_basic_has_no_sales_or_shop_but_keeps_its_data_switched_on(owner, monkeypatch):
    gym = started(owner, members=50)
    pay(owner, today=TODAY)
    monkeypatch.setattr(timezone, "localdate", lambda: TODAY + timedelta(days=35))
    assert plans.standing(gym).state == plans.PAID
    assert not modules.is_enabled(gym, SALES_GROWTH)
    assert not modules.is_enabled(gym, INVENTORY_MAINTENANCE)
    assert modules.is_switched_on(gym, SALES_GROWTH)  # nothing lost; moving up opens it


def test_standard_has_the_lead_list_but_not_the_full_crm(owner, monkeypatch):
    gym = started(owner, members=150)
    pay(owner)
    monkeypatch.setattr(timezone, "localdate", lambda: TODAY + timedelta(days=35))
    assert has_feature(gym, LEAD_LIST)
    assert not has_feature(gym, CRM)


def test_paying_early_never_loses_a_day(owner):
    started(owner)
    first = pay(owner, today=TODAY + timedelta(days=5))
    assert first.covers_from == TODAY + timedelta(days=30)  # the day after the free month
    second = pay(owner, today=TODAY + timedelta(days=6))
    assert second.covers_from == first.covers_to + timedelta(days=1)


def test_a_limited_gym_that_pays_starts_again_from_today(owner):
    started(owner)
    late = TODAY + timedelta(days=50)
    payment = pay(owner, today=late)
    assert payment.covers_from == late
    assert plans.standing(owner.gym, late).state == plans.PAID


def test_a_year_costs_ten_months(owner):
    started(owner, members=50)
    payment = pay(owner, months=12)
    assert payment.amount == 75_000 * 10
    assert payment.covers_to == date(2028, 2, 8)  # twelve months from 9 Feb 2027


def test_months_end_on_the_right_day_in_short_months():
    assert plans._add_months(date(2027, 1, 31), 1) == date(2027, 2, 28)


def test_a_reversed_payment_no_longer_counts(owner):
    started(owner)
    payment = pay(owner)
    plans.reverse_payment(payment=payment, reason="Wrong gym", actor=owner.person)
    assert plans.paid_until(owner.gym) is None


def test_a_reversal_needs_a_reason(owner):
    started(owner)
    payment = pay(owner)
    with pytest.raises(plans.PlanProblem):
        plans.reverse_payment(payment=payment, reason="  ", actor=owner.person)


def test_plan_payments_are_permanent(owner):
    started(owner)
    payment = pay(owner)
    with pytest.raises(DatabaseError), connection.cursor() as cursor:
        cursor.execute("UPDATE gyms_planpayment SET amount = 1 WHERE id = %s", [payment.id])


def test_basic_is_for_one_branch(owner, monkeypatch):
    started(owner, members=50)
    pay(owner)
    monkeypatch.setattr(timezone, "localdate", lambda: TODAY + timedelta(days=35))
    with pytest.raises(gym_services.InvalidGymDetails):
        gym_services.create_branch(by=owner.assignment, name="Kimihurura")


def test_a_gym_with_two_branches_cannot_move_down_to_basic(owner):
    started(owner, members=150)
    gym_services.create_branch(by=owner.assignment, name="Kimihurura")
    with pytest.raises(plans.PlanProblem):
        plans.change_plan(gym=owner.gym, plan=Plan.BASIC, actor=owner.person)


def test_gyms_from_before_plans_keep_everything(owner):
    assert plans.standing(owner.gym).state == plans.NO_PLAN
    assert has_feature(owner.gym, CRM)


def test_passing_the_member_limit_is_shown_not_blocked(owner, monkeypatch):
    from apps.dashboard import services as dashboard

    gym = started(owner, members=10)
    monkeypatch.setattr(dashboard.members, "members_with_valid_membership", _fake_count(101))
    usage = dashboard.plan_usage(gym, TODAY)
    assert usage.over_limit
    assert usage.next_plan.code == Plan.STANDARD


def _fake_count(n):
    class Rows:
        def count(self):
            return n

    return lambda gym, day: Rows()


def test_the_owner_sees_the_plan_page_and_how_to_pay(owner, sign_in, client, settings):
    settings.GYMOS_PAY_MOMO_NUMBER = "0700 000 000"
    started(owner, today=timezone.localdate())
    sign_in(owner)
    page = client.get(reverse("dashboard:plan")).content.decode()
    assert "Your plan" in page
    assert "0700 000 000" in page
    assert "GYM-" in page


def test_unpaid_owner_sees_a_kind_note_instead_of_the_figures(owner, sign_in, client):
    started(owner, today=timezone.localdate() - timedelta(days=60))
    sign_in(owner)
    response = client.get(reverse("dashboard:growth"))
    assert response.status_code == 402
    page = response.content.decode()
    assert "keep working" in page
    assert "Renew the plan" in page


def test_platform_records_a_payment(owner, client):
    started(owner, today=timezone.localdate())
    owner.user.is_staff = True
    owner.user.save(update_fields=["is_staff"])
    client.force_login(owner.user)
    client.post(
        reverse("platformadmin:gym_plan", args=[owner.gym.public_id]),
        {"action": "pay", "months": "1", "method": "bank", "reference": "BK-1", "amount": ""},
    )
    assert PlanPayment.objects.filter(gym=owner.gym, reference="BK-1").exists()


def test_registering_a_gym_starts_its_free_month_from_its_size(owner):
    from apps.platformadmin import services as platform

    owner.user.is_staff = True
    owner.user.save(update_fields=["is_staff"])
    created = platform.register_gym(
        user=owner.user,
        gym_name="Bravo Fitness",
        owner_name="Bosco Kamanzi",
        owner_phone="0788000002",
        members="150",
    )
    s = plans.standing(created.gym)
    assert s.state == plans.TRIAL and s.plan.code == Plan.STANDARD
    assert modules.is_enabled(created.gym, SALES_GROWTH)


def test_owners_are_listed_for_a_reminder_three_days_before(owner):
    from apps.platformadmin import services as platform

    started(owner, today=timezone.localdate() - timedelta(days=26))  # ends in 3 days
    rows = platform.plan_reminders()
    assert [r["gym"] for r in rows] == [owner.gym]
    assert rows[0]["whatsapp"].startswith("https://wa.me/")
