"""
The officer's portal: its seven places, the Overview figures, Verification
and Notification.

What is protected here is the shape the officer was promised: the menu holds
those seven and nothing else, Overview answers "this month, last month, what
I owe", and the two new pages read from the records rather than from a copy
of them.
"""

import uuid
from datetime import date, timedelta

import pytest
import time_machine
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.corporate import services as corp
from apps.corporate.models import Flag, FlagKind
from apps.corporate.services import ContractTerms, EmployeeDetails
from apps.gyms.models import Branch
from apps.members import services as member_services
from apps.modules import services as module_services
from apps.modules.catalog import ATTENDANCE_ACCESS, CORPORATE_WELLNESS, PAYMENTS_FINANCE

pytestmark = pytest.mark.django_db

KIGALI = timezone.get_fixed_timezone(120)


def at(year, month, day):
    return time_machine.travel(timezone.datetime(year, month, day, 9, 0, tzinfo=KIGALI), tick=False)


@pytest.fixture
def gym(make_gym):
    staff = make_gym("Umucyo Wellness", "0788000001", "Aline Uwase")
    for code in (PAYMENTS_FINANCE, ATTENDANCE_ACCESS, CORPORATE_WELLNESS):
        module_services.enable_module(gym=staff.gym, code=code)
    return staff


