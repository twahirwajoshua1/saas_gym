"""
Screens for the company's logistics officer: employees, contracts, visits,
warnings and bills, at every gym the company has a contract with.
"""

import csv
import io
from datetime import timedelta
from urllib.parse import quote

import segno
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.dateparse import parse_date, parse_datetime
from django.utils.translation import gettext as _
from django.views.decorators.http import require_http_methods, require_POST

from apps.corporate import services
from apps.corporate.models import (
    BillPayment,
    CompanyTalk,
    Contract,
    ContractStatus,
    CorporateBill,
    CorporateVisit,
    Employee,
    Flag,
)
from apps.corporate.services import EmployeeDetails
from apps.corporate.tenancy import company_required
from apps.corporate.views import _price_grid_for_company, error_text
from apps.members.services import InvalidDetails

EMPLOYEE_ERRORS = {
    ("note", "required"): _("Write what does not match, so the gym can correct it."),
    ("starts_at", "required"): _("Choose the day and time of the talk."),
    ("starts_at", "in_the_past"): _("The talk must be in the future."),
    ("title", "required"): _("Give the talk a title."),
    ("place", "required"): _("Say where it takes place."),
    ("speaker", "required"): _("Say who is speaking."),
    ("full_name", "required"): _("Enter the employee's name."),
    ("phone", "invalid"): _("Enter a valid phone number."),
    ("phone", "already_listed"): _("Someone with this phone number is already on the list."),
    ("employee_number", "required"): _("Enter the employee number."),
    ("employee_number", "duplicate"): _("Another employee already has this number."),
    ("pin", "invalid"): _("The PIN must be exactly 4 digits."),
    ("message", "required"): _("Say what is wrong with this visit."),
    ("reference", "required"): _("Enter the transfer reference from your bank."),
    ("amount_rwf", "out_of_range"): _("Enter the amount you paid, in figures."),
    ("amount_rwf", "more_than_owed"): _("That is more than this bill still owes."),
    ("paid_on", "future"): _("Choose the day you paid. It cannot be in the future."),
    ("bill", "already_reported"): _(
        "You have already told the gym about a payment on this bill. Wait for them to answer it."
    ),
    ("status", "not_proposed"): _("This contract has already been decided."),
    ("file", "headings"): _(
        "The file needs columns named Name, Phone and Employee number (Department is optional)."
    ),
}
IMPORT_SESSION = "employee_import_rows"
MAX_IMPORT_BYTES = 2 * 1024 * 1024


def _error(problem: InvalidDetails) -> str:
    return EMPLOYEE_ERRORS.get((problem.field, problem.reason)) or error_text(problem)


def qr_svg(text: str) -> str:
    return segno.make(text, error="m").svg_inline(
        scale=4, dark="#10201a", light="#ffffff", omitsize=True
    )


def _month(request):
    """The month chosen with ?month=2026-10 (default: this month), as (start, end)."""
    chosen = parse_date((request.GET.get("month") or "") + "-01")
    return services.month_bounds(chosen or timezone.localdate())


@company_required
def portal_home(request):
    """
    The officer's overview: what this month has cost so far, what last month
    came to, and what is owed right now.

    "This month" counts visits at the contract price for the days gone by.
    No bill exists for it yet and a questioned visit can still come off it,
    so the page says so rather than letting the number look final.
    """
    company = request.company
    today = timezone.localdate()
    last_month = today.replace(day=1) - timedelta(days=1)
    this_month = services.company_month(company, today)
    previous = services.company_month(company, last_month)

    mine, league = services.league_place(company.id, today)
    unpaid = [bill for bill in services.bills_for_company(company) if bill.owed_rwf > 0]
    waiting = [item for item in services.to_verify(company) if not item.waiting_on_gym]
    visits_today = services.visits_for_company(company, today, today)
    return render(
        request,
        "corporate/portal_home.html",
        {
            "month": this_month,
            "spent_rwf": this_month["total_rwf"],
            "last_spent_rwf": previous["total_rwf"],
            "last_month": last_month,
            "owed_rwf": sum(bill.owed_rwf for bill in unpaid),
            "overdue": [bill for bill in unpaid if bill.overdue],
            "unpaid": unpaid,
            "league": league,
            "league_mine": mine,
            "departments": services.department_league(company, today)[:6],
            "to_verify": waiting[:5],
            "to_verify_count": len(waiting),
            "pending": Contract.objects.filter(
                company=company, status=ContractStatus.PROPOSED
            ).select_related("gym"),
            "employee_count": services.employees_for(company).count(),
            "here_today": len({visit.employee_id for visit in visits_today}),
            "spent_today_rwf": sum(
                a.price_rwf
                for visit in visits_today
                for a in visit.activities.all()
                if a.cancelled_at is None
            ),
            "today": today,
        },
    )


