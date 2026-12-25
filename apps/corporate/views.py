"""
Gym screens for corporate wellness: contracts, the company desk, visits,
warnings and monthly bills. Company screens are in portal.py; the
employee's card is in card.py.
"""

import uuid
from datetime import timedelta
from urllib.parse import quote, urlencode

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.dateparse import parse_date
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy as _lazy
from django.views.decorators.http import require_POST

from apps.attendance import services as attendance
from apps.core import heavy
from apps.core.amounts import parse_rwf
from apps.corporate import paper, reportfiles, services
from apps.corporate.forms import ReportFilterForm
from apps.corporate.models import (
    BillLine,
    BillPayment,
    Contract,
    ContractStatus,
    CorporateBill,
    CorporateVisit,
    Employee,
    Flag,
    PaymentReport,
    VisitActivity,
)
from apps.corporate.tenancy import select_company
from apps.gyms import services as gym_services
from apps.gyms.models import Branch
from apps.gyms.permissions import CHECK_IN_ROLES, FRONT_DESK_ROLES, MANAGER_ROLES, OWNER_ONLY
from apps.gyms.tenancy import gym_required, select_gym
from apps.members.models import Service
from apps.members.services import InvalidDetails
from apps.modules.catalog import CORPORATE_WELLNESS
from apps.modules.decorators import module_required

DESK_BRANCH = "desk_branch"  # the same choice as the member check-in desk

ERRORS = {
    ("company_code", "not_found"): _("No company has this code. Check it with the company."),
    ("end_date", "before_start"): _("The end date is before the start date."),
    ("payment_days", "out_of_range"): _("Payment days must be between 1 and 90."),
    ("prices", "required"): _("Enter a price for at least one service."),
    ("prices", "out_of_range"): _("Prices must be whole francs above zero."),
    ("prices", "invalid"): _("Prices must be whole francs above zero."),
    ("status", "already_approved"): _("The company has approved this contract; it cannot change."),
    ("status", "not_approved"): _("Only a running contract can be ended."),
    ("ended_on", "out_of_range"): _("Choose a day within the contract."),
    ("ended_on", "in_the_past"): _("Choose today or a later day."),
    ("employee", "removed"): _("This employee is no longer on the company's list."),
    ("employee", "no_contract"): _("The company has no running contract with this gym."),
    ("services", "required"): _("Choose at least one service."),
    ("services", "not_covered"): _("The contract does not cover that service at this branch."),
    ("company_name", "required"): _("Write the company's name."),
    ("contact_phone", "invalid"): _("Enter a Rwandan phone number, for example 0788 123 456."),
    ("officer", "last_admin"): _(
        "The company needs at least one administrator. Make someone else administrator first."
    ),
    ("officer_email", "invalid"): _("Enter a valid email that no other account uses."),
    ("officer_phone", "invalid"): _("Enter a Rwandan phone number, for example 0788 123 456."),
    ("officer_phone", "already_officer"): _("This person can already sign in for the company."),
    ("officer_name", "required"): _("Write the person's full name."),
    ("pin", "wrong"): _("Wrong PIN."),
    ("reason", "required"): _("Give a reason."),
    ("note", "required"): _("Write a short note for the company."),
    ("activity", "billed"): _("This is already on a bill. Give a credit from the bill instead."),
    ("activity", "too_late"): _(
        "A visit can only be changed on the day it happened. This one is closed."
    ),
    ("month", "not_over"): _("A month's bill is issued on its last day."),
    ("reference", "required"): _("Enter the bank transfer reference."),
    ("amount_rwf", "out_of_range"): _("Enter an amount above zero."),
    ("amount_rwf", "more_than_owed"): _("This is more than what is owed on the bill."),
    ("received_on", "future"): _("The date cannot be in the future."),
    ("payment", "already_reversed"): _("This payment was already reversed."),
    ("line", "cannot_credit"): _("This line was already credited."),
    ("gym", "not_found"): _("Choose a gym from the list."),
    ("gym", "already_open"): _(
        "You already have a contract waiting with this gym. Finish it first."
    ),
    ("start_date", "required"): _("Choose the first day."),
    ("end_date", "required"): _("Choose the last day."),
    ("status", "not_waiting_for_prices"): _("This contract is not waiting for your prices."),
    ("status", "not_proposed"): _("These prices are not waiting for your check."),
    ("status", "already_asked"): _("You already asked to end it. Wait for the platform team."),
    ("prices", "branch_without_service"): _(
        "A branch price needs the service's own price filled in too."
    ),
    ("bill", "already_verified"): _("This bill is already marked Verified."),
}