@pytest.fixture
def company():
    created = corp.create_company(
        name="WASAC Test",
        tin="100000001",
        officer_name="Aimée Ingabire",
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
def portal(company):
    client = Client()
    client.force_login(User.objects.get(person=company.officer.person))
    client.get(reverse("corporate:start"))
    return client


@pytest.fixture
def service(gym):
    return member_services.create_service(by=gym.assignment, name="Gym", price_rwf=3000)


@pytest.fixture
def contract(gym, officer, service):
    branch = Branch.objects.for_gym(gym.gym).first()
    proposed = corp.propose_contract(
        by=gym.assignment,
        company_code=officer.company.code,
        terms=ContractTerms(
            start_date=timezone.localdate() - timedelta(days=365),
            end_date=timezone.localdate() + timedelta(days=365),
            payment_days=30,
            prices={(service.id, branch.id): 2500},
        ),
    )
    return corp.decide_contract(by=officer, contract=proposed, approve=True)


@pytest.fixture
def employee(officer):
    return corp.add_employee(
        by=officer,
        details=EmployeeDetails(
            full_name="Eric Mugisha",
            phone="0788111222",
            employee_number="WAS-001",
            department="Finance",
        ),
    )


def came_in(gym, employee, service):
    return corp.check_in_employee(
        by=gym.assignment, employee=employee, service_ids=[service.id], phone_code_ok=True
    )


# --- The menu ---------------------------------------------------------------

MENU = [
    ("Overview", "corporate:portal_home"),
    ("Partner facility", "corporate:portal_contracts"),
    ("Staff", "corporate:employee_list"),
    ("Live attendance", "corporate:portal_today"),
    ("Notification", "corporate:portal_notifications"),
    ("Billing", "corporate:portal_bills"),
]


def test_the_menu_holds_its_places_and_each_one_opens(portal, contract):
    page = portal.get(reverse("corporate:portal_home")).content.decode()

    for label, url_name in MENU:
        assert label in page, f"{label} is missing from the menu"
        assert reverse(url_name) in page
        assert portal.get(reverse(url_name)).status_code == 200


def test_the_menu_does_not_hold_what_was_taken_off_it(portal, contract):
    """League is kept, but reached from Overview, not from the menu."""
    page = portal.get(reverse("corporate:portal_home")).content.decode()
    menu = page.split('aria-label="Main menu"')[1].split("</nav>")[0]

    for gone in ("Employees", "Warnings", "This month", "Gyms and contracts", "Verification"):
        assert gone not in menu
    assert reverse("corporate:portal_league") not in menu
    assert reverse("corporate:portal_league") in page  # still reachable from Overview


# --- Overview ---------------------------------------------------------------


def test_overview_shows_this_month_last_month_and_what_is_owed(
    portal, gym, contract, employee, service
):
    with at(2026, 10, 6):
        came_in(gym, employee, service)
        came_in(gym, employee, service)  # same day, same visit
    with at(2026, 10, 31):
        corp.issue_bill(contract=contract, month=date(2026, 10, 1), by=gym.assignment)
    with at(2026, 11, 9):
        came_in(gym, employee, service)
        page = portal.get(reverse("corporate:portal_home")).content.decode()

    assert "Spent this month" in page and "Spent last month" in page and "Owed now" in page
    assert "2,500" in page  # November so far
    assert "not billed yet" in page  # this month is not a bill


def test_overview_says_nothing_is_owed_when_nothing_is(portal, contract):
    page = portal.get(reverse("corporate:portal_home")).content.decode()

    assert "Everything is paid" in page


def test_overview_counts_who_is_in_today(portal, gym, contract, employee, service):
    came_in(gym, employee, service)

    page = portal.get(reverse("corporate:portal_home")).content.decode()

    assert "In today" in page
    assert "RWF 2,500 so far today" in page


# --- Verification -----------------------------------------------------------


def test_a_flagged_visit_can_still_be_accepted_from_the_visit_list(
    portal, gym, contract, employee, service, officer
):
    """
    There is no Verification page any more. Accepting has to live somewhere,
    or a flagged visit could only ever be taken off the bill by the gym and
    never agreed to by the company.
    """
    first = came_in(gym, employee, service).visit
    Flag.objects.create(
        gym=gym.gym,
        visit=first,
        company=officer.company,
        kind=FlagKind.TWO_PLACES,
        message="Also at another gym 40 minutes earlier",
    )

    page = portal.get(reverse("corporate:portal_visits")).content.decode()

    assert "Eric Mugisha" in page
    assert "Accept the visit" in page


def test_overview_counts_the_visits_still_to_be_checked(
    portal, gym, contract, employee, service, officer
):
    visit = came_in(gym, employee, service).visit
    Flag.objects.create(
        gym=gym.gym, visit=visit, company=officer.company, kind=FlagKind.TWO_PLACES, message="Odd"
    )

    page = portal.get(reverse("corporate:portal_home")).content.decode()

    assert "Visits to check" in page


def test_accepting_comes_back_to_the_page_it_was_done_from(
    portal, gym, contract, employee, service, officer
):
    visit = came_in(gym, employee, service).visit
    flag = Flag.objects.create(
        gym=gym.gym, visit=visit, company=officer.company, kind=FlagKind.TWO_PLACES, message="Odd"
    )

    answer = portal.post(
        reverse("corporate:portal_warning_accept", args=[flag.public_id]),
        {"note": "Fine", "next": reverse("corporate:portal_visits")},
    )

    assert answer.status_code == 302
    assert answer.url == reverse("corporate:portal_visits")
    flag.refresh_from_db()
    assert flag.settled_at is not None


# --- Notification -----------------------------------------------------------


def test_a_bill_and_a_contract_appear_as_notifications(portal, gym, contract, employee, service):
    with at(2026, 10, 6):
        came_in(gym, employee, service)
    with at(2026, 10, 31):
        corp.issue_bill(contract=contract, month=date(2026, 10, 1), by=gym.assignment)

    page = portal.get(reverse("corporate:portal_notifications")).content.decode()

    assert "issued" in page
    assert "Umucyo Wellness" in page


def test_a_payment_the_gym_could_not_find_is_a_notification(
    portal, gym, contract, employee, service, officer
):
    with at(2026, 10, 6):
        came_in(gym, employee, service)
    with at(2026, 10, 31):
        bill = corp.issue_bill(contract=contract, month=date(2026, 10, 1), by=gym.assignment)
    said = corp.report_bill_payment(
        by=officer, bill=bill, amount_rwf=2500, reference="TRF-5", paid_on=timezone.localdate()
    )
    corp.reject_payment_report(by=gym.assignment, report=said, reason="Nothing in the account")

    page = portal.get(reverse("corporate:portal_notifications")).content.decode()

    assert "could not find your payment" in page
    assert "Nothing in the account" in page


def test_a_payment_the_gym_found_is_a_notification(
    portal, gym, contract, employee, service, officer
):
    with at(2026, 10, 6):
        came_in(gym, employee, service)
    with at(2026, 10, 31):
        bill = corp.issue_bill(contract=contract, month=date(2026, 10, 1), by=gym.assignment)
    said = corp.report_bill_payment(
        by=officer, bill=bill, amount_rwf=2500, reference="TRF-6", paid_on=timezone.localdate()
    )
    corp.confirm_payment_report(by=gym.assignment, report=said, idempotency_key=uuid.uuid4())

    page = portal.get(reverse("corporate:portal_notifications")).content.decode()

    assert "found your payment" in page


def test_the_count_beside_the_menu_clears_once_the_page_is_opened(
    portal, gym, contract, employee, service, officer
):
    with at(2026, 10, 6):
        came_in(gym, employee, service)
    with at(2026, 10, 31):
        corp.issue_bill(contract=contract, month=date(2026, 10, 1), by=gym.assignment)

    assert corp.unseen_count(officer) > 0

    portal.get(reverse("corporate:portal_notifications"))

    officer.refresh_from_db()
    assert corp.unseen_count(officer) == 0


def test_nothing_happened_yet_says_so(portal, contract):
    page = portal.get(reverse("corporate:portal_notifications")).content.decode()

    assert "Nothing has happened yet" in page


def test_one_company_never_sees_another_companys_notifications(portal, gym, contract, service):
    other = corp.create_company(
        name="Other Company",
        tin="100000002",
        officer_name="Someone Else",
        officer_phone="0788900002",
        actor=None,
    )
    user = User.objects.get(person=other.officer.person)
    user.must_change_password = False
    user.save()
    with at(2026, 10, 6):
        theirs = corp.add_employee(
            by=other.officer,
            details=EmployeeDetails(
                full_name="Their Person", phone="0788111333", employee_number="OC-1", department=""
            ),
        )
    assert theirs.company_id == other.company.id

    page = portal.get(reverse("corporate:portal_notifications")).content.decode()

    assert "Other Company" not in page


# --- Live attendance --------------------------------------------------------


def test_live_attendance_answers_a_refresh_with_only_the_part_that_changes(
    portal, gym, contract, employee, service
):
    came_in(gym, employee, service)

    whole = portal.get(reverse("corporate:portal_today")).content.decode()
    part = portal.get(reverse("corporate:portal_today"), HTTP_HX_REQUEST="true").content.decode()

    assert "Live attendance" in whole
    assert "Main menu" in whole
    assert "Eric Mugisha" in part
    assert "Main menu" not in part  # the menu is not sent again every thirty seconds
    assert "keeps itself up to date" in part


def test_the_companys_own_question_waits_on_the_gym_not_on_the_officer(
    portal, gym, contract, employee, service, officer
):
    """
    A visit this company questioned is the gym's turn to answer. Getting
    these two the wrong way round put the officer's own questions back in
    their in-tray, asking them to act on what they had already said.
    """
    visit = came_in(gym, employee, service).visit
    corp.question_visit(by=officer, visit=visit, message="He was on leave that day")

    items = corp.to_verify(officer.company)
    assert [item.waiting_on_gym for item in items] == [True]

    page = portal.get(reverse("corporate:portal_visits")).content.decode()
    # Their own question is shown as waiting, with nothing for them to do.
    assert "Waiting for the gym" in page
    assert "Accept the visit" not in page


def test_a_question_the_company_asked_is_not_shown_back_as_news(
    portal, gym, contract, employee, service, officer
):
    visit = came_in(gym, employee, service).visit
    corp.question_visit(by=officer, visit=visit, message="He was on leave that day")

    page = portal.get(reverse("corporate:portal_notifications")).content.decode()

    assert "was flagged" not in page