# --- Employees ---------------------------------------------------------------------


@company_required
def employee_list(request):
    query = request.GET.get("q", "")
    show_removed = request.GET.get("removed") == "1"
    employees = services.employees_for(request.company, query, active_only=not show_removed)
    if show_removed:
        employees = employees.filter(is_active=False)
    context = {"employees": employees[:300], "query": query, "show_removed": show_removed}
    if request.headers.get("HX-Request"):
        return render(request, "corporate/_employee_rows.html", context)
    return render(request, "corporate/employee_list.html", context)


@company_required
def employee_add(request):
    values = {"full_name": "", "phone": "", "employee_number": "", "department": ""}
    error = ""
    if request.method == "POST":
        values = {key: request.POST.get(key, "") for key in values}
        try:
            employee = services.add_employee(by=request.officer, details=EmployeeDetails(**values))
        except InvalidDetails as problem:
            error = _error(problem)
        else:
            messages.success(request, _("%(name)s was added.") % {"name": employee.full_name})
            return redirect("corporate:employee_detail", public_id=employee.public_id)
    return render(request, "corporate/employee_form.html", {"values": values, "error": error})


def _employee(request, public_id) -> Employee:
    return get_object_or_404(
        Employee.objects.filter(company=request.company).select_related("person"),
        public_id=public_id,
    )


@company_required
def employee_detail(request, public_id):
    employee = _employee(request, public_id)
    error = ""
    if request.method == "POST":
        try:
            services.update_employee(
                by=request.officer,
                employee=employee,
                employee_number=request.POST.get("employee_number", ""),
                department=request.POST.get("department", ""),
            )
        except InvalidDetails as problem:
            error = _error(problem)
        else:
            messages.success(request, _("Changes saved."))
            return redirect("corporate:employee_detail", public_id=employee.public_id)
    url = request.build_absolute_uri(reverse("corporate:card", args=[employee.card_token]))
    text = _("Your %(company)s gym card: %(url)s") % {"company": request.company.name, "url": url}
    today = timezone.localdate()
    return render(
        request,
        "corporate/employee_detail.html",
        {
            "employee": employee,
            "error": error,
            "card_url": url,
            "whatsapp_url": f"https://wa.me/{employee.person.phone.lstrip('+')}?text={quote(text)}",
            "sms_url": f"sms:{employee.person.phone}?body={quote(text)}",
            "visits": CorporateVisit.objects.filter(employee=employee)
            .filter(checked_in_on__gte=today - timedelta(days=90))
            .select_related("gym", "branch")
            .prefetch_related("activities")[:50],
        },
    )


@company_required
@require_POST
def employee_action(request, public_id):
    employee = _employee(request, public_id)
    action = request.POST.get("action")
    try:
        if action == "remove":
            services.remove_employee(by=request.officer, employee=employee)
            messages.success(request, _("%(name)s was removed.") % {"name": employee.full_name})
        elif action == "restore":
            services.add_employee(
                by=request.officer,
                details=EmployeeDetails(
                    full_name=employee.full_name,
                    phone=employee.person.phone,
                    employee_number=employee.employee_number,
                    department=employee.department,
                ),
            )
            messages.success(
                request, _("%(name)s is back on the list.") % {"name": employee.full_name}
            )
        elif action == "pin":
            services.set_pin(by=request.officer, employee=employee, pin=request.POST.get("pin", ""))
            messages.success(request, _("PIN saved. Tell the employee their PIN in person."))
        elif action == "reset_phone":
            services.reset_card(by=request.officer, employee=employee)
            messages.success(request, _("The card can now be opened on a new phone."))
        elif action == "new_link":
            services.reset_card(by=request.officer, employee=employee, new_link=True)
            messages.success(request, _("New card link made. The old link no longer works."))
    except InvalidDetails as problem:
        messages.error(request, _error(problem))
    return redirect("corporate:employee_detail", public_id=employee.public_id)


