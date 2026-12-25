"""
Business rules for corporate wellness.

Three kinds of people act here, and every function says which one it expects:

  * gym staff (`by: StaffAssignment`): contracts, the desk, bills, payments;
  * the company's logistics officer (`by: CompanyOfficer`): the employee
    list, approving contracts, questioning visits;
  * the employee, on their own card page (no sign-in; the card link is the key).

Money rules, as for members: amounts are whole francs, bills and payments are
permanent, and a mistake is corrected by adding a record (a credit, a
reversal), never by changing one.
"""

import calendar
import csv
import hashlib
import hmac
import io
import re
import secrets
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from django.conf import settings
from django.contrib.auth.hashers import check_password, make_password
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connection, transaction
from django.db.models import Count, Exists, OuterRef, Q, Sum
from django.utils import timezone
from openpyxl import load_workbook

from apps.accounts import services as account_services
from apps.attendance.services import desk_branch
from apps.audit import services as audit
from apps.corporate.models import (
    BillLine,
    BillPayment,
    BillVerification,
    Company,
    CompanyLogEntry,
    CompanyOfficer,
    CompanyRequest,
    CompanyTalk,
    Contract,
    ContractPrice,
    ContractRevision,
    ContractStatus,
    CorporateBill,
    CorporateSequence,
    CorporateVisit,
    Credit,
    Employee,
    Flag,
    FlagKind,
    FlagOutcome,
    PaymentReport,
    PaymentReversal,
    PinAttempt,
    ReportOutcome,
    RevisionAction,
    VisitActivity,
    VisitMethod,
)
from apps.gyms.models import Branch, Gym, StaffAssignment
from apps.gyms.permissions import CHECK_IN_ROLES, MANAGER_ROLES, OWNER_ONLY, require_role
from apps.members.models import Service
from apps.members.services import InvalidDetails
from apps.modules import services as module_services
from apps.modules.catalog import CORPORATE_WELLNESS
from apps.people import email as people_email
from apps.people import services as people_services
from apps.people.models import Person
from apps.people.phones import InvalidPhoneNumber, normalize_phone

MAX_PRICE_RWF = 5_000_000
MIN_PAYMENT_DAYS, MAX_PAYMENT_DAYS = 1, 90
TWO_PLACES_WINDOW = timedelta(hours=1)
PIN_LENGTH = 4
PIN_MAX_FAILURES = 5
PIN_LOCK = timedelta(minutes=15)

# The code on the employee's phone changes every CODE_STEP seconds, and the
# desk accepts the last few, so a screenshot stops working after ~2 minutes.
CODE_STEP = 30
CODE_STEPS_ACCEPTED = 4

CARD_LINK = re.compile(r"/e/([A-Za-z0-9_-]{32,64})/?(?:\?c=([0-9]{6}))?")


def _clean(value) -> str:
    return " ".join((value or "").split())


def corporate_enabled(gym: Gym) -> bool:
    return module_services.is_enabled(gym, CORPORATE_WELLNESS)


def _require_module(gym: Gym) -> None:
    if not corporate_enabled(gym):
        raise PermissionDenied("Corporate Wellness is not switched on for this gym.")


def _require_officer(by: CompanyOfficer) -> None:
    if by is None or not by.is_active or not by.company.is_active:
        raise PermissionDenied("You do not manage this company.")


def _same_company(by: CompanyOfficer, record) -> None:
    if record.company_id != by.company_id:
        raise PermissionDenied("That record belongs to a different company.")


def _same_gym(by: StaffAssignment, record) -> None:
    if record.gym_id != by.gym_id:
        raise PermissionDenied("That record belongs to a different gym.")


def log(company: Company, actor: Person | None, action: str, summary: str, **details) -> None:
    CompanyLogEntry.objects.create(
        company=company, actor=actor, action=action, summary=summary[:300], details=details
    )


# --- Companies (created by the platform) ------------------------------------


def _new_company_code() -> str:
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no 0/O or 1/I to misread
    while True:
        code = "CO-" + "".join(secrets.choice(alphabet) for _ in range(6))
        if not Company.objects.filter(code=code).exists():
            return code


@dataclass(frozen=True)
class NewCompany:
    company: Company
    officer: CompanyOfficer | None  # None when the platform registered it without one
    temporary_password: str | None  # None when the officer already had a login


@dataclass
class NewOfficer:
    officer: CompanyOfficer
    temporary_password: str | None  # None when the person already had a login


@transaction.atomic
def create_company(
    *,
    name: str,
    tin: str,
    actor: Person | None,
    officer_name: str = "",
    officer_phone: str = "",
    officer_email: str = "",
) -> NewCompany:
    """
    Register a company. The officer is optional: officers change over time and
    are not part of any contract, so platform staff usually add them later on
    the company's page. Without a phone number, no officer is made.
    """
    name = _clean(name)
    if not name:
        raise InvalidDetails("name", "required")
    if (officer_phone or "").strip():
        try:
            normalize_phone(officer_phone)
        except InvalidPhoneNumber as error:
            raise InvalidDetails("officer_phone", "invalid") from error
    company = Company.objects.create(name=name, tin=_clean(tin), code=_new_company_code())
    log(company, actor, "company.created", f"{company.name} was registered")
    if not (officer_phone or "").strip():
        return NewCompany(company=company, officer=None, temporary_password=None)
    added = add_officer(
        company=company,
        full_name=officer_name,
        phone=officer_phone,
        email=officer_email,
        actor=actor,
        admin=True,  # the company's first login manages the others
    )
    return NewCompany(
        company=company, officer=added.officer, temporary_password=added.temporary_password
    )


@transaction.atomic
def update_company(*, company: Company, name: str, tin: str, actor: Person | None) -> Company:
    """Change a company's name or TIN. Its code and history stay."""
    name = _clean(name)
    if not name:
        raise InvalidDetails("name", "required")
    before = (company.name, company.tin)
    company.name, company.tin = name, _clean(tin)
    company.save(update_fields=["name", "tin"])
    if before != (company.name, company.tin):
        log(
            company,
            actor,
            "company.changed",
            f"Name or TIN changed from {before[0]} / {before[1] or '-'}",
        )
    return company


@transaction.atomic
def set_company_active(
    *, company: Company, active: bool, actor: Person | None, reason: str = ""
) -> Company:
    """Switch a company off (its officers cannot sign in to it) or back on."""
    if not active and not _clean(reason):
        raise InvalidDetails("reason", "required")
    if company.is_active != active:
        company.is_active = active
        company.save(update_fields=["is_active"])
        log(
            company,
            actor,
            "company.activated" if active else "company.suspended",
            "Switched back on" if active else f"Switched off: {_clean(reason)}",
        )
    return company


@transaction.atomic
def add_officer(
    *,
    company: Company,
    full_name: str,
    phone: str,
    actor: Person | None,
    email: str = "",
    admin: bool = False,
    by_company: bool = False,
) -> NewOfficer:
    """
    Give a person the logistics officer role at a company, with a login if
    they have none. Email is optional: officers sign in with their username.
    Someone who was an officer before gets the role back.
    """
    try:
        phone = normalize_phone(phone)
    except InvalidPhoneNumber as error:
        raise InvalidDetails("officer_phone", "invalid") from error
    person = people_services.find_person_by_phone(phone)
    if person is None:
        if not _clean(full_name):
            raise InvalidDetails("officer_name", "required")
        person = people_services.create_person(full_name=full_name, phone=phone)
    officer, made = CompanyOfficer.objects.get_or_create(company=company, person=person)
    if not made and officer.is_active:
        raise InvalidDetails("officer_phone", "already_officer")
    if not made:
        officer.is_active = True
    # A company with no administrator gets one: somebody must manage its logins.
    officer.is_admin = admin or not _has_admin(company, besides=officer)
    officer.save(update_fields=["is_active", "is_admin"])
    password = None
    if not hasattr(person, "user_account"):
        password = account_services.generate_temporary_password()
        try:
            account_services.create_user_account(
                person=person,
                password=password,
                temporary=True,
                email=_clean(email),
                log=_log_account_by_company if by_company else None,
            )
        except ValidationError as error:
            raise InvalidDetails("officer_email", "invalid") from error
    log(company, actor, "officer.added", f"{person.full_name} became logistics officer")
    return NewOfficer(officer=officer, temporary_password=password)


def _log_account_by_company(user, summary: str) -> None:
    """The platform's "account created" entry, written for a company's administrator."""
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT corporate_log_account_created(%s, %s, %s)",
            [str(user.pk), summary, str(user.person.public_id)],
        )


def _has_admin(company: Company, besides: CompanyOfficer | None = None) -> bool:
    admins = CompanyOfficer.objects.filter(company=company, is_active=True, is_admin=True)
    if besides is not None and besides.pk:
        admins = admins.exclude(pk=besides.pk)
    return admins.exists()


@transaction.atomic
def set_officer_admin(*, officer: CompanyOfficer, admin: bool, actor: Person | None):
    """Make someone the company's administrator, or not. One must always remain."""
    if not admin and not _has_admin(officer.company, besides=officer):
        raise InvalidDetails("officer", "last_admin")
    if officer.is_admin != admin:
        officer.is_admin = admin
        officer.save(update_fields=["is_admin"])
        log(
            officer.company,
            actor,
            "officer.admin" if admin else "officer.not_admin",
            f"{officer.person.full_name} "
            + ("now manages the company's logins" if admin else "no longer manages logins"),
        )
    return officer


# --- The company's own administrator manages its logins ----------------------
#
# Gyms never make company logins, and neither must the platform team for every
# new colleague: the company's administrator (usually its IT person) adds the
# logistics officer, manager or director, and removes them when they leave.


def _require_admin(by: CompanyOfficer) -> None:
    if not (by.is_active and by.is_admin):
        raise PermissionDenied("Only the company's administrator manages logins.")


def colleagues(by: CompanyOfficer):
    """Everyone with a login for this company, current ones first."""
    return (
        CompanyOfficer.objects.filter(company=by.company)
        .select_related("person", "person__user_account")
        .order_by("-is_active", "-is_admin", "person__full_name")
    )


def add_colleague(
    *, by: CompanyOfficer, full_name: str, phone: str, email: str = "", admin: bool = False
) -> NewOfficer:
    _require_admin(by)
    return add_officer(
        company=by.company,
        full_name=full_name,
        phone=phone,
        email=email,
        actor=by.person,
        admin=admin,
        by_company=True,
    )


@transaction.atomic
def remove_colleague(*, by: CompanyOfficer, officer: CompanyOfficer) -> CompanyOfficer:
    _require_admin(by)
    _same_company(by, officer)
    if officer.is_admin and not _has_admin(by.company, besides=officer):
        raise InvalidDetails("officer", "last_admin")
    if officer.is_admin:
        officer.is_admin = False
        officer.save(update_fields=["is_admin"])
    return remove_officer(officer=officer, actor=by.person)


def set_colleague_admin(*, by: CompanyOfficer, officer: CompanyOfficer, admin: bool):
    _require_admin(by)
    _same_company(by, officer)
    return set_officer_admin(officer=officer, admin=admin, actor=by.person)


@transaction.atomic
def remove_officer(*, officer: CompanyOfficer, actor: Person | None) -> CompanyOfficer:
    """
    Take the officer role away (they left, or changed job). Their login stays,
    because they may work elsewhere; they just stop seeing this company.
    """
    if officer.is_active:
        officer.is_active = False
        officer.save(update_fields=["is_active"])
        log(
            officer.company,
            actor,
            "officer.removed",
            f"{officer.person.full_name} is no longer logistics officer",
        )
    return officer


def companies_with_counts():
    """Every company, with how many staff are on its list and how many officers it has."""
    return Company.objects.annotate(
        people=Count("employees", filter=Q(employees__is_active=True), distinct=True),
        officer_count=Count("officers", filter=Q(officers__is_active=True), distinct=True),
    ).order_by("name")


def company_overview(company: Company) -> dict:
    """What the platform shows on a company's page: officers, people, contracts."""
    contracts = list(
        Contract.objects.filter(company=company).select_related("gym").order_by("-start_date")
    )
    return {
        "officers": list(
            CompanyOfficer.objects.filter(company=company)
            .select_related("person", "person__user_account")
            .order_by("-is_active", "person__full_name")
        ),
        "employees": Employee.objects.filter(company=company, is_active=True).count(),
        "contracts": contracts,
        "history": list(
            CompanyLogEntry.objects.filter(company=company)
            .select_related("actor")
            .order_by("-id")[:12]
        ),
    }


def officer_roles_for(person: Person):
    """The companies a person manages."""
    return CompanyOfficer.objects.filter(
        person=person, is_active=True, company__is_active=True
    ).select_related("company")


def find_officer_role(*, person: Person, company_public_id) -> CompanyOfficer | None:
    return officer_roles_for(person).filter(company__public_id=company_public_id).first()


