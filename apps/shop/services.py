"""
Selling from the gym's shop and keeping count of the stock. Decision 0068.

- Standard and Premium (0061), inside Inventory and Maintenance.
- The desk sells: tick quantities, choose how they paid, press Sell. The sale
  is numbered (SHOP-000001) and its money joins the person's shift.
- A sale is never refused because the stock figure says zero: the figure may
  be wrong, the customer is in front of you. The product shows "count again".
- Managers add products, set prices, record what arrived and what they counted.
- Owners reverse a sale with a reason; the items go back on the shelf.
"""

import io
import uuid
from dataclasses import dataclass
from datetime import datetime

from django.db import transaction
from django.db.models import Max, Q, Sum
from django.utils import timezone
from PIL import Image, ImageOps, UnidentifiedImageError

from apps.audit import services as audit
from apps.gyms.models import Gym, StaffAssignment
from apps.gyms.permissions import FRONT_DESK_ROLES, MANAGER_ROLES, OWNER_ONLY, require_role
from apps.members.services import InvalidDetails
from apps.modules import plans
from apps.modules import services as module_services
from apps.modules.catalog import INVENTORY_MAINTENANCE
from apps.shop.models import METHODS, MoveKind, Product, Sale, SaleLine, SaleReversal, StockMove

LOW_STOCK = 5


def shop_open(gym: Gym) -> bool:
    """Inventory is switched on and the plan includes the shop (Standard and up, paid)."""
    return module_services.is_enabled(gym, INVENTORY_MAINTENANCE) and plans.has_feature(
        gym, plans.SHOP
    )


def _same_gym(by: StaffAssignment, record) -> None:
    if record.gym_id != by.gym_id:
        raise InvalidDetails("record", "different_gym")


def _open_or_refuse(gym: Gym) -> None:
    if not shop_open(gym):
        raise InvalidDetails("shop", "closed")


# --- Products ------------------------------------------------------------------


def save_product(
    *, by: StaffAssignment, name: str, price_rwf, product: Product | None = None
) -> Product:
    require_role(by, MANAGER_ROLES)
    _open_or_refuse(by.gym)
    name = " ".join((name or "").split())[:80]
    if not name:
        raise InvalidDetails("name", "required")
    try:
        price = int(str(price_rwf).replace(",", "").strip())
    except (TypeError, ValueError):
        raise InvalidDetails("price_rwf", "invalid") from None
    if not 0 < price <= 10_000_000:
        raise InvalidDetails("price_rwf", "invalid")
    clash = Product.objects.for_gym(by.gym).filter(name__iexact=name)
    if product is not None:
        _same_gym(by, product)
        clash = clash.exclude(pk=product.pk)
    if clash.exists():
        raise InvalidDetails("name", "taken")
    product = product or Product(gym=by.gym)
    product.name, product.price_rwf = name, price
    product.save()
    return product


def switch_product(*, by: StaffAssignment, product: Product, on: bool) -> None:
    require_role(by, MANAGER_ROLES)
    _same_gym(by, product)
    product.is_active = on
    product.save(update_fields=["is_active"])


@dataclass
class Shelf:
    product: Product
    in_stock: int

    @property
    def low(self) -> bool:
        return self.in_stock <= LOW_STOCK


def shelf(gym: Gym, active_only: bool = True) -> list[Shelf]:
    products = (
        Product.objects.for_gym(gym).defer("picture").annotate(has_picture=Q(picture__isnull=False))
    )
    if active_only:
        products = products.filter(is_active=True)
    counts = dict(
        StockMove.objects.for_gym(gym)
        .values("product_id")
        .annotate(n=Sum("change"))
        .values_list("product_id", "n")
    )
    return [Shelf(p, counts.get(p.id, 0) or 0) for p in products]


def _move(by, product, change, kind, *, sale=None, note=""):
    return StockMove.objects.create(
        gym=by.gym, product=product, change=change, kind=kind, sale=sale, note=note, by=by.person
    )


@transaction.atomic
def receive(*, by: StaffAssignment, product: Product, quantity) -> StockMove:
    """New stock arrived."""
    require_role(by, MANAGER_ROLES)
    _same_gym(by, product)
    quantity = _whole(quantity, "quantity", low=1)
    return _move(by, product, quantity, MoveKind.RECEIVED)


@transaction.atomic
def count(*, by: StaffAssignment, product: Product, on_shelf) -> StockMove | None:
    """What was really on the shelf. The difference is recorded, not overwritten."""
    require_role(by, MANAGER_ROLES)
    _same_gym(by, product)
    on_shelf = _whole(on_shelf, "on_shelf", low=0)
    now = next(s.in_stock for s in shelf(by.gym, active_only=False) if s.product.pk == product.pk)
    if on_shelf == now:
        return None
    return _move(by, product, on_shelf - now, MoveKind.COUNTED, note=f"Counted {on_shelf}")


def _whole(value, field: str, *, low: int) -> int:
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        raise InvalidDetails(field, "invalid") from None
    if not low <= number <= 100_000:
        raise InvalidDetails(field, "invalid")
    return number


# --- Selling -------------------------------------------------------------------


