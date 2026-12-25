"""
The gym's public page at /g/<short address>/ (decision 0047). Nobody is signed
in and nothing personal is shown or collected: who the gym is, where it is,
when it opens, what it costs, and buttons into the sign-up that already exists.
"""

from urllib.parse import quote

from django.contrib import messages
from django.http import Http404
from django.shortcuts import redirect, render
from django.utils.dateparse import parse_date
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET, require_POST

from apps.memberapp import services as memberapp
from apps.members import portal as member_portal
from apps.members import services as members
from apps.modules import services as module_services
from apps.modules.catalog import TRAINING_CLASSES
from apps.sales import services as sales


def _map_link(rules) -> str:
    """Where "Get directions" goes: the map point if the gym set one, else its address in words."""
    if rules.gym_latitude is not None and rules.gym_longitude is not None:
        query = f"{rules.gym_latitude},{rules.gym_longitude}"
    elif rules.street_address:
        query = quote(rules.street_address)
    else:
        return ""
    return f"https://www.google.com/maps/search/?api=1&query={query}"


@require_GET
def site(request, slug):
    gym = member_portal.site_gym(slug)
    if gym is None:
        raise Http404("No page here.")
    rules = member_portal.settings_for(gym)
    digits = rules.contact_phone.lstrip("+")
    offer = members.join_page(gym)
    return render(
        request,
        "memberapp/site.html",
        {
            "gym": gym,
            "rules": rules,
            "brand": member_portal.brand_for(gym),
            "offer": offer,
            "massages_on": module_services.is_enabled(gym, TRAINING_CLASSES),
            "timetable": memberapp.public_timetable(gym)
            if module_services.is_enabled(gym, TRAINING_CLASSES)
            else [],
            "map_link": _map_link(rules),
            "whatsapp": f"https://wa.me/{digits}" if digits else "",
            "page_url": request.build_absolute_uri(),
            "takes_visits": sales.takes_leads(gym),
            "asked": request.GET.get("asked") == "1",
        },
    )


@require_POST
def book_visit(request, slug):
    """ "Book a visit": a name, a phone and maybe a day. Reception follows it up."""
    gym = member_portal.site_gym(slug)
    if gym is None:
        raise Http404("No page here.")
    if request.POST.get("website"):  # a field people never see; robots fill it in
        return redirect("memberapp:site", slug=slug)
    try:
        sales.ask_for_visit(
            gym=gym,
            full_name=request.POST.get("full_name", ""),
            phone=request.POST.get("phone", ""),
            visit_on=parse_date(request.POST.get("visit_on", "") or "") or None,
            interest=request.POST.get("interest", ""),
        )
    except members.InvalidDetails as problem:
        messages.error(
            request,
            _("Check your phone number.")
            if problem.field == "phone"
            else _("Write your name.")
            if problem.field == "full_name"
            else _("Choose a day in the next month."),
        )
        return redirect(f"{request.path.rsplit('visit/', 1)[0]}#visit")
    return redirect(f"{request.path.rsplit('visit/', 1)[0]}?asked=1#visit")
