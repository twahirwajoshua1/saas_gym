"""The owner's figures, the renewals list and the report. Read only."""

from django.core.paginator import Paginator
from django.http import Http404, HttpResponse
from django.shortcuts import render
from django.utils import timezone

from apps.corporate import services as corporate
from apps.dashboard import reportfiles, services
from apps.dashboard.forms import ReportFilterForm
from apps.dashboard.services import PREVIEW_ROWS, RenewalView
from apps.gyms.permissions import FRONT_DESK_ROLES, MANAGER_ROLES
from apps.gyms.tenancy import gym_required
from apps.modules import services as modules
from apps.modules.catalog import CORPORATE_WELLNESS


@gym_required(*MANAGER_ROLES)
def figures(request):
    context = {"figures": services.overview(request.gym, timezone.localdate())}
    # The Overview page asks for this part on its own (via HTMX) and places it inline.
    if request.headers.get("HX-Request"):
        return render(request, "dashboard/_figures.html", context)
    return render(request, "dashboard/figures.html", context)


@gym_required(*FRONT_DESK_ROLES)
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
def report_download(request, suffix):
    """The report as a file, holding whatever the filters are showing."""
    if suffix not in ("pdf", "xlsx"):
        raise Http404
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