def company_for_code(code: str) -> tuple[int, str] | None:
    """The company with this contract code, as (id, name), or None."""
    code = _clean(code).upper()
    if not code:
        return None
    with connection.cursor() as cursor:
        cursor.execute("SELECT id, name FROM corporate_company_for_code(%s)", [code])
        row = cursor.fetchone()
    return (row[0], row[1]) if row else None


# --- Employees (managed by the company) -------------------------------------


def _new_card_token() -> str:
    return secrets.token_urlsafe(32)


@dataclass(frozen=True)
class EmployeeDetails:
    full_name: str
    phone: str
    employee_number: str
    department: str = ""


def _clean_employee(by: CompanyOfficer, details: EmployeeDetails, existing=None):
    number = _clean(details.employee_number)
    if not number:
        raise InvalidDetails("employee_number", "required")
    same_number = Employee.objects.filter(company=by.company, employee_number__iexact=number)
    if existing is not None:
        same_number = same_number.exclude(pk=existing.pk)
    if same_number.exists():
        raise InvalidDetails("employee_number", "duplicate")
    try:
        phone = normalize_phone(details.phone)
    except InvalidPhoneNumber as error:
        raise InvalidDetails("phone", "invalid") from error
    return number, phone, _clean(details.department)[:80]


@transaction.atomic
def add_employee(*, by: CompanyOfficer, details: EmployeeDetails) -> Employee:
    """Put someone on the company's list. A removed employee is brought back."""
    _require_officer(by)
    number, phone, department = _clean_employee(by, details)
    person = people_services.find_person_by_phone(phone)
    if person is None:
        if not _clean(details.full_name):
            raise InvalidDetails("full_name", "required")
        person = people_services.create_person(full_name=details.full_name, phone=phone)

    employee = Employee.objects.filter(company=by.company, person=person).first()
    if employee is not None:
        if employee.is_active:
            raise InvalidDetails("phone", "already_listed")
        employee.employee_number, employee.department = number, department
        employee.is_active, employee.removed_at = True, None
        employee.save()
        log(by.company, by.person, "employee.restored", f"{person.full_name} was put back")
        return employee

    employee = Employee.objects.create(
        company=by.company,
        person=person,
        employee_number=number,
        department=department,
        card_token=_new_card_token(),
    )
    log(
        by.company,
        by.person,
        "employee.added",
        f"{person.full_name} ({number}) was added",
        department=department,
    )
    return employee


@transaction.atomic
def update_employee(
    *, by: CompanyOfficer, employee: Employee, employee_number: str, department: str
) -> Employee:
    """Change an employee's number or department. Names and phones belong to the person."""
    _require_officer(by)
    _same_company(by, employee)
    details = EmployeeDetails(
        full_name=employee.full_name,
        phone=employee.person.phone,
        employee_number=employee_number,
        department=department,
    )
    number, _, department = _clean_employee(by, details, existing=employee)
    if (number, department) == (employee.employee_number, employee.department):
        return employee
    employee.employee_number, employee.department = number, department
    employee.save()
    log(by.company, by.person, "employee.updated", f"{employee.full_name}'s details were changed")
    return employee


@transaction.atomic
def remove_employee(*, by: CompanyOfficer, employee: Employee) -> Employee:
    """Take someone off the list. They cannot check in from this moment."""
    _require_officer(by)
    _same_company(by, employee)
    if not employee.is_active:
        return employee
    employee.is_active, employee.removed_at = False, timezone.now()
    employee.save()
    log(by.company, by.person, "employee.removed", f"{employee.full_name} was removed")
    return employee


@transaction.atomic
def set_pin(*, by: CompanyOfficer, employee: Employee, pin: str) -> None:
    """Give an employee a PIN (for those without a smartphone). Empty removes it."""
    _require_officer(by)
    _same_company(by, employee)
    pin = (pin or "").strip()
    if pin and not re.fullmatch(rf"\d{{{PIN_LENGTH}}}", pin):
        raise InvalidDetails("pin", "invalid")
    employee.pin_hash = make_password(pin) if pin else ""
    employee.save(update_fields=["pin_hash"])
    log(
        by.company,
        by.person,
        "employee.pin_set" if pin else "employee.pin_removed",
        f"{employee.full_name}'s PIN was {'set' if pin else 'removed'}",
    )


@transaction.atomic
def reset_card(*, by: CompanyOfficer, employee: Employee, new_link: bool = False) -> None:
    """
    Let the card be opened on a new phone (the employee changed phones).
    With `new_link`, the old link stops working altogether.
    """
    _require_officer(by)
    _same_company(by, employee)
    employee.device_hash = ""
    if new_link:
        employee.card_token = _new_card_token()
    employee.save(update_fields=["device_hash", "card_token"])
    log(by.company, by.person, "employee.card_reset", f"{employee.full_name}'s card was reset")


def employees_for(company: Company, query: str = "", active_only: bool = True):
    employees = Employee.objects.filter(company=company).select_related("person")
    if active_only:
        employees = employees.filter(is_active=True)
    query = _clean(query)
    if query:
        matches = (
            Q(person__full_name__icontains=query)
            | Q(employee_number__icontains=query)
            | Q(department__icontains=query)
        )
        digits = re.sub(r"\D", "", query)
        if len(digits) >= 3:
            matches |= Q(person__phone__contains=digits.lstrip("0") or digits)
        employees = employees.filter(matches)
    return employees


# --- Importing the company's Excel list -------------------------------------


@dataclass
class ImportRow:
    line: int
    details: EmployeeDetails
    problem: str = ""
    employee: Employee | None = None
    changes: list[str] = field(default_factory=list)


@dataclass
class ImportPlan:
    new: list[ImportRow] = field(default_factory=list)
    changed: list[ImportRow] = field(default_factory=list)
    unchanged: list[ImportRow] = field(default_factory=list)
    problems: list[ImportRow] = field(default_factory=list)
    missing: list[Employee] = field(default_factory=list)  # listed, but not in the file


HEADERS = {
    "full_name": ("name", "full name", "names", "employee name", "amazina"),
    "phone": ("phone", "tel", "telephone", "phone number", "tel number", "telefone"),
    "employee_number": ("employee number", "employee no", "staff number", "number", "id"),
    "department": ("department", "dept", "service", "ishami"),
}


def read_employee_rows(rows: list[list], need_number: bool = True) -> list[ImportRow]:
    """
    Turn spreadsheet rows (the first one being headings) into employee details.
    A gym's own list (decision 0069) may have no staff number column.
    """
    if not rows:
        return []
    headings = [_clean(str(cell or "")).lower() for cell in rows[0]]
    columns = {}
    for key, names in HEADERS.items():
        for index, heading in enumerate(headings):
            if heading in names:
                columns[key] = index
                break
    needed = ("full_name", "phone", "employee_number") if need_number else ("full_name", "phone")
    missing = [key for key in needed if key not in columns]
    if missing:
        raise InvalidDetails("file", "headings")

    def cell(row, key):
        index = columns.get(key)
        if index is None or index >= len(row) or row[index] is None:
            return ""
        value = row[index]
        if isinstance(value, float) and value.is_integer():
            value = int(value)
        return _clean(str(value))

    result = []
    for number, row in enumerate(rows[1:], start=2):
        if not any(_clean(str(c or "")) for c in row):
            continue
        result.append(
            ImportRow(
                line=number,
                details=EmployeeDetails(
                    full_name=cell(row, "full_name"),
                    phone=cell(row, "phone"),
                    employee_number=cell(row, "employee_number"),
                    department=cell(row, "department"),
                ),
            )
        )
    return result


def plan_import(by: CompanyOfficer, rows: list[ImportRow]) -> ImportPlan:
    """Compare the file with the current list. Nothing is saved."""
    _require_officer(by)
    plan = ImportPlan()
    current = {e.person.phone: e for e in employees_for(by.company, active_only=False)}
    seen_phones, seen_numbers = set(), set()
    for row in rows:
        try:
            phone = normalize_phone(row.details.phone)
        except InvalidPhoneNumber:
            row.problem = "phone"
            plan.problems.append(row)
            continue
        number = row.details.employee_number
        if not number:
            row.problem = "employee_number"
        elif phone in seen_phones or number.lower() in seen_numbers:
            row.problem = "repeated"
        elif not row.details.full_name and phone not in current:
            row.problem = "full_name"
        if row.problem:
            plan.problems.append(row)
            continue
        seen_phones.add(phone)
        seen_numbers.add(number.lower())
        employee = current.get(phone)
        if employee is None:
            plan.new.append(row)
            continue
        row.employee = employee
        if not employee.is_active:
            row.changes.append("restored")
        if employee.employee_number != number:
            row.changes.append("employee number")
        if employee.department != row.details.department[:80]:
            row.changes.append("department")
        (plan.changed if row.changes else plan.unchanged).append(row)

    listed = {r.employee.pk for r in plan.changed + plan.unchanged}
    plan.missing = [e for e in current.values() if e.is_active and e.pk not in listed]
    return plan


@dataclass(frozen=True)
class ImportResult:
    added: int
    updated: int
    removed: int
    failed: list[ImportRow]


@transaction.atomic
def apply_import(*, by: CompanyOfficer, plan: ImportPlan, remove_missing: bool) -> ImportResult:
    """Save an import plan. Rows that fail (for example a clash) are reported, not saved."""
    _require_officer(by)
    added = updated = removed = 0
    failed = []
    for row in plan.new:
        try:
            with transaction.atomic():
                add_employee(by=by, details=row.details)
            added += 1
        except InvalidDetails as error:
            row.problem = error.field
            failed.append(row)
    for row in plan.changed:
        try:
            with transaction.atomic():
                employee = row.employee
                if not employee.is_active:
                    employee.is_active, employee.removed_at = True, None
                    employee.save()
                update_employee(
                    by=by,
                    employee=employee,
                    employee_number=row.details.employee_number,
                    department=row.details.department,
                )
            updated += 1
        except InvalidDetails as error:
            row.problem = error.field
            failed.append(row)
    if remove_missing:
        for employee in plan.missing:
            remove_employee(by=by, employee=employee)
            removed += 1
    log(
        by.company,
        by.person,
        "employees.imported",
        f"Employee list imported: {added} added, {updated} updated, {removed} removed",
    )
    return ImportResult(added=added, updated=updated, removed=removed, failed=failed)


# --- Contracts ---------------------------------------------------------------


@dataclass(frozen=True)
class ContractTerms:
    start_date: date
    end_date: date
    payment_days: int
    # {(service_id, branch_id): price_rwf}; a missing pair is not covered.
    prices: dict


def _check_terms(by: StaffAssignment, terms: ContractTerms) -> None:
    if terms.end_date < terms.start_date:
        raise InvalidDetails("end_date", "before_start")
    if not MIN_PAYMENT_DAYS <= terms.payment_days <= MAX_PAYMENT_DAYS:
        raise InvalidDetails("payment_days", "out_of_range")
    if not terms.prices:
        raise InvalidDetails("prices", "required")
    services = set(Service.objects.for_gym(by.gym).values_list("id", flat=True))
    branches = set(Branch.objects.for_gym(by.gym).values_list("id", flat=True))
    for (service_id, branch_id), price in terms.prices.items():
        if service_id not in services or branch_id not in branches:
            raise PermissionDenied("That service or branch belongs to a different gym.")
        if not isinstance(price, int) or not 0 < price <= MAX_PRICE_RWF:
            raise InvalidDetails("prices", "out_of_range")


def _save_prices(contract: Contract, prices: dict) -> None:
    ContractPrice.objects.filter(contract=contract).delete()
    ContractPrice.objects.bulk_create(
        ContractPrice(
            gym=contract.gym,
            contract=contract,
            company=contract.company,
            service_id=service_id,
            branch_id=branch_id,
            price_rwf=price,
        )
        for (service_id, branch_id), price in prices.items()
    )


def search_companies(text: str) -> list[dict]:
    """
    Companies a gym can propose a contract to, found by part of their name or
    by their code. Only the code, name and TIN come back: nothing about the
    company's staff, contracts or other gyms.
    """
    with connection.cursor() as cursor:
        cursor.execute("SELECT code, name, tin FROM corporate_companies_named(%s)", [_clean(text)])
        return [{"code": code, "name": name, "tin": tin} for code, name, tin in cursor.fetchall()]


@transaction.atomic
def request_company(
    *,
    by: StaffAssignment,
    company_name: str,
    contact_name: str = "",
    contact_phone: str = "",
    note: str = "",
) -> CompanyRequest:
    """
    Ask the platform team to add a company the gym wants a contract with.

    Gyms never create companies or company logins (decision 0037): the
    platform team checks the company is real and its own IT person sets up
    its logins.
    """
    require_role(by, MANAGER_ROLES)
    _require_module(by.gym)
    company_name = _clean(company_name)
    if not company_name:
        raise InvalidDetails("company_name", "required")
    if (contact_phone or "").strip():
        try:
            contact_phone = normalize_phone(contact_phone)
        except InvalidPhoneNumber as error:
            raise InvalidDetails("contact_phone", "invalid") from error
    asked = CompanyRequest.objects.create(
        gym=by.gym,
        company_name=company_name[:150],
        contact_name=_clean(contact_name)[:120],
        contact_phone=contact_phone or "",
        note=_clean(note)[:300],
        asked_by=by.person,
    )
    audit.record(
        action="corporate.company_requested",
        summary=f"Asked the platform team to add {company_name}",
        gym=by.gym,
        actor=by.person,
        target=asked,
    )
    return asked