def error_text(error: InvalidDetails) -> str:
    return ERRORS.get((error.field, error.reason), _("Check what you entered."))


def corporate_gym(*roles):
    def decorator(view):
        return gym_required(*roles)(module_required(CORPORATE_WELLNESS)(view))

    return decorator


# --- Choosing where to work after signing in --------------------------------------


def start(request):
    """After sign-in: go to your gym or company, or choose when you have several."""
    if not request.user.is_authenticated:
        return redirect("accounts:login")
    person = request.user.person
    assignments = list(gym_services.active_assignments_for(person))
    officer_roles = list(services.officer_roles_for(person))
    if not officer_roles:
        return redirect("gyms:enter")
    if request.method == "POST":
        choice = request.POST.get("company")
        for officer in officer_roles:
            if str(officer.company.public_id) == choice:
                select_company(request, officer)
                return redirect("corporate:portal_home")
        for assignment in assignments:
            if str(assignment.gym.public_id) == request.POST.get("gym"):
                select_gym(request, assignment)
                return redirect("gyms:home")
    if len(officer_roles) == 1 and not assignments:
        select_company(request, officer_roles[0])
        return redirect("corporate:portal_home")
    return render(
        request,
        "corporate/start.html",
        {"assignments": assignments, "officer_roles": officer_roles},
    )


# --- Overview and contracts ------------------------------------------------------


@corporate_gym(*CHECK_IN_ROLES)
def gym_home(request):
    today = timezone.localdate()
    contracts = list(Contract.objects.for_gym(request.gym).select_related("company"))
    for contract in contracts:
        contract.days_left = services.days_left(contract, today)
    is_manager = request.assignment.role in MANAGER_ROLES
    return render(
        request,
        "corporate/gym_home.html",
        {
            "contracts": contracts,
            "today": today,
            "today_companies": services.today_by_company(request.gym, today),
            "warnings": services.open_flags_for_gym(request.gym) if is_manager else [],
            "company_requests": services.company_requests_for_gym(request.gym)
            if is_manager
            else [],
            "bills": [b for b in services.bills_for_gym(request.gym) if b.owed_rwf > 0]
            if is_manager
            else [],
            "is_manager": is_manager,
            "own_companies": [_with_waiting(c) for c in paper.companies(request.gym)],
        },
    )


def _with_waiting(company):
    company.waiting = paper.waiting(company).count()
    return company


def _reduction(posted) -> int | None:
    try:
        percent = int((posted.get("reduction") or "").strip().rstrip("%"))
    except ValueError:
        return None
    return percent if 0 <= percent < 100 else None


def _price_grid_for_company(contract):
    """The contract's prices as read-only rows, for the company's screens."""
    current = services.prices_for(contract)
    branches = list(Branch.objects.filter(gym=contract.gym, is_active=True))
    rows = []
    for service in Service.objects.filter(gym=contract.gym, is_active=True):
        cells = [(branch, "", current.get((service.id, branch.id))) for branch in branches]
        if any(price for _, _, price in cells):
            rows.append((service, cells))
    return branches, rows


@corporate_gym(*MANAGER_ROLES)
def contract_new(request):
    """
    Find a company on the platform, or ask the platform team to add it. The
    contract itself is opened by the company (decision 0052); the gym then
    fills in its prices.
    """
    posted = request.POST if request.method == "POST" else None
    values = {
        "company_code": "",
        "company_search": "",
        "contact_name": "",
        "contact_phone": "",
        "note": "",
    }
    found, error, matches, searched = None, "", [], False
    if posted is not None:
        values = {key: posted.get(key, "") for key in values}
        action = posted.get("action")
        if action == "search":
            searched = True
            matches = services.search_companies(values["company_search"])
            values["company_code"] = matches[0]["code"] if len(matches) == 1 else ""
        if action == "ask_platform":
            try:
                services.request_company(
                    by=request.assignment,
                    company_name=values["company_search"],
                    contact_name=values["contact_name"],
                    contact_phone=values["contact_phone"],
                    note=values["note"],
                )
            except InvalidDetails as problem:
                error = error_text(problem)
                searched = True
            else:
                messages.success(
                    request,
                    _(
                        "Sent to the platform team. They will contact %(company)s and set "
                        "the company up; you will see it here once it is ready."
                    )
                    % {"company": values["company_search"]},
                )
                return redirect("corporate:gym_home")
        found = services.company_for_code(values["company_code"])
    return render(
        request,
        "corporate/contract_form.html",
        {
            "values": values,
            "found": found,
            "error": error,
            "matches": matches,
            "searched": searched,
        },
    )


