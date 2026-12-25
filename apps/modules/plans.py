"""
Which applications and features each plan gives. Decision 0061.

Every plan has what a gym needs every day: members, check-in, booking all its
services, invoices, payments and receipts, renewal reminders, coins and
referrals, the general dashboard, companies with contracts, and the
community (which belongs to the members, not the gym).

Standard adds sales and growth (the lead list) and the shop and stock.
Premium adds the advanced dashboard, the full CRM and class analytics.

When a gym has not paid, its members notice nothing: every application the
plan had stays on, because members are never stuck at any step because of the
gym's bill (Joshua, 2026-12-25). What rests are the owner's and staff's own
tools: the dashboards and reports, the list of people who asked, the desk's
follow-up list and every Standard or Premium extra. Check-in, members,
payments and receipts keep working. Taking everything away is a decision the
platform makes by suspending a gym, never something a missed payment does.
"""

from apps.gyms import plans as gym_plans
from apps.gyms.models import Gym, Plan
from apps.modules import catalog as c

EVERY_PLAN = {
    c.GYM_OPERATIONS,
    c.PAYMENTS_FINANCE,
    c.ATTENDANCE_ACCESS,
    c.BUSINESS_INTELLIGENCE,
    c.RETENTION_LOYALTY,
    c.TRAINING_CLASSES,
    c.CORPORATE_WELLNESS,
    c.COMMUNITY,
}
STANDARD_UP = EVERY_PLAN | {c.SALES_GROWTH, c.INVENTORY_MAINTENANCE}

MODULES = {
    Plan.BASIC: EVERY_PLAN,
    Plan.STANDARD: STANDARD_UP,
    Plan.PREMIUM: STANDARD_UP,
}

# Features inside an application that come with a higher plan.
LEAD_LIST = "lead_list"
CRM = "crm"
ADVANCED_DASHBOARD = "advanced_dashboard"
CLASS_ANALYTICS = "class_analytics"
SHOP = "shop"
CONNECTIONS = "connections"

FEATURES = {
    LEAD_LIST: Plan.STANDARD,
    SHOP: Plan.STANDARD,
    CONNECTIONS: Plan.STANDARD,
    CRM: Plan.PREMIUM,
    ADVANCED_DASHBOARD: Plan.PREMIUM,
    CLASS_ANALYTICS: Plan.PREMIUM,
}


def plan_allows(gym: Gym, code: str) -> bool:
    """Does today's standing let this application run? No plan means yes."""
    s = gym_plans.standing(gym)
    if s.state == gym_plans.NO_PLAN:
        return True
    # Unpaid: everything the plan had stays on for the members.
    plan = s.plan if s.is_limited else s.working_plan
    return code in MODULES[plan.code]


def why_off(gym: Gym, code: str) -> str | None:
    """'unpaid' or 'plan' when the plan is what stops it; None otherwise."""
    s = gym_plans.standing(gym)
    if s.state == gym_plans.NO_PLAN:
        return None
    plan = s.plan if s.is_limited else s.working_plan
    return None if code in MODULES[plan.code] else "plan"


def staff_tools_resting(gym: Gym) -> bool:
    """While the plan is unpaid, the owner's and staff's own tools rest; members' never do."""
    return gym_plans.standing(gym).is_limited


def has_feature(gym: Gym, feature: str) -> bool:
    return gym_plans.has_plan_at_least(gym, FEATURES[feature])


def plan_for_feature(feature: str) -> gym_plans.PlanInfo:
    return gym_plans.PLANS[FEATURES[feature]]
