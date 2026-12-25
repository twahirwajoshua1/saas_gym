"""The owner's figures, the renewals list and the report. Read only."""

from datetime import timedelta

from django.conf import settings
from django.core.paginator import Paginator
from django.http import Http404, HttpResponse
from django.shortcuts import render
from django.utils import timezone
from django.utils.dateparse import parse_date

from apps.community import challenges as community_figures
from apps.core import heavy
from apps.corporate import services as corporate
from apps.dashboard import deep, reportfiles, services
from apps.dashboard.forms import ReportFilterForm
from apps.dashboard.services import PREVIEW_ROWS, RenewalView
from apps.gyms import plans as gym_plans
from apps.gyms.permissions import FRONT_DESK_ROLES, MANAGER_ROLES
from apps.gyms.tenancy import gym_required
from apps.modules import plans as module_plans
from apps.modules import services as modules
from apps.modules.catalog import COMMUNITY, CORPORATE_WELLNESS
from apps.modules.decorators import feature_required, paid_required


@gym_required(*MANAGER_ROLES)
def figures(request):
    if gym_plans.standing(request.gym).is_limited:
        # The figures rest while the plan is unpaid; say so where they would be.
        if request.headers.get("HX-Request"):
            return render(request, "modules/_plan_note.html", {"reason": "unpaid"})
        return render(request, "modules/plan_closed.html", {"reason": "unpaid"}, status=402)
    context = {"figures": services.overview(request.gym, timezone.localdate())}
    # The Overview page asks for this part on its own (via HTMX) and places it inline.
    if request.headers.get("HX-Request"):
        return render(request, "dashboard/_figures.html", context)
    return render(request, "dashboard/figures.html", context)


@gym_required(*FRONT_DESK_ROLES)
@paid_required
def renewals(request):
    view = request.GET.get("show", RenewalView.SOON)
    if view not in (RenewalView.SOON, RenewalView.LATER, RenewalView.LAPSED):
        view = RenewalView.SOON
    today = timezone.localdate()
    return render(
        request,
        "dashboard/renewals.html",
        {"view": view, "today": today, "memberships": services.renewals(request.gym, today, view)},
    )


def _recent_months(today, how_many: int) -> list:
    """
    The first day of this month and the ones before it.

    Stepping back a fixed number of days skips a month whenever one is
    shorter than the step, which is how November disappeared the first time.
    """
    months = [today.replace(day=1)]
    while len(months) < how_many:
        months.append((months[-1] - timedelta(days=1)).replace(day=1))
    return months


@gym_required(*MANAGER_ROLES)
@paid_required
def growth(request):
    """
    Whether the gym is getting bigger or smaller, and why.

    Joined, left, net, where the new ones came from, how trials are doing,
    and who is still paying but has stopped coming — the last being the
    cheapest members the gym will ever win back.
    """
    today = timezone.localdate()
    start = request.GET.get("start")
    start = parse_date(start) if start else today.replace(day=1)
    if start is None or start > today:
        start = today.replace(day=1)
    # A month button means that month, not "from then until now": picking
    # November must not quietly include December.
    next_month = (start.replace(day=28) + timedelta(days=4)).replace(day=1)
    end = min(today, next_month - timedelta(days=1))
    before = start - timedelta(days=1)
    return render(
        request,
        "dashboard/growth.html",
        {
            "today": today,
            "figures": services.growth(request.gym, start, end),
            "previous": services.growth(request.gym, before.replace(day=1), before),
            "months": _recent_months(today, 4),
        },
    )


@gym_required(*FRONT_DESK_ROLES)
@paid_required
def trials(request):
    """
    Everyone on a trial pass: how long they have left, whether they came
    back after the first visit, and whether they have bought anything.

    The desk works down this list. A trial that ends with nobody asking is
    a person the gym paid to meet and then let walk away.
    """
    today = timezone.localdate()
    found = services.trials(request.gym, today)
    return render(
        request,
        "dashboard/trials.html",
        {
            "today": today,
            "live": [t for t in found if not t.ended and not t.converted],
            "won": [t for t in found if t.converted],
            "lost": [t for t in found if t.ended and not t.converted],
            "figures": services.trial_figures(request.gym, today.replace(day=1), today),
        },
    )


# --- The report ---------------------------------------------------------------

ROWS_PER_PAGE = 100
LISTS = ("sales", "visits")