def company_requests_for_gym(gym):
    """The gym's own asks, newest first, so it sees what became of them."""
    return CompanyRequest.objects.for_gym(gym).order_by("-asked_at")[:10]


def open_company_requests():
    """Every gym's asks not yet dealt with, for the platform team."""
    return CompanyRequest.objects.filter(done_at__isnull=True).select_related("gym", "asked_by")


@transaction.atomic
def close_company_request(*, request: CompanyRequest, outcome: str, actor: Person | None):
    """The platform team says what happened (added, could not reach them...)."""
    outcome = _clean(outcome)
    if not outcome:
        raise InvalidDetails("outcome", "required")
    request.done_at = timezone.now()
    request.outcome = outcome[:300]
    request.save(update_fields=["done_at", "outcome"])
    return request


def propose_contract(
    *, by: StaffAssignment, company_code: str, terms: ContractTerms, contract_number: str = ""
) -> Contract:
    """
    A contract with all its prices at once, waiting for the company's approval.
    No screen uses this any more: the company opens contracts (decision 0052),
    see open_contract. Kept as a short way to set one up in tests.
    """
    require_role(by, MANAGER_ROLES)
    _require_module(by.gym)
    found = company_for_code(company_code)
    if found is None:
        raise InvalidDetails("company_code", "not_found")
    _check_terms(by, terms)
    contract = Contract.objects.create(
        gym=by.gym,
        company_id=found[0],
        contract_number=_clean(contract_number),
        start_date=terms.start_date,
        end_date=terms.end_date,
        payment_days=terms.payment_days,
        proposed_by=by.person,
    )
    _save_prices(contract, terms.prices)
    audit.record(
        action="corporate.contract_proposed",
        summary=f"Contract proposed to {found[1]} from {terms.start_date:%d %b %Y}",
        gym=by.gym,
        actor=by.person,
        target=contract,
        details={"payment_days": terms.payment_days, "prices": len(terms.prices)},
    )
    return contract


@transaction.atomic
def decide_contract(*, by: CompanyOfficer, contract: Contract, approve: bool) -> Contract:
    """The company approves or declines a proposed contract. Approved terms are fixed."""
    _require_officer(by)
    _same_company(by, contract)
    if contract.status != ContractStatus.PROPOSED:
        raise InvalidDetails("status", "not_proposed")
    contract.status = ContractStatus.APPROVED if approve else ContractStatus.DECLINED
    contract.decided_by, contract.decided_at = by.person, timezone.now()
    contract.save()
    _revision(contract, RevisionAction.APPROVED if approve else RevisionAction.DECLINED, by.person)
    log(
        by.company,
        by.person,
        "contract.approved" if approve else "contract.declined",
        f"Contract with {contract.gym.name} was {'approved' if approve else 'declined'}",
    )
    return contract


def prices_for(contract: Contract) -> dict:
    """{(service_id, branch_id): price_rwf} for a contract."""
    return {
        (p.service_id, p.branch_id): p.price_rwf
        for p in ContractPrice.objects.filter(contract=contract)
    }


def _last_day(contract: Contract) -> date:
    return contract.ended_on or contract.end_date


def running_contract(gym: Gym, company_id: int, on: date) -> Contract | None:
    contracts = Contract.objects.for_gym(gym).filter(
        company_id=company_id,
        status=ContractStatus.APPROVED,
        suspended_at__isnull=True,
        start_date__lte=on,
    )
    return contracts.filter(
        Q(ended_on__isnull=True, end_date__gte=on) | Q(ended_on__gte=on)
    ).first()


# --- The three steps, suspending and ending early (decision 0052) -------------
#
# 1. The company opens the contract: which gym, the dates, its own reference.
# 2. The gym fills in its prices: one price per service for all its branches,
#    and a branch may be set higher or lower.
# 3. The company checks them against what was negotiated: it confirms, sends
#    them back with a note, or declines. Every version is kept.
# Only the platform team suspends a contract, and an early end is asked by the
# company and approved or refused by the platform team, so that one click by
# one person cannot break things for a company, a gym and every employee.

ENDING_SOON_DAYS = 30
REMINDER_DAYS = (30, 14, 7)


def _revision(contract: Contract, action: str, by: Person | None, note: str = "", prices=None):
    return ContractRevision.objects.create(
        gym=contract.gym,
        contract=contract,
        company=contract.company,
        action=action,
        note=(note or "")[:500],
        prices=prices or [],
        by=by,
    )


def history(contract: Contract):
    """Every step of the contract, oldest first, with every version of the prices."""
    return ContractRevision.objects.filter(contract=contract).select_related("by")


def _require_platform(user) -> None:
    if not (user and user.is_authenticated and user.is_active and user.is_staff):
        raise PermissionDenied("Only the platform team can do this.")


def gyms_open_to_companies() -> list[dict]:
    """Gyms a company can open a contract with: their id and name only."""
    with connection.cursor() as cursor:
        cursor.execute("SELECT id, name FROM corporate_gyms_open()")
        return [{"id": gym_id, "name": name} for gym_id, name in cursor.fetchall()]


@transaction.atomic
def open_contract(
    *, by: CompanyOfficer, gym_id: int, start_date, end_date, contract_number: str = ""
) -> Contract:
    """Step 1: the company opens a contract with a gym. The gym then fills in its prices."""
    _require_officer(by)
    if gym_id not in {g["id"] for g in gyms_open_to_companies()}:
        raise InvalidDetails("gym", "not_found")
    if start_date is None:
        raise InvalidDetails("start_date", "required")
    if end_date is None:
        raise InvalidDetails("end_date", "required")
    if end_date < start_date:
        raise InvalidDetails("end_date", "before_start")
    waiting = (ContractStatus.OPENED, ContractStatus.PROPOSED, ContractStatus.SENT_BACK)
    if Contract.objects.filter(company=by.company, gym_id=gym_id, status__in=waiting).exists():
        raise InvalidDetails("gym", "already_open")
    contract = Contract.objects.create(
        gym_id=gym_id,
        company=by.company,
        contract_number=_clean(contract_number)[:60],
        start_date=start_date,
        end_date=end_date,
        status=ContractStatus.OPENED,
        opened_by=by.person,
    )
    _revision(contract, RevisionAction.OPENED, by.person)
    log(
        by.company,
        by.person,
        "contract.opened",
        f"Contract opened with {contract.gym.name} from {start_date:%d %b %Y}",
    )
    return contract


@dataclass(frozen=True)
class GymPrices:
    payment_days: int
    # {service_id: price_rwf}: the same at every branch.
    each_service: dict
    # {(service_id, branch_id): price_rwf}: a branch set higher or lower.
    branch_prices: dict = field(default_factory=dict)


def expand_prices(gym: Gym, prices: GymPrices) -> dict:
    """{(service_id, branch_id): price} for every active branch of the gym."""
    branches = list(Branch.objects.for_gym(gym).filter(is_active=True).values_list("id", flat=True))
    expanded = {}
    for service_id, price in prices.each_service.items():
        for branch_id in branches:
            expanded[(service_id, branch_id)] = prices.branch_prices.get(
                (service_id, branch_id), price
            )
    return expanded


def _snapshot(contract: Contract) -> list[dict]:
    rows = ContractPrice.objects.filter(contract=contract).select_related("service", "branch")
    return [
        {"service": p.service.name, "branch": p.branch.name, "price": p.price_rwf}
        for p in rows.order_by("service__name", "branch__name")
    ]


@transaction.atomic
def fill_prices(*, by: StaffAssignment, contract: Contract, prices: GymPrices) -> Contract:
    """Step 2: the gym fills in (or corrects) its prices and sends them to the company."""
    require_role(by, MANAGER_ROLES)
    _same_gym(by, contract)
    if contract.status not in (ContractStatus.OPENED, ContractStatus.SENT_BACK):
        raise InvalidDetails("status", "not_waiting_for_prices")
    for key in prices.branch_prices:
        if key[0] not in prices.each_service:
            raise InvalidDetails("prices", "branch_without_service")
    terms = ContractTerms(
        start_date=contract.start_date,
        end_date=contract.end_date,
        payment_days=prices.payment_days,
        prices=expand_prices(by.gym, prices),
    )
    _check_terms(by, terms)
    contract.payment_days = prices.payment_days
    contract.status = ContractStatus.PROPOSED
    contract.proposed_by = by.person
    contract.save(update_fields=["payment_days", "status", "proposed_by"])
    _save_prices(contract, terms.prices)
    _revision(contract, RevisionAction.PRICES, by.person, prices=_snapshot(contract))
    if contract.company.managed_by_gym_id == by.gym_id:
        # A company that is not on Gym OS (decision 0069): the signed paper is
        # the approval, so the prices count as the gym enters them.
        contract.status = ContractStatus.APPROVED
        contract.decided_by, contract.decided_at = by.person, timezone.now()
        contract.save(update_fields=["status", "decided_by", "decided_at"])
        _revision(contract, RevisionAction.APPROVED, by.person, note="Paper contract")
        audit.record(
            action="corporate.paper_contract_priced",
            summary=f"Prices from the paper contract with {contract.company.name} entered",
            gym=by.gym,
            actor=by.person,
            target=contract,
        )
        return contract
    audit.record(
        action="corporate.contract_priced",
        summary=f"Prices sent to {contract.company.name} for checking",
        gym=by.gym,
        actor=by.person,
        target=contract,
    )
    email_officers(
        contract.company,
        f"{contract.gym.name} sent its prices",
        f"{contract.gym.name} filled in its prices for your contract. Sign in to the company "
        "pages to check them against what you agreed, then confirm or send them back.",
    )
    return contract


@transaction.atomic
def send_back(*, by: CompanyOfficer, contract: Contract, note: str) -> Contract:
    """Step 3, not matching: the company sends the prices back with a note."""
    _require_officer(by)
    _same_company(by, contract)
    if contract.status != ContractStatus.PROPOSED:
        raise InvalidDetails("status", "not_proposed")
    note = _clean(note)
    if not note:
        raise InvalidDetails("note", "required")
    contract.status = ContractStatus.SENT_BACK
    contract.sent_back_note = note[:500]
    contract.save(update_fields=["status", "sent_back_note"])
    _revision(contract, RevisionAction.SENT_BACK, by.person, note=note)
    log(by.company, by.person, "contract.sent_back", f"Prices sent back to {contract.gym.name}")
    return contract


@transaction.atomic
def suspend_contract(*, user, contract: Contract, reason: str) -> Contract:
    """Platform team only. Nobody can check in; past visits are still billed."""
    _require_platform(user)
    reason = _clean(reason)
    if not reason:
        raise InvalidDetails("reason", "required")
    if contract.status != ContractStatus.APPROVED or contract.is_suspended:
        raise InvalidDetails("status", "not_approved")
    contract.suspended_at = timezone.now()
    contract.suspended_reason = reason[:300]
    contract.save(update_fields=["suspended_at", "suspended_reason"])
    _revision(contract, RevisionAction.SUSPENDED, user.person, note=reason)
    email_officers(
        contract.company,
        f"Contract with {contract.gym.name} suspended",
        f"The platform team suspended your contract with {contract.gym.name}: {reason}\n"
        "Your employees cannot check in there until it is lifted.",
    )
    return contract


@transaction.atomic
def resume_contract(*, user, contract: Contract, note: str = "") -> Contract:
    _require_platform(user)
    if not contract.is_suspended:
        raise InvalidDetails("status", "not_suspended")
    contract.suspended_at = None
    contract.suspended_reason = ""
    contract.save(update_fields=["suspended_at", "suspended_reason"])
    _revision(contract, RevisionAction.RESUMED, user.person, note=_clean(note))
    email_officers(
        contract.company,
        f"Contract with {contract.gym.name} running again",
        f"The suspension of your contract with {contract.gym.name} was lifted.",
    )
    return contract


