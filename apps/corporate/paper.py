"""
Companies that are not on Gym OS: the gym keeps them itself. Decision 0069.

Joshua: a gym may start tomorrow with companies that will never log in. So the
gym adds the company, copies the prices from the paper contract (the contract
is approved as the gym enters it: the paper is the agreement), and keeps the
employee list:

- by uploading the company's Excel file or pasting the list (name, phone and,
  if they have it, department); a staff number is not needed;
- by sharing one invitation link in the company's WhatsApp group: an employee
  types their phone number and, if it is on the list, gets their card at once;
- somebody not on the list signs up through the same link and waits until
  reception has seen their staff card or contract, then is confirmed on the spot.

If the company joins Gym OS later, the platform gives it an officer, who takes
the list over.
"""

import re
import secrets
from dataclasses import dataclass

from django.db import connection, transaction
from django.utils import timezone

from apps.audit import services as audit
from apps.core import tenant_db
from apps.corporate import services
from apps.corporate.models import Company, Contract, ContractStatus, Employee, RevisionAction
from apps.gyms.models import Gym, StaffAssignment
from apps.gyms.permissions import FRONT_DESK_ROLES, MANAGER_ROLES, require_role
from apps.members.services import InvalidDetails
from apps.people import services as people_services
from apps.people.phones import InvalidPhoneNumber, normalize_phone


@dataclass(frozen=True)
class _Acting:
    """The gym standing in for a company's officer, for the shared list rules."""

    company: Company
    person: object
    is_active: bool = True

    @property
    def company_id(self) -> int:
        return self.company.pk


def is_paper(company: Company, gym: Gym) -> bool:
    return company.managed_by_gym_id == gym.pk


def acting_for(by: StaffAssignment, company: Company) -> _Acting:
    require_role(by, FRONT_DESK_ROLES)
    if not is_paper(company, by.gym):
        raise InvalidDetails("company", "not_yours")
    return _Acting(company=company, person=by.person)


def companies(gym: Gym):
    return Company.objects.filter(managed_by_gym=gym).order_by("name")


@transaction.atomic
def add_company(
    *, by: StaffAssignment, name: str, start_date, end_date, contract_number: str = ""
) -> Contract:
    """
    The company and its contract, waiting for the prices from the paper. The
    gym then fills them in on the usual prices page, and they count at once.
    """
    require_role(by, MANAGER_ROLES)
    services._require_module(by.gym)
    name = services._clean(name)[:150]
    if not name:
        raise InvalidDetails("name", "required")
    if start_date is None or end_date is None:
        raise InvalidDetails("start_date", "required")
    if end_date < start_date:
        raise InvalidDetails("end_date", "before_start")
    if companies(by.gym).filter(name__iexact=name).exists():
        raise InvalidDetails("name", "taken")
    company = Company.objects.create(
        name=name,
        code=services._new_company_code(),
        managed_by_gym=by.gym,
        invite_token=secrets.token_urlsafe(18),
        in_league=False,
    )
    services.log(company, by.person, "company.created", f"{name} was added by {by.gym.name}")
    contract = Contract.objects.create(
        gym=by.gym,
        company=company,
        contract_number=services._clean(contract_number)[:60],
        start_date=start_date,
        end_date=end_date,
        status=ContractStatus.OPENED,
        opened_by=by.person,
    )
    services._revision(contract, RevisionAction.OPENED, by.person, note="Paper contract")
    audit.record(
        action="corporate.paper_company",
        summary=f"{name} was added with a paper contract",
        gym=by.gym,
        actor=by.person,
        target=contract,
    )
    return contract


# --- The employee list -------------------------------------------------------------


def _number_for(phone: str) -> str:
    """A list without staff numbers gets one made from the phone number."""
    return "T" + re.sub(r"\D", "", phone)[-9:]


def add_employee(
    *, by: StaffAssignment, company: Company, full_name: str, phone: str, department: str = ""
) -> Employee:
    acting = acting_for(by, company)
    try:
        phone = normalize_phone(phone)
    except InvalidPhoneNumber:
        raise InvalidDetails("phone", "invalid") from None
    return services.add_employee(
        by=acting,
        details=services.EmployeeDetails(
            full_name=full_name,
            phone=phone,
            employee_number=_number_for(phone),
            department=department,
        ),
    )


def read_pasted(text: str) -> list[services.ImportRow]:
    """
    Lines pasted from WhatsApp or an email: a name, a phone number and maybe a
    department on each line, separated by commas, tabs or dashes, in any order.
    """
    rows = []
    for number, line in enumerate((text or "").splitlines(), start=1):
        line = line.strip()
        if not line:
            continue
        phone_match = re.search(r"(\+?\d[\d\s]{8,14}\d)", line)
        phone = phone_match.group(1) if phone_match else ""
        rest = line.replace(phone, " ") if phone else line
        parts = [p.strip(" -:;") for p in re.split(r"[,\t;|]|\s-\s", rest) if p.strip(" -:;")]
        name = parts[0] if parts else ""
        department = parts[1] if len(parts) > 1 else ""
        rows.append(
            services.ImportRow(
                line=number,
                details=services.EmployeeDetails(
                    full_name=name, phone=phone, employee_number="", department=department
                ),
            )
        )
    return rows


