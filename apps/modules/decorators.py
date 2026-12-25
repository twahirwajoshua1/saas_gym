"""
Protects a screen so it only works for gyms that have switched an application on.

Use it under @gym_required, which is what sets `request.gym`:

    @gym_required()
    @module_required(PAYMENTS_FINANCE)
    def payments_home(request): ...

When the gym's plan is what keeps the screen closed, people get a plain page
saying so (and, for the owner, what to do) instead of a locked door.
"""

from functools import wraps

from django.core.exceptions import PermissionDenied
from django.shortcuts import render

from apps.gyms import plans as gym_plans
from apps.modules import plans, services


def plan_page(request, reason: str, wanted=None):
    """The page shown in place of a screen the plan does not open today."""
    return render(
        request,
        "modules/plan_closed.html",
        {"reason": reason, "wanted": wanted},
        status=402 if reason == "unpaid" else 403,
    )


def module_required(code: str):
    module = services.get_module(code)

    def decorator(view):
        @wraps(view)
        def wrapped(request, *args, **kwargs):
            if not services.is_enabled(request.gym, code):
                reason = plans.why_off(request.gym, code)
                if reason and services.is_switched_on(request.gym, code):
                    return plan_page(request, reason)
                raise PermissionDenied(f"{module.name} is not switched on for this gym.")
            return view(request, *args, **kwargs)

        return wrapped

    return decorator


def feature_required(feature: str):
    """A screen that comes with a higher plan, such as the full CRM."""

    def decorator(view):
        @wraps(view)
        def wrapped(request, *args, **kwargs):
            if not plans.has_feature(request.gym, feature):
                reason = "unpaid" if gym_plans.standing(request.gym).is_limited else "plan"
                return plan_page(request, reason, plans.plan_for_feature(feature))
            return view(request, *args, **kwargs)

        return wrapped

    return decorator


def paid_required(view):
    """A screen that rests while the gym's plan is unpaid, such as the dashboard."""

    @wraps(view)
    def wrapped(request, *args, **kwargs):
        if gym_plans.standing(request.gym).is_limited:
            return plan_page(request, "unpaid")
        return view(request, *args, **kwargs)

    return wrapped
