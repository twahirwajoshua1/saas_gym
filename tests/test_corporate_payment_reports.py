"""
A company telling a gym it has paid, and the gym answering.

The rule being protected here: the payer never writes money into the payee's
books. A report is a claim until the gym finds the money, and the database
enforces that split as well as the services do.
"""

import uuid
from datetime import date, timedelta

import pytest
import time_machine
from django.core.exceptions import PermissionDenied
from django.db import DatabaseError, connection, transaction
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.core import tenant_db
from apps.corporate import services as corp
from apps.corporate.models import PaymentReport
from apps.corporate.services import ContractTerms, EmployeeDetails
from apps.gyms.models import Branch, Role
from apps.members import services as member_services
from apps.members.services import InvalidDetails
from apps.modules import services as module_services
from apps.modules.catalog import ATTENDANCE_ACCESS, CORPORATE_WELLNESS, PAYMENTS_FINANCE

pytestmark = pytest.mark.django_db

KIGALI = timezone.get_fixed_timezone(120)


def switch_on(staff):
    for code in (PAYMENTS_FINANCE, ATTENDANCE_ACCESS, CORPORATE_WELLNESS):
        module_services.enable_module(gym=staff.gym, code=code)


def in_month(day):
    return time_machine.travel(timezone.datetime(2026, 10, day, 9, 0, tzinfo=KIGALI), tick=False)


@pytest.fixture
def alpha(make_gym):
    staff = make_gym("Alpha Fitness", "0788000001", "Aline Uwase")
    switch_on(staff)
    return staff


@pytest.fixture
def bravo(make_gym):
    staff = make_gym("Bravo Fitness", "0788000002", "Bosco Kamanzi")
    switch_on(staff)
    return staff


@pytest.fixture
def company():
    created = corp.create_company(
        name="Bank of Kigali Test",
        tin="100000001",
        officer_name="Diane Mukamana",
        officer_phone="0788900001",
        actor=None,
    )
    user = User.objects.get(person=created.officer.person)
    user.must_change_password = False
    user.save()
    return created


@pytest.fixture
def officer(company):
    return company.officer


@pytest.fixture
def officer_client(company):
    """The officer signed in and inside their company, like the real pages do."""
    client = Client()
    client.force_login(User.objects.get(person=company.officer.person))
    client.get(reverse("corporate:start"))
    return client


@pytest.fixture
def employee(officer):
    return corp.add_employee(
        by=officer,
        details=EmployeeDetails(
            full_name="Eric Mugisha",
            phone="0788111222",
            employee_number="BK-001",
            department="Finance",
        ),
    )


@pytest.fixture
def gym_service(alpha):
    return member_services.create_service(by=alpha.assignment, name="Gym", price_rwf=3000)


@pytest.fixture
def bill(alpha, officer, employee, gym_service):
    """One October bill for RWF 6,500: a gym visit and a sauna."""
    sauna = member_services.create_service(by=alpha.assignment, name="Sauna", price_rwf=5000)
    branch = Branch.objects.for_gym(alpha.gym).first()
    with in_month(1):
        contract = corp.propose_contract(
            by=alpha.assignment,
            company_code=officer.company.code,
            terms=ContractTerms(
                start_date=date(2026, 10, 1),
                end_date=date(2027, 9, 30),
                payment_days=30,
                prices={(gym_service.id, branch.id): 2500, (sauna.id, branch.id): 4000},
            ),
        )
        corp.decide_contract(by=officer, contract=contract, approve=True)
    with in_month(6):
        corp.check_in_employee(
            by=alpha.assignment,
            employee=employee,
            service_ids=[gym_service.id, sauna.id],
            phone_code_ok=True,
        )
    with in_month(31):
        return corp.issue_bill(contract=contract, month=date(2026, 10, 1), by=alpha.assignment)


def report(officer, bill, amount=6500, reference="TRF-77", **kwargs):
    return corp.report_bill_payment(
        by=officer,
        bill=bill,
        amount_rwf=amount,
        reference=reference,
        paid_on=kwargs.pop("paid_on", timezone.localdate()),
        **kwargs,
    )


# --- Reporting --------------------------------------------------------------


def test_reporting_a_payment_changes_nothing_the_bill_owes(officer, bill):
    before = corp.bill_state(bill).owed_rwf

    said = report(officer, bill)

    assert before == 6500
    assert corp.bill_state(bill).owed_rwf == 6500  # still owed: nobody has found the money
    assert said.is_open is True
    assert said.payment is None
    assert bill.payments.count() == 0