def _contract(request, public_id) -> Contract:
    return get_object_or_404(
        Contract.objects.for_gym(request.gym).select_related("company"), public_id=public_id
    )


@corporate_gym(*MANAGER_ROLES)
def contract_detail(request, public_id):
    contract = _contract(request, public_id)
    branches, rows = _price_grid_for_company(contract)
    return render(
        request,
        "corporate/contract_detail.html",
        {
            "contract": contract,
            "branches": branches,
            "rows": rows,
            "needs_prices": contract.status in (ContractStatus.OPENED, ContractStatus.SENT_BACK),
            "history": services.history(contract),
            "today": timezone.localdate(),
            "days_left": services.days_left(contract),
        },
    )


def _service_price_rows(gym, contract, posted, percent=None):
    """
    One row per service: the price for every branch, then a box per branch to
    set that branch higher or lower. Filled from what the gym sent before.
    """
    current = services.prices_for(contract)
    branches = list(Branch.objects.for_gym(gym).filter(is_active=True))
    rows = []
    for service in Service.objects.for_gym(gym).filter(is_active=True):
        name = f"price_{service.public_id}"
        given = [current[(service.id, b.id)] for b in branches if (service.id, b.id) in current]
        usual = max(set(given), key=given.count) if given else None
        if percent is not None:
            value = str(max(100, int(round(service.price_rwf * (100 - percent) / 100, -2))))
        elif posted is not None:
            value = posted.get(name, "")
        else:
            value = str(usual) if usual else ""
        cells = []
        for branch in branches:
            cell = f"{name}_{branch.public_id}"
            if posted is not None and percent is None:
                own = posted.get(cell, "")
            else:
                price = current.get((service.id, branch.id))
                own = str(price) if price and price != usual and percent is None else ""
            cells.append((branch, cell, own))
        rows.append((service, name, value, cells))
    return branches, rows


def _read_gym_prices(posted, rows) -> services.GymPrices:
    each, by_branch = {}, {}
    for service, _name, value, cells in rows:
        if value.strip():
            amount = parse_rwf(value)
            if amount is None:
                raise InvalidDetails("prices", "invalid")
            each[service.id] = amount
        for branch, _cell, own in cells:
            if own.strip():
                amount = parse_rwf(own)
                if amount is None:
                    raise InvalidDetails("prices", "invalid")
                by_branch[(service.id, branch.id)] = amount
    try:
        days = int(posted.get("payment_days", ""))
    except ValueError as error:
        raise InvalidDetails("payment_days", "out_of_range") from error
    return services.GymPrices(payment_days=days, each_service=each, branch_prices=by_branch)


@corporate_gym(*MANAGER_ROLES)
def contract_prices(request, public_id):
    """Step 2: the gym fills in its prices for a contract the company opened."""
    contract = _contract(request, public_id)
    if contract.status not in (ContractStatus.OPENED, ContractStatus.SENT_BACK):
        return redirect("corporate:contract_detail", public_id=contract.public_id)
    posted = request.POST if request.method == "POST" else None
    error, percent = "", None
    if posted is not None and posted.get("action") == "fill":
        percent = _reduction(posted)
        if percent is None:
            error = _("Enter the reduction as a whole number from 0 to 99.")
    branches, rows = _service_price_rows(request.gym, contract, posted, percent)
    payment_days = (posted or {}).get("payment_days") or str(contract.payment_days)
    if posted is not None and posted.get("action") == "send":
        try:
            services.fill_prices(
                by=request.assignment, contract=contract, prices=_read_gym_prices(posted, rows)
            )
        except InvalidDetails as problem:
            error = error_text(problem)
        else:
            messages.success(
                request,
                _("Prices sent to %(company)s. They check them and confirm.")
                % {"company": contract.company.name},
            )
            return redirect("corporate:contract_detail", public_id=contract.public_id)
    return render(
        request,
        "corporate/contract_prices.html",
        {
            "contract": contract,
            "branches": branches,
            "rows": rows,
            "error": error,
            "payment_days": payment_days,
            "reduction": (posted or {}).get("reduction", ""),
        },
    )