def _read_upload(upload) -> list[list]:
    name = (upload.name or "").lower()
    data = upload.read(MAX_IMPORT_BYTES + 1)
    if len(data) > MAX_IMPORT_BYTES:
        raise InvalidDetails("file", "too_big")
    if name.endswith(".csv"):
        text = data.decode("utf-8-sig", errors="replace")
        return [row for row in csv.reader(io.StringIO(text))]
    if name.endswith(".xlsx"):
        from openpyxl import load_workbook

        try:
            sheet = load_workbook(io.BytesIO(data), read_only=True, data_only=True).active
        except Exception as error:  # a damaged or wrong file
            raise InvalidDetails("file", "unreadable") from error
        return [list(row) for row in sheet.iter_rows(values_only=True)][:5001]
    raise InvalidDetails("file", "type")


def _rows_from_session(request):
    stored = request.session.get(IMPORT_SESSION) or []
    return [
        services.ImportRow(line=row["line"], details=EmployeeDetails(**row["details"]))
        for row in stored
    ]


@company_required
def employee_import(request):
    error = ""
    if request.method == "POST" and request.FILES.get("file"):
        try:
            rows = services.read_employee_rows(_read_upload(request.FILES["file"]))
        except InvalidDetails as problem:
            error = EMPLOYEE_ERRORS.get(
                (problem.field, problem.reason),
                _("Upload an Excel (.xlsx) or CSV file under 2 MB."),
            )
        else:
            request.session[IMPORT_SESSION] = [
                {"line": r.line, "details": r.details.__dict__} for r in rows
            ]
            return redirect("corporate:employee_import_review")
    return render(request, "corporate/employee_import.html", {"error": error})


@company_required
def employee_import_review(request):
    rows = _rows_from_session(request)
    if not rows:
        return redirect("corporate:employee_import")
    plan = services.plan_import(request.officer, rows)
    if request.method == "POST":
        result = services.apply_import(
            by=request.officer,
            plan=plan,
            remove_missing=request.POST.get("remove_missing") == "yes",
        )
        request.session.pop(IMPORT_SESSION, None)
        messages.success(
            request,
            _("List updated: %(a)s added, %(u)s changed, %(r)s removed.")
            % {"a": result.added, "u": result.updated, "r": result.removed},
        )
        if result.failed:
            messages.warning(
                request,
                _("%(n)s row(s) could not be saved; check them and add them by hand.")
                % {"n": len(result.failed)},
            )
        return redirect("corporate:employee_list")
    return render(request, "corporate/employee_import_review.html", {"plan": plan})


# --- Contracts ------------------------------------------------------------------------


@company_required
def contract_list(request):
    today = timezone.localdate()
    contracts = list(Contract.objects.filter(company=request.company).select_related("gym"))
    for contract in contracts:
        contract.days_left = services.days_left(contract, today)
    return render(
        request,
        "corporate/portal_contracts.html",
        {
            "contracts": contracts,
            "company": request.company,
            "gyms": services.gyms_open_to_companies(),
            "today": today,
            "ending": services.ending_soon(contracts, today),
        },
    )


@company_required
@require_POST
def contract_open(request):
    """Step 1: the company opens a contract with a gym."""
    gym_id = request.POST.get("gym", "")
    try:
        contract = services.open_contract(
            by=request.officer,
            gym_id=int(gym_id) if gym_id.isdigit() else 0,
            start_date=parse_date(request.POST.get("start_date", "")),
            end_date=parse_date(request.POST.get("end_date", "")),
            contract_number=request.POST.get("contract_number", ""),
        )
    except InvalidDetails as problem:
        messages.error(request, _error(problem))
        return redirect("corporate:portal_contracts")
    messages.success(
        request,
        _("Contract opened. %(gym)s now fills in its prices; you then check them here.")
        % {"gym": contract.gym.name},
    )
    return redirect("corporate:portal_contract_detail", public_id=contract.public_id)


