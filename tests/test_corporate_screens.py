"""
The corporate wellness screens, walked through as each person would use them,
with the restricted database role switched on (as in real use).
"""

import io

import pytest
from django.test import Client
from django.urls import reverse
from openpyxl import Workbook

from apps.accounts.models import User
from apps.corporate import services as corp
from apps.corporate.models import Company, CompanyOfficer, Contract, CorporateVisit, Employee
from apps.corporate.services import EmployeeDetails
from apps.gyms.models import Role
from apps.members import services as member_services
from apps.members.models import Service
from apps.modules import services as module_services
from apps.modules.catalog import ATTENDANCE_ACCESS, CORPORATE_WELLNESS, PAYMENTS_FINANCE
from tests.conftest import TEST_PASSWORD

pytestmark = pytest.mark.django_db


@pytest.fixture
def gym(make_gym):
    staff = make_gym("Alpha Fitness", "0788000001", "Aline Uwase")
    for code in (PAYMENTS_FINANCE, ATTENDANCE_ACCESS, CORPORATE_WELLNESS):
        module_services.enable_module(gym=staff.gym, code=code)
    member_services.create_service(by=staff.assignment, name="Gym", price_rwf=3000)
    member_services.create_service(by=staff.assignment, name="Sauna", price_rwf=5000)
    return staff


@pytest.fixture
def company():
    created = corp.create_company(
        name="Kigali Bank", tin="", officer_name="Diane", officer_phone="0788900001", actor=None
    )
    user = User.objects.get(person=created.officer.person)
    user.set_password(TEST_PASSWORD)
    user.must_change_password = False
    user.save()
    return created


@pytest.fixture
def officer_client(company):
    client = Client()
    client.force_login(User.objects.get(person=company.officer.person))
    response = client.get(reverse("corporate:start"))
    assert response["Location"] == reverse("corporate:portal_home")
    return client


@pytest.fixture
def gym_client(gym, sign_in):
    return sign_in(gym)


def propose_and_approve(gym_client, officer_client, gym, company):
    """The three steps (decision 0052), through the real screens."""
    services = {s.name: s for s in Service.objects.for_gym(gym.gym)}
    # 1. The company opens the contract with the gym.
    gyms = officer_client.get(reverse("corporate:portal_contracts")).content.decode()
    assert "Open a contract with a gym" in gyms and "Alpha Fitness" in gyms
    officer_client.post(
        reverse("corporate:portal_contract_open"),
        {"gym": gym.gym.id, "start_date": "2026-01-01", "end_date": "2027-12-31"},
    )
    contract = Contract.objects.get()
    assert contract.status == "opened"

    # 2. The gym fills in one price per service and sends them.
    home = gym_client.get(reverse("corporate:gym_home")).content.decode()
    assert "Kigali Bank" in home and "Fill in your prices" in home
    response = gym_client.post(
        reverse("corporate:contract_prices", args=[contract.public_id]),
        {
            "payment_days": "30",
            f"price_{services['Gym'].public_id}": "2,500",
            f"price_{services['Sauna'].public_id}": "4000",
            "action": "send",
        },
    )
    assert response.status_code == 302

    # 3. The company checks them and confirms.
    home = officer_client.get(reverse("corporate:portal_home")).content.decode()
    assert "Alpha Fitness" in home
    detail = officer_client.get(
        reverse("corporate:portal_contract_detail", args=[contract.public_id])
    )
    assert "2,500" in detail.content.decode()
    officer_client.post(
        reverse("corporate:portal_contract_decide", args=[contract.public_id]),
        {"decision": "approve"},
    )
    contract.refresh_from_db()
    assert contract.status == "approved"
    return contract, services


