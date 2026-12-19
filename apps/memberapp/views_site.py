"""
The gym's public page at /g/<short address>/ (decision 0047). Nobody is signed
in and nothing personal is shown or collected: who the gym is, where it is,
when it opens, what it costs, and buttons into the sign-up that already exists.
"""

from urllib.parse import quote

from django.http import Http404
from django.shortcuts import render
from django.views.decorators.http import require_GET

from apps.memberapp import services as memberapp
from apps.members import portal as member_portal
from apps.members import services as members
from apps.modules import services as module_services
from apps.modules.catalog import TRAINING_CLASSES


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
        },
    )