# --- The company desk ---------------------------------------------------------------


def _desk_branch(request):
    chosen = None
    chosen_id = request.session.get(DESK_BRANCH)
    if chosen_id:
        chosen = Branch.objects.for_gym(request.gym).filter(public_id=chosen_id).first()
    try:
        return attendance.desk_branch(request.assignment, chosen)
    except attendance.BranchNeeded:
        return None


@corporate_gym(*CHECK_IN_ROLES)
def desk(request):
    """
    There is one desk for everybody now. This address is kept so old links
    and bookmarks still work: it opens the desk with the same search.
    """
    query = request.GET.get("q", "")
    target = reverse("frontdesk:desk")
    if query:
        target += "?" + urlencode({"q": query})
    return redirect(target)


def _back_to_desk(request) -> str:
    """After checking an employee in: back to the page that asked, if it is ours."""
    target = request.POST.get("next", "")
    if target and url_has_allowed_host_and_scheme(
        target, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    ):
        return target
    return reverse("frontdesk:desk")


@corporate_gym(*CHECK_IN_ROLES)
@require_POST
def desk_check_in(request, public_id):
    employee = get_object_or_404(
        Employee.objects.select_related("person", "company"), public_id=public_id
    )
    code = request.POST.get("code", "")
    service_ids = [
        s.id
        for s in Service.objects.for_gym(request.gym).filter(
            public_id__in=[v for v in request.POST.getlist("service") if _is_uuid(v)]
        )
    ]
    try:
        result = services.check_in_employee(
            by=request.assignment,
            employee=employee,
            service_ids=service_ids,
            branch=_desk_branch(request),
            phone_code_ok=services.code_is_fresh(employee, code),
            pin=request.POST.get("pin", "").strip(),
        )
    except services.NeedsProof:
        messages.error(
            request,
            _(
                "Ask %(name)s to open their card on their phone and scan it again, "
                "or to type their PIN."
            )
            % {"name": employee.full_name},
        )
    except services.PinLocked:
        messages.error(request, _("Too many wrong PINs. Try again in 15 minutes."))
    except InvalidDetails as problem:
        messages.error(request, error_text(problem))
    except attendance.BranchNeeded:
        messages.error(request, _("Choose this desk's branch on the Check-in page first."))
    else:
        names = ", ".join(a.service_name for a in result.added) or _("nothing new")
        messages.success(
            request,
            _("%(name)s (%(company)s) checked in: %(services)s.")
            % {"name": employee.full_name, "company": employee.company.name, "services": names},
        )
        if result.warned_two_places:
            messages.warning(
                request,
                _(
                    "Warning: %(name)s was also checked in at another place within the last "
                    "hour. The company has been alerted."
                )
                % {"name": employee.full_name},
            )
    return redirect(_back_to_desk(request))


def _is_uuid(value) -> bool:
    try:
        uuid.UUID(str(value))
    except ValueError:
        return False
    return True


# --- Visits and warnings -----------------------------------------------------------


@corporate_gym(*CHECK_IN_ROLES)
def visit_list(request):
    day = parse_date(request.GET.get("day", "")) or timezone.localdate()
    companies = services.companies_with_contracts(request.gym)
    chosen = next(
        (c for c in companies if str(c.public_id) == request.GET.get("company", "")), None
    )
    visits = list(
        services.visits_for_gym(request.gym, day, day, company_id=chosen.id if chosen else None)
    )
    return render(
        request,
        "corporate/gym_visits.html",
        {
            "day": day,
            "visits": visits,
            "companies": companies,
            "company": chosen,
            "day_total": sum(v.billed_rwf for v in visits),
        },
    )


