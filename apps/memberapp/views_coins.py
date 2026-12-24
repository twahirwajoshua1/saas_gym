"""The member's coins (decision 0053): wallet, weekly promise, rewards, Thank you."""

from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect
from django.utils import timezone
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy
from django.views.decorators.http import require_http_methods

from apps.coins import services as coins
from apps.memberapp.views import _member_for_token, _portal
from apps.members.services import InvalidDetails

ERRORS = {
    ("reward", "not_enough_coins"): gettext_lazy("Not enough coins for this reward yet."),
    ("reward", "not_available"): gettext_lazy("This reward is no longer offered."),
    ("claim", "not_open"): gettext_lazy("This reward was already handed over."),
    ("visits", "out_of_range"): gettext_lazy("Choose 1 to 4 visits a week."),
    ("session", "not_found"): gettext_lazy("This session cannot be thanked any more."),
}


@require_http_methods(["GET", "POST"])
def coins_page(request, token):
    member = _member_for_token(token)
    person = member.person
    if request.method == "POST":
        action = request.POST.get("action")
        try:
            if action == "promise":
                coins.set_promise(person, int(request.POST.get("visits", "0") or 0))
                messages.success(request, _("Promise saved."))
            elif action == "claim":
                reward = get_object_or_404(
                    coins.rewards_on_offer(), public_id=request.POST.get("reward")
                )
                made = coins.claim(person, reward)
                messages.success(
                    request,
                    _("Done. Show code %(code)s at the desk to get it.") % {"code": made.code},
                )
            elif action == "cancel":
                made = get_object_or_404(
                    coins.open_claims(person), public_id=request.POST.get("claim")
                )
                coins.cancel_claim(person, made)
                messages.success(request, _("Cancelled. Your coins are back."))
            elif action == "thanks":
                session = next(
                    (
                        s
                        for s in coins.sessions_to_thank(member)
                        if str(s.public_id) == request.POST.get("session")
                    ),
                    None,
                )
                if session is None:
                    raise InvalidDetails("session", "not_found")
                coins.thank(member, session)
                messages.success(request, _("Thank you sent. Your coach gets 5 coins."))
        except (InvalidDetails, ValueError) as problem:
            key = (getattr(problem, "field", ""), getattr(problem, "reason", ""))
            messages.error(request, ERRORS.get(key, _("That did not work. Try again.")))
        return redirect("memberapp:coins", token=token)

    today = timezone.localdate()
    promise = coins.promise_of(person, today)
    return _portal(
        request,
        "memberapp/coins.html",
        member,
        "offers",
        balance=coins.balance(person),
        this_week=coins.earned_this_week(person, today),
        entries=coins.history(person, 30),
        rewards=coins.rewards_on_offer(),
        claims=coins.open_claims(person),
        ways=coins.MEMBER_WAYS,
        promise=promise,
        to_thank=coins.sessions_to_thank(member, today),
    )