def _contract(request, public_id) -> Contract:
    return get_object_or_404(
        Contract.objects.filter(company=request.company).select_related("gym"),
        public_id=public_id,
    )


@company_required
def contract_detail(request, public_id):
    contract = _contract(request, public_id)
    branches, rows = _price_grid_for_company(contract)
    return render(
        request,
        "corporate/portal_contract_detail.html",
        {
            "contract": contract,
            "branches": branches,
            "rows": rows,
            "today": timezone.localdate(),
            "days_left": services.days_left(contract),
            "history": services.history(contract),
        },
    )


@company_required
@require_POST
def contract_decide(request, public_id):
    """Step 3: confirm the prices, send them back with a note, or decline."""
    contract = _contract(request, public_id)
    decision = request.POST.get("decision")
    try:
        if decision == "send_back":
            services.send_back(
                by=request.officer, contract=contract, note=request.POST.get("note", "")
            )
        else:
            services.decide_contract(
                by=request.officer, contract=contract, approve=decision == "approve"
            )
    except InvalidDetails as problem:
        messages.error(request, _error(problem))
    else:
        texts = {
            "approve": _("Contract confirmed. Your employees can now use %(gym)s."),
            "send_back": _("Sent back. %(gym)s corrects its prices and sends them again."),
        }
        messages.success(
            request,
            texts.get(decision, _("Contract declined.")) % {"gym": contract.gym.name},
        )
    return redirect("corporate:portal_contract_detail", public_id=contract.public_id)


@company_required
@require_POST
def contract_ask_end(request, public_id):
    """Ask to end early. The platform team approves or refuses."""
    contract = _contract(request, public_id)
    try:
        services.ask_to_end(
            by=request.officer,
            contract=contract,
            on=parse_date(request.POST.get("ended_on", "")),
            reason=request.POST.get("reason", ""),
        )
    except InvalidDetails as problem:
        messages.error(request, _error(problem))
    else:
        messages.success(request, _("Sent to the platform team. You will get their answer here."))
    return redirect("corporate:portal_contract_detail", public_id=contract.public_id)


# --- Visits and warnings -----------------------------------------------------------


@company_required
def visit_list(request):
    start, end = _month(request)
    gym_id = request.GET.get("gym") or None
    contracts = Contract.objects.filter(company=request.company).select_related("gym")
    gyms = {c.gym_id: c.gym for c in contracts}
    visits = services.visits_for_company(
        request.company, start, end, gym_id=int(gym_id) if gym_id and gym_id.isdigit() else None
    )
    total = sum(a.price_rwf for v in visits for a in v.activities.all() if a.cancelled_at is None)
    months = []
    month = timezone.localdate().replace(day=1)
    for _i in range(12):
        months.append(month)
        month = (month - timedelta(days=1)).replace(day=1)
    return render(
        request,
        "corporate/portal_visits.html",
        {
            "visits": visits,
            "start": start,
            "gyms": gyms.values(),
            "gym_id": gym_id,
            "months": months,
            "total": total,
        },
    )


@company_required
@require_POST
def visit_question(request, public_id):
    visit = get_object_or_404(
        CorporateVisit.objects.filter(company=request.company).select_related(
            "gym", "employee__person"
        ),
        public_id=public_id,
    )
    try:
        services.question_visit(
            by=request.officer, visit=visit, message=request.POST.get("message", "")
        )
    except InvalidDetails as problem:
        messages.error(request, _error(problem))
    else:
        messages.success(
            request,
            _(
                "The visit is questioned. %(gym)s sees the warning; "
                "it stays off the bill until settled."
            )
            % {"gym": visit.gym.name},
        )
    return redirect(request.POST.get("next") or reverse("corporate:portal_visits"))