def test_the_whole_journey(gym, company, gym_client, officer_client):
    # The officer adds an employee and sends them the card link.
    response = officer_client.post(
        reverse("corporate:employee_add"),
        {
            "full_name": "Eric Mugisha",
            "phone": "0788111222",
            "employee_number": "KB-7",
            "department": "IT",
        },
    )
    assert response.status_code == 302
    employee = Employee.objects.get()
    detail = officer_client.get(response["Location"]).content.decode()
    assert "wa.me/250788111222" in detail

    contract, services = propose_and_approve(gym_client, officer_client, gym, company)

    # The employee opens the card on their phone: the phone is now the card's phone.
    phone = Client()
    card_url = reverse("corporate:card", args=[employee.card_token])
    page = phone.get(card_url)
    assert page.status_code == 200 and "Company card" in page.content.decode()
    other_phone = Client()
    assert "set up on another phone" in other_phone.get(card_url).content.decode()

    # Reception scans the card from the phone and records gym + sauna.
    link = f"http://testserver{card_url}?c={corp.card_code(employee)}"
    desk = gym_client.get(reverse("frontdesk:desk_search"), {"q": link}).content.decode()
    assert "Eric Mugisha" in desk and "Card checked on their phone" in desk
    response = gym_client.post(
        reverse("corporate:desk_check_in", args=[employee.public_id]),
        {
            "code": corp.card_code(employee),
            "service": [str(services["Gym"].public_id), str(services["Sauna"].public_id)],
        },
    )
    assert response.status_code == 302
    visit = CorporateVisit.objects.get()
    # The scan of the card on the phone is the signature: nothing more to confirm.
    assert visit.activities.count() == 2 and visit.confirmed_at is not None

    # The employee's card now shows their streak and this visit.
    page = phone.get(card_url).content.decode()
    assert "Your streak" in page and "Please confirm" not in page

    # The company sees the visit with day, hour and services, and can question it.
    visits = officer_client.get(reverse("corporate:portal_visits")).content.decode()
    assert "Eric Mugisha" in visits and "Sauna" in visits and "KB-7" in visits
    officer_client.post(
        reverse("corporate:portal_visit_question", args=[visit.public_id]),
        {"message": "Was on leave"},
    )
    warnings = gym_client.get(reverse("corporate:warning_list")).content.decode()
    assert "Was on leave" in warnings

    # Other pages open for both sides.
    for name in ("gym_home", "visit_list", "bill_list"):
        assert gym_client.get(reverse(f"corporate:{name}")).status_code == 200
    for name in ("employee_list", "portal_contracts", "portal_warnings", "portal_bills"):
        assert officer_client.get(reverse(f"corporate:{name}")).status_code == 200


def test_a_printed_card_needs_the_pin_at_the_desk(gym, company, gym_client, officer_client):
    employee = corp.add_employee(
        by=company.officer,
        details=EmployeeDetails(full_name="Grace", phone="0788111555", employee_number="9"),
    )
    _, services = propose_and_approve(gym_client, officer_client, gym, company)
    officer_client.post(
        reverse("corporate:employee_action", args=[employee.public_id]),
        {"action": "pin", "pin": "2468"},
    )
    url = reverse("corporate:desk_check_in", args=[employee.public_id])
    gym_client.post(url, {"service": [str(services["Gym"].public_id)]})
    assert not CorporateVisit.objects.exists()  # no proof
    gym_client.post(url, {"service": [str(services["Gym"].public_id)], "pin": "2468"})
    assert CorporateVisit.objects.get().confirmed_at is not None


def test_uploading_the_excel_list(company, officer_client):
    book = Workbook()
    sheet = book.active
    sheet.append(["Name", "Phone", "Employee number", "Department"])
    sheet.append(["Eric Mugisha", "0788111222", 101, "IT"])
    sheet.append(["Grace Uwera", "0788111555", 102, "Finance"])
    data = io.BytesIO()
    book.save(data)
    data.seek(0)
    data.name = "staff.xlsx"
    response = officer_client.post(reverse("corporate:employee_import"), {"file": data})
    assert response["Location"] == reverse("corporate:employee_import_review")
    review = officer_client.get(response["Location"]).content.decode()
    assert "Grace Uwera" in review
    officer_client.post(reverse("corporate:employee_import_review"))
    assert sorted(Employee.objects.values_list("employee_number", flat=True)) == ["101", "102"]


def test_a_gym_cannot_open_another_companys_pages_and_desk_staff_cannot_make_contracts(
    gym, company, gym_client, add_staff, sign_in
):
    assert gym_client.get(reverse("corporate:portal_home"))["Location"] == reverse(
        "corporate:start"
    )
    desk = add_staff(gym.gym, "0788000007", Role.RECEPTIONIST)
    client = sign_in(desk)
    assert client.get(reverse("corporate:contract_new")).status_code == 403
    # The old company check-in address now opens the one desk.
    assert client.get(reverse("corporate:desk"))["Location"] == reverse("frontdesk:desk")