@transaction.atomic
def ask_to_end(*, by: CompanyOfficer, contract: Contract, on: date, reason: str) -> Contract:
    """The company asks to end a running contract early; the platform team decides."""
    _require_officer(by)
    _same_company(by, contract)
    if contract.status != ContractStatus.APPROVED or contract.ended_on is not None:
        raise InvalidDetails("status", "not_approved")
    if contract.end_is_asked:
        raise InvalidDetails("status", "already_asked")
    reason = _clean(reason)
    if not reason:
        raise InvalidDetails("reason", "required")
    _check_end_day(contract, on)
    contract.end_asked_for, contract.end_asked_reason = on, reason[:300]
    contract.end_asked_by, contract.end_asked_at = by.person, timezone.now()
    contract.end_refused_note = ""
    contract.save(
        update_fields=[
            "end_asked_for",
            "end_asked_reason",
            "end_asked_by",
            "end_asked_at",
            "end_refused_note",
        ]
    )
    _revision(contract, RevisionAction.END_ASKED, by.person, note=f"{on:%d %b %Y}: {reason}")
    log(by.company, by.person, "contract.end_asked", f"Asked to end {contract.gym.name} early")
    return contract


def _check_end_day(contract: Contract, on: date) -> None:
    if on is None or not contract.start_date - timedelta(days=1) <= on <= contract.end_date:
        raise InvalidDetails("ended_on", "out_of_range")
    if on < timezone.localdate() - timedelta(days=1):
        raise InvalidDetails("ended_on", "in_the_past")


@transaction.atomic
def decide_end_request(*, user, contract: Contract, approve: bool, note: str = "") -> Contract:
    """The platform team approves (the contract ends that day) or refuses an early end."""
    _require_platform(user)
    if not contract.end_is_asked:
        raise InvalidDetails("status", "not_asked")
    note = _clean(note)
    if not approve and not note:
        raise InvalidDetails("note", "required")
    if approve:
        _check_end_day(contract, contract.end_asked_for)
        contract.ended_on = contract.end_asked_for
    else:
        contract.end_refused_note = note[:300]
    asked_for = contract.end_asked_for
    contract.end_asked_for, contract.end_asked_reason = None, ""
    contract.end_asked_by, contract.end_asked_at = None, None
    contract.save()
    _revision(
        contract,
        RevisionAction.END_APPROVED if approve else RevisionAction.END_REFUSED,
        user.person,
        note=note,
    )
    email_officers(
        contract.company,
        f"Your request to end the contract with {contract.gym.name}",
        (
            f"Approved: the last day is {asked_for:%d %b %Y}. Visits until then are still billed."
            if approve
            else f"Refused: {note}"
        ),
    )
    return contract


def contracts_for_platform():
    """Suspended contracts and early-end requests first, for the platform team."""
    contracts = Contract.objects.filter(status=ContractStatus.APPROVED).select_related(
        "gym", "company", "end_asked_by"
    )
    asked = [c for c in contracts if c.end_is_asked]
    suspended = [c for c in contracts if c.is_suspended and not c.end_is_asked]
    today = timezone.localdate()
    running = [
        c for c in contracts if not c.end_is_asked and not c.is_suspended and c.last_day >= today
    ]
    return {"asked": asked, "suspended": suspended, "running": running}


# --- Expiring soon -------------------------------------------------------------------


def days_left(contract: Contract, today: date | None = None) -> int:
    return (contract.last_day - (today or timezone.localdate())).days


def ending_soon(contracts, today: date | None = None) -> list[Contract]:
    """Running contracts with 30 days or fewer left, soonest first, each with .days_left."""
    today = today or timezone.localdate()
    found = []
    for contract in contracts:
        if contract.status != ContractStatus.APPROVED or contract.last_day < today:
            continue
        contract.days_left = days_left(contract, today)
        if contract.days_left <= ENDING_SOON_DAYS:
            found.append(contract)
    return sorted(found, key=lambda c: c.days_left)


def officer_addresses(company: Company) -> list[str]:
    """The email of every active officer of the company (on their account or person)."""
    addresses = []
    officers = CompanyOfficer.objects.filter(company=company, is_active=True).select_related(
        "person", "person__user_account"
    )
    for officer in officers:
        account = getattr(officer.person, "user_account", None)
        address = (account.email if account and account.email else "") or officer.person.email
        if address and address.lower() not in addresses:
            addresses.append(address.lower())
    return addresses


def email_officers(company: Company, subject: str, body: str) -> int:
    """Email the company's officers through the mailbox in .env. Returns how many went."""
    sent = 0
    for address in officer_addresses(company):
        if people_email.send(address, subject, f"{body}\n\n{company.name} · Gym Business OS"):
            sent += 1
    return sent


@transaction.atomic
def send_contract_reminders(today: date | None = None) -> int:
    """
    Email officers when a running contract has 30, 14 or 7 days left; each
    reminder goes once. Run once a day (manage.py send_contract_reminders).
    Runs as the platform, outside any one gym or company.
    """
    today = today or timezone.localdate()
    sent = 0
    contracts = Contract.objects.filter(status=ContractStatus.APPROVED).select_related(
        "gym", "company"
    )
    for contract in contracts:
        left = days_left(contract, today)
        due = min((d for d in REMINDER_DAYS if left <= d), default=None)
        if left < 0 or due is None or (contract.reminded_days and contract.reminded_days <= due):
            continue
        email_officers(
            contract.company,
            f"Your contract with {contract.gym.name} ends in {left} days",
            f"Your contract with {contract.gym.name} ends on {contract.last_day:%d %b %Y}. "
            "To continue, open a new contract with the gym from the company pages.",
        )
        contract.reminded_days = due
        contract.save(update_fields=["reminded_days"])
        sent += 1
    return sent


# --- The officer marks a monthly bill Verified -----------------------------------


@transaction.atomic
def verify_bill(*, by: CompanyOfficer, bill: CorporateBill) -> BillVerification:
    """The officer checked the bill against their own records. Once, permanently."""
    _require_officer(by)
    _same_company(by, bill)
    if BillVerification.objects.filter(bill=bill).exists():
        raise InvalidDetails("bill", "already_verified")
    done = BillVerification.objects.create(
        gym=bill.gym, bill=bill, company=bill.company, by=by.person
    )
    log(
        by.company,
        by.person,
        "bill.verified",
        f"Bill {bill.number} from {bill.gym.name} marked Verified",
    )
    return done


# --- Nutrition talks for employees (decision 0052) ------------------------------


def upcoming_talks(company: Company, now=None):
    now = now or timezone.now()
    return CompanyTalk.objects.filter(
        company=company, cancelled_at__isnull=True, starts_at__gte=now - timedelta(hours=2)
    )


@transaction.atomic
def add_talk(
    *, by: CompanyOfficer, title: str, starts_at, place: str, speaker: str, details: str = ""
) -> CompanyTalk:
    _require_officer(by)
    if starts_at is None:
        raise InvalidDetails("starts_at", "required")
    if starts_at < timezone.now():
        raise InvalidDetails("starts_at", "in_the_past")
    values = {}
    for name, value, longest, needed in (
        ("title", title, 100, True),
        ("place", place, 120, True),
        ("speaker", speaker, 120, True),
        ("details", details, 300, False),
    ):
        value = _clean(value)
        if needed and not value:
            raise InvalidDetails(name, "required")
        values[name] = value[:longest]
    talk = CompanyTalk.objects.create(
        company=by.company, starts_at=starts_at, created_by=by.person, **values
    )
    log(by.company, by.person, "talk.added", f"Talk planned: {talk.title}")
    return talk


@transaction.atomic
def cancel_talk(*, by: CompanyOfficer, talk: CompanyTalk) -> None:
    _require_officer(by)
    if talk.company_id != by.company_id:
        raise PermissionDenied
    talk.cancelled_at = timezone.now()
    talk.save(update_fields=["cancelled_at"])
    log(by.company, by.person, "talk.cancelled", f"Talk cancelled: {talk.title}")


# --- The employee's card ------------------------------------------------------


