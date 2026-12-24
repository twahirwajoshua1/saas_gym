"""
Gym discounts: offers with dates, and prices changing on a date (decision 0042).

The rules that must not break: nothing is free, a promotion and a reward never
add up, a price change keeps what past sales paid, and one gym cannot touch
another gym's offers.
"""

import uuid
from datetime import timedelta

import pytest
from django.core.exceptions import PermissionDenied
from django.urls import reverse
from django.utils import timezone

from apps.audit.models import AuditEntry
from apps.billing import services as billing
from apps.billing.models import Invoice, InvoiceLine
from apps.billing.services import PaymentInput
from apps.gyms.models import Role
from apps.members import services
from apps.members.models import Promotion, SignUp
from apps.members.services import InvalidDetails, MemberDetails
from apps.modules import services as module_services
from apps.modules.catalog import ATTENDANCE_ACCESS, PAYMENTS_FINANCE

pytestmark = pytest.mark.django_db


@pytest.fixture
def alpha(make_gym):
    staff = make_gym("Alpha Fitness", "0788000001", "Aline Uwase")
    for code in (PAYMENTS_FINANCE, ATTENDANCE_ACCESS):
        module_services.enable_module(gym=staff.gym, code=code)
    return staff


@pytest.fixture
def bravo(make_gym):
    return make_gym("Bravo Fitness", "0788000002", "Bosco Kamanzi")


@pytest.fixture
def gym_service(alpha):
    return services.create_service(by=alpha.assignment, name="Gym", price_rwf=5000)


@pytest.fixture
def monthly(alpha, gym_service):
    return services.create_package(
        by=alpha.assignment,
        name="Gym, monthly",
        price_rwf=35000,
        services=[gym_service],
        duration_count=1,
        duration_unit="month",
    )


def today():
    return timezone.localdate()


def offer(alpha, monthly=None, **extra):
    values = {
        "name": "New Year",
        "kind": "percent",
        "value": 10,
        "starts_on": today(),
        "ends_on": today() + timedelta(days=30),
        "all_packages": True,
    }
    values.update(extra)
    if monthly is not None and "packages" not in extra:
        values["packages"] = [monthly]
        values["all_packages"] = False
    return services.create_promotion(by=alpha.assignment, **values)


def register(alpha, phone, name):
    return services.register_member(
        by=alpha.assignment, phone=phone, details=MemberDetails(full_name=name)
    )


def sell(alpha, member, package, start_date=None, **extra):
    return billing.sell_package(
        by=alpha.assignment,
        member=member,
        package=package,
        start_date=start_date or today(),
        idempotency_key=uuid.uuid4(),
        payment=PaymentInput(method="cash", amount_rwf=None, reference=""),
        **extra,
    )


# --- Offers ---------------------------------------------------------------------


def test_an_offer_takes_money_off_and_the_invoice_says_which(alpha, monthly):
    promo = offer(alpha, monthly, value=20)
    grace = register(alpha, "0788111111", "Grace Kamanzi")

    sale = sell(alpha, grace, monthly)

    assert sale.invoice.total_rwf == 28000
    line = InvoiceLine.objects.for_gym(alpha.gym).get(invoice=sale.invoice)
    assert line.promotion == promo and line.promotion_discount_rwf == 7000
    assert "20% off: New Year" in line.description
    # The package itself still costs what it cost: an offer is not a price change.
    monthly.refresh_from_db()
    assert monthly.price_rwf == 35000


def test_an_offer_in_francs_takes_off_that_many(alpha, monthly):
    offer(alpha, monthly, kind="amount", value=5000)

    price = services.promotion_for(alpha.gym, monthly)

    assert (price.list_price_rwf, price.discount_rwf, price.price_rwf) == (35000, 5000, 30000)


def test_nothing_is_ever_free(alpha, monthly):
    """Even an offer made of more francs than the price cannot take off more than 90%."""
    offer(alpha, monthly, kind="amount", value=999999)

    assert services.promotion_for(alpha.gym, monthly).price_rwf == 3500
    with pytest.raises(InvalidDetails):
        offer(alpha, monthly, kind="percent", value=100)
    with pytest.raises(InvalidDetails):
        offer(alpha, monthly, kind="percent", value=0)


def test_an_offer_is_only_for_its_packages_and_its_days(alpha, monthly, gym_service):
    yearly = services.create_package(
        by=alpha.assignment,
        name="Gym, yearly",
        price_rwf=300000,
        services=[gym_service],
        duration_count=1,
        duration_unit="year",
    )
    offer(alpha, monthly)
    offer(alpha, name="Next month", all_packages=True, starts_on=today() + timedelta(days=5))

    assert services.promotion_for(alpha.gym, monthly).discount_rwf == 3500
    assert services.promotion_for(alpha.gym, yearly).discount_rwf == 0  # not chosen, not started
    later = today() + timedelta(days=6)
    assert services.promotion_for(alpha.gym, yearly, day=later).discount_rwf == 30000


