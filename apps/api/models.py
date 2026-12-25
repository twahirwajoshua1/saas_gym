"""Keys that let another program read a gym's data (decision 0073)."""

from django.db import models

from apps.gyms.models import GymOwnedModel
from apps.people.models import Person


class ApiKey(GymOwnedModel):
    """
    One program the owner connected, such as their accounting software. Only a
    hash of the key is kept: it is shown once, when it is made.
    """

    name = models.CharField(max_length=80)
    prefix = models.CharField(max_length=12)  # the first characters, to tell keys apart
    key_hash = models.CharField(max_length=64, unique=True)
    created_by = models.ForeignKey(Person, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    last_used_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.name} ({self.prefix}…)"
