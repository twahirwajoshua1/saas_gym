"""
Which applications and features each plan gives. Decision 0061.

Every plan has what a gym needs every day: members, check-in, booking all its
services, invoices, payments and receipts, renewal reminders, coins and
referrals, the general dashboard, companies with contracts, and the
community (which belongs to the members, not the gym).

Standard adds sales and growth (the lead list) and the shop and stock.
Premium adds the advanced dashboard, the full CRM and class analytics.

When a gym has not paid, it keeps only what keeps people moving through the
door and money recorded: check-in, members, payments and receipts. Members'
own pages keep working, so a gym's customers are never punished for the
gym's bill.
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

# Kept while unpaid. Classes, companies and community stay so members, and
# company employees at the door, are not stuck because of the gym's bill.
WHILE_UNPAID = {
    c.GYM_OPERATIONS,
    c.ATTENDANCE_ACCESS,
    c.PAYMENTS_FINANCE,
    c.TRAINING_CLASSES,
    c.CORPORATE_WELLNESS,
    c.COMMUNITY,
}

# Features inside an application that come with a higher plan.
LEAD_LIST = "lead_list"
CRM = "crm"
ADVANCED_DASHBOARD = "advanced_dashboard"
CLASS_ANALYTICS = "class_analytics"
SHOP = "shop"

FEATURES = {
    LEAD_LIST: Plan.STANDARD,
    SHOP: Plan.STANDARD,
    CRM: Plan.PREMIUM,
    ADVANCED_DASHBOARD: Plan.PREMIUM,
    CLASS_ANALYTICS: Plan.PREMIUM,
}


def plan_allows(gym: Gym, code: str) -> bool:
    """Does today's standing let this application run? No plan means yes."""
    s = gym_plans.standing(gym)
    if s.state == gym_plans.NO_PLAN:
        return True
    if s.is_limited:
        return code in WHILE_UNPAID
    return code in MODULES[s.working_plan.code]


def why_off(gym: Gym, code: str) -> str | None:
    """'unpaid' or 'plan' when the plan is what stops it; None otherwise."""
    s = gym_plans.standing(gym)
    if s.state == gym_plans.NO_PLAN:
        return None
    if s.is_limited and code not in WHILE_UNPAID:
        return "unpaid"
    if not s.is_limited and code not in MODULES[s.working_plan.code]:
        return "plan"
    return None


def has_feature(gym: Gym, feature: str) -> bool:
    return gym_plans.has_plan_at_least(gym, FEATURES[feature])


def plan_for_feature(feature: str) -> gym_plans.PlanInfo:
    return gym_plans.PLANS[FEATURES[feature]]