def _platform_client():
    from apps.accounts import services as account_services

    admin = account_services.create_platform_admin(
        full_name="Platform", phone="0788100000", password=TEST_PASSWORD
    )
    client = Client()
    client.force_login(admin)
    return client


def test_platform_staff_register_a_company_without_an_officer(db):
    client = _platform_client()
    response = client.post(
        reverse("platformadmin:company_create"), {"name": "MTN Test", "tin": "123"}, follow=True
    )
    page = response.content.decode()
    assert "MTN Test is registered" in page and "CO-" in page
    assert "No officer yet" in page
    company = Company.objects.get(name="MTN Test")
    assert not company.officers.exists()


def test_officers_are_added_and_removed_on_the_company_page_and_email_is_optional(db):
    client = _platform_client()
    company = corp.create_company(name="MTN Test", tin="", actor=None).company
    page = reverse("platformadmin:company_detail", args=[company.public_id])

    added = client.post(
        reverse("platformadmin:company_officer_add", args=[company.public_id]),
        {"officer_name": "Jean Uwimana", "officer_phone": "0788900002", "officer_email": ""},
    ).content.decode()
    assert "Jean Uwimana is now an officer of MTN Test" in added
    officer = company.officers.get()
    assert officer.is_active and officer.person.user_account.email == ""

    again = client.post(
        reverse("platformadmin:company_officer_add", args=[company.public_id]),
        {"officer_name": "Jean Uwimana", "officer_phone": "0788900002"},
        follow=True,
    ).content.decode()
    assert "already an officer" in again

    client.post(
        reverse("platformadmin:company_officer_remove", args=[company.public_id, officer.pk])
    )
    officer.refresh_from_db()
    assert not officer.is_active
    assert corp.officer_roles_for(officer.person).count() == 0  # cannot open the company now
    assert "Former officer" in client.get(page).content.decode()

    # Coming back gives the same role back, with the history kept.
    client.post(
        reverse("platformadmin:company_officer_add", args=[company.public_id]),
        {"officer_name": "", "officer_phone": "0788900002"},
    )
    officer.refresh_from_db()
    assert officer.is_active and company.officers.count() == 1


def test_the_company_page_edits_details_and_switches_the_company_off(db):
    client = _platform_client()
    company = corp.create_company(name="MTN Test", tin="", actor=None).company
    client.post(
        reverse("platformadmin:company_update", args=[company.public_id]),
        {"name": "MTN Rwanda", "tin": "100200300"},
    )
    company.refresh_from_db()
    assert (company.name, company.tin) == ("MTN Rwanda", "100200300")

    refused = client.post(
        reverse("platformadmin:company_active", args=[company.public_id]),
        {"active": "no", "reason": ""},
        follow=True,
    ).content.decode()
    assert "Give a reason" in refused
    company.refresh_from_db()
    assert company.is_active

    client.post(
        reverse("platformadmin:company_active", args=[company.public_id]),
        {"active": "no", "reason": "Contract ended"},
    )
    company.refresh_from_db()
    assert not company.is_active
    page = client.get(reverse("platformadmin:company_detail", args=[company.public_id]))
    assert "Switched off: Contract ended" in page.content.decode()
    listed = client.get(reverse("platformadmin:company_list")).content.decode()
    assert "MTN Rwanda" in listed and "Switched off" in listed


def test_gym_staff_cannot_open_a_company_page(gym, company, gym_client):
    page = reverse("platformadmin:company_detail", args=[company.company.public_id])
    assert gym_client.get(page).status_code in (302, 403)


