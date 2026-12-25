"""People who asked about the gym and have not joined yet. Decision 0065."""

import uuid

from django.db import models

from apps.gyms.models import GymOwnedModel
from apps.people.models import Person


class LeadStatus(models.TextChoices):
    NEW = "new", "Asked"
    CONTACTED = "contacted", "Contacted"
    VISITED = "visited", "Came to visit"
    JOINED = "joined", "Joined"
    LOST = "lost", "Not interested"


class LeadSource(models.TextChoices):
    PAGE = "page", "Gym's page"
    DESK = "desk", "At the desk"


class Lead(GymOwnedModel):
    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    full_name = models.CharField(max_length=150)
    phone = models.CharField(max_length=16)
    visit_on = models.DateField(null=True, blank=True)  # the day they said they would come
    interest = models.CharField(max_length=200, blank=True)
    source = models.CharField(max_length=10, choices=LeadSource.choices, default=LeadSource.PAGE)
    status = models.CharField(max_length=10, choices=LeadStatus.choices, default=LeadStatus.NEW)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    contacted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.full_name} ({self.get_status_display()})"


class LeadNote(GymOwnedModel):
    """What happened when somebody followed a lead up (the full CRM, Premium)."""

    lead = models.ForeignKey(Lead, on_delete=models.CASCADE, related_name="notes")
    text = models.CharField(max_length=500)
    by = models.ForeignKey(Person, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