def card_code(employee: Employee, at: float | None = None) -> str:
    """The 6-digit code shown with the card's QR; it changes every 30 seconds."""
    step = int((at or time.time()) // CODE_STEP)
    digest = hmac.new(
        settings.SECRET_KEY.encode(), f"{employee.card_token}:{step}".encode(), hashlib.sha256
    ).digest()
    return f"{int.from_bytes(digest[:4], 'big') % 1_000_000:06d}"


def code_is_fresh(employee: Employee, code: str | None) -> bool:
    if not code:
        return False
    now = time.time()
    return any(
        hmac.compare_digest(card_code(employee, now - i * CODE_STEP), code)
        for i in range(CODE_STEPS_ACCEPTED)
    )


def company_id_for_card(token: str) -> int | None:
    if not re.fullmatch(r"[A-Za-z0-9_-]{32,64}", token or ""):
        return None
    with connection.cursor() as cursor:
        cursor.execute("SELECT corporate_company_for_card(%s)", [token])
        return cursor.fetchone()[0]


def _device_hash(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


class CardPhone:
    NEW = "new"  # first opening: this phone becomes the card's phone
    THIS = "this"
    OTHER = "other"  # set up on another phone


def card_cookie_name(employee: Employee) -> str:
    """The name of the cookie that keeps this employee's card secret on their phone."""
    return f"gymos_card_{employee.pk}"


def card_phone_status(employee: Employee, device_secret: str | None) -> str:
    if not employee.device_hash:
        return CardPhone.NEW
    if device_secret and hmac.compare_digest(employee.device_hash, _device_hash(device_secret)):
        return CardPhone.THIS
    return CardPhone.OTHER


def claim_card(employee: Employee) -> str:
    """Make the phone opening the card for the first time its phone. Returns its secret."""
    secret = secrets.token_urlsafe(32)
    updated = Employee.objects.filter(pk=employee.pk, device_hash="").update(
        device_hash=_device_hash(secret)
    )
    if not updated:
        raise PermissionDenied("This card is already set up on another phone.")
    return secret


def visits_to_confirm(employee: Employee):
    return (
        CorporateVisit.objects.filter(employee=employee, confirmed_at__isnull=True)
        .filter(checked_in_on__gte=timezone.localdate() - timedelta(days=2))
        .select_related("gym", "branch")
        .prefetch_related("activities")
    )


def recent_visits(employee: Employee, limit: int = 10):
    return (
        CorporateVisit.objects.filter(employee=employee)
        .select_related("gym", "branch")
        .prefetch_related("activities")[:limit]
    )


@transaction.atomic
def confirm_visit(*, employee: Employee, visit: CorporateVisit) -> None:
    """The employee confirms, on their own phone, that they made this visit."""
    if visit.employee_id != employee.pk:
        raise PermissionDenied("That visit is someone else's.")
    if visit.confirmed_at is None:
        visit.confirmed_at = timezone.now()
        visit.save(update_fields=["confirmed_at"])


# --- The desk -----------------------------------------------------------------


@dataclass
class DeskLookup:
    employee: Employee
    contract: Contract | None
    phone_code_ok: bool = False
    visit_today: CorporateVisit | None = None

    @property
    def allowed(self) -> bool:
        return self.employee.is_active and self.contract is not None


def _desk_lookup(gym: Gym, employee: Employee, code_ok: bool, today: date) -> DeskLookup:
    visit = (
        CorporateVisit.objects.for_gym(gym)
        .filter(employee=employee, checked_in_on=today)
        .prefetch_related("activities")
        .first()
    )
    return DeskLookup(
        employee=employee,
        contract=running_contract(gym, employee.company_id, today),
        phone_code_ok=code_ok,
        visit_today=visit,
    )


def covered_at_desk(lookup: DeskLookup, branch) -> list[dict]:
    """
    What the employee's contract covers at this branch, with prices, for the
    desk to tick. Services already recorded on today's visit come back marked
    as taken, so they are not counted twice.
    """
    if lookup.contract is None or branch is None:
        return []
    prices = prices_for(lookup.contract)
    taken = set()
    if lookup.visit_today is not None:
        branch = lookup.visit_today.branch
        activities = lookup.visit_today.activities.all()
        taken = {a.service_id for a in activities if a.cancelled_at is None}
    result = []
    for service in Service.objects.for_gym(lookup.contract.gym).filter(is_active=True):
        price = prices.get((service.id, branch.id))
        if price:
            result.append({"service": service, "price": price, "taken": service.id in taken})
    return result


def find_for_desk(gym: Gym, text: str) -> list[DeskLookup]:
    """
    Employees for the desk: from a scanned card link, or by name, employee
    number or phone. Only companies with an approved contract are searched.
    """
    text = (text or "").strip()
    today = timezone.localdate()
    match = CARD_LINK.search(text)
    if match:
        employee = (
            Employee.objects.filter(card_token=match.group(1))
            .select_related("person", "company")
            .first()
        )
        if employee is None:
            return []
        code_ok = code_is_fresh(employee, match.group(2))
        return [_desk_lookup(gym, employee, code_ok, today)]
    query = _clean(text)
    if len(query) < 2:
        return []
    matches = Q(person__full_name__icontains=query) | Q(employee_number__iexact=query)
    digits = re.sub(r"\D", "", query)
    if len(digits) >= 3:
        matches |= Q(person__phone__contains=digits.lstrip("0") or digits)
    employees = Employee.objects.filter(matches).select_related("person", "company")[:8]
    return [_desk_lookup(gym, employee, False, today) for employee in employees]


class NeedsProof(Exception):
    """Neither a fresh code from the employee's phone nor a correct PIN was given."""


class PinLocked(Exception):
    """Too many wrong PINs at this gym; try again later."""


def _check_pin(gym: Gym, employee: Employee, pin: str) -> bool:
    since = timezone.now() - PIN_LOCK
    recent = PinAttempt.objects.for_gym(gym).filter(employee=employee, at__gte=since)
    last_success = recent.filter(succeeded=True).order_by("-at").values("at").first()
    failures = recent.filter(succeeded=False)
    if last_success:
        failures = failures.filter(at__gt=last_success["at"])
    if failures.count() >= PIN_MAX_FAILURES:
        raise PinLocked()
    ok = bool(employee.pin_hash) and check_password(pin, employee.pin_hash)
    PinAttempt.objects.create(gym=gym, employee=employee, succeeded=ok)
    return ok


@dataclass(frozen=True)
class DeskResult:
    visit: CorporateVisit
    added: list[VisitActivity]
    warned_two_places: bool


def check_in_employee(
    *,
    by: StaffAssignment,
    employee: Employee,
    service_ids: list[int],
    branch: Branch | None = None,
    phone_code_ok: bool = False,
    pin: str = "",
) -> DeskResult:
    """
    Reception records a company employee's visit and the services they use.
    Calling it again the same day adds services to the same visit.

    The first check-in of the day needs proof it is really the employee: the
    fresh code from the card on their phone, or their PIN. That proof is the
    employee's signature: the visit is confirmed there and then.
    """
    require_role(by, CHECK_IN_ROLES)
    _require_module(by.gym)
    pin_ok = False
    if pin:
        # Checked (and the attempt saved) on its own, so a wrong PIN still counts.
        pin_ok = _check_pin(by.gym, employee, pin)
        if not pin_ok:
            raise InvalidDetails("pin", "wrong")
    visit = (
        CorporateVisit.objects.for_gym(by.gym)
        .filter(employee=employee, checked_in_on=timezone.localdate())
        .first()
    )
    return _record_visit(
        gym=by.gym,
        branch=visit.branch if visit is not None else desk_branch(by, branch),
        employee=employee,
        service_ids=service_ids,
        person=by.person,
        phone_code_ok=phone_code_ok,
        pin_ok=pin_ok,
        method=None,
    )


def self_check_in_employee(
    *,
    gym: Gym,
    branch: Branch,
    employee: Employee,
    service_ids: list[int],
    phone_code_ok: bool = False,
    pin: str = "",
) -> DeskResult:
    """
    A company employee checks themselves in at the entrance tablet of `branch`.
    The caller has already checked the request comes from a connected tablet.
    """
    _require_module(gym)
    if branch.gym_id != gym.id:
        raise PermissionDenied("That branch belongs to a different gym.")
    pin_ok = False
    if pin:
        pin_ok = _check_pin(gym, employee, pin)
        if not pin_ok:
            raise InvalidDetails("pin", "wrong")
    visit = (
        CorporateVisit.objects.for_gym(gym)
        .filter(employee=employee, checked_in_on=timezone.localdate())
        .first()
    )
    return _record_visit(
        gym=gym,
        branch=visit.branch if visit is not None else branch,
        employee=employee,
        service_ids=service_ids,
        person=None,
        phone_code_ok=phone_code_ok,
        pin_ok=pin_ok,
        method=VisitMethod.TABLET,
    )


def check_employee(gym: Gym, employee: Employee, branch: Branch) -> list[dict]:
    """
    Before a check-in: the services this employee's contract covers at this
    branch today, with prices. Raises InvalidDetails when they cannot come in.
    """
    if not employee.is_active:
        raise InvalidDetails("employee", "removed")
    contract = running_contract(gym, employee.company_id, timezone.localdate())
    if contract is None:
        raise InvalidDetails("employee", "no_contract")
    prices = prices_for(contract)
    covered = [
        {"service": service, "price": prices[(service.id, branch.id)]}
        for service in Service.objects.for_gym(gym).filter(is_active=True)
        if (service.id, branch.id) in prices
    ]
    # The usual facilities first (the gym itself on top), then the rest A-Z.
    usual = ["gym", "sauna", "massage", "swimming", "aerobics"]
    covered.sort(
        key=lambda c: (
            usual.index(c["service"].name.lower()) if c["service"].name.lower() in usual else 99,
            c["service"].name.lower(),
        )
    )
    return covered


@transaction.atomic
def _record_visit(
    *,
    gym: Gym,
    branch: Branch,
    employee: Employee,
    service_ids: list[int],
    person: Person | None,
    phone_code_ok: bool,
    pin_ok: bool,
    method: str | None,
) -> DeskResult:
    if not employee.is_active:
        raise InvalidDetails("employee", "removed")
    today = timezone.localdate()
    contract = running_contract(gym, employee.company_id, today)
    if contract is None:
        raise InvalidDetails("employee", "no_contract")
    visit = (
        CorporateVisit.objects.for_gym(gym).filter(employee=employee, checked_in_on=today).first()
    )
    if not service_ids:
        raise InvalidDetails("services", "required")
    prices = prices_for(visit.contract if visit is not None else contract)
    services = {s.id: s for s in Service.objects.for_gym(gym).filter(id__in=service_ids)}
    for service_id in service_ids:
        if service_id not in services or (service_id, branch.id) not in prices:
            raise InvalidDetails("services", "not_covered")
    if visit is None and not (phone_code_ok or pin_ok):
        raise NeedsProof()

    warned = False
    if visit is None:
        visit = CorporateVisit.objects.create(
            gym=gym,
            company_id=employee.company_id,
            contract=contract,
            employee=employee,
            branch=branch,
            checked_in_on=today,
            method=method or (VisitMethod.PIN if pin_ok else VisitMethod.PHONE),
            admitted_by=person,
            # The scan of the phone card (or the PIN) is the signature.
            confirmed_at=timezone.now(),
        )
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT corporate_visited_elsewhere(%s, %s, %s, %s)",
                [employee.pk, gym.id, branch.pk, timezone.now() - TWO_PLACES_WINDOW],
            )
            if cursor.fetchone()[0]:
                Flag.objects.create(
                    gym=gym,
                    visit=visit,
                    company_id=employee.company_id,
                    kind=FlagKind.TWO_PLACES,
                    message="Also checked in at another gym or branch within the last hour.",
                )
                warned = True

    existing = set(
        visit.activities.filter(cancelled_at__isnull=True).values_list("service_id", flat=True)
    )
    added = []
    for service_id in service_ids:
        if service_id in existing:
            continue
        previous = visit.activities.filter(service_id=service_id).first()
        service = services[service_id]
        if previous is not None:  # it was cancelled earlier today; bring it back
            previous.cancelled_at, previous.cancelled_by, previous.cancel_reason = None, None, ""
            previous.price_rwf = prices[(service_id, visit.branch_id)]
            previous.added_at, previous.added_by = timezone.now(), person
            previous.save()
            added.append(previous)
            continue
        added.append(
            VisitActivity.objects.create(
                gym=gym,
                visit=visit,
                company_id=employee.company_id,
                service=service,
                service_name=service.name,
                price_rwf=prices[(service_id, visit.branch_id)],
                added_by=person,
            )
        )
    return DeskResult(visit=visit, added=added, warned_two_places=warned)


def visit_days(employee: Employee, since: date) -> list[date]:
    """The days an employee came in (at any gym) since a day: their streak."""
    return list(
        CorporateVisit.objects.filter(employee=employee, checked_in_on__gte=since).values_list(
            "checked_in_on", flat=True
        )
    )


# --- The company league -----------------------------------------------------------

LEAGUE_VISITS = 4


@dataclass(frozen=True)
class LeagueRow:
    rank: int
    company_id: int
    name: str
    listed: int
    active: int

    @property
    def percent(self) -> int:
        return round(self.active * 100 / self.listed) if self.listed else 0


def league(month: date) -> list[LeagueRow]:
    """
    This month's league of companies taking part: the share of each company's
    listed employees who came at least 4 times (at any gym). Only names and
    percentages leave the database, never people or money.
    """
    start, end = month_bounds(month)
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT company_id, name, listed, active FROM corporate_league(%s, %s, %s)",
            [start, end, LEAGUE_VISITS],
        )
        rows = cursor.fetchall()
    rows = [r for r in rows if r[2] > 0]
    rows.sort(key=lambda r: (-(r[3] / r[2]), r[1]))
    return [
        LeagueRow(rank=i + 1, company_id=r[0], name=r[1], listed=r[2], active=r[3])
        for i, r in enumerate(rows)
    ]


def league_place(company_id: int, month: date) -> tuple[LeagueRow | None, list[LeagueRow]]:
    rows = league(month)
    mine = next((r for r in rows if r.company_id == company_id), None)
    return mine, rows


def department_league(company: Company, month: date) -> list[dict]:
    """Inside one company: the share of each department who came 4+ times."""
    start, end = month_bounds(month)
    employees = Employee.objects.filter(company=company, is_active=True)
    counts = dict(
        CorporateVisit.objects.filter(company=company, checked_in_on__range=(start, end))
        .values("employee_id")
        .annotate(n=Count("id"))
        .values_list("employee_id", "n")
    )
    groups: dict[str, list[int]] = {}
    for employee in employees:
        name = employee.department or "No department"
        groups.setdefault(name, []).append(counts.get(employee.pk, 0))
    result = [
        {
            "name": name,
            "listed": len(visits),
            "active": sum(1 for v in visits if v >= LEAGUE_VISITS),
        }
        for name, visits in groups.items()
    ]
    for row in result:
        row["percent"] = round(row["active"] * 100 / row["listed"]) if row["listed"] else 0
    return sorted(result, key=lambda r: (-r["percent"], r["name"]))


@transaction.atomic
def cancel_activity(*, by: StaffAssignment, activity: VisitActivity, reason: str) -> None:
    """Take back a service recorded by mistake, before it is billed."""
    require_role(by, CHECK_IN_ROLES)
    _same_gym(by, activity)
    reason = _clean(reason)
    if not reason:
        raise InvalidDetails("reason", "required")
    if hasattr(activity, "bill_line"):
        raise InvalidDetails("activity", "billed")
    # Only on the day. A visit that was not corrected the same day is taken as
    # right, and nobody can change it afterwards: that is what stops a quiet
    # change to a month the company has already been shown.
    if activity.visit.checked_in_on != timezone.localdate():
        raise InvalidDetails("activity", "too_late")
    if activity.cancelled_at is None:
        activity.cancelled_at, activity.cancelled_by = timezone.now(), by.person
        activity.cancel_reason = reason[:200]
        activity.save()
        audit.record(
            action="corporate.activity_cancelled",
            summary=f"{activity.service_name} for {activity.visit.employee.full_name} cancelled",
            gym=by.gym,
            actor=by.person,
            target=activity,
            details={"reason": reason},
        )


def companies_with_contracts(gym: Gym):
    """Every company this gym has ever had a contract with, by name."""
    ids = Contract.objects.for_gym(gym).values("company_id")
    return Company.objects.filter(id__in=ids).order_by("name")


def visits_for_gym(gym: Gym, start: date, end: date, company_id=None):
    visits = (
        CorporateVisit.objects.for_gym(gym)
        .filter(checked_in_on__range=(start, end))
        .select_related("employee__person", "company", "branch")
        .prefetch_related("activities", "flags")
    )
    return visits.filter(company_id=company_id) if company_id else visits


def visits_for_company(company: Company, start: date, end: date, gym_id=None):
    visits = (
        CorporateVisit.objects.filter(company=company, checked_in_on__range=(start, end))
        .select_related("employee__person", "gym", "branch")
        .prefetch_related("activities", "flags")
    )
    return visits.filter(gym_id=gym_id) if gym_id else visits


# --- Warnings -----------------------------------------------------------------


@transaction.atomic
def question_visit(*, by: CompanyOfficer, visit: CorporateVisit, message: str) -> Flag:
    """The company questions a visit. It stays off the bill until settled."""
    _require_officer(by)
    _same_company(by, visit)
    message = _clean(message)
    if not message:
        raise InvalidDetails("message", "required")
    flag = Flag.objects.create(
        gym=visit.gym,
        visit=visit,
        company=by.company,
        kind=FlagKind.DISPUTED,
        message=message[:300],
        raised_by=by.person,
    )
    log(
        by.company,
        by.person,
        "visit.questioned",
        f"Visit of {visit.employee.full_name} on {visit.checked_in_on:%d %b} at "
        f"{visit.gym.name} was questioned",
    )
    return flag


