"""The owner's connection keys, and the read-only API. Decision 0073."""

from datetime import timedelta
from functools import wraps

from django.contrib import messages
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.dateparse import parse_date
from django.utils.translation import gettext as _
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from apps.api import services
from apps.api.models import ApiKey
from apps.gyms.permissions import OWNER_ONLY
from apps.gyms.tenancy import gym_required
from apps.members.services import InvalidDetails
from apps.modules import plans
from apps.modules.decorators import feature_required

MAX_DAYS = 366


@gym_required(*OWNER_ONLY)
@feature_required(plans.CONNECTIONS)
def keys_page(request):
    made = None
    if request.method == "POST":
        try:
            made = services.make_key(by=request.assignment, name=request.POST.get("name", ""))
        except InvalidDetails:
            messages.error(request, _("Name the program, for example: Accounting."))
    return render(
        request,
        "api/keys.html",
        {
            "keys": services.keys(request.gym),
            "made": made,
            "under_settings": True,
            "nav_section": "settings",
            "base": request.build_absolute_uri("/api/v1/"),
        },
    )


@gym_required(*OWNER_ONLY)
@require_POST
def stop(request, pk):
    services.stop_key(
        by=request.assignment, key=get_object_or_404(ApiKey.objects.for_gym(request.gym), pk=pk)
    )
    messages.success(request, _("Stopped. That program can no longer read anything."))
    return redirect("api:keys")


def _api(view):
    @csrf_exempt
    @require_GET
    @wraps(view)
    def wrapped(request):
        key = services.key_for(request.headers.get("Authorization", ""))
        if key is None:
            return JsonResponse({"error": "A valid key is needed."}, status=401)
        if not plans.has_feature(key.gym, plans.CONNECTIONS):
            # Standard and Premium only (decision 0073); an unpaid plan rests it too.
            return JsonResponse(
                {"error": "This gym's plan does not include connections."}, status=403
            )
        try:
            offset = max(0, int(request.GET.get("offset", 0)))
        except ValueError:
            offset = 0
        data = view(request, key.gym, offset)
        if isinstance(data, JsonResponse):
            return data
        return JsonResponse(
            {"results": data, "offset": offset, "limit": services.PAGE_LIMIT}, status=200
        )

    return wrapped


def _range(request):
    today = timezone.localdate()
    end = parse_date(request.GET.get("to", "") or "") or today
    start = parse_date(request.GET.get("from", "") or "") or end - timedelta(days=30)
    if start > end or (end - start).days > MAX_DAYS:
        return None
    return start, end


@_api
def members(request, gym, offset):
    return services.members(gym, offset)


@_api
def memberships(request, gym, offset):
    return services.memberships(gym, offset)


@_api
def payments(request, gym, offset):
    found = _range(request)
    if found is None:
        return JsonResponse({"error": "Use from and to (YYYY-MM-DD), at most a year."}, status=400)
    return services.payments(gym, *found, offset)


@_api
def check_ins(request, gym, offset):
    found = _range(request)
    if found is None:
        return JsonResponse({"error": "Use from and to (YYYY-MM-DD), at most a year."}, status=400)
    return services.check_ins(gym, *found, offset)
