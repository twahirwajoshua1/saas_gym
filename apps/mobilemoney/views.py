"""The owner's mobile money page, and the address MTN and Airtel call back."""

from django.contrib import messages
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy as _lazy
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from apps.core import tenant_db
from apps.gyms.models import Gym, Role
from apps.gyms.tenancy import gym_required
from apps.members.services import InvalidDetails
from apps.mobilemoney import services
from apps.mobilemoney.models import PayRequest, Provider
from apps.modules.catalog import PAYMENTS_FINANCE
from apps.modules.decorators import module_required

PROBLEMS = {
    "base_url": _lazy("Write the provider's address; it starts with https://."),
    "username": _lazy("Write the user or client ID the provider gave you."),
    "secret": _lazy("Write the key or secret the provider gave you."),
    "subscription_key": _lazy("Write MTN's subscription key."),
    "target_environment": _lazy("Write MTN's environment name, for example mtnrwanda."),
    "is_on": _lazy("Test the keys first: they must work before members can use them."),
}


@gym_required(Role.OWNER)
@module_required(PAYMENTS_FINANCE)
def settings_page(request):
    return render(
        request,
        "mobilemoney/settings.html",
        {
            "connections": services.connections(request.gym),
            "providers": Provider.choices,
            "recent": services.recent(request.gym),
            "under_settings": True,
            "nav_section": "settings",
        },
    )


@gym_required(Role.OWNER)
@module_required(PAYMENTS_FINANCE)
@require_POST
def save(request, provider):
    if provider not in Provider.values:
        return redirect("mobilemoney:settings")
    data = request.POST
    try:
        connection = services.save_connection(
            by=request.assignment,
            provider=provider,
            base_url=data.get("base_url", ""),
            username=data.get("username", ""),
            secret=data.get("secret", ""),
            subscription_key=data.get("subscription_key", ""),
            target_environment=data.get("target_environment", ""),
            is_live=data.get("is_live") == "yes",
        )
    except InvalidDetails as problem:
        messages.error(request, PROBLEMS.get(problem.field, _("Check the details.")))
    else:
        if connection.tested_ok_at:
            messages.success(request, _("Saved and tested: the provider accepted the keys."))
        else:
            messages.error(request, _("Saved, but the test failed: ") + connection.last_error)
    return redirect("mobilemoney:settings")


@gym_required(Role.OWNER)
@module_required(PAYMENTS_FINANCE)
@require_POST
def switch(request, provider):
    connection = services.connections(request.gym).get(provider)
    if connection is not None:
        try:
            services.switch(
                by=request.assignment, connection=connection, on=request.POST.get("on") == "yes"
            )
        except InvalidDetails as problem:
            messages.error(request, PROBLEMS.get(problem.field, _("Check the details.")))
        else:
            messages.success(request, _("Saved."))
    return redirect("mobilemoney:settings")


@csrf_exempt
@require_POST
def callback(request, gym_id, request_id):
    """
    MTN or Airtel telling us a request changed. We do not read what they sent:
    anybody could send anything here. It only makes us ask the provider ourselves.
    """
    gym = get_object_or_404(Gym, public_id=gym_id)
    tenant_db.set_current_gym(gym.id)
    pay_request = PayRequest.objects.for_gym(gym).filter(public_id=request_id).first()
    if pay_request is not None:
        services.check(pay_request, force=True)
    return HttpResponse(status=204)