@transaction.atomic
def settle_flag(*, by, flag: Flag, note: str = "") -> Flag:
    """
    Settle a warning.
      * The company settles it by accepting the visit: it goes on the bill.
      * The gym settles it by taking the visit off: its services are cancelled.
    """
    if flag.settled_at is not None:
        return flag
    note = _clean(note)[:300]
    if isinstance(by, CompanyOfficer):
        _require_officer(by)
        _same_company(by, flag)
        flag.outcome = FlagOutcome.KEPT
        log(by.company, by.person, "warning.accepted", f"Warning on a visit to {flag.gym} accepted")
    else:
        require_role(by, MANAGER_ROLES)
        _same_gym(by, flag)
        if not note:
            raise InvalidDetails("note", "required")
        for activity in flag.visit.activities.filter(cancelled_at__isnull=True):
            if hasattr(activity, "bill_line"):
                continue
            activity.cancelled_at, activity.cancelled_by = timezone.now(), by.person
            activity.cancel_reason = f"Warning settled: {note}"[:200]
            activity.save()
        flag.outcome = FlagOutcome.REMOVED
        audit.record(
            action="corporate.warning_settled",
            summary=f"Visit of {flag.visit.employee.full_name} taken off the bill",
            gym=by.gym,
            actor=by.person,
            target=flag,
            details={"note": note},
        )
    flag.settled_note, flag.settled_by, flag.settled_at = note, by.person, timezone.now()
    flag.save()
    return flag


def open_flags_for_gym(gym: Gym):
    return (
        Flag.objects.for_gym(gym)
        .filter(settled_at__isnull=True)
        .select_related("visit__employee__person", "company", "visit__branch")
    )


def open_flags_for_company(company: Company):
    return Flag.objects.filter(company=company, settled_at__isnull=True).select_related(
        "visit__employee__person", "gym", "visit__branch"
    )


# --- Monthly bills --------------------------------------------------------------


def month_bounds(day: date) -> tuple[date, date]:
    return day.replace(day=1), day.replace(day=calendar.monthrange(day.year, day.month)[1])


def _next_bill_number(gym: Gym) -> int:
    sequence, _ = CorporateSequence.objects.select_for_update().get_or_create(gym=gym)
    sequence.last_number += 1
    sequence.save(update_fields=["last_number"])
    return sequence.last_number


def billable_activities(contract: Contract, until: date):
    """Services used under a contract up to a day that are not yet billed or held back."""
    open_flag = Flag.objects.filter(visit=OuterRef("visit"), settled_at__isnull=True)
    return (
        VisitActivity.objects.filter(
            gym=contract.gym,
            visit__contract=contract,
            visit__checked_in_on__lte=until,
            cancelled_at__isnull=True,
            bill_line__isnull=True,
        )
        .filter(~Exists(open_flag))
        .select_related("visit__employee__person", "visit__branch")
    )


@transaction.atomic
def issue_bill(*, contract: Contract, month: date, by: StaffAssignment | None = None):
    """
    The bill for one month: every service used up to the month's last day that
    is not billed yet and has no open warning (earlier ones held back included),
    minus credits. Returns None when there is nothing to bill or it exists.
    """
    if by is not None:
        require_role(by, MANAGER_ROLES)
        _same_gym(by, contract)
    start, end = month_bounds(month)
    if end > timezone.localdate():
        raise InvalidDetails("month", "not_over")
    CorporateSequence.objects.select_for_update().get_or_create(gym=contract.gym)
    if CorporateBill.objects.filter(contract=contract, period_start=start).exists():
        return None
    activities = list(billable_activities(contract, end))
    credits = list(
        Credit.objects.filter(contract=contract, bill_line__isnull=True).select_related(
            "original_line"
        )
    )
    if not activities and not credits:
        return None

    total = sum(a.price_rwf for a in activities) - sum(c.original_line.amount_rwf for c in credits)
    issued = timezone.localdate()
    bill = CorporateBill.objects.create(
        gym=contract.gym,
        number=_next_bill_number(contract.gym),
        company=contract.company,
        contract=contract,
        period_start=start,
        period_end=end,
        issued_on=issued,
        due_on=issued + timedelta(days=contract.payment_days),
        total_rwf=total,
        issued_by=by.person if by else None,
    )
    lines = []
    for activity in activities:
        visit = activity.visit
        lines.append(
            BillLine(
                gym=contract.gym,
                bill=bill,
                company=contract.company,
                activity=activity,
                employee_name=visit.employee.full_name,
                employee_number=visit.employee.employee_number,
                department=visit.employee.department,
                phone=visit.employee.person.phone,
                branch_name=visit.branch.name,
                service_name=activity.service_name,
                visit_date=visit.checked_in_on,
                check_in_time=timezone.localtime(visit.checked_in_at).time().replace(microsecond=0),
                confirmed=visit.confirmed_at is not None,
                amount_rwf=activity.price_rwf,
            )
        )
    for credit in credits:
        original = credit.original_line
        lines.append(
            BillLine(
                gym=contract.gym,
                bill=bill,
                company=contract.company,
                credit=credit,
                employee_name=original.employee_name,
                employee_number=original.employee_number,
                department=original.department,
                phone=original.phone,
                branch_name=original.branch_name,
                service_name=f"Credit: {original.service_name}",
                visit_date=original.visit_date,
                check_in_time=original.check_in_time,
                confirmed=original.confirmed,
                amount_rwf=-original.amount_rwf,
            )
        )
    BillLine.objects.bulk_create(lines)
    audit.record(
        action="corporate.bill_issued",
        summary=f"{bill.display_number} for {total:,} RWF issued to {contract.company.name}",
        gym=contract.gym,
        actor=by.person if by else None,
        target=bill,
        details={"period": f"{start:%Y-%m}", "lines": len(lines)},
    )
    return bill


def months_to_bill(contract: Contract, today: date) -> list[date]:
    """First days of the months of a contract whose last day has come."""
    months = []
    month = contract.start_date.replace(day=1)
    last = min(_last_day(contract), today)
    while month <= last:
        if month_bounds(month)[1] <= today:
            months.append(month)
        month = (month + timedelta(days=32)).replace(day=1)
    return months


@dataclass
class BillPreview:
    contract: Contract
    month: date
    activities: list
    credits: list

    @property
    def total_rwf(self) -> int:
        return sum(a.price_rwf for a in self.activities) - sum(
            c.original_line.amount_rwf for c in self.credits
        )


def bill_preview(contract: Contract, month: date) -> BillPreview:
    """
    What the bill for a month would hold, without writing anything (question 35:
    a person checks every company bill before it is issued, then taps Issue).
    """
    _start, end = month_bounds(month)
    credits = list(
        Credit.objects.filter(contract=contract, bill_line__isnull=True).select_related(
            "original_line"
        )
    )
    activities = list(billable_activities(contract, end).order_by("visit__checked_in_at"))
    return BillPreview(contract=contract, month=month, activities=activities, credits=credits)


def bills_ready(gym: Gym, today: date | None = None) -> list[tuple[Contract, date]]:
    """Months that have ended and have something to bill, waiting for a person to check."""
    today = today or timezone.localdate()
    ready = []
    for contract in (
        Contract.objects.for_gym(gym)
        .filter(status=ContractStatus.APPROVED)
        .select_related("company")
    ):
        billed = set(
            CorporateBill.objects.filter(contract=contract).values_list("period_start", flat=True)
        )
        for month in months_to_bill(contract, today):
            if (
                month not in billed
                and billable_activities(contract, month_bounds(month)[1]).exists()
            ):
                ready.append((contract, month))
    return ready


def issue_due_bills(today: date | None = None) -> list[CorporateBill]:
    """
    Issue every bill that is due, with no person checking. Only the sample data
    uses this now: real bills are checked and issued by the gym (question 35).
    """
    today = today or timezone.localdate()
    issued = []
    contracts = Contract.objects.filter(status=ContractStatus.APPROVED).select_related(
        "company", "gym"
    )
    for contract in contracts:
        for month in months_to_bill(contract, today):
            bill = issue_bill(contract=contract, month=month)
            if bill is not None:
                issued.append(bill)
    return issued


@dataclass
class BillState:
    bill: CorporateBill
    paid_rwf: int
    owed_rwf: int
    overdue: bool

    @property
    def status(self) -> str:
        if self.owed_rwf <= 0:
            return "paid"
        if self.overdue:
            return "overdue"
        return "part_paid" if self.paid_rwf else "unpaid"


def bill_state(bill: CorporateBill, today: date | None = None) -> BillState:
    paid = (
        BillPayment.objects.filter(bill=bill, reversal__isnull=True).aggregate(s=Sum("amount_rwf"))[
            "s"
        ]
        or 0
    )
    owed = bill.total_rwf - paid
    today = today or timezone.localdate()
    return BillState(
        bill=bill, paid_rwf=paid, owed_rwf=owed, overdue=owed > 0 and today > bill.due_on
    )


def bills_for_gym(gym: Gym):
    bills = CorporateBill.objects.for_gym(gym).select_related("company")
    return [bill_state(b) for b in bills]


def bills_for_company(company: Company):
    bills = CorporateBill.objects.filter(company=company).select_related("gym")
    return [bill_state(b) for b in bills]


# --- What the officer has to look at -----------------------------------------


@dataclass
class Item:
    """One line on the Verification or Notification page."""

    kind: str
    when: datetime
    title: str
    detail: str
    gym_name: str
    url_name: str = ""
    url_arg: str = ""
    amount_rwf: int = 0
    visit: object = None
    flag_id: str = ""
    waiting_on_gym: bool = False
    is_new: bool = False


def to_verify(company: Company) -> list[Item]:
    """
    Visits the officer should look at before they are billed.

    Two kinds: ones the gym's own checks flagged (the same person at two
    places within an hour, which usually means a lent card), and ones this
    company has already questioned, which are waiting for the gym. Both stay
    off the bill until they are settled.
    """
    items = []
    for flag in open_flags_for_company(company).order_by("-raised_at"):
        visit = flag.visit
        # DISPUTED is this company's own question, so the gym owes the answer.
        # TWO_PLACES and QUESTION are the gym's side asking, so they are the
        # officer's turn.
        questioned = flag.kind == FlagKind.DISPUTED
        items.append(
            Item(
                kind="questioned" if questioned else "flagged",
                when=flag.raised_at,
                title=visit.employee.full_name,
                detail=flag.message or flag.get_kind_display(),
                gym_name=f"{flag.gym.name}, {visit.branch.name}",
                amount_rwf=sum(
                    a.price_rwf for a in visit.activities.all() if a.cancelled_at is None
                ),
                visit=visit,
                flag_id=str(flag.public_id),
                waiting_on_gym=questioned,
            )
        )
    return items


def notifications(company: Company, limit: int = 40) -> list[Item]:
    """
    What has happened to this company, newest first.

    Worked out from the records themselves rather than kept in a table of
    its own. A gym's session cannot write a row the company owns (the
    policies see to that), so a notification table would have to be written
    from somewhere, and anything written twice can disagree with the thing
    it describes. Reading it back from the bills, contracts, reports and
    flags cannot drift.
    """
    items: list[Item] = []

    for contract in (
        Contract.objects.filter(company=company).select_related("gym").order_by("-id")[:limit]
    ):
        if contract.status == ContractStatus.PROPOSED:
            items.append(
                Item(
                    kind="contract_proposed",
                    when=contract.created_at,
                    title=f"{contract.gym.name} has offered you a contract",
                    detail="Prices and dates are waiting for your answer.",
                    gym_name=contract.gym.name,
                    url_name="corporate:portal_contract_detail",
                    url_arg=str(contract.public_id),
                )
            )
        elif contract.ended_on:
            items.append(
                Item(
                    kind="contract_ended",
                    when=contract.decided_at or contract.created_at,
                    title=f"Your contract with {contract.gym.name} ended",
                    detail="Your staff pay walk-in prices there now.",
                    gym_name=contract.gym.name,
                    url_name="corporate:portal_contract_detail",
                    url_arg=str(contract.public_id),
                )
            )

    for bill in CorporateBill.objects.filter(company=company).select_related("gym")[:limit]:
        items.append(
            Item(
                kind="bill_issued",
                when=bill.created_at,
                title=f"{bill.gym.name} issued {bill.display_number}",
                detail=f"{bill.period_start:%B %Y} · due {bill.due_on:%-d %b %Y}",
                gym_name=bill.gym.name,
                amount_rwf=bill.total_rwf,
                url_name="corporate:portal_bill_detail",
                url_arg=str(bill.public_id),
            )
        )

    for report in (
        PaymentReport.objects.filter(company=company)
        .exclude(outcome="")
        .select_related("bill", "bill__gym")[:limit]
    ):
        found = report.outcome == ReportOutcome.CONFIRMED
        items.append(
            Item(
                kind="payment_found" if found else "payment_not_found",
                when=report.decided_at,
                title=(
                    f"{report.bill.gym.name} found your payment"
                    if found
                    else f"{report.bill.gym.name} could not find your payment"
                ),
                detail=(
                    f"{report.bill.display_number} · transfer {report.reference}"
                    if found
                    else f"{report.bill.display_number} · {report.decided_note}"
                ),
                gym_name=report.bill.gym.name,
                amount_rwf=report.amount_rwf,
                url_name="corporate:portal_bill_detail",
                url_arg=str(report.bill.public_id),
            )
        )

    for flag in (
        Flag.objects.filter(company=company)
        .exclude(kind=FlagKind.DISPUTED)  # the company's own question is not news to it
        .select_related("gym", "visit__employee__person")
        .order_by("-raised_at")[:limit]
    ):
        items.append(
            Item(
                kind="visit_flagged",
                when=flag.raised_at,
                title=f"A visit by {flag.visit.employee.full_name} was flagged",
                detail=flag.message or flag.get_kind_display(),
                gym_name=flag.gym.name,
                url_name="corporate:portal_visits",
            )
        )

    items = [item for item in items if item.when is not None]
    items.sort(key=lambda item: item.when, reverse=True)
    return items[:limit]