@company_required
def warning_list(request):
    return render(
        request,
        "corporate/portal_warnings.html",
        {
            "warnings": services.open_flags_for_company(request.company),
            "settled": Flag.objects.filter(
                company=request.company, settled_at__isnull=False
            ).select_related("gym", "visit__employee__person")[:30],
        },
    )


@company_required
@require_POST
def warning_accept(request, public_id):
    flag = get_object_or_404(Flag.objects.filter(company=request.company), public_id=public_id)
    services.settle_flag(by=request.officer, flag=flag, note=request.POST.get("note", ""))
    messages.success(request, _("Accepted. The visit will go on the next bill."))
    return redirect(request.POST.get("next") or "corporate:portal_visits")


# --- League ---------------------------------------------------------------------------


@company_required
def league(request):
    today = timezone.localdate()
    mine, rows = services.league_place(request.company.id, today)
    return render(
        request,
        "corporate/portal_league.html",
        {
            "rows": rows,
            "mine": mine,
            "departments": services.department_league(request.company, today),
            "today": today,
            "minimum": services.LEAGUE_VISITS,
        },
    )


# --- Bills ----------------------------------------------------------------------------


@company_required
def bill_list(request):
    return render(
        request,
        "corporate/portal_bills.html",
        {"bills": services.bills_for_company(request.company)},
    )


@company_required
@require_POST
def bill_verify(request, public_id):
    bill = get_object_or_404(
        CorporateBill.objects.filter(company=request.company), public_id=public_id
    )
    try:
        services.verify_bill(by=request.officer, bill=bill)
    except InvalidDetails as problem:
        messages.error(request, _error(problem))
    else:
        messages.success(request, _("Marked as Verified."))
    return redirect("corporate:portal_bill_detail", public_id=bill.public_id)


@company_required
def bill_detail(request, public_id):
    bill = get_object_or_404(
        CorporateBill.objects.filter(company=request.company).select_related("gym", "contract"),
        public_id=public_id,
    )
    return render(
        request,
        "corporate/bill_detail.html",
        {
            "state": services.bill_state(bill),
            "bill": bill,
            "groups": services.lines_by_service(bill),
            "payments": BillPayment.objects.filter(bill=bill).select_related("reversal"),
            "reports": services.reports_for_bill(bill),
            "open_report": services.open_report_for(bill),
            "side": "company",
            "layout": "layouts/company.html",
        },
    )


@company_required
def bill_report_payment(request, public_id):
    """
    The company tells the gym it has paid: date, amount and the transfer
    reference. The bill still owes the same until the gym confirms it.
    """
    bill = get_object_or_404(
        CorporateBill.objects.filter(company=request.company).select_related("gym"),
        public_id=public_id,
    )
    state = services.bill_state(bill)
    values = {
        "amount_rwf": str(state.owed_rwf),
        "reference": "",
        "paid_on": timezone.localdate().isoformat(),
        "note": "",
    }
    error = ""
    if request.method == "POST":
        values = {field: (request.POST.get(field) or "").strip() for field in values}
        try:
            services.report_bill_payment(
                by=request.officer,
                bill=bill,
                amount_rwf=int(values["amount_rwf"] or 0),
                reference=values["reference"],
                paid_on=parse_date(values["paid_on"]) or timezone.localdate(),
                note=values["note"],
            )
        except ValueError:
            error = _("Enter the amount in figures, with no spaces.")
        except InvalidDetails as problem:
            error = _error(problem)
        else:
            messages.success(
                request,
                _("%(gym)s has been told. The bill stays open until they confirm it.")
                % {"gym": bill.gym.name},
            )
            return redirect("corporate:portal_bill_detail", public_id=bill.public_id)
    return render(
        request,
        "corporate/portal_report_payment.html",
        {"bill": bill, "state": state, "values": values, "error": error},
    )


@company_required
def notifications(request):
    """
    What has happened to this company, newest first.

    Opening the page marks it seen, so the count beside the menu means
    "since you last looked" rather than a number that never goes down.
    """
    items = services.notifications(request.company)
    seen_before = request.officer.notifications_seen_at
    for item in items:
        item.is_new = seen_before is None or item.when > seen_before
    services.mark_notifications_seen(request.officer)
    return render(request, "corporate/portal_notifications.html", {"items": items})


