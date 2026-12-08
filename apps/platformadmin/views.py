"""Screens for platform staff: gyms, their owners and their applications."""

from datetime import date
from functools import wraps

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from apps.accounts import services as accounts
from apps.accounts.models import SignInEvent
from apps.audit.models import AuditEntry
from apps.corporate import services as corporate
from apps.corporate.models import Company
from apps.gyms.models import Branch, Gym
from apps.members.services import InvalidDetails
from apps.modules import services as modules
from apps.people.phones import InvalidPhoneNumber
from apps.platformadmin import services

MESSAGES = {
    "phone_invalid": "Enter a valid phone number for the owner.",
    "owner_name_required": "Enter the owner's name.",
    "gym_name_required": "Enter the gym's name.",
    "reason_required": "Give a reason for suspending the gym.",
}


def platform_staff_required(view):
    @wraps(view)
    @login_required
    def wrapped(request, *args, **kwargs):
        if not request.user.is_staff:
            raise PermissionDenied("Only platform staff may open this page.")
        return view(request, *args, **kwargs)

    return wrapped


@platform_staff_required
def gym_list(request):
    return render(request, "platformadmin/gym_list.html", {"rows": services.gyms_with_counts()})


@platform_staff_required
def gym_create(request):
    values = {"gym_name": "", "owner_name": "", "owner_phone": ""}
    error = ""
    if request.method == "POST":
        values = {key: request.POST.get(key, "") for key in values}
        try:
            created = services.register_gym(user=request.user, **values)
        except services.PlatformProblem as problem:
            error = MESSAGES.get(problem.reason, "This cannot be done.")
        else:
            return render(request, "platformadmin/gym_created.html", {"created": created})
    return render(request, "platformadmin/gym_form.html", {"values": values, "error": error})


@platform_staff_required
def gym_detail(request, public_id):
    gym = get_object_or_404(Gym, public_id=public_id)
    return render(
        request,
        "platformadmin/gym_detail.html",
        {
            "gym": gym,
            "statuses": modules.module_status(gym),
            "branches": Branch.objects.for_gym(gym),
            "recent": AuditEntry.objects.for_gym(gym).filter(action__startswith="module.")[:10],
        },
    )


@platform_staff_required
@require_POST
def gym_module(request, public_id):
    gym = get_object_or_404(Gym, public_id=public_id)
    try:
        services.set_module(
            user=request.user,
            gym=gym,
            code=request.POST.get("module", ""),
            on=request.POST.get("on") == "yes",
        )
    except modules.ModuleError as problem:
        messages.error(request, str(problem))
    else:
        messages.success(request, "Saved.")
    return redirect("platformadmin:gym_detail", public_id=gym.public_id)


@platform_staff_required
@require_POST
def gym_active(request, public_id):
    gym = get_object_or_404(Gym, public_id=public_id)
    try:
        services.set_gym_active(
            user=request.user,
            gym=gym,
            active=request.POST.get("active") == "yes",
            reason=request.POST.get("reason", ""),
        )
    except services.PlatformProblem as problem:
        messages.error(request, MESSAGES.get(problem.reason, "This cannot be done."))
    else:
        messages.success(request, "Saved.")
    return redirect("platformadmin:gym_detail", public_id=gym.public_id)


# --- Companies (corporate wellness) ----------------------------------------------

COMPANY_MESSAGES = {
    "name": "Enter the company's name.",
    "officer_name": "Enter the logistics officer's name.",
    "officer_phone": "Enter a valid phone number for the logistics officer.",
}


@platform_staff_required
def company_list(request):
    return render(request, "platformadmin/company_list.html", {"companies": Company.objects.all()})


@platform_staff_required
def company_create(request):
    values = {"name": "", "tin": "", "officer_name": "", "officer_phone": ""}
    error = ""
    if request.method == "POST":
        values = {key: request.POST.get(key, "") for key in values}
        try:
            created = corporate.create_company(actor=request.user.person, **values)
        except InvalidDetails as problem:
            error = COMPANY_MESSAGES.get(problem.field, "Check what you entered.")
        else:
            return render(request, "platformadmin/company_created.html", {"created": created})
    return render(request, "platformadmin/company_form.html", {"values": values, "error": error})


def _date(text):
    try:
        return date.fromisoformat(text)
    except (TypeError, ValueError):
        return None


@platform_staff_required
def sign_in_log(request):
    """Who signed in, who failed, who is locked. For platform administrators only."""
    kind = request.GET.get("kind", "")
    if kind not in SignInEvent.Kind.values:
        kind = ""
    gym = None
    try:
        if request.GET.get("gym"):
            gym = Gym.objects.filter(public_id=request.GET["gym"]).first()
    except ValidationError:
        gym = None
    events = services.sign_in_log(
        user=request.user,
        kind=kind,
        search=request.GET.get("q", ""),
        gym=gym,
        since=_date(request.GET.get("since")),
        until=_date(request.GET.get("until")),
    )
    page = Paginator(events, services.SIGN_IN_ROWS_PER_PAGE).get_page(request.GET.get("page"))
    query = request.GET.copy()
    query.pop("page", None)
    return render(
        request,
        "platformadmin/sign_in_log.html",
        {
            "page": page,
            "locked": services.locked_now(user=request.user),
            "kinds": SignInEvent.Kind.choices,
            "gyms": Gym.objects.order_by("name"),
            "chosen": {
                "kind": kind,
                "q": request.GET.get("q", ""),
                "gym": request.GET.get("gym", ""),
                "since": request.GET.get("since", ""),
                "until": request.GET.get("until", ""),
            },
            "query": query.urlencode(),
        },
    )


@platform_staff_required
@require_POST
def sign_in_unlock(request):
    try:
        removed = accounts.unlock_sign_in(
            phone=request.POST.get("phone", ""), by=request.user.person.full_name
        )
    except InvalidPhoneNumber:
        messages.error(request, "That is not a valid phone number.")
    else:
        messages.success(request, "Unlocked." if removed else "That number was not locked.")
    return redirect("platformadmin:sign_in_log")
