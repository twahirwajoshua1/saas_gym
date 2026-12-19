from django.db import models


class JobRun(models.Model):
    """
    One run of a scheduled job (for example the nightly one). Written when the run
    starts and finished when it ends, so a run that was cut off shows as unfinished.
    Platform-level: it belongs to no gym and holds no personal data.
    """

    name = models.CharField(max_length=40)
    started_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    ok = models.BooleanField(null=True, blank=True)
    # One line per step: what it did, or what went wrong.
    summary = models.TextField(blank=True)

    class Meta:
        ordering = ["-started_at", "-id"]
        indexes = [models.Index(fields=["name", "-started_at"])]

    def __str__(self):
        return f"{self.name} {self.started_at:%Y-%m-%d %H:%M}"