def unseen_count(officer: CompanyOfficer) -> int:
    """How much has happened since this officer last opened the page."""
    since = officer.notifications_seen_at
    items = notifications(officer.company, limit=50)
    if since is None:
        return len(items)
    return sum(1 for item in items if item.when > since)


def mark_notifications_seen(officer: CompanyOfficer) -> None:
    officer.notifications_seen_at = timezone.now()
    officer.save(update_fields=["notifications_seen_at"])


def lines_by_service(bill: CorporateBill) -> list[dict]:
    """
    The bill's lines grouped by service, like the paper lists. Every kind of
    massage (and its credits) is one "Massage" group, each line still saying
    which kind it was. Only the showing is grouped: the lines are as written.
    """
    massages = massage_names(bill.gym)
    groups: dict[str, list[BillLine]] = {}
    for line in bill.lines.all():
        plain = line.service_name.removeprefix("Credit: ").lower()
        groups.setdefault(MASSAGE if plain in massages else line.service_name, []).append(line)
    return [
        {
            "name": name,
            "lines": lines,
            "total": sum(x.amount_rwf for x in lines),
            "show_kind": name == MASSAGE,
        }
        for name, lines in groups.items()
    ]


@transaction.atomic
def record_bill_payment(
    *,
    by: StaffAssignment,
    bill: CorporateBill,
    amount_rwf: int,
    reference: str,
    received_on: date,
    idempotency_key,
) -> BillPayment:
    """Record a bank transfer received from the company for a bill."""
    require_role(by, MANAGER_ROLES)
    _same_gym(by, bill)
    CorporateSequence.objects.select_for_update().get_or_create(gym=by.gym)
    earlier = BillPayment.objects.for_gym(by.gym).filter(idempotency_key=idempotency_key).first()
    if earlier is not None:
        return earlier
    reference = _clean(reference)
    if not reference:
        raise InvalidDetails("reference", "required")
    owed = bill_state(bill).owed_rwf
    if not isinstance(amount_rwf, int) or isinstance(amount_rwf, bool) or amount_rwf <= 0:
        raise InvalidDetails("amount_rwf", "out_of_range")
    if amount_rwf > owed:
        raise InvalidDetails("amount_rwf", "more_than_owed")
    if received_on > timezone.localdate():
        raise InvalidDetails("received_on", "future")
    payment = BillPayment.objects.create(
        gym=by.gym,
        bill=bill,
        company=bill.company,
        amount_rwf=amount_rwf,
        reference=reference[:60],
        received_on=received_on,
        recorded_by=by.person,
        idempotency_key=idempotency_key,
    )
    audit.record(
        action="corporate.payment_recorded",
        summary=f"{amount_rwf:,} RWF received from {bill.company.name} for {bill.display_number}",
        gym=by.gym,
        actor=by.person,
        target=payment,
        details={"reference": reference},
    )
    return payment


# --- The company says it has paid; the gym confirms -------------------------


@transaction.atomic
def report_bill_payment(
    *,
    by: CompanyOfficer,
    bill: CorporateBill,
    amount_rwf: int,
    reference: str,
    paid_on: date,
    note: str = "",
) -> PaymentReport:
    """
    The company tells the gym it has paid a bill.

    Nothing about the bill changes. The gym still has to find the money and
    confirm it; until then the bill owes exactly what it owed before.
    """
    _require_officer(by)
    _same_company(by, bill)
    if PaymentReport.objects.filter(bill=bill, outcome="").exists():
        raise InvalidDetails("bill", "already_reported")
    reference = _clean(reference)
    if not reference:
        raise InvalidDetails("reference", "required")
    if not isinstance(amount_rwf, int) or isinstance(amount_rwf, bool) or amount_rwf <= 0:
        raise InvalidDetails("amount_rwf", "out_of_range")
    if amount_rwf > bill_state(bill).owed_rwf:
        raise InvalidDetails("amount_rwf", "more_than_owed")
    if paid_on > timezone.localdate():
        raise InvalidDetails("paid_on", "future")
    report = PaymentReport.objects.create(
        gym=bill.gym,
        bill=bill,
        company=by.company,
        amount_rwf=amount_rwf,
        reference=reference[:60],
        paid_on=paid_on,
        note=_clean(note)[:300],
        reported_by=by.person,
    )
    log(
        by.company,
        by.person,
        "bill.payment_reported",
        f"{amount_rwf:,} RWF reported as paid for {bill.display_number} at {bill.gym.name}",
        reference=reference,
    )
    # No audit entry here. The gym's audit trail is written in the gym's own
    # session, and this runs in the company's: the audit table's policy
    # rightly refuses a row with no gym behind it. The company's log above,
    # and the report itself, are the record until the gym answers it.
    return report


@transaction.atomic
def confirm_payment_report(
    *, by: StaffAssignment, report: PaymentReport, idempotency_key
) -> BillPayment:
    """
    The gym found the money. This is the moment it becomes a payment.

    The amount recorded is the one the company reported: a gym that received
    something different rejects the report and records what actually arrived.
    """
    require_role(by, MANAGER_ROLES)
    _same_gym(by, report)
    if not report.is_open:
        raise InvalidDetails("report", "already_decided")
    payment = record_bill_payment(
        by=by,
        bill=report.bill,
        amount_rwf=report.amount_rwf,
        reference=report.reference,
        received_on=report.paid_on,
        idempotency_key=idempotency_key,
    )
    report.outcome = ReportOutcome.CONFIRMED
    report.decided_by = by.person
    report.decided_at = timezone.now()
    report.payment = payment
    report.save(update_fields=["outcome", "decided_by", "decided_at", "payment"])
    # Nothing is written to the company's log from here: this runs in the
    # gym's session, and that log belongs to the company. The company reads
    # the answer off the report itself, which both sides can see.
    return payment


@transaction.atomic
def reject_payment_report(*, by: StaffAssignment, report: PaymentReport, reason: str):
    """
    The gym could not find the money. The company is told why.

    The report stays, with the reason on it, so neither side can later claim
    the other said nothing.
    """
    require_role(by, MANAGER_ROLES)
    _same_gym(by, report)
    if not report.is_open:
        raise InvalidDetails("report", "already_decided")
    reason = _clean(reason)
    if not reason:
        raise InvalidDetails("reason", "required")
    report.outcome = ReportOutcome.REJECTED
    report.decided_note = reason[:300]
    report.decided_by = by.person
    report.decided_at = timezone.now()
    report.save(update_fields=["outcome", "decided_note", "decided_by", "decided_at"])
    audit.record(
        action="corporate.payment_report_rejected",
        summary=f"Payment reported by {report.company.name} was not found: {reason}",
        gym=by.gym,
        actor=by.person,
        target=report,
    )
    return report


def open_report_for(bill: CorporateBill) -> PaymentReport | None:
    """The report waiting for an answer on this bill, if there is one."""
    return PaymentReport.objects.filter(bill=bill, outcome="").select_related("bill").first()


def open_reports_for_gym(gym: Gym):
    """Payments companies say they have made, which this gym has not answered."""
    return (
        PaymentReport.objects.for_gym(gym)
        .filter(outcome="")
        .select_related("bill", "company")
        .order_by("reported_at")
    )


def reports_for_bill(bill: CorporateBill):
    return PaymentReport.objects.filter(bill=bill).select_related("decided_by", "reported_by")


@transaction.atomic
def reverse_bill_payment(*, by: StaffAssignment, payment: BillPayment, reason: str):
    """Cancel a payment recorded by mistake. It stays visible, marked as reversed."""
    require_role(by, OWNER_ONLY)
    _same_gym(by, payment)
    reason = _clean(reason)
    if not reason:
        raise InvalidDetails("reason", "required")
    if payment.is_reversed:
        raise InvalidDetails("payment", "already_reversed")
    reversal = PaymentReversal.objects.create(
        gym=by.gym,
        payment=payment,
        company=payment.company,
        reason=reason[:300],
        reversed_by=by.person,
    )
    audit.record(
        action="corporate.payment_reversed",
        summary=f"Payment of {payment.amount_rwf:,} RWF from {payment.company.name} reversed",
        gym=by.gym,
        actor=by.person,
        target=payment,
        details={"reason": reason},
    )
    return reversal


@transaction.atomic
def credit_line(*, by: StaffAssignment, line: BillLine, reason: str) -> Credit:
    """Take back a billed service: it appears as a minus line on the next bill."""
    require_role(by, MANAGER_ROLES)
    _same_gym(by, line)
    reason = _clean(reason)
    if not reason:
        raise InvalidDetails("reason", "required")
    if line.activity_id is None or hasattr(line, "credited_by"):
        raise InvalidDetails("line", "cannot_credit")
    credit = Credit.objects.create(
        gym=by.gym,
        company=line.company,
        contract=line.bill.contract,
        original_line=line,
        reason=reason[:300],
        created_by=by.person,
    )
    audit.record(
        action="corporate.credit_given",
        summary=f"{line.service_name} for {line.employee_name} on {line.visit_date:%d %b} credited",
        gym=by.gym,
        actor=by.person,
        target=credit,
        details={"amount_rwf": line.amount_rwf, "reason": reason},
    )
    return credit


def month_so_far(company: Company, today: date | None = None) -> list[dict]:
    """For the company: this month's visits and amount so far, per gym."""
    today = today or timezone.localdate()
    start, _ = month_bounds(today)
    rows = (
        VisitActivity.objects.filter(
            company=company, visit__checked_in_on__range=(start, today), cancelled_at__isnull=True
        )
        .values("gym__name")
        .annotate(total=Sum("price_rwf"))
        .order_by("gym__name")
    )
    return list(rows)


def checked_in_at_local(visit: CorporateVisit) -> datetime:
    return timezone.localtime(visit.checked_in_at)


# --- The company's month at a glance ---------------------------------------------------


@dataclass
class GymMonthRow:
    gym_id: int
    gym_name: str
    cells: dict  # service name -> {"count", "amount"}
    total_rwf: int
    owed_rwf: int
    owed_note: str


def company_month(company: Company, month: date) -> dict:
    """
    For the logistics officer: this month's services at each gym, as
    "visits x price", and what is still owed to each gym on issued bills.
    """
    start, end = month_bounds(month)
    rows = (
        VisitActivity.objects.filter(
            company=company,
            cancelled_at__isnull=True,
            visit__checked_in_on__range=(start, end),
        )
        .values("gym_id", "gym__name", "service_name")
        .annotate(count=Count("id"), amount=Sum("price_rwf"))
    )
    services: list[str] = []
    by_gym: dict[int, GymMonthRow] = {}
    for row in rows:
        if row["service_name"] not in services:
            services.append(row["service_name"])
        entry = by_gym.setdefault(
            row["gym_id"], GymMonthRow(row["gym_id"], row["gym__name"], {}, 0, 0, "")
        )
        entry.cells[row["service_name"]] = {"count": row["count"], "amount": row["amount"]}
        entry.total_rwf += row["amount"]
    # Gyms with an approved contract appear even before anyone visits.
    for contract in Contract.objects.filter(
        company=company, status=ContractStatus.APPROVED
    ).select_related("gym"):
        by_gym.setdefault(
            contract.gym_id, GymMonthRow(contract.gym_id, contract.gym.name, {}, 0, 0, "")
        )
    for state in bills_for_company(company):
        if state.owed_rwf <= 0:
            continue
        entry = by_gym.setdefault(
            state.bill.gym_id, GymMonthRow(state.bill.gym_id, state.bill.gym.name, {}, 0, 0, "")
        )
        entry.owed_rwf += state.owed_rwf
        word = "overdue since" if state.overdue else "due"
        note = f"{state.bill.period_start:%b} bill · {word} {state.bill.due_on:%d %b}"
        entry.owed_note = note if not entry.owed_note else entry.owed_note + "; " + note
    preferred = ["Gym", "Sauna", "Massage", "Swimming", "Aerobics"]
    services.sort(key=lambda n: (preferred.index(n) if n in preferred else 99, n))
    gyms = sorted(by_gym.values(), key=lambda r: (-r.total_rwf, r.gym_name))
    totals = {
        name: {
            "count": sum(g.cells.get(name, {}).get("count", 0) for g in gyms),
            "amount": sum(g.cells.get(name, {}).get("amount", 0) for g in gyms),
        }
        for name in services
    }
    visits = CorporateVisit.objects.filter(company=company, checked_in_on__range=(start, end))
    listed = Employee.objects.filter(company=company, is_active=True).count()
    per_employee = (
        visits.values("employee_id").annotate(n=Count("id")).filter(n__gte=LEAGUE_VISITS).count()
    )
    return {
        "start": start,
        "end": min(end, timezone.localdate()),
        "services": services,
        "gyms": gyms,
        "totals": totals,
        "total_rwf": sum(g.total_rwf for g in gyms),
        "owed_rwf": sum(g.owed_rwf for g in gyms),
        "visits": visits.count(),
        "activities": sum(t["count"] for t in totals.values()),
        "listed": listed,
        "active": per_employee,
    }


