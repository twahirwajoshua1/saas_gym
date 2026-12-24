# ruff: noqa: F811  (pytest fixtures are imported from the other corporate tests)
"""
Company contracts (decision 0052): three steps, prices with branch overrides,
every version kept, platform-only suspend, end early by request, Verified
bills, and reminders when a contract is ending.
"""

from datetime import date, timedelta

import pytest
from django.core import mail
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, InternalError, transaction
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.corporate import services as corp
from apps.corporate.models import BillVerification, ContractRevision, ContractStatus
from apps.gyms import services as gym_services
from apps.gyms.models import Branch
from apps.members.models import Service
from apps.members.services import InvalidDetails
from tests.test_corporate import alpha, employee, make_bill, officer  # noqa: F401
from tests.test_corporate_screens import (  # noqa: F401  (fixtures)
    company,
    gym,
    gym_client,
    officer_client,
)

pytestmark = pytest.mark.django_db


@pytest.fixture
def two_branches(gym):
    gym_services.create_branch(by=gym.assignment, name="Musanze")
    return list(Branch.objects.for_gym(gym.gym).order_by("id"))


@pytest.fixture
def platform_user(make_gym):
    staff = make_gym("Platform Home", "0788000099", owner_name="Platform Admin")
    User.objects.filter(pk=staff.user.pk).update(is_staff=True)
    return User.objects.get(pk=staff.user.pk)


def opened(company, gym, start=None, end=None):
    start = start or timezone.localdate() - timedelta(days=10)
    return corp.open_contract(
        by=company.officer,
        gym_id=gym.gym.id,
        start_date=start,
        end_date=end or start + timedelta(days=365),
    )


def services_of(gym):
    return {s.name: s for s in Service.objects.for_gym(gym.gym)}


def priced(company, gym, **kwargs):
    contract = opened(company, gym, **kwargs)
    s = services_of(gym)
    return corp.fill_prices(
        by=gym.assignment,
        contract=contract,
        prices=corp.GymPrices(payment_days=30, each_service={s["Gym"].id: 2500}),
    )


def running(company, gym, **kwargs):
    contract = priced(company, gym, **kwargs)
    return corp.decide_contract(by=company.officer, contract=contract, approve=True)


def test_one_price_covers_every_branch_and_a_branch_can_differ(gym, company, two_branches):
    kigali, musanze = two_branches
    s = services_of(gym)
    contract = opened(company, gym)

    corp.fill_prices(
        by=gym.assignment,
        contract=contract,
        prices=corp.GymPrices(
            payment_days=30,
            each_service={s["Gym"].id: 2500, s["Sauna"].id: 4000},
            branch_prices={(s["Sauna"].id, musanze.id): 3500},
        ),
    )

    assert corp.prices_for(contract) == {
        (s["Gym"].id, kigali.id): 2500,
        (s["Gym"].id, musanze.id): 2500,
        (s["Sauna"].id, kigali.id): 4000,
        (s["Sauna"].id, musanze.id): 3500,
    }
    assert contract.status == ContractStatus.PROPOSED


def test_sent_back_prices_are_corrected_and_every_version_is_kept(gym, company):
    s = services_of(gym)
    contract = priced(company, gym)

    with pytest.raises(InvalidDetails):
        corp.send_back(by=company.officer, contract=contract, note="  ")
    corp.send_back(by=company.officer, contract=contract, note="Gym should be 2,000 (clause 4)")
    corp.fill_prices(
        by=gym.assignment,
        contract=contract,
        prices=corp.GymPrices(payment_days=30, each_service={s["Gym"].id: 2000}),
    )
    corp.decide_contract(by=company.officer, contract=contract, approve=True)

    steps = list(corp.history(contract).values_list("action", flat=True))
    assert steps == ["opened", "prices", "sent_back", "prices", "approved"]
    versions = [r.prices for r in corp.history(contract) if r.action == "prices"]
    assert versions[0][0]["price"] == 2500 and versions[1][0]["price"] == 2000


def test_history_can_never_be_changed(gym, company):
    contract = opened(company, gym)
    step = ContractRevision.objects.get(contract=contract)
    step.note = "rewritten"
    with pytest.raises((InternalError, IntegrityError, Exception)), transaction.atomic():
        step.save()


