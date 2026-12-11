"""
The places in a gym: the floor, the pool, the sauna, a boxing ring, courts.

The owner writes each place down once: what it is, whether members just walk
in or book a time, how many lanes or courts it has, and which service (and so
which packages) let a member use it. Classes, trainers and massages are not
places: they already have their own timetables.

Everything here belongs to one gym and is protected by row-level security as
well as `.for_gym()`.
"""

import uuid
from datetime import time

from django.db import models
from django.utils import timezone

from apps.gyms.models import Branch, GymOwnedModel
from apps.members.models import Member, Service


class PlaceKind(models.TextChoices):
    FLOOR = "floor", "Gym floor"
    STUDIO = "studio", "Studio"
    POOL = "pool", "Swimming pool"
    SAUNA = "sauna", "Sauna or steam room"
    BOXING = "boxing", "Boxing or martial arts"
    COURT = "court", "Court"
    OTHER = "other", "Something else"


class PlaceUse(models.TextChoices):
    OPEN = "open", "Walk in (check in only)"
    SLOT = "slot", "Book a time"


class Place(GymOwnedModel):
    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    branch = models.ForeignKey(Branch, on_delete=models.PROTECT, related_name="+")
    name = models.CharField(max_length=80)
    kind = models.CharField(max_length=8, choices=PlaceKind.choices, default=PlaceKind.OTHER)
    use = models.CharField(max_length=5, choices=PlaceUse.choices, default=PlaceUse.OPEN)

    # For a place booked by time: how long one booking lasts, how many lanes or
    # courts there are, and how many people may share one of them (a sauna is one
    # room for six; a lane is one swimmer).
    slot_minutes = models.PositiveSmallIntegerField(default=60)
    units = models.PositiveSmallIntegerField(default=1)
    people_per_unit = models.PositiveSmallIntegerField(default=1)
    opens_at = models.TimeField(default=time(6, 0))
    closes_at = models.TimeField(default=time(21, 0))

    # Only for a pool: the length of one lap, in metres, so laps become distance.
    pool_length_m = models.PositiveSmallIntegerField(null=True, blank=True)

    # The service a member needs in their package to use this place. Empty means
    # every member with a membership that is running.
    service = models.ForeignKey(
        Service, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )

    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["branch__name", "name"]
        constraints = [
            models.UniqueConstraint(
                fields=["gym", "branch", "name"], name="one_place_name_per_branch"
            ),
            models.CheckConstraint(
                condition=models.Q(units__gte=1, people_per_unit__gte=1, slot_minutes__gte=10),
                name="place_sizes_positive",
            ),
        ]

    def __str__(self):
        return self.name

    @property
    def capacity(self) -> int:
        return self.units * self.people_per_unit

    @property
    def is_booked(self) -> bool:
        return self.use == PlaceUse.SLOT


class PlaceBooking(GymOwnedModel):
    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    place = models.ForeignKey(Place, on_delete=models.PROTECT, related_name="bookings")
    member = models.ForeignKey(Member, on_delete=models.PROTECT, related_name="place_bookings")
    held_on = models.DateField()
    starts_at = models.TimeField()
    # Which lane or court, when a place has several and one person has each.
    unit = models.PositiveSmallIntegerField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now)
    cancelled_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["held_on", "starts_at", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["place", "member", "held_on", "starts_at"],
                condition=models.Q(cancelled_at__isnull=True),
                name="one_open_place_booking_per_member_and_time",
            )
        ]

    @property
    def is_open(self) -> bool:
        return self.cancelled_at is None


class PlaceVisit(GymOwnedModel):
    """A member said they are in a walk-in place (the sauna, the floor)."""

    place = models.ForeignKey(Place, on_delete=models.PROTECT, related_name="visits")
    member = models.ForeignKey(Member, on_delete=models.PROTECT, related_name="place_visits")
    at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-at"]
