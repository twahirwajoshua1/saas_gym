"""
Mobile money paid straight into the gym's own MTN or Airtel merchant account.

Decision 0062. Gym OS never holds the money: each gym connects its own
merchant account with the keys MTN or Airtel gave it. Until a gym has
connected and the connection has been tested, nothing here is used and members
keep paying the way they did.
"""

import uuid

from django.db import models

from apps.billing.models import Invoice, Payment
from apps.gyms.models import GymOwnedModel
from apps.members.models import Member


class Provider(models.TextChoices):
    MTN = "mtn", "MTN MoMo"
    AIRTEL = "airtel", "Airtel Money"


class Connection(GymOwnedModel):
    """
    A gym's own merchant account with one provider. The secret parts are kept
    encrypted (apps/mobilemoney/secrets.py) and never shown again once saved.
    """

    provider = models.CharField(max_length=10, choices=Provider.choices)
    # Test (the provider's sandbox) or real money.
    is_live = models.BooleanField(default=False)
    # Where the provider's service answers. MTN and Airtel give it with the keys.
    base_url = models.URLField(max_length=200)
    # MTN: the "target environment" name they give (for example "mtnrwanda").
    target_environment = models.CharField(max_length=40, blank=True)
    # MTN: API user and subscription key; Airtel: client ID.
    username = models.CharField(max_length=120)
    subscription_key_encrypted = models.TextField(blank=True)
    # MTN: API key; Airtel: client secret.
    secret_encrypted = models.TextField()
    # Members see the button only once a test has succeeded and the owner switched it on.
    tested_ok_at = models.DateTimeField(null=True, blank=True)
    last_error = models.CharField(max_length=300, blank=True)
    is_on = models.BooleanField(default=False)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["gym", "provider"], name="one_connection_per_provider")
        ]

    def __str__(self):
        return f"{self.gym.name}: {self.get_provider_display()}"

    @property
    def ready(self) -> bool:
        return self.is_on and self.tested_ok_at is not None


class RequestStatus(models.TextChoices):
    WAITING = "waiting", "Waiting for the member"
    PAID = "paid", "Paid"
    FAILED = "failed", "Not paid"
    # Money arrived but the bill had meanwhile been paid another way: a person decides.
    CHECK_AT_DESK = "check", "Paid, reception to check"


class PayRequest(GymOwnedModel):
    """
    One "please pay" sent to a member's phone. Its public_id is the reference
    the provider knows it by. When the provider says it is paid, the payment
    and receipt are recorded once (the public_id is the payment's idempotency key).
    """

    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    provider = models.CharField(max_length=10, choices=Provider.choices)
    member = models.ForeignKey(Member, on_delete=models.PROTECT, related_name="pay_requests")
    invoice = models.ForeignKey(Invoice, on_delete=models.PROTECT, related_name="pay_requests")
    amount_rwf = models.PositiveIntegerField()
    phone = models.CharField(max_length=16)
    status = models.CharField(
        max_length=10, choices=RequestStatus.choices, default=RequestStatus.WAITING
    )
    provider_reference = models.CharField(max_length=80, blank=True)
    reason = models.CharField(max_length=200, blank=True)
    payment = models.OneToOneField(
        Payment, null=True, blank=True, on_delete=models.PROTECT, related_name="pay_request"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    checked_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.amount_rwf} RWF from {self.member_id} ({self.status})"
