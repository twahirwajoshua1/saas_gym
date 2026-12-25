"""
The gym's shop: water, protein, clothes. Decision 0068.

Sales, their lines, reversals and every stock movement are permanent, like all
money records: a mistake is undone by a reversal, and a wrong stock figure by a
count, never by editing. How many are on the shelf is the sum of the moves.
"""

import uuid

from django.db import models

from apps.gyms.models import GymOwnedModel
from apps.people.models import Person

# The same words billing uses, so the shift's cash adds up across both.
METHODS = [
    ("cash", "Cash"),
    ("mtn_momo", "MTN Mobile Money"),
    ("airtel_money", "Airtel Money"),
    ("card", "Card"),
]


class Product(GymOwnedModel):
    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    name = models.CharField(max_length=80)
    price_rwf = models.PositiveIntegerField()
    # The gym's own photo of it, taken with a phone. Empty: a drawing is chosen
    # from the name (static/img/products).
    picture = models.BinaryField(null=True, blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]
        constraints = [
            models.UniqueConstraint(fields=["gym", "name"], name="unique_product_name_per_gym")
        ]

    def __str__(self):
        return self.name


class Sale(GymOwnedModel):
    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    number = models.PositiveIntegerField()
    total_rwf = models.PositiveIntegerField()
    method = models.CharField(max_length=20, choices=METHODS)
    sold_by = models.ForeignKey(Person, on_delete=models.PROTECT, related_name="+")
    sold_at = models.DateTimeField(auto_now_add=True)
    idempotency_key = models.UUIDField()

    class Meta:
        ordering = ["-number"]
        constraints = [
            models.UniqueConstraint(fields=["gym", "number"], name="unique_shop_sale_number"),
            models.UniqueConstraint(fields=["gym", "idempotency_key"], name="unique_shop_sale_key"),
        ]

    @property
    def display_number(self) -> str:
        return f"SHOP-{self.number:06d}"

    @property
    def is_reversed(self) -> bool:
        return hasattr(self, "reversal")


class SaleLine(GymOwnedModel):
    sale = models.ForeignKey(Sale, on_delete=models.PROTECT, related_name="lines")
    product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name="+")
    quantity = models.PositiveIntegerField()
    price_rwf = models.PositiveIntegerField()  # each, as it was that day


class SaleReversal(GymOwnedModel):
    sale = models.OneToOneField(Sale, on_delete=models.PROTECT, related_name="reversal")
    reason = models.CharField(max_length=300)
    by = models.ForeignKey(Person, on_delete=models.PROTECT, related_name="+")
    at = models.DateTimeField(auto_now_add=True)


class MoveKind(models.TextChoices):
    RECEIVED = "received", "Received"
    SOLD = "sold", "Sold"
    COUNTED = "counted", "Counted"
    RETURNED = "returned", "Sale reversed"


class StockMove(GymOwnedModel):
    product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name="moves")
    change = models.IntegerField()
    kind = models.CharField(max_length=10, choices=MoveKind.choices)
    sale = models.ForeignKey(
        Sale, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    note = models.CharField(max_length=200, blank=True)
    by = models.ForeignKey(Person, on_delete=models.PROTECT, related_name="+")
    at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-at", "-id"]
