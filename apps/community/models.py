"""
Community tables. **None of these belongs to one gym.** They are shared across
the country and hold only what a person chose to share (a username, a photo,
posts). They never copy a phone number, an email address, a payment, a
membership or a card link: `tests/test_community_boundary.py` checks that.

The two bridges to gym data are `GymLink` (which gyms this person trains at)
and, later, `WeekTally` (which days they visited which gym).
"""

import uuid

from django.db import models

from apps.gyms.models import Gym
from apps.people.models import Person


class ProfileKind(models.TextChoices):
    MEMBER = "member", "Member"
    TRAINER = "trainer", "Coach"


class Profile(models.Model):
    """
    Who somebody is in the community. A person has one member profile and, if
    they are also a trainer, a separate trainer profile: a trainer is always a
    trainer and the two are never merged.
    """

    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    person = models.ForeignKey(Person, on_delete=models.PROTECT, related_name="+")
    kind = models.CharField(max_length=7, choices=ProfileKind.choices)

    # Chosen on the first visit. Empty until then.
    username = models.CharField(max_length=30, unique=True, null=True, blank=True)  # noqa: DJ001
    photo = models.BinaryField(null=True, blank=True)
    about = models.CharField(max_length=150, blank=True)

    # Copied from the gym's record (or asked on the first visit), only to apply
    # the under-18 rule. Never displayed.
    birth_date = models.DateField(null=True, blank=True)
    parent_consent = models.BooleanField(default=False)

    posting_blocked = models.BooleanField(default=False)
    removed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    last_feed_seen_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["person", "kind"], name="one_profile_per_kind"),
        ]

    def __str__(self):
        return self.username or f"(no name yet) {self.public_id}"

    @property
    def is_trainer(self) -> bool:
        return self.kind == ProfileKind.TRAINER


class GymLink(models.Model):
    """
    "This profile trains at this gym." Written only when the profile is opened
    from that gym (a member's or employee's card of that gym, or a trainer's
    staff assignment there). Never shown on the profile. It is how the "My gym"
    feed, a gym's own statistics, and which coaches may verify are decided,
    without reading any gym's private data.
    """

    profile = models.ForeignKey(Profile, on_delete=models.CASCADE, related_name="gym_links")
    gym = models.ForeignKey(Gym, on_delete=models.CASCADE, related_name="+")
    since = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["profile", "gym"], name="one_link_per_profile_gym"),
        ]

    def __str__(self):
        return f"{self.profile_id} trains at {self.gym_id}"
