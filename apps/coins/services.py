"""
The wallet, the rewards coins buy, the message taps and the "Thank you" button
(decision 0053). How coins are earned is in earning.py.
"""

from dataclasses import dataclass
from datetime import date, timedelta

from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from apps.attendance.models import CheckIn
from apps.classes.models import PersonalSession
from apps.coins.earning import monday
from apps.coins.models import (
    CoinEntry,
    CoinReward,
    MessageTap,
    RewardClaim,
    Rule,
    TapReason,
    WeeklyPromise,
)
from apps.gyms.models import StaffAssignment
from apps.members.models import Member
from apps.members.services import InvalidDetails
from apps.people.models import Person

THANKS_COINS = 5
THANKS_WITHIN_DAYS = 7


# --- The wallet ------------------------------------------------------------------


def balance(person: Person) -> int:
    return CoinEntry.objects.filter(person=person).aggregate(total=Sum("coins"))["total"] or 0


def history(person: Person, limit: int = 50):
    return CoinEntry.objects.filter(person=person).select_related("gym")[:limit]


def earned_this_week(person: Person, today: date | None = None) -> int:
    start = monday(today or timezone.localdate())
    found = CoinEntry.objects.filter(person=person, earned_on__gte=start, coins__gt=0)
    return found.aggregate(total=Sum("coins"))["total"] or 0


@dataclass(frozen=True)
class Way:
    what: str
    coins: str
    limit: str = ""


# What the wallet page lists under "How to earn", from decision 0053.
MEMBER_WAYS = [
    Way("Check in at the gym", "10", "once a day"),
    Way("Come to a class", "10", "once a day"),
    Way("Train with a personal trainer", "10", "on top of the check-in"),
    Way("Keep your weekly promise", "10 per visit promised", "each week"),
    Way("4, 12 or 52 weeks in a row", "50, 150, 500"),
    Way("Your first visit", "20", "once"),
    Way("Come back after 3 weeks away", "20", "on your 2nd visit within 2 weeks"),
    Way("A friend you invited pays a month", "100", "5 friends a month"),
    Way("Your first visit after being invited", "50", "once"),
    Way("Check in with your crew within 30 minutes", "5", "once a day"),
    Way("Complete your profile", "20", "once"),
    Way("Visit in your birthday week", "20", "once a year"),
    Way("A coach confirms your personal record", "20", "once a week"),
    Way("Finish a challenge", "30", "post your entry before it closes"),
]
COACH_WAYS = [
    Way("A session with a client who checked in", "10", "no limit"),
    Way("A class you taught", "10 + 5 per person who came", "with other coaches: 10 + 2 each"),
    Way("The same client again within 30 days", "10", "once a month per client"),
    Way("A massage marked done", "10"),
    Way("A client taps Thank you after a session", "5", "once per session"),
    Way("A reliable week: 3+ sessions, none called off by you", "10"),
    Way("4, 12 or 52 reliable weeks in a row", "50, 150, 500"),
    Way("A client trains with you 4 weeks in a row", "20"),
]
DESK_WAYS = [
    Way("You messaged a member ending soon who renews", "20", "within 7 days"),
    Way("You messaged a lapsed member who renews", "60", "within 7 days"),
    Way("You messaged a quiet member who comes back", "30", "within 7 days"),
    Way("You registered a new member who pays", "40"),
    Way("A day pass you sold", "5"),
    Way("A card scanned at your desk", "2", "at most 50 a day"),
    Way("Close your shift with the cash exact", "10"),
    Way("A whole month of exact shifts (8 or more)", "50"),
]


# --- The weekly promise -----------------------------------------------------------


def promise_of(person: Person, today: date | None = None) -> WeeklyPromise | None:
    week = monday(today or timezone.localdate())
    return WeeklyPromise.objects.filter(
        person=person, from_week__lte=week + timedelta(days=7)
    ).first()


@transaction.atomic
def set_promise(person: Person, visits: int, today: date | None = None) -> WeeklyPromise:
    """A new promise counts from next Monday, so a week cannot be won by lowering it."""
    if visits not in (1, 2, 3, 4):
        raise InvalidDetails("visits", "out_of_range")
    today = today or timezone.localdate()
    starts = monday(today) + timedelta(days=7)
    first_ever = not WeeklyPromise.objects.filter(person=person).exists()
    if first_ever:
        starts = monday(today)  # the very first one counts this week
    WeeklyPromise.objects.filter(person=person, from_week=starts).delete()
    return WeeklyPromise.objects.create(person=person, visits=visits, from_week=starts)


# --- Rewards (set by the platform team) -------------------------------------------


def _require_platform(user) -> None:
    if not (user and user.is_authenticated and user.is_active and user.is_staff):
        raise PermissionDenied("Only the platform team can do this.")


def rewards_on_offer():
    return CoinReward.objects.filter(is_active=True)


@transaction.atomic
def add_reward(*, user, name: str, coins, description: str = "") -> CoinReward:
    _require_platform(user)
    name = " ".join((name or "").split())
    if not name:
        raise InvalidDetails("name", "required")
    try:
        coins = int(str(coins).replace(",", ""))
    except ValueError as error:
        raise InvalidDetails("coins", "invalid") from error
    if not 1 <= coins <= 1_000_000:
        raise InvalidDetails("coins", "invalid")
    return CoinReward.objects.create(
        name=name[:80],
        coins=coins,
        description=(description or "").strip()[:300],
        created_by=user.person,
    )