def test_an_offer_for_new_joiners_is_not_for_regulars(alpha, monthly):
    offer(alpha, monthly, new_joiners_only=True, value=50)
    regular = register(alpha, "0788222222", "Eric Habimana")
    first = sell(alpha, regular, monthly)
    assert first.invoice.total_rwf == 17500  # first purchase: a new joiner

    again = sell(alpha, regular, monthly, start_date=today() + timedelta(days=40))
    assert again.invoice.total_rwf == 35000  # no longer new


def test_offers_do_not_add_up_the_best_one_wins(alpha, monthly):
    offer(alpha, monthly, name="Ten", value=10)
    offer(alpha, monthly, name="Twenty", value=20)

    price = services.promotion_for(alpha.gym, monthly)

    assert price.promotion.name == "Twenty" and price.discount_rwf == 7000


def test_a_stopped_offer_stops_and_the_invoice_still_points_at_it(alpha, monthly):
    promo = offer(alpha, monthly)
    grace = register(alpha, "0788111111", "Grace Kamanzi")
    sale = sell(alpha, grace, monthly)

    services.stop_promotion(by=alpha.assignment, promotion=promo)

    assert services.promotion_for(alpha.gym, monthly).promotion is None
    line = InvoiceLine.objects.for_gym(alpha.gym).get(invoice=sale.invoice)
    assert line.promotion == promo  # kept
    assert AuditEntry.objects.for_gym(alpha.gym).filter(action="promotion.stopped").exists()


def test_an_offer_and_a_reward_add_up(alpha, monthly):
    """Question 20 (2026-12-24): the offer comes off first, then the reward off what is left."""
    from apps.members.models import Reward, RewardKind

    offer(alpha, monthly, name="Small", value=5)
    grace = register(alpha, "0788111111", "Grace Kamanzi")
    reward = Reward.objects.create(gym=alpha.gym, member=grace, kind=RewardKind.STREAK, percent=40)

    sale = sell(alpha, grace, monthly)

    reward.refresh_from_db()
    # 35,000 - 5% = 33,250; then 40% of 33,250 = 13,300 off; 19,950 to pay.
    assert sale.invoice.total_rwf == 19950
    assert reward.used_invoice_id == sale.invoice.pk and reward.discount_rwf == 13300
    line = InvoiceLine.objects.for_gym(alpha.gym).get(invoice=sale.invoice)
    assert line.promotion is not None and line.promotion_discount_rwf == 1750
    assert "Small" in line.description and "40% reward" in line.description


def test_only_the_owner_runs_offers_and_only_on_their_own_packages(alpha, bravo, monthly):
    desk = alpha.assignment
    with pytest.raises(PermissionDenied):
        services.create_promotion(
            by=bravo.assignment,
            name="Mine",
            kind="percent",
            value=10,
            starts_on=today(),
            ends_on=today(),
            packages=[monthly],  # another gym's package
        )
    assert not Promotion.objects.exists()
    assert desk is not None


def test_a_wrong_offer_saves_nothing(alpha, monthly):
    for bad in (
        {"name": ""},
        {"ends_on": today() - timedelta(days=1)},
        {"kind": "dozens"},
    ):
        with pytest.raises(InvalidDetails):
            offer(alpha, monthly, **bad)
    with pytest.raises(InvalidDetails):
        offer(alpha, packages=[], all_packages=False)  # chosen, but none ticked
    assert not Promotion.objects.exists()


# --- Joining on the phone ---------------------------------------------------------


def test_the_join_page_shows_the_old_price_crossed_out(alpha, monthly, client):
    offer(alpha, monthly, value=20)

    page = client.get(reverse("members:join", args=[alpha.gym.public_id])).content.decode()

    assert "<s>35,000</s>" in page and "28,000" in page