def test_a_company_cannot_report_more_than_the_bill_owes(officer, bill):
    with pytest.raises(InvalidDetails) as problem:
        report(officer, bill, amount=9000)

    assert problem.value.field == "amount_rwf"


def test_a_payment_cannot_be_reported_for_a_day_that_has_not_come(officer, bill):
    with pytest.raises(InvalidDetails) as problem:
        report(officer, bill, paid_on=timezone.localdate() + timedelta(days=1))

    assert problem.value.field == "paid_on"


def test_a_reference_is_required_because_the_gym_searches_for_it(officer, bill):
    with pytest.raises(InvalidDetails) as problem:
        report(officer, bill, reference="   ")

    assert problem.value.field == "reference"


def test_only_one_report_waits_on_a_bill_at_a_time(officer, bill):
    report(officer, bill, amount=2000)

    with pytest.raises(InvalidDetails) as problem:
        report(officer, bill, amount=3000)

    assert problem.value.field == "bill"


def test_another_companys_bill_cannot_be_reported_on(officer, bill, company):
    other = corp.create_company(
        name="Other Company",
        tin="100000002",
        officer_name="Someone Else",
        officer_phone="0788900002",
        actor=None,
    )

    with pytest.raises(PermissionDenied):
        report(other.officer, bill)


# --- The gym answering ------------------------------------------------------


def test_confirming_a_report_records_the_money_and_settles_the_bill(alpha, officer, bill):
    said = report(officer, bill)

    payment = corp.confirm_payment_report(
        by=alpha.assignment, report=said, idempotency_key=uuid.uuid4()
    )

    said.refresh_from_db()
    assert corp.bill_state(bill).owed_rwf == 0
    assert payment.amount_rwf == 6500 and payment.reference == "TRF-77"
    assert said.outcome == "confirmed"
    assert said.payment_id == payment.id
    assert said.decided_by == alpha.person


def test_rejecting_a_report_leaves_the_bill_owing_and_says_why(alpha, officer, bill):
    said = report(officer, bill)

    corp.reject_payment_report(
        by=alpha.assignment, report=said, reason="Nothing in the account for that reference"
    )

    said.refresh_from_db()
    assert said.outcome == "rejected"
    assert "Nothing in the account" in said.decided_note
    assert corp.bill_state(bill).owed_rwf == 6500
    assert bill.payments.count() == 0


def test_a_rejection_needs_a_reason(alpha, officer, bill):
    said = report(officer, bill)

    with pytest.raises(InvalidDetails) as problem:
        corp.reject_payment_report(by=alpha.assignment, report=said, reason=" ")

    assert problem.value.field == "reason"


def test_a_report_is_answered_once(alpha, officer, bill):
    said = report(officer, bill)
    corp.confirm_payment_report(by=alpha.assignment, report=said, idempotency_key=uuid.uuid4())

    with pytest.raises(InvalidDetails):
        corp.reject_payment_report(by=alpha.assignment, report=said, reason="Changed my mind")


def test_another_gym_cannot_answer_this_gyms_report(bravo, officer, bill):
    said = report(officer, bill)

    with pytest.raises(PermissionDenied):
        corp.confirm_payment_report(by=bravo.assignment, report=said, idempotency_key=uuid.uuid4())


def test_a_receptionist_cannot_confirm_money(alpha, officer, bill, add_staff):
    desk = add_staff(alpha.gym, "0788000009", Role.RECEPTIONIST, name="Desk")
    said = report(officer, bill)

    with pytest.raises(PermissionDenied):
        corp.confirm_payment_report(by=desk.assignment, report=said, idempotency_key=uuid.uuid4())


def test_a_settled_report_frees_the_bill_for_another_one(alpha, officer, bill):
    first = report(officer, bill, amount=2000, reference="TRF-1")
    corp.confirm_payment_report(by=alpha.assignment, report=first, idempotency_key=uuid.uuid4())

    second = report(officer, bill, amount=4500, reference="TRF-2")

    assert second.is_open is True
    assert corp.bill_state(bill).owed_rwf == 4500


# --- The database keeps the two sides apart ---------------------------------


def test_the_database_itself_refuses_to_let_a_company_decide_a_report(officer, bill, company):
    """
    Not only the service: the row-level policy allows the company to add a
    report and never to change one, so no code path can mark a bill paid.
    """
    said = report(officer, bill)

    try:
        tenant_db.enter_app_role(person_id=officer.person_id)
        tenant_db.set_current_company(company.company.id)
        with connection.cursor() as cursor:
            cursor.execute(
                "UPDATE corporate_paymentreport SET outcome = 'confirmed' WHERE id = %s",
                [said.id],
            )
            changed = cursor.rowcount
    finally:
        tenant_db.leave_app_role()

    assert changed == 0  # the policy hid the row from the company's update
    said.refresh_from_db()
    assert said.outcome == ""


