"""
A member's own training record: plans, lifting sets, swims and runs, weight.

All of it is the member's. Staff can see it (a trainer helps with a plan) but it
is not part of the gym's business records, so none of it is money or audit.
Protected by row-level security like everything else.
"""

import uuid
from decimal import Decimal

from django.db import models
from django.utils import timezone

from apps.gyms.models import GymOwnedModel
from apps.members.models import Member
from apps.people.models import Person


class MuscleGroup(models.TextChoices):
    CHEST = "chest", "Chest"
    BACK = "back", "Back"
    LEGS = "legs", "Legs"
    SHOULDERS = "shoulders", "Shoulders"
    ARMS = "arms", "Arms"
    GLUTES = "glutes", "Glutes"
    CORE = "core", "Core"
    WHOLE_BODY = "whole", "Whole body"


class Exercise(models.Model):
    """
    One exercise in the library (question 40, decided 2026-12-24), the same for
    every gym and written by the platform team. Plans pick from it, or the
    member types their own. A picture is uploaded by the team, never copied.
    """

    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    name = models.CharField(max_length=60, unique=True)
    muscle_group = models.CharField(max_length=9, choices=MuscleGroup.choices)
    equipment = models.CharField(max_length=60, blank=True)  # "Barbell", "None", ...
    how_to = models.TextField(max_length=800, blank=True)
    picture = models.BinaryField(null=True, blank=True)
    # A short looping clip of the movement (decision 0066), kept as a file in
    # EXERCISE_VIDEOS_DIR, named after the exercise's public_id. Empty: none yet.
    video_name = models.CharField(max_length=80, blank=True)
    is_active = models.BooleanField(default=True)
    created_by = models.ForeignKey(Person, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["muscle_group", "name"]

    def __str__(self):
        return self.name


class WorkoutPlan(GymOwnedModel):
    """A list of exercises a member (or their trainer) wrote for a session."""

    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    member = models.ForeignKey(Member, on_delete=models.PROTECT, related_name="plans")
    name = models.CharField(max_length=60)
    # Who wrote it when it was not the member: their trainer.
    made_by = models.ForeignKey(
        Person, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name", "id"]


class PlanExercise(GymOwnedModel):
    plan = models.ForeignKey(WorkoutPlan, on_delete=models.CASCADE, related_name="exercises")
    name = models.CharField(max_length=60)
    # Set when the name was picked from the library; empty when typed by the member.
    exercise = models.ForeignKey(
        Exercise, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    sets = models.PositiveSmallIntegerField(default=3)
    reps = models.PositiveSmallIntegerField(default=10)
    kg = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True)
    position = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["position", "id"]


class WorkoutSession(GymOwnedModel):
    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    member = models.ForeignKey(Member, on_delete=models.PROTECT, related_name="workouts")
    plan = models.ForeignKey(
        WorkoutPlan, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    title = models.CharField(max_length=60, blank=True)
    started_at = models.DateTimeField(default=timezone.now)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-started_at"]


class SetLog(GymOwnedModel):
    """One set: so many kilograms, so many times."""

    workout = models.ForeignKey(WorkoutSession, on_delete=models.CASCADE, related_name="sets")
    member = models.ForeignKey(Member, on_delete=models.PROTECT, related_name="+")
    # The exercise as the member wrote it; matching ignores capitals and spaces.
    exercise = models.CharField(max_length=60)
    set_no = models.PositiveSmallIntegerField(default=1)
    kg = models.DecimalField(max_digits=6, decimal_places=2, default=Decimal("0"))
    reps = models.PositiveSmallIntegerField()
    done_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["done_at", "id"]
        indexes = [models.Index(fields=["member", "exercise"])]


class ActivityKind(models.TextChoices):
    SWIM = "swim", "Swimming"
    RUN = "run", "Running"
    BIKE = "bike", "Cycling"
    ROW = "row", "Rowing"
    WALK = "walk", "Walking"
    OTHER = "other", "Something else"


class ActivityLog(GymOwnedModel):
    """A swim, a run, a ride: how far and how long. Other things: just how long."""

    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    member = models.ForeignKey(Member, on_delete=models.PROTECT, related_name="activities")
    kind = models.CharField(max_length=5, choices=ActivityKind.choices)
    done_on = models.DateField(default=timezone.localdate)
    seconds = models.PositiveIntegerField()
    distance_m = models.PositiveIntegerField(null=True, blank=True)
    # Laps and the length of one lap, when the member counted laps.
    laps = models.PositiveSmallIntegerField(null=True, blank=True)
    lap_length_m = models.PositiveSmallIntegerField(null=True, blank=True)
    note = models.CharField(max_length=120, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-done_on", "-id"]
        indexes = [models.Index(fields=["member", "kind"])]


class WeightSource(models.TextChoices):
    TYPED = "typed", "Typed"
    PHOTO = "photo", "Read from a photo of the scale"


class WeightLog(GymOwnedModel):
    member = models.ForeignKey(Member, on_delete=models.PROTECT, related_name="weights")
    kg = models.DecimalField(max_digits=5, decimal_places=1)
    measured_on = models.DateField(default=timezone.localdate)
    source = models.CharField(
        max_length=5, choices=WeightSource.choices, default=WeightSource.TYPED
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["measured_on", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["member", "measured_on"], name="one_weight_per_member_per_day"
            )
        ]


class BodyGoal(GymOwnedModel):
    """The weight a member wants to reach. One per member."""

    member = models.OneToOneField(Member, on_delete=models.PROTECT, related_name="body_goal")
    target_kg = models.DecimalField(max_digits=5, decimal_places=1)