@corporate_gym(*CHECK_IN_ROLES)
@require_POST
def activity_cancel(request, public_id):
    activity = get_object_or_404(
        VisitActivity.objects.for_gym(request.gym).select_related("visit__employee__person"),
        public_id=public_id,
    )
    try:
        services.cancel_activity(
            by=request.assignment, activity=activity, reason=request.POST.get("reason", "")
        )
    except InvalidDetails as problem:
        messages.error(request, error_text(problem))
    else:
        messages.success(
            request, _("%(service)s was cancelled.") % {"service": activity.service_name}
        )
    return redirect(reverse("corporate:visit_change", args=[activity.visit.public_id]))


@corporate_gym(*MANAGER_ROLES)
def warning_list(request):
    return render(
        request,
        "corporate/gym_warnings.html",
        {"warnings": services.open_flags_for_gym(request.gym)},
    )


@corporate_gym(*MANAGER_ROLES)
@require_POST
def warning_settle(request, public_id):
    flag = get_object_or_404(
        Flag.objects.for_gym(request.gym).select_related("visit__employee__person"),
        public_id=public_id,
    )
    try:
        services.settle_flag(by=request.assignment, flag=flag, note=request.POST.get("note", ""))
    except InvalidDetails as problem:
        messages.error(request, error_text(problem))
    else:
        messages.success(request, _("The visit was taken off the bill."))
    return redirect("corporate:warning_list")


# --- Bills ----------------------------------------------------------------------------


@corporate_gym(*MANAGER_ROLES)
def bill_list(request):
    ready = services.bills_ready(request.gym)
    return render(
        request,
        "corporate/gym_bills.html",
        {
            "bills": services.bills_for_gym(request.gym),
            "ready": ready,
            "reports": services.open_reports_for_gym(request.gym),
        },
    )


@corporate_gym(*MANAGER_ROLES)
def bill_check(request, public_id):
    """Every line a month's bill would hold, for an owner or manager to check before issuing."""
    contract = _contract(request, public_id)
    month = parse_date(request.GET.get("month", ""))
    if month is None:
        raise PermissionDenied("No month given.")
    month = month.replace(day=1)
    return render(
        request,
        "corporate/bill_check.html",
        {"preview": services.bill_preview(contract, month), "contract": contract, "month": month},
    )


@corporate_gym(*MANAGER_ROLES)
@require_POST
def bill_issue(request, public_id):
    contract = _contract(request, public_id)
    month = parse_date(request.POST.get("month", ""))
    if month is None:
        raise PermissionDenied("No month given.")
    try:
        bill = services.issue_bill(contract=contract, month=month, by=request.assignment)
    except InvalidDetails as problem:
        messages.error(request, error_text(problem))
        return redirect("corporate:bill_list")
    if bill is None:
        messages.info(request, _("There was nothing to bill."))
        return redirect("corporate:bill_list")
    messages.success(request, _("%(number)s was issued.") % {"number": bill.display_number})
    return redirect("corporate:bill_detail", public_id=bill.public_id)


def _bill(request, public_id) -> CorporateBill:
    return get_object_or_404(
        CorporateBill.objects.for_gym(request.gym).select_related("company", "contract"),
        public_id=public_id,
    )


@corporate_gym(*MANAGER_ROLES)
def bill_detail(request, public_id):
    bill = _bill(request, public_id)
    return render(
        request,
        "corporate/bill_detail.html",
        {
            "state": services.bill_state(bill),
            "bill": bill,
            "groups": services.lines_by_service(bill),
            "payments": BillPayment.objects.for_gym(request.gym)
            .filter(bill=bill)
            .select_related("reversal"),
            "reports": services.reports_for_bill(bill),
            "open_report": services.open_report_for(bill),
            "side": "gym",
            "layout": "layouts/gym.html",
            "key": uuid.uuid4(),
            "today": timezone.localdate(),
            "can_reverse": request.assignment.role in OWNER_ONLY,
        },
    )