def test_a_report_belongs_to_one_gym_only(alpha, bravo, officer, bill):
    report(officer, bill)

    assert corp.open_reports_for_gym(alpha.gym).count() == 1
    assert corp.open_reports_for_gym(bravo.gym).count() == 0


# --- The screens ------------------------------------------------------------


def test_the_company_reports_a_payment_from_the_bill_page(officer, bill, officer_client):
    page = officer_client
    url = reverse("corporate:portal_bill_report_payment", args=[bill.public_id])

    assert (
        "I have paid this"
        in page.get(reverse("corporate:portal_bill_detail", args=[bill.public_id])).content.decode()
    )

    answer = page.post(
        url,
        {
            "amount_rwf": "6500",
            "reference": "TRF-99",
            "paid_on": timezone.localdate().isoformat(),
            "note": "Sent from our BK account",
        },
    )

    assert answer.status_code == 302
    said = PaymentReport.objects.get(bill=bill)
    assert said.amount_rwf == 6500 and said.reference == "TRF-99"
    assert corp.bill_state(bill).owed_rwf == 6500


def test_the_gym_sees_a_reported_payment_waiting_and_can_confirm_it(alpha, officer, bill, sign_in):
    report(officer, bill)
    staff = sign_in(alpha)

    bills_page = staff.get(reverse("corporate:bill_list")).content.decode()
    assert "Payments to check" in bills_page
    assert "TRF-77" in bills_page

    detail = staff.get(reverse("corporate:bill_detail", args=[bill.public_id])).content.decode()
    assert "Money is here" in detail

    said = PaymentReport.objects.get(bill=bill)
    staff.post(
        reverse("corporate:report_confirm", args=[said.public_id]), {"key": str(uuid.uuid4())}
    )

    assert corp.bill_state(bill).owed_rwf == 0


def test_the_company_sees_that_it_is_waiting_for_the_gym(officer, bill, officer_client):
    report(officer, bill)

    page = officer_client.get(
        reverse("corporate:portal_bill_detail", args=[bill.public_id])
    ).content.decode()

    assert "Waiting for Alpha Fitness" in page
    assert "I have paid this" not in page


# --- Today ------------------------------------------------------------------


def test_todays_page_shows_who_came_and_what_it_cost(
    alpha, officer, employee, bill, gym_service, officer_client
):
    corp.check_in_employee(
        by=alpha.assignment, employee=employee, service_ids=[gym_service.id], phone_code_ok=True
    )

    page = officer_client.get(reverse("corporate:portal_today")).content.decode()

    assert "Eric Mugisha" in page
    assert "RWF 2,500" in page  # the contract price, not the walk-in price
    assert "Spent today" in page


def test_todays_page_is_empty_before_anyone_comes(officer, bill, officer_client):
    page = officer_client.get(reverse("corporate:portal_today")).content.decode()

    assert "Nobody has come in yet today." in page


def test_yesterdays_visits_are_not_on_todays_page(
    alpha, officer, employee, bill, gym_service, officer_client
):
    with in_month(6):
        corp.check_in_employee(
            by=alpha.assignment,
            employee=employee,
            service_ids=[gym_service.id],
            phone_code_ok=True,
        )

    page = officer_client.get(reverse("corporate:portal_today")).content.decode()

    assert "Nobody has come in yet today." in page


def test_one_company_never_sees_another_companys_day(alpha, officer, employee, bill, gym_service):
    other = corp.create_company(
        name="Other Company",
        tin="100000002",
        officer_name="Someone Else",
        officer_phone="0788900002",
        actor=None,
    )
    corp.check_in_employee(
        by=alpha.assignment, employee=employee, service_ids=[gym_service.id], phone_code_ok=True
    )
    other_client = Client()
    other_client.force_login(User.objects.get(person=other.officer.person))
    other_client.get(reverse("corporate:start"))

    page = other_client.get(reverse("corporate:portal_today")).content.decode()

    assert "Eric Mugisha" not in page


def test_a_report_cannot_be_changed_once_it_is_a_payment(alpha, officer, bill):
    """The payment it created is permanent, like every other financial record."""
    said = report(officer, bill)
    payment = corp.confirm_payment_report(
        by=alpha.assignment, report=said, idempotency_key=uuid.uuid4()
    )

    with transaction.atomic(), pytest.raises(DatabaseError):
        payment.amount_rwf = 1
        payment.save(update_fields=["amount_rwf"])
