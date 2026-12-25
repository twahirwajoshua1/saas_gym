"""
What a gym pays Gym OS, and what it gets. Decision 0061.

    Basic     75,000 RWF a month   up to 100 members   one branch
    Standard 100,000 RWF a month   up to 200 members   several branches
    Premium  150,000 RWF a month   no member limit     several branches

- A new gym gets one free month of Premium.
- A year costs ten months (two months free).
- Paid time is never cut short. The day after it ends (no grace days) the gym
  drops to "limited": check-in, members and taking payments with receipts keep
  working, so nobody is stuck at the door and no cash goes unrecorded; the
  rest pauses until the gym pays. Nothing is deleted.
- Passing the member limit never turns anybody away: the owner is told and
  offered the next plan.

Which applications each plan switches on lives in apps/modules/plans.py,
because the applications are defined there.
"""

from dataclasses import dataclass
from datetime import date, timedelta

from django.db import transaction
from django.utils import timezone

from apps.audit import services as audit
from apps.gyms.models import Branch, Gym, Plan, PlanPayment, PlanPaymentReversal, Subscription
from apps.people.models import Person

TRIAL_DAYS = 30
YEAR_MONTHS = 12
YEAR_PRICE_MONTHS = 10
REMIND_DAYS = (7, 3, 1)


@dataclass(frozen=True)
class PlanInfo:
    code: str
    name: str
    monthly_price: int
    member_limit: int | None
    several_branches: bool
    rank: int

    @property
    def yearly_price(self) -> int:
        return self.monthly_price * YEAR_PRICE_MONTHS


PLANS = {
    Plan.BASIC: PlanInfo(Plan.BASIC, "Basic", 75_000, 100, False, 1),
    Plan.STANDARD: PlanInfo(Plan.STANDARD, "Standard", 100_000, 200, True, 2),
    Plan.PREMIUM: PlanInfo(Plan.PREMIUM, "Premium", 150_000, None, True, 3),
}
ORDER = [PLANS[Plan.BASIC], PLANS[Plan.STANDARD], PLANS[Plan.PREMIUM]]


class PlanProblem(ValueError):
    """Something about a plan or a plan payment cannot be done."""


# --- Which plan suits a gym -----------------------------------------------------


def suggest_plan(members: int) -> str:
    """The smallest plan whose limit fits this many members."""
    for info in ORDER:
        if info.member_limit is None or members <= info.member_limit:
            return info.code
    return Plan.PREMIUM


def next_plan(code: str) -> PlanInfo | None:
    rank = PLANS[code].rank
    return next((p for p in ORDER if p.rank == rank + 1), None)


# --- Where a gym stands ---------------------------------------------------------

TRIAL, PAID, LIMITED, NO_PLAN = "trial", "paid", "limited", "no_plan"


@dataclass(frozen=True)
class Standing:
    """Where a gym stands with Gym OS today. Built by `standing(gym)`."""

    state: str  # TRIAL, PAID, LIMITED or NO_PLAN
    plan: PlanInfo | None  # the plan they pay for (None without a plan)
    working_plan: PlanInfo | None  # what they get today: Premium in the trial
    ends_on: date | None  # last day of the trial or of paid time
    days_left: int | None

    @property
    def is_limited(self) -> bool:
        return self.state == LIMITED

    @property
    def reminder_due(self) -> bool:
        """Owners are reminded in the last week, and loudest on 7, 3 and 1 days."""
        return self.days_left is not None and 0 <= self.days_left <= max(REMIND_DAYS)


def paid_until(gym: Gym) -> date | None:
    """The last day paid for, from the payments that were not reversed."""
    row = (
        PlanPayment.objects.for_gym(gym)
        .filter(reversal__isnull=True)
        .order_by("-covers_to")
        .values_list("covers_to", flat=True)
        .first()
    )
    return row


def standing(gym: Gym, today: date | None = None) -> Standing:
    today = today or timezone.localdate()
    sub = Subscription.objects.filter(gym=gym).first()
    if sub is None:
        return Standing(NO_PLAN, None, None, None, None)
    plan = PLANS[sub.plan]
    paid = paid_until(gym)
    known = [d for d in (paid, sub.trial_ends_on) if d is not None]
    covered = max(known) if known else None
    if sub.trial_ends_on is not None and sub.trial_ends_on >= today:
        # In the free month. Paying during it adds time after it, so the
        # reminders count to the end of everything covered.
        return Standing(TRIAL, plan, PLANS[Plan.PREMIUM], covered, (covered - today).days)
    if paid is not None and paid >= today:
        return Standing(PAID, plan, plan, paid, (paid - today).days)
    return Standing(LIMITED, plan, None, covered, None)


def working_rank(gym: Gym) -> int | None:
    """How much of the product the gym has today: 1-3, 0 when limited, None without a plan."""
    s = standing(gym)
    if s.state == NO_PLAN:
        return None
    if s.is_limited:
        return 0
    return s.working_plan.rank


def has_plan_at_least(gym: Gym, code: str) -> bool:
    """Has the gym got this plan's features today? A gym without a plan keeps everything."""
    rank = working_rank(gym)
    return rank is None or rank >= PLANS[code].rank


def may_add_branch(gym: Gym, active_branches: int) -> bool:
    """Basic is for one place. A gym without a plan keeps everything."""
    sub = Subscription.objects.filter(gym=gym).first()
    if sub is None:
        return True
    if standing(gym).state == TRIAL:
        return True
    return PLANS[sub.plan].several_branches or active_branches < 1


