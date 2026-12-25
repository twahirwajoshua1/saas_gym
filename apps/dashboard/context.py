"""One line at the top of the owner's pages about the gym's plan, when there is something to say."""

from apps.dashboard import services
from apps.gyms import plans as gym_plans
from apps.gyms.permissions import MANAGER_ROLES


def plan_notice(request):
    gym = getattr(request, "gym", None)
    assignment = getattr(request, "assignment", None)
    if gym is None or assignment is None or assignment.role not in MANAGER_ROLES:
        return {}
    s = gym_plans.standing(gym)
    if s.state == gym_plans.NO_PLAN:
        return {}
    if s.is_limited:
        return {"plan_notice": {"kind": "limited"}}
    if s.reminder_due:
        return {"plan_notice": {"kind": "ending", "days": s.days_left, "state": s.state}}
    usage = services.plan_usage(gym)
    if usage.over_limit and usage.next_plan:
        return {"plan_notice": {"kind": "grown", "next": usage.next_plan.name}}
    return {}