@corporate_gym(*MANAGER_ROLES)
@require_POST
def bill_payment(request, public_id):
    bill = _bill(request, public_id)
    try:
        key = uuid.UUID(request.POST.get("key", ""))
    except ValueError as error:
        raise PermissionDenied("Missing form code.") from error
    amount = parse_rwf(request.POST.get("amount_rwf", ""))
    received = parse_date(request.POST.get("received_on", "")) or timezone.localdate()
    try:
        services.record_bill_payment(
            by=request.assignment,
            bill=bill,
            amount_rwf=amount if amount is not None else 0,
            reference=request.POST.get("reference", ""),
            received_on=received,
            idempotency_key=key,
        )
    except InvalidDetails as problem:
        messages.error(request, error_text(problem))
    else:
        messages.success(request, _("Payment recorded."))
    return redirect("corporate:bill_detail", public_id=bill.public_id)


def _payment_report(request, public_id) -> PaymentReport:
    return get_object_or_404(
        PaymentReport.objects.for_gym(request.gym).select_related("bill", "company"),
        public_id=public_id,
    )


@corporate_gym(*MANAGER_ROLES)
@require_POST
def report_confirm(request, public_id):
    """The money the company reported is in the account. Record it."""
    report = _payment_report(request, public_id)
    try:
        key = uuid.UUID(request.POST.get("key", ""))
    except ValueError as error:
        raise PermissionDenied("Missing form code.") from error
    try:
        services.confirm_payment_report(by=request.assignment, report=report, idempotency_key=key)
    except InvalidDetails as problem:
        messages.error(request, error_text(problem))
    else:
        messages.success(
            request,
            _("Payment of %(amount)s recorded for %(number)s.")
            % {"amount": f"{report.amount_rwf:,} RWF", "number": report.bill.display_number},
        )
    return redirect("corporate:bill_detail", public_id=report.bill.public_id)


@corporate_gym(*MANAGER_ROLES)
@require_POST
def report_reject(request, public_id):
    """The money is not there. The company is told why."""
    report = _payment_report(request, public_id)
    try:
        services.reject_payment_report(
            by=request.assignment, report=report, reason=request.POST.get("reason", "")
        )
    except InvalidDetails as problem:
        messages.error(request, error_text(problem))
    else:
        messages.success(
            request, _("%(company)s has been told.") % {"company": report.company.name}
        )
    return redirect("corporate:bill_detail", public_id=report.bill.public_id)


@corporate_gym(*OWNER_ONLY)
@require_POST
def bill_payment_reverse(request, public_id):
    payment = get_object_or_404(
        BillPayment.objects.for_gym(request.gym).select_related("bill", "company"),
        public_id=public_id,
    )
    try:
        services.reverse_bill_payment(
            by=request.assignment, payment=payment, reason=request.POST.get("reason", "")
        )
    except InvalidDetails as problem:
        messages.error(request, error_text(problem))
    else:
        messages.success(request, _("The payment was reversed."))
    return redirect("corporate:bill_detail", public_id=payment.bill.public_id)


@corporate_gym(*MANAGER_ROLES)
@require_POST
def bill_line_credit(request, pk):
    line = get_object_or_404(
        BillLine.objects.for_gym(request.gym).select_related("bill__contract"), pk=pk
    )
    try:
        services.credit_line(
            by=request.assignment, line=line, reason=request.POST.get("reason", "")
        )
    except InvalidDetails as problem:
        messages.error(request, error_text(problem))
    else:
        messages.success(request, _("Credit given. It will appear on the next bill."))
    return redirect("corporate:bill_detail", public_id=line.bill.public_id)


# --- The monthly report a gym sends a company ---------------------------------


def _month_choices(count: int = 24) -> list[tuple[str, str]]:
    """The last two years of months, newest first, as values a form can use."""
    month = timezone.localdate().replace(day=1)
    months = []
    for _step in range(count):
        months.append((month.isoformat(), f"{month:%B %Y}"))
        month = (month - timedelta(days=1)).replace(day=1)
    return months


