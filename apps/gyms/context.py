"""Makes the current gym and the person's role available to every page template."""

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
        if name in ("places_admin", "invite_photo_upload", "new_print_code", "announce"):
            return "settings"
        return "member"
    if match.app_name in ("team", "spreadsheets", "modules"):
        return "settings"
    if match.app_name == "dashboard":
        if name.startswith("report"):
            return "reports"
        if name in ("trials", "growth"):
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


# Pages reached straight from the Settings page. Each shows "← Settings".
SETTINGS_PAGES = {
    "members:package_list",
    "members:join_link",
    "team:staff_list",
    "gyms:branch_list",
    "gyms:activity",
    "modules:list",
    "spreadsheets:home",
    "memberapp:settings",
    "memberapp:places_admin",
    "frontdesk:tablets",
    "massage:type_list",
}


def current_gym(request):
    assignment = getattr(request, "assignment", None)
    if assignment is None:
        return {}
    is_manager = assignment.role in MANAGER_ROLES
    return {
        "nav_section": _nav_section(request),
        "gym": assignment.gym,
        "assignment": assignment,
        "role_is_owner": assignment.role in OWNER_ONLY,
        "role_is_manager": is_manager,
        # An owner with a receptionist is not shown the desk; one without is.
        "managers_at_desk": is_manager and gym_services.managers_work_desk(assignment.gym),
        "role_is_front_desk": assignment.role in FRONT_DESK_ROLES,
        "role_can_check_in": assignment.role in CHECK_IN_ROLES,
        "role_is_trainer": assignment.role == Role.TRAINER,
        "may_choose_branch": gym_session.may_choose_branch(request),
        "under_settings": is_manager
        and request.resolver_match is not None
        and request.resolver_match.view_name in SETTINGS_PAGES,
    }