@transaction.atomic
def switch_reward(*, user, reward: CoinReward, on: bool) -> CoinReward:
    """Rewards are switched off, never deleted: claims point at them."""
    _require_platform(user)
    reward.is_active = on
    reward.save(update_fields=["is_active"])
    return reward


@transaction.atomic
def claim(person: Person, reward: CoinReward) -> RewardClaim:
    """Spend coins on a reward. The person shows the code at a gym's desk to get it."""
    Person.objects.select_for_update().filter(pk=person.pk).first()  # one claim at a time
    if not reward.is_active:
        raise InvalidDetails("reward", "not_available")
    if balance(person) < reward.coins:
        raise InvalidDetails("reward", "not_enough_coins")
    made = RewardClaim.objects.create(
        person=person, reward=reward, reward_name=reward.name, coins=reward.coins
    )
    CoinEntry.objects.create(
        person=person,
        coins=-reward.coins,
        rule=Rule.REWARD,
        source=f"claim:{made.id}",
        earned_on=timezone.localdate(),
        note=reward.name,
    )
    return made


def open_claims(person: Person):
    return RewardClaim.objects.filter(
        person=person, handed_over_at__isnull=True, cancelled_at__isnull=True
    )


@transaction.atomic
def cancel_claim(person: Person, made: RewardClaim) -> RewardClaim:
    """Changed your mind before it was handed over: the coins come back."""
    if made.person_id != person.id or made.handed_over_at or made.cancelled_at:
        raise InvalidDetails("claim", "not_open")
    made.cancelled_at = timezone.now()
    made.save(update_fields=["cancelled_at"])
    CoinEntry.objects.create(
        person=person,
        coins=made.coins,
        rule=Rule.REWARD_RETURNED,
        source=f"claim:{made.id}",
        earned_on=timezone.localdate(),
        note=made.reward_name,
    )
    return made


def claim_for_code(code: str) -> RewardClaim | None:
    code = "".join(ch for ch in (code or "").upper() if ch.isalnum())
    return RewardClaim.objects.filter(code=code).select_related("person").first() if code else None


@transaction.atomic
def hand_over(*, by: StaffAssignment, made: RewardClaim) -> RewardClaim:
    """The desk hands the reward over and says so. Once."""
    if not by.is_active:
        raise PermissionDenied
    if made.handed_over_at or made.cancelled_at:
        raise InvalidDetails("claim", "not_open")
    made.handed_over_at = timezone.now()
    made.handed_over_by = by.person
    made.handed_over_gym = by.gym
    made.save(update_fields=["handed_over_at", "handed_over_by", "handed_over_gym"])
    return made


def claims_for_platform(limit: int = 100):
    return RewardClaim.objects.select_related("person", "handed_over_gym")[:limit]


# --- Message taps -----------------------------------------------------------------


@transaction.atomic
def record_tap(*, by: StaffAssignment, member: Member, reason: str) -> MessageTap:
    """Written before WhatsApp or SMS opens, so a renewal afterwards can be credited."""
    if not by.is_active or member.gym_id != by.gym_id:
        raise PermissionDenied
    if reason not in TapReason.values:
        reason = TapReason.QUIET
    return MessageTap.objects.create(gym=by.gym, member=member, by=by.person, reason=reason)


# --- "Thank you" after a session --------------------------------------------------


def sessions_to_thank(member: Member, today: date | None = None) -> list[PersonalSession]:
    """This week's held sessions with a coach, after the member checked in that day."""
    today = today or timezone.localdate()
    sessions = list(
        PersonalSession.objects.for_gym(member.gym)
        .filter(
            member=member,
            cancelled_at__isnull=True,
            held_on__range=(today - timedelta(days=THANKS_WITHIN_DAYS), today),
        )
        .select_related("trainer__staff__person")
        .order_by("-held_on")
    )
    came = set(
        CheckIn.objects.for_gym(member.gym)
        .filter(member=member, checked_in_on__in=[s.held_on for s in sessions])
        .values_list("checked_in_on", flat=True)
    )
    thanked = set(
        CoinEntry.objects.filter(
            rule=Rule.THANKS, source__in=[f"pt:{s.id}" for s in sessions]
        ).values_list("source", flat=True)
    )
    for s in sessions:
        s.thanked = f"pt:{s.id}" in thanked
    return [s for s in sessions if s.held_on in came]


@transaction.atomic
def thank(member: Member, session: PersonalSession, today: date | None = None) -> CoinEntry:
    """The client says thank you; the system pays the coach 5 coins, once per session."""
    if session.id not in {s.id for s in sessions_to_thank(member, today)}:
        raise InvalidDetails("session", "not_found")
    coach = session.trainer.staff.person
    entry, _ = CoinEntry.objects.get_or_create(
        person=coach,
        rule=Rule.THANKS,
        source=f"pt:{session.id}",
        defaults={
            "coins": THANKS_COINS,
            "gym": member.gym,
            "earned_on": timezone.localdate(),
            "note": member.full_name,
        },
    )
    return entry