@transaction.atomic
def sell(*, by: StaffAssignment, quantities: dict, method: str, idempotency_key) -> Sale:
    """
    Sell what was ticked: {product public_id: quantity}. The same form twice
    makes one sale.
    """
    require_role(by, FRONT_DESK_ROLES)
    _open_or_refuse(by.gym)
    earlier = Sale.objects.for_gym(by.gym).filter(idempotency_key=idempotency_key).first()
    if earlier is not None:
        return earlier
    if method not in dict(METHODS):
        raise InvalidDetails("method", "invalid")
    products = {
        str(p.public_id): p
        for p in Product.objects.for_gym(by.gym).filter(
            is_active=True, public_id__in=[k for k in quantities if _is_uuid(k)]
        )
    }
    lines = []
    for key, value in quantities.items():
        product = products.get(key)
        if product is None:
            continue
        quantity = _whole(value or 0, "quantity", low=0)
        if quantity:
            lines.append((product, quantity))
    if not lines:
        raise InvalidDetails("quantity", "nothing")

    Gym.objects.select_for_update().filter(pk=by.gym_id).first()  # one number at a time
    last = Sale.objects.for_gym(by.gym).aggregate(n=Max("number"))["n"] or 0
    sale = Sale.objects.create(
        gym=by.gym,
        number=last + 1,
        total_rwf=sum(p.price_rwf * q for p, q in lines),
        method=method,
        sold_by=by.person,
        idempotency_key=idempotency_key,
    )
    for product, quantity in lines:
        SaleLine.objects.create(
            gym=by.gym, sale=sale, product=product, quantity=quantity, price_rwf=product.price_rwf
        )
        _move(by, product, -quantity, MoveKind.SOLD, sale=sale)
    audit.record(
        action="shop.sold",
        summary=f"{sale.display_number}: {sale.total_rwf:,} RWF",
        gym=by.gym,
        actor=by.person,
        target=sale,
    )
    return sale


def _is_uuid(text: str) -> bool:
    try:
        uuid.UUID(str(text))
    except ValueError:
        return False
    return True


@transaction.atomic
def reverse(*, by: StaffAssignment, sale: Sale, reason: str) -> SaleReversal:
    """Undo a sale made by mistake. Owner only; the items go back on the shelf."""
    require_role(by, OWNER_ONLY)
    _same_gym(by, sale)
    reason = " ".join((reason or "").split())
    if not reason:
        raise InvalidDetails("reason", "required")
    if SaleReversal.objects.for_gym(by.gym).filter(sale=sale).exists():
        raise InvalidDetails("sale", "already_reversed")
    reversal = SaleReversal.objects.create(gym=by.gym, sale=sale, reason=reason[:300], by=by.person)
    for line in sale.lines.all():
        _move(by, line.product, line.quantity, MoveKind.RETURNED, sale=sale)
    audit.record(
        action="shop.reversed",
        summary=f"{sale.display_number} was reversed: {reason[:100]}",
        gym=by.gym,
        actor=by.person,
        target=sale,
    )
    return reversal


def sales_since(gym: Gym, since: datetime):
    return (
        Sale.objects.for_gym(gym)
        .filter(sold_at__gte=since)
        .select_related("sold_by")
        .prefetch_related("lines__product")
    )


def takings_by_method(gym: Gym, person, since: datetime) -> dict[str, int]:
    """What this person took in the shop since a moment, by how it was paid. For the shift."""
    rows = (
        Sale.objects.for_gym(gym)
        .filter(sold_by=person, sold_at__gte=since, reversal__isnull=True)
        .values("method")
        .annotate(total=Sum("total_rwf"))
    )
    return {row["method"]: row["total"] or 0 for row in rows}


def today_start():
    return timezone.make_aware(datetime.combine(timezone.localdate(), datetime.min.time()))


# --- Photos -------------------------------------------------------------------------

# A drawing for each kind of thing a gym sells, until the gym adds its own photo.
# First match wins, so the more specific words come first.
DRAWINGS = (
    ("shake", ("shake", "smoothie", "shaker")),
    ("tub", ("whey", "protein", "creatine", "supplement", "bcaa", "vitamin", "powder")),
    ("bar", ("bar", "snack", "biscuit", "cookie")),
    ("water", ("water", "amazi", "bottle")),
    ("can", ("energy", "soda", "fanta", "coke", "cola", "drink", "red bull", "can")),
    ("juice", ("juice", "jus", "umutobe")),
    ("coffee", ("coffee", "tea", "icyayi", "ikawa")),
    ("shirt", ("shirt", "tee", "top", "vest", "jersey", "hoodie", "short", "legging", "cloth")),
    ("towel", ("towel", "isume")),
    ("gloves", ("glove", "wrap", "strap", "belt")),
)


def drawing_for(name: str) -> str:
    text = (name or "").lower()
    for drawing, words in DRAWINGS:
        if any(word in text for word in words):
            return drawing
    return "item"


def save_picture(*, by: StaffAssignment, product: Product, data: bytes) -> Product:
    """The gym's own photo of a product: made small and square, kept with it."""
    require_role(by, MANAGER_ROLES)
    _same_gym(by, product)
    if not data or data.lstrip()[:5] in (b"<svg ", b"<?xml"):
        raise InvalidDetails("picture", "not_a_picture")
    try:
        image = ImageOps.exif_transpose(Image.open(io.BytesIO(data))).convert("RGB")
    except (UnidentifiedImageError, OSError):
        raise InvalidDetails("picture", "not_a_picture") from None
    image = ImageOps.fit(image, (480, 480))
    out = io.BytesIO()
    image.save(out, "JPEG", quality=82)
    product.picture = out.getvalue()
    product.save(update_fields=["picture"])
    return product