def test_a_signup_is_priced_with_the_offer_and_the_desk_honours_it(alpha, monthly, client):
    desk = alpha.assignment
    promo = offer(alpha, monthly, value=20)
    signup = services.create_signup(
        alpha.gym,
        full_name="Grace Kamanzi",
        phone="0788123456",
        package=monthly,
        pay_method="desk",
    )
    assert signup.price_rwf == 28000  # what the mobile money code will ask for

    # The offer ends before the person reaches the desk; it still counts.
    Promotion.objects.filter(pk=promo.pk).update(
        starts_on=today() - timedelta(days=10), ends_on=today() - timedelta(days=1)
    )
    SignUp.objects.filter(pk=signup.pk).update(created_at=timezone.now() - timedelta(days=2))
    Promotion.objects.filter(pk=promo.pk).update(ends_on=today() - timedelta(days=1))
    signup.refresh_from_db()
    member = services.register_from_signup(by=desk, signup=signup)
    sale = sell(alpha, member, monthly, promotion_day=timezone.localtime(signup.created_at).date())

    assert sale.invoice.total_rwf == 28000


# --- Price changes ------------------------------------------------------------------


def test_a_price_changes_on_its_day_and_past_sales_keep_their_price(alpha, monthly):
    grace = register(alpha, "0788111111", "Grace Kamanzi")
    before = sell(alpha, grace, monthly)
    change = services.schedule_price_change(
        by=alpha.assignment,
        package=monthly,
        new_price_rwf=30000,
        effective_on=today() + timedelta(days=3),
    )

    assert services.apply_due_price_changes(alpha.gym) == 0
    monthly.refresh_from_db()
    assert monthly.price_rwf == 35000

    from apps.members.models import PriceChange

    PriceChange.objects.filter(pk=change.pk).update(effective_on=today())
    assert services.apply_due_price_changes(alpha.gym) == 1
    assert services.apply_due_price_changes(alpha.gym) == 0  # only once
    monthly.refresh_from_db()
    assert monthly.price_rwf == 30000
    assert Invoice.objects.for_gym(alpha.gym).get(pk=before.invoice.pk).total_rwf == 35000
    entry = AuditEntry.objects.for_gym(alpha.gym).get(action="package.price_changed")
    assert "30,000" in entry.summary and "35,000" in entry.summary


def test_a_price_change_is_made_by_whoever_reads_the_prices_first(alpha, monthly, client):
    from apps.members.models import PriceChange

    change = services.schedule_price_change(
        by=alpha.assignment,
        package=monthly,
        new_price_rwf=30000,
        effective_on=today() + timedelta(days=1),
    )
    PriceChange.objects.filter(pk=change.pk).update(effective_on=today())

    page = client.get(reverse("members:join", args=[alpha.gym.public_id])).content.decode()

    assert "30,000" in page and "35,000" not in page


def test_a_price_change_needs_a_future_day_and_a_different_price(alpha, monthly):
    for price, day in ((35000, 3), (0, 3), (30000, 0), (30000, -2)):
        with pytest.raises(InvalidDetails):
            services.schedule_price_change(
                by=alpha.assignment,
                package=monthly,
                new_price_rwf=price,
                effective_on=today() + timedelta(days=day),
            )


def test_a_planned_change_can_be_called_off(alpha, monthly):
    change = services.schedule_price_change(
        by=alpha.assignment,
        package=monthly,
        new_price_rwf=30000,
        effective_on=today() + timedelta(days=3),
    )

    services.cancel_price_change(by=alpha.assignment, change=change)

    assert not services.scheduled_price_changes(alpha.gym).exists()


# --- The screens --------------------------------------------------------------------


def test_the_owner_sets_an_offer_from_the_screen(alpha, monthly, sign_in):
    client = sign_in(alpha)

    page = client.get(reverse("members:discounts")).content.decode()
    assert "Start an offer" in page and "Change a price from a date" in page

    response = client.post(
        reverse("members:promotion_create"),
        {
            "name": "New Year",
            "kind": "percent",
            "value": "15",
            "scope": "chosen",
            "packages": [str(monthly.public_id)],
            "who": "new",
            "starts_on": str(today()),
            "ends_on": str(today() + timedelta(days=14)),
        },
        follow=True,
    )

    promo = Promotion.objects.get()
    assert promo.value == 15 and promo.new_joiners_only and not promo.all_packages
    assert "New Year" in response.content.decode()


def test_a_receptionist_cannot_reach_the_discounts(alpha, add_staff, sign_in):
    desk = add_staff(alpha.gym, "0788000007", Role.RECEPTIONIST, "Gisele Mugwaneza")

    response = sign_in(desk).get(reverse("members:discounts"))

    assert response.status_code in (302, 403, 404)


def test_another_gym_cannot_stop_my_offer(alpha, bravo, monthly, sign_in):
    promo = offer(alpha, monthly)

    response = sign_in(bravo).post(reverse("members:promotion_stop", args=[promo.public_id]))

    assert response.status_code == 404
    promo.refresh_from_db()
    assert promo.stopped_at is None
