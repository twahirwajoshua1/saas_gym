"""Makes the current gym and the person's role available to every page template."""

from django.utils.translation import gettext_lazy as _

from apps.gyms import services as gym_services
from apps.gyms import session as gym_session
from apps.gyms.models import Role
from apps.gyms.permissions import (
    CHECK_IN_ROLES,
    FRONT_DESK_ROLES,
    MANAGER_ROLES,
    OWNER_ONLY,
)


def _nav_section(request) -> str:
    """Which item of the side menu the current page belongs to."""
    match = request.resolver_match
    if match is None:
        return ""
    if match.app_name == "corporate":
        if (match.url_name or "").startswith("report"):
            return "reports"
        return "companies"
    if match.app_name in ("classes", "massage"):
        if match.app_name == "classes" and (match.url_name or "").startswith("my_"):
            return "coach"
        if (match.url_name or "").startswith("my_") or match.url_name == "note":
            return "myday"
        if match.app_name == "massage" and (match.url_name or "").startswith(("type", "rules")):
            return "settings"
        return "classes"
    if match.app_name == "frontdesk":
        if match.url_name == "my_shift":
            return "shift"
        if match.url_name == "people":
            return "member"
        return "settings" if match.url_name.startswith("tablet") else "checkin"
    if match.url_name == "settings":
        return "settings"
    if match.url_name == "member_register":
        return "register"
    if match.url_name == "my_shift":
        return "shift"
    name = match.url_name or ""
    if match.app_name == "memberapp":
        # Places and the members' app are set up once, like the rest of Settings.
        if name in (
            "places_admin",
            "invite_photo_upload",
            "new_print_code",
            "announce",
            "deal_add",
            "deal_stop",
            "brand_colour_save",
            "brand_logo_save",
            "gym_photo_add",
            "gym_photo_remove",
        ):
            return "settings"
        return "member"
    if match.app_name in ("team", "spreadsheets", "modules"):
        return "settings"
    if match.app_name == "dashboard":
        if name.startswith("report"):
            return "reports"
        if name in ("trials", "growth", "community"):
            return name
        return "renewals" if name == "renewals" else "overview"
    if match.app_name == "attendance":
        return "member" if name == "member_visits" else "checkin"
    if match.app_name == "billing":
        # Selling and a member's account are reached from the member's page.
        return "member" if name in ("sell", "member_account") else "payment"
    if name.startswith(
        ("service", "package", "branch", "activity", "join_link", "facilit", "price", "ticket")
    ):
        return "settings"
    if name.startswith("member"):
        return "member"
    return "overview"


# Pages reached straight from the Settings page, with the name the top bar
# shows after "Settings /", so the way back is always in the same place.
SETTINGS_PAGES = {
    "members:package_list": _("Packages and services"),
    "members:join_link": _("Sign-up link"),
    "team:staff_list": _("Staff"),
    "team:staff_detail": _("Staff"),
    "team:staff_edit": _("Staff"),
    "gyms:branch_list": _("Branches"),
    "gyms:activity": _("Activity log"),
    "modules:list": _("Applications"),
    "spreadsheets:home": _("Import and export"),
    "memberapp:settings": _("Members' app"),
    "memberapp:places_admin": _("Places"),
    "frontdesk:tablets": _("Entrance tablets"),
    "massage:type_new": _("Packages and services"),
    "massage:type_edit": _("Packages and services"),
    "massage:rules": _("Packages and services"),
}

# The name of each part of the menu, for the top bar.
SECTION_NAMES = {
    "overview": _("Today"),
    "checkin": _("Desk"),
    "member": _("Members"),
    "register": _("Members"),
    "classes": _("Sessions"),
    "companies": _("Companies"),
    "payment": _("Money"),
    "growth": _("Growth"),
    "trials": _("Trials"),
    "reports": _("Reports"),
    "settings": _("Settings"),
    "packages": _("Prices"),
    "myday": _("My day"),
    "coach": _("My day"),
    "shift": _("My shift"),
    "renewals": _("Renewals"),
}


def current_gym(request):
    assignment = getattr(request, "assignment", None)
    if assignment is None:
        return {}
    is_manager = assignment.role in MANAGER_ROLES
    section = _nav_section(request)
    # The desk has no Settings: the price list is its own "Prices" place.
    if section == "settings" and not is_manager:
        section = "packages"
    view_name = request.resolver_match.view_name if request.resolver_match else ""
    settings_page = SETTINGS_PAGES.get(view_name) if is_manager else None
    return {
        "nav_section": section,
        # The desk's own menu calls the desk "Home".
        "section_name": _("Home")
        if section == "checkin" and not is_manager
        else SECTION_NAMES.get(section, ""),
        "settings_page": settings_page,
        "gym": assignment.gym,
        "assignment": assignment,
        "role_is_owner": assignment.role in OWNER_ONLY,
        "role_is_manager": is_manager,
        # An owner with a receptionist is not shown the desk; one without is.
        "managers_at_desk": is_manager and gym_services.managers_work_desk(assignment.gym),
        "role_is_front_desk": assignment.role in FRONT_DESK_ROLES,
        "role_can_check_in": assignment.role in CHECK_IN_ROLES,
        "role_is_trainer": assignment.role == Role.TRAINER,
        "role_may_post_for_gym": assignment.may_post_for_gym,
        "may_choose_branch": gym_session.may_choose_branch(request),
        "under_settings": settings_page is not None,
    }