def _report(request):
    """Read the filters and work out what the report covers. Shared by both views."""
    months = _month_choices()
    form = ReportFilterForm(
        request.GET or None,
        gym=request.gym,
        companies=services.companies_with_contracts(request.gym),
        months=months,
    )
    chosen = form.cleaned_data if form.is_valid() else {}
    last_month = parse_date(chosen.get("last_month") or "") or timezone.localdate().replace(day=1)
    start, end = services.report_window(last_month, chosen.get("months") or 1)
    company, service = chosen.get("company"), chosen.get("service")
    lines = services.report_lines(
        request.gym, start=start, end=end, company=company, service=service
    )
    heading = " · ".join(
        [
            company.name if company else _("All companies"),
            service.name if service else _("All activities"),
            f"{start:%B %Y}"
            if start.month == end.month and start.year == end.year
            else f"{start:%B %Y} to {end:%B %Y}",
        ]
    )
    return form, lines, heading, start, end


@corporate_gym(*CHECK_IN_ROLES)
def reports(request):
    form, lines, heading, start, end = _report(request)
    totals = services.report_totals(lines)
    return render(
        request,
        "corporate/reports.html",
        {
            "form": form,
            "lines": lines,
            "heading": heading,
            "totals": totals,
            "total_times": sum(times for _, times, _ in totals),
            "total_amount": sum(amount for _, _, amount in totals),
            "start": start,
            "end": end,
            "query": request.GET.urlencode(),
        },
    )


