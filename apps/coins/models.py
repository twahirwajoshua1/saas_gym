"""
Coins. The wallet is a list of entries, never a stored balance: the balance is
their sum. Entries are permanent (enforced in the database); a mistake is put
right by a reversing entry that points at the one it cancels.

CoinEntry, CoinReward, RewardClaim and WeeklyPromise belong to a person, not to
a gym (one wallet across every gym the person uses), like Person itself. Only
the person sees their wallet. MessageTap belongs to a gym and has both locks.
"""

import secrets
import uuid

from django.db import models
from django.utils import timezone

from apps.gyms.models import Gym, GymOwnedModel
from apps.members.models import Member
from apps.people.models import Person


class Rule(models.TextChoices):
    # Members
    CHECK_IN = "check_in", "Check-in at the gym"
    CLASS = "class", "Class attended"
    TRAINER_SESSION = "pt", "Session with a personal trainer"
    WEEK_KEPT = "week_kept", "Weekly promise kept"
    STREAK = "streak", "Weeks in a row"
    FIRST_VISIT = "first_visit", "First visit ever"
    BACK = "back", "Back after three weeks away"
    INVITED_FRIEND_PAID = "invite_paid", "A friend you invited paid a month"
    INVITED_FIRST_VISIT = "invited_visit", "First visit after being invited"
    CREW = "crew", "Trained with your crew"
    PROFILE = "profile", "Profile completed"
    BIRTHDAY = "birthday", "Visit in your birthday week"
    RECORD = "record", "Personal record confirmed by a coach"
    CHALLENGE = "challenge", "Challenge finished"
    # Coaches and massage therapists
    COACH_SESSION = "coach_session", "Session with a client who came"
    CLASS_TAUGHT = "class_taught", "Class taught"
    CLIENT_AGAIN = "client_again", "Client booked again within 30 days"
    MASSAGE = "massage", "Massage given"
    THANKS = "thanks", "A client said thank you"
    RELIABLE_WEEK = "reliable_week", "Reliable week"
    RELIABLE_RUN = "reliable_run", "Reliable weeks in a row"
    CLIENT_RUN = "client_run", "A client trained with you 4 weeks in a row"
    # Receptionists
    RENEWED_AFTER_MESSAGE = "renewed", "Member renewed after your message"
    LAPSED_BACK = "lapsed_back", "Lapsed member renewed after your message"
    QUIET_BACK = "quiet_back", "Quiet member came back after your message"
    NEW_MEMBER = "new_member", "New member registered and paid"
    DAY_PASS = "day_pass", "Day pass sold"
    DESK_SCAN = "desk_scan", "Card scanned at your desk"
    CLEAN_SHIFT = "clean_shift", "Shift closed with the cash exact"
    CLEAN_MONTH = "clean_month", "A month of exact shifts"
    # Spending and corrections
    REWARD = "reward", "Reward taken"
    REWARD_RETURNED = "reward_back", "Reward cancelled, coins returned"
    REVERSAL = "reversal", "Correction"


class CoinEntry(models.Model):
    person = models.ForeignKey(Person, on_delete=models.PROTECT, related_name="coin_entries")
    coins = models.IntegerField()  # negative when spent or reversed
    rule = models.CharField(max_length=14, choices=Rule.choices)
    # What earned it, e.g. "checkin:812". With the rule and person, never twice.
    source = models.CharField(max_length=80)
    gym = models.ForeignKey(Gym, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    earned_on = models.DateField()
    note = models.CharField(max_length=200, blank=True)
    reverses = models.OneToOneField(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="reversed_by"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-earned_on", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["person", "rule", "source"], name="coins_earned_once_per_source"
            )
        ]
        indexes = [models.Index(fields=["person", "earned_on"])]

    def __str__(self):
        return f"{self.coins:+d} {self.get_rule_display()}"


class CoinReward(models.Model):
    """Something coins can buy, set by the platform team (decision 0053)."""

    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    name = models.CharField(max_length=80)
    description = models.CharField(max_length=300, blank=True)
    coins = models.PositiveIntegerField()
    is_active = models.BooleanField(default=True)
    created_by = models.ForeignKey(Person, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["coins", "name"]

    def __str__(self):
        return f"{self.name} ({self.coins} coins)"


def _claim_code() -> str:
    alphabet = "ACDEFGHJKLMNPQRTUVWXY34679"  # no look-alikes
    return "".join(secrets.choice(alphabet) for _ in range(6))


class RewardClaim(models.Model):
    """A reward bought with coins, handed over at a gym's desk."""

    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    person = models.ForeignKey(Person, on_delete=models.PROTECT, related_name="reward_claims")
    reward = models.ForeignKey(CoinReward, on_delete=models.PROTECT, related_name="claims")
    reward_name = models.CharField(max_length=80)
    coins = models.PositiveIntegerField()
    code = models.CharField(max_length=6, unique=True, default=_claim_code)
    claimed_at = models.DateTimeField(default=timezone.now)
    handed_over_at = models.DateTimeField(null=True, blank=True)
    handed_over_by = models.ForeignKey(
        Person, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    handed_over_gym = models.ForeignKey(
        Gym, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    cancelled_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-claimed_at"]

    def __str__(self):
        return f"{self.reward_name} · {self.code}"


class WeeklyPromise(models.Model):
    """How many visits a week the person promises (1 to 4). The latest one counts."""

    person = models.ForeignKey(Person, on_delete=models.PROTECT, related_name="+")
    visits = models.PositiveSmallIntegerField()
    from_week = models.DateField()  # a Monday
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-from_week", "-id"]

    def __str__(self):
        return f"{self.visits} a week from {self.from_week}"


class TapReason(models.TextChoices):
    ENDING = "ending", "Membership ending soon"
    LAPSED = "lapsed", "Membership ended"
    QUIET = "quiet", "Not seen for a while"
    BIRTHDAY = "birthday", "Birthday"


class MessageTap(GymOwnedModel):
    """
    A staff member opened WhatsApp or SMS to a member. Recorded before the app
    opens, so a renewal or a return afterwards can be credited to whoever
    messaged last. It does not prove the message was sent; the renewal does.
    """

    member = models.ForeignKey(Member, on_delete=models.PROTECT, related_name="+")
    by = models.ForeignKey(Person, on_delete=models.PROTECT, related_name="+")
    reason = models.CharField(max_length=10, choices=TapReason.choices)
    at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-at"]
        indexes = [models.Index(fields=["member", "at"])]

    def __str__(self):
        return f"{self.get_reason_display()} at {self.at:%Y-%m-%d %H:%M}"