def test_contract_prices_can_be_filled_with_a_reduction_on_member_prices(
    gym, company, gym_client, officer_client
):
    officer_client.post(
        reverse("corporate:portal_contract_open"),
        {"gym": gym.gym.id, "start_date": "2026-01-01", "end_date": "2026-12-31"},
    )
    opened = Contract.objects.get()
    page = gym_client.post(
        reverse("corporate:contract_prices", args=[opened.public_id]),
        {"payment_days": "30", "reduction": "20", "action": "fill"},
    ).content.decode()
    assert 'value="2400"' in page and 'value="4000"' in page  # Gym 3,000 and Sauna 5,000, -20%
    assert Contract.objects.get().status == "opened"  # filling the boxes sends nothing

    services = {s.name: s for s in Service.objects.for_gym(gym.gym)}
    gym_client.post(
        reverse("corporate:contract_prices", args=[opened.public_id]),
        {"payment_days": "30", f"price_{services['Gym'].public_id}": "2500", "action": "send"},
    )
    detail = officer_client.get(
        reverse("corporate:portal_contract_detail", args=[opened.public_id])
    ).content.decode()
    assert "Members pay" in detail and "−17%" in detail  # Gym: 2,500 instead of 3,000


# --- One desk for members and company staff ---------------------------------


def test_the_one_desk_finds_company_staff_by_name_and_still_asks_for_proof(
    gym, company, gym_client, officer_client
):
    employee = corp.add_employee(
        by=company.officer,
        details=EmployeeDetails(full_name="Grace Uwimana", phone="0788111555", employee_number="9"),
    )
    _, services = propose_and_approve(gym_client, officer_client, gym, company)
    officer_client.post(
        reverse("corporate:employee_action", args=[employee.public_id]),
        {"action": "pin", "pin": "2468"},
    )

    found = gym_client.get(reverse("frontdesk:desk_search"), {"q": "Grace"}).content.decode()
    assert "Grace Uwimana" in found and "Kigali Bank" in found and "PIN needed" in found

    url = reverse("corporate:desk_check_in", args=[employee.public_id])
    desk = reverse("frontdesk:desk")
    # Typing the name alone never puts a visit on the company's bill.
    gym_client.post(url, {"service": [str(services["Gym"].public_id)], "next": desk})
    assert not CorporateVisit.objects.exists()
    # With the PIN it does, and the receptionist is back at the desk.
    answer = gym_client.post(
        url, {"service": [str(services["Gym"].public_id)], "pin": "2468", "next": desk}
    )
    assert answer["Location"] == desk
    assert CorporateVisit.objects.count() == 1


def test_someone_who_is_a_member_and_company_staff_is_asked_which_one(
    gym, company, gym_client, officer_client
):
    member_services.register_member(
        by=gym.assignment,
        phone="0788111666",
        details=member_services.MemberDetails(full_name="Jean Habimana"),
    )
    corp.add_employee(
        by=company.officer,
        details=EmployeeDetails(
            full_name="Jean Habimana", phone="0788111666", employee_number="12"
        ),
    )
    propose_and_approve(gym_client, officer_client, gym, company)

    found = gym_client.get(reverse("frontdesk:desk_search"), {"q": "Habimana"}).content.decode()
    assert "is a member and also Kigali Bank staff" in found
    assert "Own membership" in found and "Company staff" in found


def test_the_companies_page_has_no_separate_check_in(gym, gym_client):
    page = gym_client.get(reverse("corporate:gym_home")).content.decode()
    assert "Company check-in" not in page


# --- Companies: found by name, asked for, never created by a gym -------------


def test_a_new_contract_finds_the_company_by_name(gym, company, gym_client):
    page = gym_client.post(
        reverse("corporate:contract_new"), {"company_search": "Kigali", "action": "search"}
    ).content.decode()
    assert "Kigali Bank" in page and "Kigali Bank opens the contract" in page


def test_a_company_not_on_the_platform_is_asked_for_not_created(gym, gym_client):
    page = gym_client.post(
        reverse("corporate:contract_new"), {"company_search": "WASAC", "action": "search"}
    ).content.decode()
    assert "is not on the platform yet" in page and "Ask the platform team" in page

    answer = gym_client.post(
        reverse("corporate:contract_new"),
        {"company_search": "WASAC", "contact_phone": "0788900077", "action": "ask_platform"},
    )
    assert answer["Location"] == reverse("corporate:gym_home")
    assert not Company.objects.filter(name="WASAC").exists()
    home = gym_client.get(reverse("corporate:gym_home")).content.decode()
    assert "WASAC" in home and "Waiting for the platform team" in home

    # The old way of adding a company from the gym does nothing any more.
    gym_client.post(
        reverse("corporate:contract_new"),
        {"new_name": "Fake Co", "new_officer_phone": "0788900078", "action": "register"},
    )
    assert not Company.objects.filter(name="Fake Co").exists()