@company_required
def today(request):
    """
    Who is in today, what they used and what it has cost so far.

    The page asks for itself again every thirty seconds, so an officer
    watching it sees arrivals without touching anything.
    """
    day = timezone.localdate()
    visits = services.visits_for_company(request.company, day, day)
    spent = sum(a.price_rwf for v in visits for a in v.activities.all() if a.cancelled_at is None)
    context = {
        "visits": visits,
        "day": day,
        "spent": spent,
        "people": len({visit.employee_id for visit in visits}),
        "now": timezone.localtime(),
    }
    if request.headers.get("HX-Request"):
        return render(request, "corporate/_live_attendance.html", context)
    return render(request, "corporate/portal_today.html", context)


# --- Users: the company's administrator manages its own logins -------------------


@company_required
def users(request):
    """
    Who at the company can sign in: logistics officer, manager, director...
    Everyone sees the list; only the administrator (usually the company's IT
    person) adds, removes or makes someone administrator. Gyms never do.
    """
    return render(
        request,
        "corporate/portal_users.html",
        {
            "people": services.colleagues(request.officer),
            "is_admin": request.officer.is_admin,
            "added": None,
        },
    )


@company_required
@require_POST
def user_add(request):
    try:
        added = services.add_colleague(
            by=request.officer,
            full_name=request.POST.get("full_name", ""),
            phone=request.POST.get("phone", ""),
            email=request.POST.get("email", ""),
            admin=request.POST.get("admin") == "yes",
        )
    except InvalidDetails as problem:
        messages.error(request, _error(problem))
        return redirect("corporate:portal_users")
    except PermissionDenied:
        messages.error(request, _("Only the company's administrator adds people."))
        return redirect("corporate:portal_users")
    return render(
        request,
        "corporate/portal_users.html",
        {
            "people": services.colleagues(request.officer),
            "is_admin": request.officer.is_admin,
            "added": added,
        },
    )


@company_required
@require_POST
def user_action(request, pk):
    officer = get_object_or_404(services.colleagues(request.officer), pk=pk)
    action = request.POST.get("action")
    try:
        if action == "remove":
            services.remove_colleague(by=request.officer, officer=officer)
            messages.success(
                request, _("%(name)s can no longer sign in.") % {"name": officer.person.full_name}
            )
        elif action in ("admin", "not_admin"):
            services.set_colleague_admin(
                by=request.officer, officer=officer, admin=action == "admin"
            )
            messages.success(request, _("Saved."))
    except InvalidDetails as problem:
        messages.error(request, _error(problem))
    except PermissionDenied:
        messages.error(request, _("Only the company's administrator changes logins."))
    return redirect("corporate:portal_users")


# --- Nutrition talks for employees (decision 0052) ------------------------------


@company_required
@require_http_methods(["GET", "POST"])
def talks(request):
    """Plan a nutrition talk the company pays for; employees see it on their card."""
    if request.method == "POST":
        try:
            if request.POST.get("action") == "cancel":
                talk = get_object_or_404(
                    CompanyTalk.objects.filter(company=request.company),
                    public_id=request.POST.get("talk"),
                )
                services.cancel_talk(by=request.officer, talk=talk)
                messages.success(request, _("Talk cancelled. It is gone from employees' cards."))
            else:
                when = parse_datetime(request.POST.get("starts_at", "") or "")
                if when is not None and timezone.is_naive(when):
                    when = timezone.make_aware(when)
                services.add_talk(
                    by=request.officer,
                    title=request.POST.get("title", ""),
                    starts_at=when,
                    place=request.POST.get("place", ""),
                    speaker=request.POST.get("speaker", ""),
                    details=request.POST.get("details", ""),
                )
                messages.success(request, _("Talk added. Your employees see it on their card."))
        except InvalidDetails as problem:
            messages.error(request, _error(problem))
        return redirect("corporate:portal_talks")
    return render(
        request,
        "corporate/portal_talks.html",
        {"talks": services.upcoming_talks(request.company), "company": request.company},
    )