def _with_numbers(rows):
    for row in rows:
        if not row.details.employee_number:
            try:
                phone = normalize_phone(row.details.phone)
            except InvalidPhoneNumber:
                continue
            row.details = services.EmployeeDetails(
                full_name=row.details.full_name,
                phone=row.details.phone,
                employee_number=_number_for(phone),
                department=row.details.department,
            )
    return rows


def plan_import(*, by: StaffAssignment, company: Company, rows) -> services.ImportPlan:
    return services.plan_import(acting_for(by, company), _with_numbers(rows))


def apply_import(*, by: StaffAssignment, company: Company, plan) -> services.ImportResult:
    # A gym's list only ever adds: removing people stays a decision made one by one.
    return services.apply_import(by=acting_for(by, company), plan=plan, remove_missing=False)


def remove_employee(*, by: StaffAssignment, company: Company, employee: Employee) -> Employee:
    return services.remove_employee(by=acting_for(by, company), employee=employee)


# --- The invitation link -------------------------------------------------------------


def company_for_invite(token: str) -> Company | None:
    """The company of a shared invitation link, with its gym set for the rest of the request."""
    if not re.fullmatch(r"[A-Za-z0-9_-]{16,40}", token or ""):
        return None
    with connection.cursor() as cursor:
        cursor.execute("SELECT app_gym_for_company_invite(%s)", [token])
        gym_id = cursor.fetchone()[0]
    if gym_id is None:
        return None
    tenant_db.set_current_gym(gym_id)
    return Company.objects.filter(invite_token=token, managed_by_gym_id=gym_id).first()


def card_for_phone(company: Company, phone: str) -> Employee | None:
    """An active employee on the list with this number, whose card is not yet on another phone."""
    try:
        phone = normalize_phone(phone)
    except InvalidPhoneNumber:
        return None
    return (
        Employee.objects.filter(company=company, person__phone=phone, is_active=True)
        .filter(device_hash="")
        .first()
    )


@transaction.atomic
def ask_to_join(*, company: Company, full_name: str, phone: str, department: str = "") -> Employee:
    """Somebody not on the list. They wait until reception has seen their staff card."""
    try:
        phone = normalize_phone(phone)
    except InvalidPhoneNumber:
        raise InvalidDetails("phone", "invalid") from None
    full_name = services._clean(full_name)[:150]
    if len(full_name) < 2:
        raise InvalidDetails("full_name", "required")
    existing = Employee.objects.filter(company=company, person__phone=phone).first()
    if existing is not None:
        return existing
    person = people_services.find_person_by_phone(phone) or people_services.create_person(
        full_name=full_name, phone=phone
    )
    employee = Employee.objects.create(
        company=company,
        person=person,
        employee_number=_number_for(phone),
        department=services._clean(department)[:80],
        card_token=services._new_card_token(),
        is_active=False,
        asked_at=timezone.now(),
    )
    services.log(company, None, "employee.asked", f"{full_name} asked to join through the link")
    return employee


def waiting(company: Company):
    return Employee.objects.filter(
        company=company, is_active=False, asked_at__isnull=False, removed_at__isnull=True
    ).select_related("person")


@transaction.atomic
def confirm(*, by: StaffAssignment, company: Company, employee: Employee, saw_proof: bool):
    """Reception saw their staff card or contract (or did not: then they are turned down)."""
    acting_for(by, company)
    if employee.company_id != company.pk:
        raise InvalidDetails("employee", "not_this_company")
    now = timezone.now()
    if saw_proof:
        employee.is_active, employee.asked_at = True, None
    else:
        employee.removed_at = now
    employee.save(update_fields=["is_active", "asked_at", "removed_at"])
    services.log(
        company,
        by.person,
        "employee.confirmed" if saw_proof else "employee.turned_down",
        f"{employee.full_name} was {'confirmed by' if saw_proof else 'turned down at'} reception",
    )
    return employee


def invite_message(company: Company, gym: Gym, link: str) -> str:
    return (
        f"Hello {company.name} team! {gym.name} now lets you check in with your phone: "
        f"no paperwork, no queue. Open this link, type your phone number, and your card is "
        f"ready: {link}"
    )


def new_phone(*, by: StaffAssignment, company: Company, employee: Employee) -> Employee:
    """
    The employee changed phones: their card may now be opened on the new one.
    Reception does this for a company it keeps (the officer does it otherwise).
    """
    services.reset_card(by=acting_for(by, company), employee=employee)
    employee.refresh_from_db()
    return employee