@corporate_gym(*CHECK_IN_ROLES)
def report_download(request, suffix):
    if suffix not in ("pdf", "xlsx"):
        raise Http404
    with heavy.big_file():
        form, lines, heading, start, end = _report(request)
        totals = services.report_totals(lines)
        write = reportfiles.to_pdf if suffix == "pdf" else reportfiles.to_excel
        content = write(gym_name=request.gym.name, heading=heading, lines=lines, totals=totals)
    company = form.cleaned_data.get("company") if form.is_bound and form.is_valid() else None
    name = reportfiles.file_name(
        gym_name=request.gym.name,
        company_name=company.name if company else "all-companies",
        start=start,
        end=end,
        suffix=suffix,
    )
    kind = (
        "application/pdf"
        if suffix == "pdf"
        else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    response = HttpResponse(content, content_type=kind)
    response["Content-Disposition"] = f'attachment; filename="{name}"'
    return response


@corporate_gym(*CHECK_IN_ROLES)
def visit_change(request, public_id):
    """
    Fix a service ticked by mistake on a company visit, on the day it happened.

    Nothing is deleted: the service stays on record, crossed out, with who
    took it off and why, so the company can see the correction on its report.
    """
    visit = get_object_or_404(
        CorporateVisit.objects.for_gym(request.gym)
        .select_related("employee__person", "company", "branch")
        .prefetch_related("activities"),
        public_id=public_id,
    )
    return render(
        request,
        "corporate/visit_change.html",
        {
            "visit": visit,
            "activities": visit.activities.order_by("service_name"),
            "today": timezone.localdate(),
            "can_change": visit.checked_in_on == timezone.localdate(),
        },
    )


# --- Companies that are not on Gym OS (decision 0069) ------------------------------

PAPER_PROBLEMS = {
    "name": _lazy("Write the company's name (one this gym does not already have)."),
    "start_date": _lazy("Write the contract's first and last day."),
    "end_date": _lazy("The last day must come after the first."),
    "phone": _lazy("Check the phone number."),
    "full_name": _lazy("Write the person's name."),
    "file": _lazy("Use the company's Excel (.xlsx) or a .csv file with name and phone columns."),
}


def _paper_company(request, public_id):
    return get_object_or_404(paper.companies(request.gym), public_id=public_id)


@gym_required(*MANAGER_ROLES)
@module_required(CORPORATE_WELLNESS)
def paper_new(request):
    if request.method == "POST":
        try:
            contract = paper.add_company(
                by=request.assignment,
                name=request.POST.get("name", ""),
                contract_number=request.POST.get("contract_number", ""),
                start_date=parse_date(request.POST.get("start_date", "") or ""),
                end_date=parse_date(request.POST.get("end_date", "") or ""),
            )
        except InvalidDetails as problem:
            messages.error(request, PAPER_PROBLEMS.get(problem.field, _("Check the details.")))
        else:
            messages.success(request, _("Added. Now copy the prices from the paper contract."))
            return redirect("corporate:contract_prices", public_id=contract.public_id)
    return render(request, "corporate/paper_new.html", {"nav_section": "companies"})


@gym_required(*FRONT_DESK_ROLES)
@module_required(CORPORATE_WELLNESS)
def paper_company(request, public_id):
    company = _paper_company(request, public_id)
    link = request.build_absolute_uri(reverse("corporate:join", args=[company.invite_token]))
    message = paper.invite_message(company, request.gym, link)
    return render(
        request,
        "corporate/paper_company.html",
        {
            "company": company,
            "employees": services.employees_for(company, request.GET.get("q", "")),
            "waiting": paper.waiting(company),
            "link": link,
            "share": "https://wa.me/?text=" + quote(message),
            "message": message,
            "nav_section": "companies",
        },
    )


@gym_required(*FRONT_DESK_ROLES)
@module_required(CORPORATE_WELLNESS)
@require_POST
def paper_add(request, public_id):
    company = _paper_company(request, public_id)
    try:
        if request.FILES.get("file") or request.POST.get("pasted", "").strip():
            if request.FILES.get("file"):
                rows = services.read_employee_rows(
                    services.read_upload(request.FILES["file"]), need_number=False
                )
            else:
                rows = paper.read_pasted(request.POST["pasted"])
            plan = paper.plan_import(by=request.assignment, company=company, rows=rows)
            result = paper.apply_import(by=request.assignment, company=company, plan=plan)
            problems = plan.problems + result.failed
            text = _("Added %(added)s, updated %(updated)s.") % {
                "added": result.added,
                "updated": result.updated,
            }
            if problems:
                lines = ", ".join(str(r.line) for r in problems[:12])
                text += " " + _("Check lines %(lines)s (name or phone).") % {"lines": lines}
            messages.success(request, text)
        else:
            paper.add_employee(
                by=request.assignment,
                company=company,
                full_name=request.POST.get("full_name", ""),
                phone=request.POST.get("phone", ""),
                department=request.POST.get("department", ""),
            )
            messages.success(request, _("Added to the list."))
    except InvalidDetails as problem:
        messages.error(request, PAPER_PROBLEMS.get(problem.field, _("Check the details.")))
    return redirect("corporate:paper_company", public_id=company.public_id)


@gym_required(*FRONT_DESK_ROLES)
@module_required(CORPORATE_WELLNESS)
@require_POST
def paper_confirm(request, public_id, employee_id):
    company = _paper_company(request, public_id)
    employee = get_object_or_404(paper.waiting(company), public_id=employee_id)
    paper.confirm(
        by=request.assignment,
        company=company,
        employee=employee,
        saw_proof=request.POST.get("saw") == "yes",
    )
    return redirect("corporate:paper_company", public_id=company.public_id)


def join(request, token):
    """The one link shared in the company's WhatsApp group. No sign-in."""
    company = paper.company_for_invite(token)
    if company is None:
        raise Http404("No link here.")
    gym = company.managed_by_gym
    context = {"company": company, "gym": gym, "token": token}
    if request.method == "POST":
        if request.POST.get("full_name"):
            try:
                paper.ask_to_join(
                    company=company,
                    full_name=request.POST.get("full_name", ""),
                    phone=request.POST.get("phone", ""),
                    department=request.POST.get("department", ""),
                )
            except InvalidDetails as problem:
                context["error"] = PAPER_PROBLEMS.get(problem.field, _("Check the details."))
                context["not_listed"] = True
                context["phone"] = request.POST.get("phone", "")
            else:
                context["asked"] = True
        else:
            employee = paper.card_for_phone(company, request.POST.get("phone", ""))
            if employee is not None:
                return redirect("corporate:card", token=employee.card_token)
            context["not_listed"] = True
            context["phone"] = request.POST.get("phone", "")
    return render(request, "corporate/join.html", context)


@gym_required(*FRONT_DESK_ROLES)
@module_required(CORPORATE_WELLNESS)
@require_POST
def paper_new_phone(request, public_id, employee_id):
    """Let the card open on the employee's new phone."""
    company = _paper_company(request, public_id)
    employee = get_object_or_404(services.employees_for(company), public_id=employee_id)
    paper.new_phone(by=request.assignment, company=company, employee=employee)
    messages.success(
        request,
        _("Done. %(name)s can open the link on the new phone.") % {"name": employee.full_name},
    )
    return redirect("corporate:paper_company", public_id=company.public_id)