def gym_company_month(gym: Gym, month: date) -> list[dict]:
    """
    For the gym owner: each company this month, its visits and the amount so
    far (what the bill will be), and the state of its last bill.
    """
    start, end = month_bounds(month)
    amounts = {
        r["company_id"]: r
        for r in VisitActivity.objects.for_gym(gym)
        .filter(cancelled_at__isnull=True, visit__checked_in_on__range=(start, end))
        .values("company_id")
        .annotate(amount=Sum("price_rwf"))
    }
    visits = dict(
        CorporateVisit.objects.for_gym(gym)
        .filter(checked_in_on__range=(start, end))
        .values("company_id")
        .annotate(n=Count("id"))
        .values_list("company_id", "n")
    )
    rows = []
    for contract in (
        Contract.objects.for_gym(gym)
        .filter(status=ContractStatus.APPROVED)
        .select_related("company")
        .order_by("company__name")
    ):
        last = (
            CorporateBill.objects.for_gym(gym)
            .filter(contract=contract)
            .order_by("-period_start")
            .first()
        )
        state = bill_state(last) if last else None
        rows.append(
            {
                "company": contract.company,
                "visits": visits.get(contract.company_id, 0),
                "amount_rwf": (amounts.get(contract.company_id) or {}).get("amount") or 0,
                "last_bill": state,
            }
        )
    return sorted(rows, key=lambda r: -r["amount_rwf"])


# --- The monthly report a gym sends a company ---------------------------------

# How many whole months a report may cover. A company pays for whole months, so
# a report is always whole months too: half a month would never match a bill.
REPORT_MONTHS = (1, 2, 3, 4, 5, 6, 12)


def report_window(last_month: date, months: int) -> tuple[date, date]:
    """
    The first and last day covered by a report of `months` whole months ending
    with the month `last_month` falls in.
    """
    if months not in REPORT_MONTHS:
        raise InvalidDetails("months", "out_of_range")
    end = last_month.replace(day=calendar.monthrange(last_month.year, last_month.month)[1])
    year, month = last_month.year, last_month.month - (months - 1)
    while month < 1:
        year, month = year - 1, month + 12
    return date(year, month, 1), end


@dataclass(frozen=True)
class ReportLine:
    """One activity on one visit: a line of what the company is being billed for."""

    when: datetime
    company_name: str
    employee_number: str
    employee_name: str
    department: str
    branch_name: str
    service_name: str
    price_rwf: int
    how: str
    cancelled: bool
    cancel_note: str
    is_massage: bool = False  # any kind of massage: grouped as one "Massage" line

    @property
    def amount_rwf(self) -> int:
        """Nothing is charged for a service that was taken off the same day."""
        return 0 if self.cancelled else self.price_rwf


def report_lines(
    gym: Gym, *, start: date, end: date, company=None, service=None
) -> list[ReportLine]:
    """
    Every service used by company staff between two days, in detail.

    This is what the gym sends the company: not a total, but who came, from
    which department, when, and what they used. A service taken off the same
    day stays on the list, crossed out, so the company can see the correction.
    """
    activities = (
        VisitActivity.objects.for_gym(gym)
        .filter(visit__checked_in_on__range=(start, end))
        .select_related("visit__employee__person", "visit__branch", "company", "service")
        .order_by("-visit__checked_in_at", "service_name")
    )
    if company is not None:
        activities = activities.filter(company=company)
    if service is not None:
        activities = activities.filter(service=service)
    massages = massage_names(gym)

    return [
        ReportLine(
            when=activity.visit.checked_in_at,
            company_name=activity.company.name,
            employee_number=activity.visit.employee.employee_number,
            employee_name=activity.visit.employee.person.full_name,
            department=activity.visit.employee.department,
            branch_name=activity.visit.branch.name,
            service_name=activity.service_name,
            price_rwf=activity.price_rwf,
            how=VisitMethod(activity.visit.method).label,
            cancelled=activity.cancelled_at is not None,
            cancel_note=activity.cancel_reason,
            is_massage=activity.service_name.lower() in massages,
        )
        for activity in activities
    ]


MASSAGE = "Massage"


def massage_names(gym: Gym) -> set[str]:
    """
    The names (lower case) of everything that is a massage at this gym: every
    massage type, and a plain facility called "Massage". Companies think of
    all of them as one thing, so reports and bills show them as one line.
    """
    names = {
        name.lower()
        for name in Service.objects.for_gym(gym)
        .filter(massage_type__isnull=False)
        .values_list("name", flat=True)
    }
    names.add(MASSAGE.lower())
    return names


class ServiceTotal(tuple):
    """
    (service, times used, amount), as before, plus `details`: for the grouped
    "Massage" line, the same three figures for each kind of massage.
    """

    def __new__(cls, name: str, times: int, amount: int, details=()):
        row = super().__new__(cls, (name, times, amount))
        row.details = list(details)
        return row


def report_totals(lines: list[ReportLine]) -> list[ServiceTotal]:
    """
    Per service: how many times it was used and what that comes to. Every kind
    of massage is added up into one "Massage" line, with the kinds as details.
    """
    counted: dict[str, list[int]] = {}
    massages: dict[str, list[int]] = {}
    for line in lines:
        if line.cancelled:
            continue
        into = massages if line.is_massage else counted
        row = into.setdefault(line.service_name, [0, 0])
        row[0] += 1
        row[1] += line.amount_rwf
    totals = [ServiceTotal(name, t, a) for name, (t, a) in counted.items()]
    if massages:
        details = [ServiceTotal(name, t, a) for name, (t, a) in sorted(massages.items())]
        totals.append(
            ServiceTotal(MASSAGE, sum(r[1] for r in details), sum(r[2] for r in details), details)
        )
    return sorted(totals, key=lambda row: row[0])


@dataclass
class Participation:
    """How a company's staff took part at this gym between two days."""

    on_list: int  # staff on the company's list today
    came: int  # different people who came at least once
    visits: int  # visits (days in) by all of them
    amount_rwf: int  # what those visits come to under the contract
    by_service: list  # (service, times used, amount)
    people: list  # one dict per person who came, most visits first
    check_ins: list  # every visit, newest first: when, who, what they used

    @property
    def share(self) -> int:
        """Of the staff on the list, the percentage who came at least once."""
        return round(self.came * 100 / self.on_list) if self.on_list else 0

    @property
    def never_came(self) -> int:
        return max(self.on_list - self.came, 0)


def company_participation(gym: Gym, company, start: date, end: date) -> Participation:
    """
    The company's own picture for the gym's report: how many of its staff
    used the gym, how often, on what, and what it comes to. Corrections made
    the same day are left out, as on the bill.
    """
    lines = report_lines(gym, start=start, end=end, company=company)
    visits = visits_for_gym(gym, start, end, company.id)
    people: dict[str, dict] = {}
    check_ins = []
    for visit in visits.order_by("-checked_in_at"):
        employee = visit.employee
        check_ins.append(
            {
                "at": visit.checked_in_at,
                "name": employee.person.full_name,
                "number": employee.employee_number,
                "branch": visit.branch.name,
                "used": ", ".join(
                    a.service_name for a in visit.activities.all() if a.cancelled_at is None
                ),
            }
        )
        row = people.setdefault(
            employee.public_id,
            {
                "name": employee.person.full_name,
                "number": employee.employee_number,
                "department": employee.department,
                "visits": 0,
                "amount_rwf": 0,
                "last": visit.checked_in_on,
            },
        )
        row["visits"] += 1
        row["last"] = max(row["last"], visit.checked_in_on)
    by_person = {(row["number"], row["name"]): row for row in people.values()}
    for line in lines:
        row = by_person.get((line.employee_number, line.employee_name))
        if row is not None and not line.cancelled:
            row["amount_rwf"] += line.amount_rwf
    by_service = report_totals(lines)
    return Participation(
        on_list=Employee.objects.filter(company=company, is_active=True).count(),
        came=len(people),
        visits=sum(row["visits"] for row in people.values()),
        amount_rwf=sum(amount for _, _, amount in by_service),
        by_service=by_service,
        people=sorted(people.values(), key=lambda row: (-row["visits"], row["name"])),
        check_ins=check_ins,
    )


def contract_end_dates(gym: Gym, company_ids) -> dict[int, date]:
    """
    For each company, the last day its running contract with this gym covers.
    Used to say "EDCL staff, to 31 Dec 2026" next to an employee's name.
    """
    running = (
        Contract.objects.for_gym(gym)
        .filter(
            company_id__in=set(company_ids),
            status=ContractStatus.APPROVED,
            ended_on__isnull=True,
        )
        .values_list("company_id", "end_date")
        .order_by("end_date")
    )
    return {company_id: end_date for company_id, end_date in running}


def agreed_price(gym: Gym, company, service, branch: Branch, on: date | None = None):
    """
    What a company agreed to pay for one service at one branch, or None when
    its contract does not cover it. An employee pays for what is not covered.
    """
    day = on or timezone.localdate()
    contract = running_contract(gym, company.pk, day)
    if contract is None:
        return None
    price = ContractPrice.objects.filter(contract=contract, service=service, branch=branch).first()
    return price.price_rwf if price else None


def search_employees(gym: Gym, query: str = "", company=None):
    """
    Company staff this gym may see: people at a company it has a contract with.
    Matches on name, staff number or phone number.
    """
    companies = companies_with_contracts(gym)
    if company is not None:
        companies = companies.filter(pk=company.pk)
    people = Employee.objects.filter(company__in=companies, is_active=True).select_related(
        "person", "company"
    )
    text = (query or "").strip()
    if not text:
        return people
    digits = "".join(ch for ch in text if ch.isdigit())
    matches = Q(person__full_name__icontains=text) | Q(employee_number__icontains=text)
    if digits:
        matches |= Q(person__phone__contains=digits)
    return people.filter(matches)


# --- Today, by company --------------------------------------------------------


@dataclass(frozen=True)
class CompanyToday:
    """
    One company's day at the gym, counted.

    A gym that has five companies does not want fifty names on its home page.
    It wants to know that WASAC sent four people and what they came for, which
    is what it will talk to WASAC about.
    """

    company: Company
    people: int
    services: list[tuple[str, int]]

    @property
    def name(self) -> str:
        return self.company.name


def today_by_company(gym: Gym, day: date | None = None) -> list[CompanyToday]:
    """
    Today's company visits, one line per company, busiest first.

    Cancelled activities are left out: somebody who changed their mind at the
    desk did not use the sauna, and the company is not billed for it.
    """
    day = day or timezone.localdate()
    visits = visits_for_gym(gym, day, day)
    by_company: dict[int, list] = {}
    for visit in visits:
        by_company.setdefault(visit.company_id, []).append(visit)
    rows = []
    for group in by_company.values():
        counted: dict[str, int] = {}
        for visit in group:
            for activity in visit.activities.all():
                if activity.cancelled_at is None:
                    counted[activity.service_name] = counted.get(activity.service_name, 0) + 1
        rows.append(
            CompanyToday(
                company=group[0].company,
                people=len(group),
                services=sorted(counted.items(), key=lambda pair: (-pair[1], pair[0])),
            )
        )
    return sorted(rows, key=lambda row: (-row.people, row.name))


# --- Reading an uploaded list (company officers and gyms) -----------------------------

MAX_IMPORT_BYTES = 2 * 1024 * 1024


def read_upload(upload) -> list[list]:
    name = (upload.name or "").lower()
    data = upload.read(MAX_IMPORT_BYTES + 1)
    if len(data) > MAX_IMPORT_BYTES:
        raise InvalidDetails("file", "too_big")
    if name.endswith(".csv"):
        text = data.decode("utf-8-sig", errors="replace")
        return [row for row in csv.reader(io.StringIO(text))]
    if name.endswith(".xlsx"):
        try:
            sheet = load_workbook(io.BytesIO(data), read_only=True, data_only=True).active
        except Exception as error:  # a damaged or wrong file
            raise InvalidDetails("file", "unreadable") from error
        return [list(row) for row in sheet.iter_rows(values_only=True)][:5001]
    raise InvalidDetails("file", "type")