def test_the_company_administrator_adds_a_colleague_on_the_users_page(company, officer_client):
    assert company.officer.is_admin
    answer = officer_client.post(
        reverse("corporate:portal_user_add"),
        {"full_name": "Logistics Director", "phone": "0788900055"},
    ).content.decode()
    assert "Logistics Director can now sign in" in answer
    page = officer_client.get(reverse("corporate:portal_users")).content.decode()
    assert "Logistics Director" in page and "Administrator" in page
    # The platform's own log still records the new login.
    from apps.audit.models import AuditEntry

    assert AuditEntry.objects.filter(
        action="account.created", summary__contains="Logistics Director", gym=None
    ).exists()


def test_an_ordinary_company_login_cannot_add_people(company, officer_client):
    director = corp.add_colleague(
        by=company.officer, full_name="Director", phone="0788900056"
    ).officer
    user = User.objects.get(person=director.person)
    user.set_password(TEST_PASSWORD)
    user.must_change_password = False
    user.save()
    client = Client()
    client.force_login(user)
    client.get(reverse("corporate:start"))
    page = client.get(reverse("corporate:portal_users")).content.decode()
    assert "ask your company's administrator" in page
    client.post(reverse("corporate:portal_user_add"), {"full_name": "X", "phone": "0788900057"})
    assert not CompanyOfficer.objects.filter(person__phone__endswith="788900057").exists()


# --- Reports: choosing a company shows how its staff took part ---------------


def test_the_report_for_one_company_shows_its_staff_taking_part(
    gym, company, gym_client, officer_client
):
    came = corp.add_employee(
        by=company.officer,
        details=EmployeeDetails(full_name="Grace Uwimana", phone="0788111555", employee_number="9"),
    )
    corp.add_employee(
        by=company.officer,
        details=EmployeeDetails(full_name="Never Came", phone="0788111556", employee_number="10"),
    )
    _, services = propose_and_approve(gym_client, officer_client, gym, company)
    officer_client.post(
        reverse("corporate:employee_action", args=[came.public_id]),
        {"action": "pin", "pin": "2468"},
    )
    gym_client.post(
        reverse("corporate:desk_check_in", args=[came.public_id]),
        {"service": [str(services["Gym"].public_id)], "pin": "2468"},
    )

    page = gym_client.get(
        reverse("dashboard:reports"), {"company": company.company.pk}
    ).content.decode()
    assert "Staff on the list" in page and "Came at least once" in page
    assert "Grace Uwimana" in page and "1 never came" in page and "50%" in page
    assert "Kigali Bank check-ins" in page and "1 check-in in these days" in page
    # The gym's own money and packages are not about the company: left out.
    assert "Subscriptions sold" not in page

    everyone = gym_client.get(reverse("dashboard:reports")).content.decode()
    assert "Subscriptions sold" in everyone and "Staff on the list" not in everyone

    for kind in ("pdf", "xlsx"):
        download = gym_client.get(
            reverse("dashboard:report_download", args=[kind]), {"company": company.company.pk}
        )
        assert download.status_code == 200


def test_a_person_checks_the_bill_before_it_is_issued(gym, company, gym_client, officer_client):
    """Question 35: nothing issues a company bill on its own; the gym checks every line first."""
    from datetime import date  # noqa: PLC0415

    from django.core.management import call_command  # noqa: PLC0415

    from apps.corporate import services as corp  # noqa: PLC0415
    from apps.corporate.models import CorporateBill  # noqa: PLC0415

    contract, _ = propose_and_approve(gym_client, officer_client, gym, company)
    call_command("issue_corporate_bills")
    assert not CorporateBill.objects.exists()

    month = date(2026, 1, 1)
    page = gym_client.get(
        reverse("corporate:bill_check", args=[contract.public_id]), {"month": "2026-01-01"}
    ).content.decode()
    assert "Nothing has been written yet" in page
    assert corp.bill_preview(contract, month).total_rwf == 0