# --- Changes, made by the platform side -----------------------------------------


@transaction.atomic
def start(
    *, gym: Gym, members: int | None, actor: Person | None, today: date | None = None
) -> Subscription:
    """Give a new gym its free month, with the plan that fits its size afterwards."""
    if Subscription.objects.filter(gym=gym).exists():
        raise PlanProblem("This gym already has a plan.")
    today = today or timezone.localdate()
    plan = suggest_plan(members or 0)
    sub = Subscription.objects.create(
        gym=gym,
        plan=plan,
        trial_ends_on=today + timedelta(days=TRIAL_DAYS - 1),
        members_at_signup=members,
    )
    audit.record(
        action="plan.started",
        summary=f"{gym.name} started a free month; {PLANS[plan].name} afterwards",
        gym=gym,
        actor=actor,
        target=gym,
        details={"plan": plan, "members": members},
    )
    return sub


@transaction.atomic
def change_plan(*, gym: Gym, plan: str, actor: Person) -> Subscription:
    """Move a gym to another plan from today. Time already paid for is kept."""
    if plan not in PLANS:
        raise PlanProblem("Choose Basic, Standard or Premium.")
    sub = Subscription.objects.filter(gym=gym).first()
    if sub is None:
        sub = Subscription.objects.create(gym=gym, plan=plan)
    elif sub.plan == plan:
        return sub
    branches = Branch.objects.for_gym(gym).filter(is_active=True).count()
    if not PLANS[plan].several_branches and branches > 1:
        raise PlanProblem(f"Basic is for one branch; this gym has {branches}.")
    old = sub.plan
    sub.plan = plan
    sub.save(update_fields=["plan", "updated_at"])
    audit.record(
        action="plan.changed",
        summary=f"{gym.name} moved to {PLANS[plan].name}",
        gym=gym,
        actor=actor,
        target=gym,
        details={"from": old, "to": plan},
    )
    return sub


def price_for(plan: str, months: int) -> int:
    info = PLANS[plan]
    return info.yearly_price if months == YEAR_MONTHS else info.monthly_price * months


def _add_months(day: date, months: int) -> date:
    """The same day `months` later (the last day of the month if it has fewer days)."""
    month = day.month - 1 + months
    year, month = day.year + month // 12, month % 12 + 1
    for d in (day.day, 30, 29, 28):
        try:
            return date(year, month, d)
        except ValueError:
            continue
    raise AssertionError("unreachable")


@transaction.atomic
def record_payment(
    *,
    gym: Gym,
    months: int,
    method: str,
    reference: str,
    actor: Person,
    amount: int | None = None,
    today: date | None = None,
) -> PlanPayment:
    """
    Record money the gym paid Gym OS for its plan. The new time starts the day
    after the time already paid (or the free month) ends, so paying early never
    loses a day; a gym that had dropped to limited starts again from today.
    """
    sub = Subscription.objects.select_for_update().filter(gym=gym).first()
    if sub is None:
        raise PlanProblem("Give the gym a plan first.")
    if months not in (1, 3, 6, YEAR_MONTHS):
        raise PlanProblem("Pay for 1, 3, 6 or 12 months.")
    if method not in ("momo", "bank"):
        raise PlanProblem("Choose mobile money or bank transfer.")
    reference = " ".join((reference or "").split())
    if not reference:
        raise PlanProblem("Write the mobile money or bank reference.")
    today = today or timezone.localdate()
    expected = price_for(sub.plan, months)
    amount = expected if amount is None else amount
    if amount <= 0:
        raise PlanProblem("The amount must be more than zero.")

    already = [d for d in (paid_until(gym), sub.trial_ends_on) if d and d >= today]
    starts = max(already) + timedelta(days=1) if already else today
    ends = _add_months(starts, months) - timedelta(days=1)
    payment = PlanPayment.objects.create(
        gym=gym,
        plan=sub.plan,
        months=months,
        amount=amount,
        method=method,
        reference=reference[:80],
        covers_from=starts,
        covers_to=ends,
        recorded_by=actor,
    )
    audit.record(
        action="plan.paid",
        summary=f"{gym.name} paid {amount:,} RWF: {PLANS[sub.plan].name} to {ends:%d %b %Y}",
        gym=gym,
        actor=actor,
        target=payment,
        details={"months": months, "expected": expected, "amount": amount, "method": method},
    )
    return payment


@transaction.atomic
def reverse_payment(*, payment: PlanPayment, reason: str, actor: Person) -> PlanPaymentReversal:
    """Undo a payment recorded by mistake. The payment stays, marked as reversed."""
    reason = " ".join((reason or "").split())
    if not reason:
        raise PlanProblem("Say why this payment is being reversed.")
    if PlanPaymentReversal.objects.filter(payment=payment).exists():
        raise PlanProblem("This payment was already reversed.")
    reversal = PlanPaymentReversal.objects.create(
        gym=payment.gym, payment=payment, reason=reason[:300], recorded_by=actor
    )
    audit.record(
        action="plan.payment_reversed",
        summary=f"A plan payment of {payment.amount:,} RWF was reversed: {reason[:100]}",
        gym=payment.gym,
        actor=actor,
        target=payment,
        details={"reason": reason[:300]},
    )
    return reversal


def payments(gym: Gym):
    return PlanPayment.objects.for_gym(gym).select_related("reversal")
