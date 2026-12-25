"""
Coins for staff (decision 0053): their own wallet, handing a reward over at the
desk, and recording a message tap before WhatsApp or SMS opens.
"""

from django.contrib import messages
from django.http import HttpResponseBadRequest, HttpResponseRedirect
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy
from django.views.decorators.http import require_http_methods, require_POST

from apps.coins import services as coins
from apps.gyms.models import Role
from apps.gyms.permissions import FRONT_DESK_ROLES
from apps.gyms.tenancy import gym_required
from apps.members.models import Member
from apps.members.services import InvalidDetails

CLAIM_ERRORS = {
    ("claim", "not_open"): gettext_lazy("This reward was already handed over or cancelled."),
    ("reward", "not_enough_coins"): gettext_lazy("Not enough coins for this reward."),
    ("reward", "not_available"): gettext_lazy("This reward is no longer offered."),
}


@gym_required()
@require_http_methods(["GET", "POST"])
def my_coins(request):
    """Every staff member's own wallet: the same one as when they train as a member."""
    person = request.assignment.person
    if request.method == "POST":
        try:
            if request.POST.get("action") == "claim":
                reward = get_object_or_404(
                    coins.rewards_on_offer(), public_id=request.POST.get("reward")
                )
                made = coins.claim(person, reward)
                messages.success(
                    request,
                    _("Done. Show code %(code)s at a gym's desk to get it.") % {"code": made.code},
                )
            elif request.POST.get("action") == "cancel":
                made = get_object_or_404(
                    coins.open_claims(person), public_id=request.POST.get("claim")
                )
                coins.cancel_claim(person, made)
                messages.success(request, _("Cancelled. Your coins are back."))
        except InvalidDetails as problem:
            messages.error(
                request, CLAIM_ERRORS.get((problem.field, problem.reason), _("Not possible."))
            )
        return redirect("frontdesk:my_coins")
    role = request.assignment.role
    ways = coins.COACH_WAYS if role == Role.TRAINER else coins.DESK_WAYS
    if role in (Role.OWNER, Role.BRANCH_MANAGER):
        ways = coins.DESK_WAYS + coins.COACH_WAYS
    return render(
        request,
        "frontdesk/my_coins.html",
        {
            "balance": coins.balance(person),
            "this_week": coins.earned_this_week(person),
            "entries": coins.history(person),
            "rewards": coins.rewards_on_offer(),
            "claims": coins.open_claims(person),
            "ways": ways,
            "member_ways": coins.MEMBER_WAYS,
        },
    )


@gym_required(*FRONT_DESK_ROLES)
@require_http_methods(["GET", "POST"])
def reward_hand_over(request):
    """Someone shows a reward code: see what it is, then hand it over."""
    code = (request.POST or request.GET).get("code", "")
    found = coins.claim_for_code(code) if code else None
    if request.method == "POST" and found and request.POST.get("action") == "hand_over":
        try:
            coins.hand_over(by=request.assignment, made=found)
        except InvalidDetails as problem:
            messages.error(request, CLAIM_ERRORS.get((problem.field, problem.reason)))
        else:
            messages.success(
                request,
                _("Handed over: %(what)s to %(who)s.")
                % {"what": found.reward_name, "who": found.person.full_name},
            )
            return redirect("frontdesk:reward_hand_over")
    return render(
        request,
        "frontdesk/reward_hand_over.html",
        {"code": code, "found": found, "looked": bool(code)},
    )


@gym_required()
@require_POST
def message_tap(request, public_id):
    """
    Record that this staff member is about to message or call a member, then
    open WhatsApp, SMS or the phone. Only those kinds of address are followed.
    """
    target = request.POST.get("to", "")
    if not target.startswith(("https://wa.me/", "sms:", "tel:")):
        return HttpResponseBadRequest("Only WhatsApp, SMS or a call.")
    member = get_object_or_404(Member.objects.for_gym(request.gym), public_id=public_id)
    coins.record_tap(by=request.assignment, member=member, reason=request.POST.get("reason", ""))
    return _OpenApp(target)


class _OpenApp(HttpResponseRedirect):
    """A redirect that may open WhatsApp, the SMS app or the phone's dialler."""

    allowed_schemes = ["https", "sms", "tel"]