def _read_filters(request):
    """
    Read the filters once. The page and the two downloads all go through
    here, so a download holds exactly what is on the screen.
    """
    companies = None
    if modules.is_enabled(request.gym, CORPORATE_WELLNESS):
        companies = corporate.companies_with_contracts(request.gym)
    form = ReportFilterForm(request.GET or None, companies=companies, today=timezone.localdate())
    form.is_valid()
    chosen = form.cleaned_data if hasattr(form, "cleaned_data") else {}
    start, end = form.window()
    report = services.gym_report(
        request.gym,
        start=start,
        end=end,
        name=chosen.get("name") or "",
        company=chosen.get("company"),
    )
    return form, report, chosen


@gym_required(*FRONT_DESK_ROLES)
@paid_required
def reports(request):
    """
    What happened between two days: money in, subscriptions sold, who came.

    By default a few rows of each list are shown; `?show=sales` or
    `?show=visits` opens one of them in full, a page at a time.
    """
    form, report, _chosen = _read_filters(request)
    show = request.GET.get("show")
    show = show if show in LISTS else ""

    rows = page = None
    if show == "sales" and report.sales is not None:
        page = Paginator(report.sales, ROWS_PER_PAGE).get_page(request.GET.get("page"))
    elif show == "visits" and report.visits is not None:
        page = Paginator(report.visits, ROWS_PER_PAGE).get_page(request.GET.get("page"))
    else:
        rows = {
            "sales": list(report.sales[:PREVIEW_ROWS]) if report.sales is not None else [],
            "visits": list(report.visits[:PREVIEW_ROWS]) if report.visits is not None else [],
        }

    keep = request.GET.copy()
    for field in ("show", "page"):
        keep.pop(field, None)
    return render(
        request,
        "dashboard/reports.html",
        {
            "form": form,
            "report": report,
            "show": show,
            "rows": rows,
            "page": page,
            "preview_rows": PREVIEW_ROWS,
            "filters": keep.urlencode(),
            "query": request.GET.urlencode(),
        },
    )


@gym_required(*FRONT_DESK_ROLES)
@paid_required
def report_download(request, suffix):
    """The report as a file, holding whatever the filters are showing."""
    if suffix not in ("pdf", "xlsx"):
        raise Http404
    # Reading the rows and writing the file both happen inside the slot:
    # together they are what takes the memory.
    with heavy.big_file():
        form, report, _chosen = _read_filters(request)
        show = request.GET.get("show")
        sections = reportfiles.sections(report, only=show if show in LISTS else "")
        heading = reportfiles.heading(report, name=request.GET.get("name", ""))

        write = reportfiles.to_pdf if suffix == "pdf" else reportfiles.to_excel
        content = write(gym_name=request.gym.name, heading=heading, sections=sections)
    kind = (
        "application/pdf"
        if suffix == "pdf"
        else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    response = HttpResponse(content, content_type=kind)
    name = reportfiles.file_name(
        gym_name=request.gym.name, start=report.start, end=report.end, suffix=suffix
    )
    response["Content-Disposition"] = f'attachment; filename="{name}"'
    return response


@gym_required(*MANAGER_ROLES)
@paid_required
def community(request):
    """How the community posts of this gym's coaches are doing. Counts only, never names."""
    if not modules.is_enabled(request.gym, COMMUNITY):
        raise Http404("Community is not switched on for this gym.")
    return render(
        request,
        "dashboard/community.html",
        {"rows": community_figures.gym_trainer_figures(request.assignment)},
    )


@gym_required(*MANAGER_ROLES)
def plan(request):
    """The gym's own plan with Gym OS: where it stands, what each plan gives, how to pay."""
    usage = services.plan_usage(request.gym)
    return render(
        request,
        "dashboard/plan.html",
        {
            "usage": usage,
            "s": usage.standing,
            "plans": gym_plans.ORDER,
            "payments": list(gym_plans.payments(request.gym)[:12]),
            "momo_number": settings.GYMOS_PAY_MOMO_NUMBER,
            "momo_name": settings.GYMOS_PAY_MOMO_NAME,
            "bank": settings.GYMOS_PAY_BANK,
            "reference": services.plan_reference(request.gym),
            "under_settings": True,
            "nav_section": "settings",
        },
    )


@gym_required(*MANAGER_ROLES)
@paid_required
@feature_required(module_plans.ADVANCED_DASHBOARD)
def deep_figures(request):
    """Premium: the deep figures (decision 0070)."""
    return render(
        request,
        "dashboard/deep.html",
        {"deep": deep.figures(request.gym), "nav_section": "deep"},
    )