def test_prices_are_fixed_once_confirmed(gym, company):
    contract = running(company, gym)
    s = services_of(gym)
    with pytest.raises(InvalidDetails):
        corp.fill_prices(
            by=gym.assignment,
            contract=contract,
            prices=corp.GymPrices(payment_days=30, each_service={s["Gym"].id: 1}),
        )


def test_a_company_cannot_open_two_waiting_contracts_with_one_gym(gym, company):
    opened(company, gym)
    with pytest.raises(InvalidDetails):
        opened(company, gym)


def test_only_the_platform_suspends_and_check_in_stops(gym, company, platform_user):
    contract = running(company, gym)
    today = timezone.localdate()
    assert corp.running_contract(gym.gym, company.company.id, today) == contract

    with pytest.raises(PermissionDenied):
        corp.suspend_contract(user=gym.user, contract=contract, reason="unpaid")
    corp.suspend_contract(user=platform_user, contract=contract, reason="Bills unpaid 3 months")

    assert corp.running_contract(gym.gym, company.company.id, today) is None
    contract.refresh_from_db()
    assert contract.status == ContractStatus.APPROVED  # past visits are still billed
    corp.resume_contract(user=platform_user, contract=contract)
    assert corp.running_contract(gym.gym, company.company.id, today) == contract


def test_ending_early_is_asked_by_the_company_and_decided_by_the_platform(
    gym, company, platform_user
):
    contract = running(company, gym)
    last_day = timezone.localdate() + timedelta(days=5)

    corp.ask_to_end(by=company.officer, contract=contract, on=last_day, reason="Budget cut")
    contract.refresh_from_db()
    assert contract.ended_on is None  # nothing changes until the platform decides

    with pytest.raises(InvalidDetails):
        corp.decide_end_request(user=platform_user, contract=contract, approve=False)
    corp.decide_end_request(user=platform_user, contract=contract, approve=True)
    contract.refresh_from_db()
    assert contract.ended_on == last_day and not contract.end_is_asked


def test_the_gym_and_company_cannot_end_a_contract_with_one_click(gym, company, gym_client):
    contract = running(company, gym)
    assert not hasattr(corp, "end_contract")
    page = gym_client.get(reverse("corporate:contract_detail", args=[contract.public_id]))
    assert "End contract" not in page.content.decode()


def test_the_officer_marks_a_bill_verified_once(alpha, officer, employee):
    bill = make_bill(alpha, officer, employee)
    corp.verify_bill(by=officer, bill=bill)
    with pytest.raises(InvalidDetails):
        corp.verify_bill(by=officer, bill=bill)
    assert BillVerification.objects.filter(bill=bill).count() == 1


def test_reminders_go_at_30_14_and_7_days_once_each(gym, company, settings):
    settings.EMAIL_HOST, settings.DEFAULT_FROM_EMAIL = "smtp.example.org", "gymos@example.org"
    User.objects.filter(person=company.officer.person).update(email="diane@bank.rw")
    start = date(2026, 1, 1)
    running(company, gym, start=start, end=date(2026, 12, 31))

    assert corp.send_contract_reminders(date(2026, 11, 20)) == 0  # 41 days left
    assert corp.send_contract_reminders(date(2026, 12, 1)) == 1  # 30 days left
    assert corp.send_contract_reminders(date(2026, 12, 2)) == 0  # not again
    assert corp.send_contract_reminders(date(2026, 12, 17)) == 1  # 14 days
    assert corp.send_contract_reminders(date(2026, 12, 24)) == 1  # 7 days
    assert [m.to for m in mail.outbox[-3:]] == [["diane@bank.rw"]] * 3
    assert "ends in 7 days" in mail.outbox[-1].subject


def test_the_company_sees_the_ending_soon_warning(gym, company, officer_client):
    today = timezone.localdate()
    running(company, gym, start=today - timedelta(days=300), end=today + timedelta(days=12))
    page = officer_client.get(reverse("corporate:portal_contracts")).content.decode()
    assert "ends in 12 days" in page
