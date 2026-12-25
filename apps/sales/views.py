"""The list of people who asked about the gym. Decision 0065."""

from django.contrib import messages
from django.http import HttpResponseBadRequest, HttpResponseRedirect
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.dateparse import parse_date
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from apps.gyms.permissions import FRONT_DESK_ROLES
from apps.gyms.tenancy import gym_required
from apps.members.services import InvalidDetails
from apps.modules import plans
from apps.modules.decorators import feature_required
from apps.sales import services
from apps.sales.models import Lead, LeadStatus


class _OpenApp(HttpResponseRedirect):
    allowed_schemes = ["https", "tel"]


def _lead(request, public_id) -> Lead:
    return get_object_or_404(Lead.objects.for_gym(request.gym), public_id=public_id)


@gym_required(*FRONT_DESK_ROLES)
@feature_required(plans.LEAD_LIST)
def lead_list(request):
    show = request.GET.get("show", "open")
    today = timezone.localdate()
    crm = services.full_follow_up(request.gym)
    return render(
        request,
        "sales/leads.html",
        {
            "leads": services.leads(request.gym, show)[:200],
            "show": show,
            "statuses": LeadStatus.choices,
            "crm": crm,
            "funnel": services.funnel(request.gym, today.replace(day=1), today) if crm else None,
            "nav_section": "leads",
        },
    )


@gym_required(*FRONT_DESK_ROLES)
@feature_required(plans.LEAD_LIST)
@require_POST
def lead_add(request):
    try:
        services.add_at_desk(
            by=request.assignment,
            full_name=request.POST.get("full_name", ""),
            phone=request.POST.get("phone", ""),
            visit_on=parse_date(request.POST.get("visit_on", "") or "") or None,
            interest=request.POST.get("interest", ""),
        )
    except InvalidDetails:
        messages.error(request, _("Write a name and a valid phone number."))
    else:
        messages.success(request, _("Added. They are on today's list to reach."))
    return redirect("sales:leads")


@gym_required(*FRONT_DESK_ROLES)
@require_POST
def reach(request, public_id):
    """Mark them reached, then open WhatsApp or the phone."""
    target = request.POST.get("to", "")
    if not target.startswith(("https://wa.me/", "tel:")):
        return HttpResponseBadRequest("Only WhatsApp or a call.")
    services.reached(by=request.assignment, lead=_lead(request, public_id))
    return _OpenApp(target)


@gym_required(*FRONT_DESK_ROLES)
@feature_required(plans.LEAD_LIST)
@require_POST
def status(request, public_id):
    try:
        services.set_status(
            by=request.assignment, lead=_lead(request, public_id), status=request.POST.get("status")
        )
    except InvalidDetails:
        messages.error(request, _("Choose what happened."))
    return redirect(request.POST.get("back") or "sales:leads")


@gym_required(*FRONT_DESK_ROLES)
@feature_required(plans.CRM)
@require_POST
def note(request, public_id):
    try:
        services.add_note(
            by=request.assignment, lead=_lead(request, public_id), text=request.POST.get("text")
        )
    except InvalidDetails:
        messages.error(request, _("Write what happened."))
    return redirect("sales:leads")
